"""The /chess route's hardened external-fetch behavior.

All external HTTP is mocked; these tests cover the success path, the
timeout/failure fallbacks, the per-request timeout wiring, the overall
fetch deadline, and the 5-minute result cache (including empty results).
"""
import json
import re
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import requests

import app as site


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text=''):
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        return self._json


SAMPLE_PGN = '''[Event "Live Chess"]
[Site "Chess.com"]
[Date "2024.03.11"]
[White "mtmccarthy14"]
[Black "opponent1"]
[Result "1-0"]
[TimeControl "900+10"]
[ECO "B01"]
[ECOUrl "https://www.chess.com/openings/Scandinavian-Defense"]
[UTCDate "2024.03.12"]
[UTCTime "00:05:00"]
[Link "https://www.chess.com/game/live/123456789"]

1. e4 d5 2. exd5 1-0


[Event "Live Chess"]
[Site "Chess.com"]
[Date "2024.03.11"]
[White "opponent2"]
[Black "mtmccarthy14"]
[Result "0-1"]
[TimeControl "300+0"]
[ECO "A45"]
[ECOUrl "https://www.chess.com/openings/Indian-Game"]
[UTCDate "2024.03.12"]
[UTCTime "00:20:00"]
[Link "https://www.chess.com/game/live/987654321"]

1. d4 Nf6 0-1
'''

SAMPLE_LICHESS_NDJSON = '\n'.join([
    json.dumps({
        'id': 'abcd1234',
        'createdAt': int(datetime(2024, 3, 12, 0, 30, tzinfo=timezone.utc).timestamp() * 1000),
        'winner': 'white',
        'players': {'white': {'user': {'name': 'midnightconquer'}},
                    'black': {'user': {'name': 'rival'}}},
        'clock': {'initial': 600, 'increment': 5},
        'opening': {'eco': 'C50', 'name': 'Italian Game', 'ply': 5},
    }),
    json.dumps({
        'id': 'efgh5678',
        'createdAt': int(datetime(2024, 3, 12, 0, 10, tzinfo=timezone.utc).timestamp() * 1000),
        'players': {'white': {'user': {'name': 'rival2'}},
                    'black': {'user': {'name': 'midnightconquer'}}},
    }),
])


@pytest.fixture
def chess_apis(monkeypatch):
    """Mock both chess APIs and record the requests."""
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith('/games/archives'):
            return FakeResponse(json_data={'archives': [
                'https://api.chess.com/pub/player/mtmccarthy14/games/2024/02',
                'https://api.chess.com/pub/player/mtmccarthy14/games/2024/03',
            ]})
        if url.endswith('/2024/03/pgn'):
            return FakeResponse(text=SAMPLE_PGN)
        if url.endswith('/2024/02/pgn'):
            return FakeResponse(text='')
        if url == 'https://lichess.org/api/games/user/midnightconquer':
            return FakeResponse(text=SAMPLE_LICHESS_NDJSON)
        raise AssertionError(f'unexpected URL {url}')

    monkeypatch.setattr(site.requests, 'get', fake_get)
    return calls


def test_chess_com_success_parses_games(chess_apis):
    games = site.fetch_chess_com_games()

    assert games, 'expected parsed games'
    newest = games[0]
    assert newest['white'] == 'opponent2'
    assert newest['black'] == 'mtmccarthy14'
    assert newest['result'] == '0-1'
    assert newest['time_control'] == '5+0'
    assert newest['platform'] == 'Chess.com'
    assert games[1]['time_control'] == '15+10'


def test_chess_com_sorts_by_utc_time_before_truncating(chess_apis):
    assert [game['white'] for game in site.fetch_chess_com_games(max_games=1)] == ['opponent2']


def test_chess_com_skips_older_archive_when_newest_fills_limit(chess_apis):
    games = site.fetch_chess_com_games(max_games=2)

    assert len(games) == 2
    assert [url.rsplit('/', 2)[-2:] for url, _ in chess_apis] == [
        ['games', 'archives'], ['03', 'pgn'],
    ]


def test_chess_com_requests_use_configured_timeout(chess_apis):
    site.fetch_chess_com_games()

    assert chess_apis, 'expected at least one HTTP call'
    for _url, kwargs in chess_apis:
        assert kwargs.get('timeout') == site.CHESS_API_TIMEOUT


def test_chess_com_timeout_reports_failure(monkeypatch):
    def timing_out(url, **kwargs):
        raise requests.exceptions.Timeout('simulated timeout')

    monkeypatch.setattr(site.requests, 'get', timing_out)
    assert site.fetch_chess_com_games() is None


def test_chess_com_non_200_reports_failure(monkeypatch):
    monkeypatch.setattr(site.requests, 'get',
                        lambda url, **kwargs: FakeResponse(status_code=503))
    assert site.fetch_chess_com_games() is None


def test_lichess_success_parses_games(chess_apis):
    games = site.fetch_lichess_games()

    assert len(games) == 2
    assert games[0]['platform'] == 'Lichess'
    assert games[0]['white'] == 'midnightconquer'
    assert games[0]['result'] == '1-0'
    assert games[0]['time_control'] == '10+5'
    assert games[0]['url'] == 'https://lichess.org/abcd1234'
    assert games[0]['opening'] == 'Italian Game'
    assert games[1]['result'] == '1/2-1/2'
    assert games[1]['opening'] == 'Unknown'
    assert chess_apis[0][1].get('timeout') == site.CHESS_API_TIMEOUT


def test_lichess_requests_opening_names(chess_apis):
    site.fetch_lichess_games()

    assert chess_apis[0][1]['params']['opening'] == 'true'


@pytest.mark.skipif(not hasattr(time, 'tzset'), reason='requires time.tzset')
def test_lichess_formats_dates_in_utc(chess_apis, monkeypatch):
    try:
        with monkeypatch.context() as local:
            local.setenv('TZ', 'EST5')
            time.tzset()
            assert site.fetch_lichess_games()[0]['date'] == '2024.03.12'
    finally:
        time.tzset()


def test_fetch_recent_games_returns_each_platforms_games(chess_apis):
    games = site.fetch_recent_games()

    assert [game['white'] for game in games['Chess.com']] == ['opponent2', 'mtmccarthy14']
    assert [game['white'] for game in games['Lichess']] == ['midnightconquer', 'rival2']


def test_chess_page_renders_chess_com_game_link_and_opening(client, chess_apis):
    response = client.get('/chess')

    assert response.status_code == 200
    assert b'href="https://www.chess.com/game/live/123456789"' in response.data
    assert b'Scandinavian Defense' in response.data


CHESS_COM_GAME = b'href="https://www.chess.com/game/live/987654321"'
LICHESS_GAME = b'href="https://lichess.org/abcd1234"'
NEW_LICHESS_GAME = b'href="https://lichess.org/fresh1234"'
OLDER_CHESS_COM_GAME = b'href="https://www.chess.com/game/live/555222"'
NO_RECENT_GAMES = b'No recent games found.'


def test_chess_page_shows_games_from_both_healthy_platforms(client, chess_apis):
    response = client.get('/chess')

    assert response.status_code == 200
    game_links = (LICHESS_GAME, CHESS_COM_GAME, b'href="https://lichess.org/efgh5678"',
                  b'href="https://www.chess.com/game/live/123456789"')
    positions = [response.data.index(link) for link in game_links]
    assert positions == sorted(positions)
    assert NO_RECENT_GAMES not in response.data


def test_chess_page_keeps_both_platforms_after_cache_expires_in_outage(client, chess_apis, monkeypatch):
    assert client.get('/chess').status_code == 200
    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    failed_calls = []

    def outage(url, **kwargs):
        failed_calls.append(url)
        return FakeResponse(status_code=503)

    monkeypatch.setattr(site.requests, 'get', outage)

    response = client.get('/chess')

    assert response.status_code == 200
    assert CHESS_COM_GAME in response.data
    assert LICHESS_GAME in response.data
    assert NO_RECENT_GAMES not in response.data
    assert len(failed_calls) == 2
    assert client.get('/chess').data == response.data
    assert len(failed_calls) == 2


@pytest.mark.parametrize('failure', ['http', 'deadline'])
def test_chess_page_keeps_last_chess_com_games_and_updates_lichess(client, chess_apis, monkeypatch, failure):
    assert client.get('/chess').status_code == 200
    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    release_chess_com = threading.Event()

    if failure == 'deadline':
        monkeypatch.setattr(site, 'CHESS_FETCH_DEADLINE', 0.5)

    def chess_com_down(url, **kwargs):
        if url.startswith('https://api.chess.com/'):
            if failure == 'deadline':
                release_chess_com.wait(timeout=10)
                return FakeResponse(json_data={'archives': []})
            return FakeResponse(status_code=503)
        return FakeResponse(text=SAMPLE_LICHESS_NDJSON.replace('abcd1234', 'fresh1234'))

    monkeypatch.setattr(site.requests, 'get', chess_com_down)

    try:
        response = client.get('/chess')
    finally:
        release_chess_com.set()

    assert response.status_code == 200
    assert CHESS_COM_GAME in response.data
    assert NEW_LICHESS_GAME in response.data
    assert LICHESS_GAME not in response.data


def test_chess_page_keeps_last_games_when_newest_archive_fails(client, chess_apis, monkeypatch):
    assert client.get('/chess').status_code == 200
    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    healthy_get = site.requests.get

    def newest_month_fails(url, **kwargs):
        if url.endswith('/2024/03/pgn'):
            return FakeResponse(status_code=500)
        if url.endswith('/2024/02/pgn'):
            older = SAMPLE_PGN.replace('2024.03', '2024.02').replace('987654321', '555222')
            return FakeResponse(text=older)
        return healthy_get(url, **kwargs)

    monkeypatch.setattr(site.requests, 'get', newest_month_fails)

    response = client.get('/chess')

    assert response.status_code == 200
    assert CHESS_COM_GAME in response.data
    assert LICHESS_GAME in response.data
    assert OLDER_CHESS_COM_GAME not in response.data


@pytest.mark.parametrize('older_failure', [500, 404, 'timeout', 'invalid-pgn'])
@pytest.mark.parametrize('warm_cache', [False, True], ids=['cold', 'warm'])
def test_chess_page_shows_newest_games_when_older_archive_fails(
    client, chess_apis, monkeypatch, older_failure, warm_cache,
):
    if warm_cache:
        assert CHESS_COM_GAME in client.get('/chess').data
        site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    healthy_get = site.requests.get
    attempted_months = []

    def older_month_fails(url, **kwargs):
        if url.endswith('/2024/03/pgn'):
            attempted_months.append('03')
            return FakeResponse(text=SAMPLE_PGN.replace('987654321', '123456780'))
        if url.endswith('/2024/02/pgn'):
            attempted_months.append('02')
            if older_failure == 'timeout':
                raise requests.exceptions.Timeout('simulated older archive timeout')
            if older_failure == 'invalid-pgn':
                return FakeResponse(text='<html>Archive unavailable</html>')
            return FakeResponse(status_code=older_failure)
        return healthy_get(url, **kwargs)

    monkeypatch.setattr(site.requests, 'get', older_month_fails)
    response = client.get('/chess')

    assert response.status_code == 200
    assert b'href="https://www.chess.com/game/live/123456780"' in response.data
    assert CHESS_COM_GAME not in response.data
    assert LICHESS_GAME in response.data
    assert attempted_months == ['03', '02']


def test_chess_page_replaces_last_games_with_successful_empty_response(client, chess_apis, monkeypatch):
    assert client.get('/chess').status_code == 200
    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    monkeypatch.setattr(site.requests, 'get', lambda *a, **k: FakeResponse(json_data={'archives': []}))

    response = client.get('/chess')

    assert response.status_code == 200
    assert NO_RECENT_GAMES in response.data
    assert CHESS_COM_GAME not in response.data and LICHESS_GAME not in response.data


@pytest.mark.parametrize(('url_suffix', 'body'), [
    ('/2024/03/pgn', '<html>Archive unavailable</html>'),
    ('/midnightconquer', '{"error": "Unavailable"}'),
    ('/midnightconquer', SAMPLE_LICHESS_NDJSON.replace('abcd1234', 'fresh1234') + '\n{"id":'),
], ids=['bad-pgn', 'error-json', 'truncated-ndjson'])
def test_chess_page_keeps_last_games_when_api_returns_invalid_body(
    client, chess_apis, monkeypatch, url_suffix, body,
):
    before = client.get('/chess')
    assert CHESS_COM_GAME in before.data and LICHESS_GAME in before.data
    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    healthy_get = site.requests.get

    def invalid_body(url, **kwargs):
        if url.endswith(url_suffix):
            return FakeResponse(text=body)
        return healthy_get(url, **kwargs)

    monkeypatch.setattr(site.requests, 'get', invalid_body)

    assert client.get('/chess').data == before.data


def test_lichess_connection_error_reports_failure(monkeypatch):
    def failing(url, **kwargs):
        raise requests.exceptions.ConnectionError('simulated outage')

    monkeypatch.setattr(site.requests, 'get', failing)
    assert site.fetch_lichess_games() is None


def test_fetch_recent_games_enforces_overall_deadline(monkeypatch):
    """Report a hung platform as failed and return the fast platform's games."""
    monkeypatch.setattr(site, 'CHESS_FETCH_DEADLINE', 0.2)

    release_hung_fetch = threading.Event()

    def hung_fetch(*args, **kwargs):
        release_hung_fetch.wait(timeout=10)
        return [{'platform': 'Chess.com', 'white': 'too', 'black': 'slow', 'date': '2024.01.01'}]

    fast_games = [{'platform': 'Lichess', 'white': 'a', 'black': 'b', 'date': '2024.03.01'}]
    monkeypatch.setattr(site, 'fetch_chess_com_games', hung_fetch)
    monkeypatch.setattr(site, 'fetch_lichess_games', lambda *a, **k: list(fast_games))

    try:
        start = time.monotonic()
        games = site.fetch_recent_games()
        elapsed = time.monotonic() - start
    finally:
        release_hung_fetch.set()

    assert games == {'Chess.com': None, 'Lichess': fast_games}
    assert elapsed < 2, f'deadline not enforced (took {elapsed:.2f}s)'


def test_chess_route_caches_results(client, chess_apis):
    assert client.get('/chess').status_code == 200
    assert len(chess_apis) == 4
    assert client.get('/chess').status_code == 200
    assert len(chess_apis) == 4, 'second request within TTL must hit the cache'

    site._games_cache['timestamp'] -= site.CACHE_TTL + 1
    assert client.get('/chess').status_code == 200
    assert len(chess_apis) == 8, 'expired cache must trigger a refetch'


def test_chess_route_expires_when_wall_time_advances_during_pause(client, chess_apis, monkeypatch):
    wall_time = 1700000000
    monkeypatch.setattr(site, 'time', SimpleNamespace(time=lambda: wall_time, monotonic=lambda: 100))

    assert client.get('/chess').status_code == 200
    calls_before_pause = len(chess_apis)
    wall_time += site.CACHE_TTL + 1

    assert client.get('/chess').status_code == 200
    assert len(chess_apis) == 2 * calls_before_pause


def test_chess_route_does_not_retry_cold_outage_within_ttl(client, monkeypatch):
    calls = []

    def failing(url, **kwargs):
        calls.append(url)
        raise requests.exceptions.ConnectionError('simulated outage')

    monkeypatch.setattr(site.requests, 'get', failing)

    response = client.get('/chess')
    assert response.status_code == 200
    assert NO_RECENT_GAMES in response.data
    assert len(calls) == 2

    calls.clear()
    assert client.get('/chess').status_code == 200
    assert calls == [], 'a down API must not be re-queried within the TTL'


@pytest.mark.parametrize('raw,expected', [
    ('900+10', '15+10'),
    ('300+0', '5+0'),
    ('5+3', '0:05+3'),
    ('600', '10'),
    ('30', '0:30'),
    ('3630+30', '60:30+30'),
    ('0+3', '0+3'),
    # Leading zeros are dropped and do not count toward the length limit.
    ('0000000600+3', '10+3'),
    ('0000000180', '3'),
    ('180+02', '3+2'),
    ('180+00', '3+0'),
    ('000+00', '0+0'),
    pytest.param('0' * 1000, '0', id='1000-zeros'),
    pytest.param('0' * 1000 + '90+3', '1:30+3', id='1000-zeros-then-90+3'),
    # More than nine significant digits is not a clock, so it is unchanged.
    ('999999999+2', '16666666:39+2'),
    ('1000000000+2', '1000000000+2'),
    ('0001000000000+02', '0001000000000+02'),
    pytest.param('9' * 5000, '9' * 5000, id='5000-nines'),
    ('Unknown', 'Unknown'),
    ('', 'Unknown'),
    (None, 'Unknown'),
    ('weird', 'weird'),
])
def test_format_time_control(raw, expected):
    assert site.format_time_control(raw) == expected


def _rendered_clocks(client, monkeypatch, time_control, clock):
    """Load /chess with one game per platform; return each card's clock label."""
    pgn = '[White "mtmccarthy14"]\n[Black "rival"]\n[Result "1-0"]'
    if time_control is not None:
        pgn += f'\n[TimeControl "{time_control}"]'
    game = {'id': 'abcd1234', 'players': {}}
    if clock is not None:
        game['clock'] = clock

    def fake_get(url, **kwargs):
        if url.endswith('/games/archives'):
            return FakeResponse(json_data={'archives': ['https://api.chess.com/2024/03']})
        return FakeResponse(text=pgn if url.endswith('/pgn') else json.dumps(game))

    monkeypatch.setattr(site.requests, 'get', fake_get)
    response = client.get('/chess')
    assert response.status_code == 200
    assert [len(games) for games in site._games_cache['data'].values()] == [1, 1]

    labels = {}
    # Each card starts with its platform badge and shows its clock last.
    cards = re.split(r'<span[^>]*>\s*(Chess\.com|Lichess)\s*</span>', response.get_data(as_text=True))
    for platform, card in zip(cards[1::2], cards[2::2]):
        label = re.search(r'fa-clock[^>]*></i>([^<]*)</span>', card)
        labels[platform] = label[1] if label else None
    assert set(labels) == {'Chess.com', 'Lichess'}
    return labels


@pytest.mark.parametrize('increment', [None, 0, 3])
@pytest.mark.parametrize('seconds,base', [
    (30, '0:30'),
    (60, '1'),
    (90, '1:30'),
    (120, '2'),
    (900, '15'),
    (1800, '30'),
])
def test_chess_page_shows_exact_clock(client, monkeypatch, seconds, base, increment):
    time_control, clock = str(seconds), {'initial': seconds}
    if increment is not None:
        time_control += f'+{increment}'
        clock['increment'] = increment

    assert _rendered_clocks(client, monkeypatch, time_control, clock) == {
        'Chess.com': base if increment is None else f'{base}+{increment}',
        'Lichess': f'{base}+{increment or 0}',
    }


@pytest.mark.parametrize('time_control', ['?', '-', '1/86400', '40/9000:300', '*180', '90+3+7', '90+', '90.5+3'])
def test_chess_page_keeps_unsupported_pgn_controls(client, monkeypatch, time_control):
    assert _rendered_clocks(client, monkeypatch, time_control, None) == {
        'Chess.com': time_control, 'Lichess': None,
    }


@pytest.mark.parametrize('clock', [
    None, {}, [], {'increment': 3}, {'initial': None}, {'initial': 'weird', 'increment': 3},
    {'initial': 90.5, 'increment': 3}, {'initial': True}, {'initial': -90, 'increment': 3},
    {'initial': 90, 'increment': None}, {'initial': 90, 'increment': 1.5},
])
def test_chess_page_hides_incomplete_clocks(client, monkeypatch, clock):
    assert _rendered_clocks(client, monkeypatch, None, clock) == {'Chess.com': None, 'Lichess': None}


def test_parse_pgn_games_extracts_tags():
    games = site.parse_pgn_games(SAMPLE_PGN)

    assert len(games) == 2
    assert games[0]['white'] == 'mtmccarthy14'
    assert games[0]['eco'] == 'B01'


def test_parse_pgn_games_reads_chess_com_link():
    games = site.parse_pgn_games(SAMPLE_PGN)

    assert games[0]['url'] == 'https://www.chess.com/game/live/123456789'


def test_parse_pgn_games_reads_chess_com_opening_slug():
    games = site.parse_pgn_games(SAMPLE_PGN)

    assert games[0]['opening'] == 'Scandinavian Defense'


def test_parse_pgn_games_uses_utc_date():
    assert site.parse_pgn_games(SAMPLE_PGN)[0]['date'] == '2024.03.12'


def test_parse_pgn_games_falls_back_to_legacy_tags():
    pgn = '''[White "player1"]
[Black "player2"]
[Date "2024.03.11"]
[UTCDate "????.??.??"]
[UTCTime "??:??:??"]
[Site "https://www.chess.com/game/live/123456789?ref=archive"]
[Opening "Scandinavian Defense"]'''

    game, = site.parse_pgn_games(pgn)

    assert game['date'] == '2024.03.11'
    assert game['opening'] == 'Scandinavian Defense'
    assert game['url'] == 'https://www.chess.com/game/live/123456789'


def pgn_game(white, **tags):
    """Build one Chess.com PGN block from synthetic tags."""
    tags = {'White': white, 'Black': 'rival', 'Result': '1-0', **tags}
    return '\n'.join(f'[{key} "{value}"]' for key, value in tags.items()) + '\n\n1. e4 1-0'


@pytest.mark.parametrize('utc_date', ['2024.02.29', '2000.02.29', '2023.02.28', '2024.12.31'])
def test_parse_pgn_games_prefers_real_utc_dates(utc_date):
    game, = site.parse_pgn_games(
        pgn_game('a', Date='2024.03.11', UTCDate=utc_date, UTCTime='23:59:59'))

    assert (game['date'], game['utc_time']) == (utc_date, '23:59:59.000')


IMPOSSIBLE_OR_UNKNOWN_DATES = [
    '2023.02.29', '1900.02.29', '2024.02.30', '2024.04.31', '2024.19.12', '2024.00.12',
    '2024.03.00', '2024.03.32', '0000.03.12', '????.??.??', '2024.??.??', '2024.03.??',
    '2024.3.12', '2024-03-12', '٢٠٢٤.٠٣.١٢', '',
]


@pytest.mark.parametrize('utc_date', IMPOSSIBLE_OR_UNKNOWN_DATES)
def test_parse_pgn_games_uses_date_tag_without_utc_time_when_utc_date_is_invalid(utc_date):
    game, = site.parse_pgn_games(
        pgn_game('a', Date='2024.03.11', UTCDate=utc_date, UTCTime='12:00:00'))

    assert game['date'] == '2024.03.11'
    assert 'utc_time' not in game


@pytest.mark.parametrize('date', IMPOSSIBLE_OR_UNKNOWN_DATES)
def test_parse_pgn_games_leaves_games_without_a_real_date_undated(date):
    game, = site.parse_pgn_games(pgn_game('a', Date=date, UTCDate='????.??.??', UTCTime='12:00:00'))

    assert game['date'] == ''
    assert 'utc_time' not in game


@pytest.mark.parametrize('utc_time', [
    '24:00:00', '29:10:00', '12:60:00', '12:00:60', '??:??:??', '1:02:03', '12:00', '١٢:٠٠:٠٠', '',
])
def test_parse_pgn_games_keeps_utc_date_when_utc_time_is_invalid(utc_time):
    game, = site.parse_pgn_games(
        pgn_game('a', Date='2024.03.11', UTCDate='2024.03.12', UTCTime=utc_time))

    assert game['date'] == '2024.03.12'
    assert 'utc_time' not in game


def test_chess_page_orders_impossible_dates_behind_real_ones(client, monkeypatch):
    """Bad timestamps must not win a slot before truncation or lead the merged page."""
    newest_archive = '\n\n\n'.join([
        pgn_game('undated', Date='????.??.??', UTCDate='????.??.??', UTCTime='??:??:??'),
        pgn_game('undated-month-19', Date='2024.19.12', UTCDate='2024.19.12', UTCTime='10:00:00'),
        pgn_game('fallback-mar-09', Date='2024.03.09', UTCDate='2024.19.12', UTCTime='23:00:00'),
        pgn_game('hour-29-mar-10', Date='2024.03.10', UTCDate='2024.03.10', UTCTime='29:00:00'),
        pgn_game('real-mar-10', Date='2024.03.10', UTCDate='2024.03.10', UTCTime='08:00:00'),
        pgn_game('real-mar-12', Date='2024.03.11', UTCDate='2024.03.12', UTCTime='00:20:00'),
        pgn_game('real-feb-29', Date='2024.02.29', UTCDate='2024.02.29', UTCTime='09:00:00'),
    ])
    lichess = '\n'.join(json.dumps({
        'id': name,
        'players': {'white': {'user': {'name': name}}, 'black': {'user': {'name': 'rival'}}},
        **({'createdAt': int(started.timestamp() * 1000)} if started else {}),
    }) for name, started in [
        ('lichess-mar-12', datetime(2024, 3, 12, 0, 30, tzinfo=timezone.utc)),
        ('lichess-mar-10', datetime(2024, 3, 10, 7, 0, tzinfo=timezone.utc)),
        ('lichess-undated', None),
    ])

    def fake_get(url, **kwargs):
        if url.endswith('/games/archives'):
            return FakeResponse(json_data={'archives': ['https://api.chess.com/pub/player/x/games/2024/03']})
        if url.endswith('/2024/03/pgn'):
            return FakeResponse(text=newest_archive)
        if url.startswith('https://lichess.org/'):
            return FakeResponse(text=lichess)
        raise AssertionError(f'unexpected URL {url}')

    monkeypatch.setattr(site.requests, 'get', fake_get)

    # Five of the seven games fit, so both undated ones are cut.
    assert [game['white'] for game in site.fetch_chess_com_games(max_games=5)] == [
        'real-mar-12', 'real-mar-10', 'hour-29-mar-10', 'fallback-mar-09', 'real-feb-29',
    ]

    page = client.get('/chess').get_data(as_text=True)
    assert re.findall(r'(?:real|hour|fallback|undated|lichess)-[\w-]+(?=</div>)', page) == [
        'lichess-mar-12', 'real-mar-12', 'real-mar-10', 'lichess-mar-10', 'hour-29-mar-10',
        'fallback-mar-09', 'real-feb-29', 'lichess-undated',
    ]
    assert '????.??.??' not in page and '2024.19.12' not in page


def test_parse_pgn_games_rejects_offsite_game_links():
    pgn = SAMPLE_PGN.replace('https://www.chess.com/game/live/', 'https://www.chess.com.example/game/live/')

    assert all('url' not in game for game in site.parse_pgn_games(pgn))


# Tag-shaped lines a game's movetext can carry: none may override the header.
COMMENTED_TAGS = '\n'.join([
    '[White "Comment White"]',
    '[Black "Comment Black"]',
    '[Result "0-1"]',
    '[Date "2099.01.01"]',
    '[UTCDate "2099.01.01"]',
    '[UTCTime "23:59:59"]',
    '[TimeControl "60"]',
    '[ECO "Z99"]',
    '[ECOUrl "https://www.chess.com/openings/Comment-Opening"]',
    '[Opening "Comment Opening"]',
    '[Link "https://www.chess.com/game/live/111"]',
])


def header_game(white, moves='1. e4 e5 1-0'):
    """One synthetic Chess.com game with a full header and the given movetext."""
    return (f'[Event "Live Chess"]\n[White "{white}"]\n[Black "rival"]\n[Result "1-0"]\n'
            f'[Date "2024.03.11"]\n[UTCDate "2024.03.12"]\n[UTCTime "08:00:00"]\n'
            f'[TimeControl "600"]\n[ECO "C50"]\n'
            f'[ECOUrl "https://www.chess.com/openings/Italian-Game"]\n'
            f'[Link "https://www.chess.com/game/live/222"]\n\n{moves}')


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
@pytest.mark.parametrize('moves', [
    '1. e4 {Study notes:\n' + COMMENTED_TAGS + '\n} e5 1-0',
    '{Opening notes\n' + COMMENTED_TAGS + '}\n1. e4 e5 1-0',
    '1. e4 {A comment with blank lines\n\n\n' + COMMENTED_TAGS + '\n\n\nend of notes} e5 1-0',
    '1. e4 e5 1-0\n' + COMMENTED_TAGS,
], ids=['multiline-comment', 'comment-before-moves', 'comment-with-separator', 'after-moves'])
def test_parse_pgn_games_reads_tags_only_from_the_header(moves, newline):
    archive = '\n\n\n'.join([header_game('first', moves), header_game('second')])

    games = site.parse_pgn_games(archive.replace('\n', newline))

    assert games == site.parse_pgn_games('\n\n\n'.join([header_game('first'), header_game('second')]))
    assert [(game['white'], game['black'], game['result'], game['date'], game['utc_time'],
             game['time_control'], game['eco'], game['opening'], game['url']) for game in games] == [
        (white, 'rival', '1-0', '2024.03.12', '08:00:00.000', '10', 'C50', 'Italian Game',
         'https://www.chess.com/game/live/222')
        for white in ('first', 'second')
    ]


def test_parse_pgn_games_ignores_braces_inside_semicolon_comments():
    archive = '\n\n\n'.join([header_game('first', '1. e4 ; a { in a line comment\ne5 1-0'),
                             header_game('second')])

    assert [game['white'] for game in site.parse_pgn_games(archive)] == ['first', 'second']


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
@pytest.mark.parametrize('extra_header', [
    '; a line comment among the tags',
    '% an escape line among the tags',
    '[Result "1-0"] {a comment after a tag\n' + COMMENTED_TAGS + '\n}',
    '{a comment between tags\n\n\n' + COMMENTED_TAGS + '\n}',
], ids=['semicolon', 'escape', 'after-tag', 'between-tags'])
def test_parse_pgn_games_keeps_reading_the_header_past_comments(extra_header, newline):
    first = header_game('first').replace('[Black "rival"]', extra_header + '\n[Black "rival"]')
    archive = '\n\n\n'.join([first, header_game('second')])

    games = site.parse_pgn_games(archive.replace('\n', newline))

    assert games == site.parse_pgn_games('\n\n\n'.join([header_game('first'), header_game('second')]))


def test_parse_pgn_games_ignores_braces_on_escape_lines():
    archive = '\n\n\n'.join([header_game('first', '1. e4\n% { not a comment\ne5 1-0'), header_game('second')])

    assert [game['white'] for game in site.parse_pgn_games(archive)] == ['first', 'second']


FAKE_TAGS = '[White "Fake"]\n[Result "0-1"]\n[UTCDate "2099.01.01"]'


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
@pytest.mark.parametrize('bom_at', ['file', 'every-game'])
def test_parse_pgn_games_ignores_a_byte_order_mark(newline, bom_at):
    games = [header_game('first'), header_game('second')]
    if bom_at == 'every-game':
        games = ['\ufeff' + game for game in games]
    archive = '\ufeff' + '\n\n\n'.join(games) if bom_at == 'file' else '\n\n\n'.join(games)

    parsed = site.parse_pgn_games(archive.replace('\n', newline))

    assert parsed == site.parse_pgn_games('\n\n\n'.join([header_game('first'), header_game('second')]))
    assert [game['white'] for game in parsed] == ['first', 'second']


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
@pytest.mark.parametrize('moves', [
    '{note} 1. e4\n' + FAKE_TAGS + '\ne5 1-0',
    '{line1\nline2} 1. e4\n' + FAKE_TAGS + '\ne5 1-0',
    '{a} {b} 1. e4\n' + FAKE_TAGS + '\ne5 1-0',
    '{note}\n1. e4\n' + FAKE_TAGS + '\ne5 1-0',
    '{a} {b\nc} 1. e4 ; a { line comment\n' + FAKE_TAGS + '\ne5 1-0',
    '{a {nested} 1. e4\n' + FAKE_TAGS + '\ne5 1-0',
], ids=['single-line', 'multiline', 'two-comments', 'comment-only-line', 'mixed-comments', 'nested-brace'])
def test_parse_pgn_games_starts_moves_right_after_a_comment(moves, newline):
    archive = '\n\n\n'.join([header_game('first', moves), header_game('second')])

    games = site.parse_pgn_games(archive.replace('\n', newline))

    assert [(game['white'], game['result'], game['date']) for game in games] == [
        ('first', '1-0', '2024.03.12'), ('second', '1-0', '2024.03.12')]


def test_parse_pgn_games_comment_only_line_keeps_reading_tags():
    first = header_game('first').replace('[Black "rival"]', '{note}\n[Black "rival"]')
    archive = '\n\n\n'.join([first, header_game('second')])

    assert site.parse_pgn_games(archive) == site.parse_pgn_games(
        '\n\n\n'.join([header_game('first'), header_game('second')]))


def test_parse_pgn_games_survives_an_unclosed_comment():
    games = site.parse_pgn_games(header_game('first', '{never closed\n' + FAKE_TAGS + '\n1. e4 1-0'))

    assert [(game['white'], game['result']) for game in games] == [('first', '1-0')]


@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['lf', 'crlf'])
def test_parse_pgn_games_keeps_header_only_games_and_separators(newline):
    archive = (pgn_game('a').split('\n\n')[0] + '\n\n\n\n' + pgn_game('b') + '\n\n\n'
               + '[White "no-black"]\n\n1. e4 1-0\n\n\n' + pgn_game('c').split('\n\n')[0] + '\n')

    games = site.parse_pgn_games(archive.replace('\n', newline))

    assert [(game['white'], game['result']) for game in games] == [('a', '1-0'), ('b', '1-0'), ('c', '1-0')]


def test_chess_page_shows_header_values_not_commented_tags(client, monkeypatch):
    commented = '\n\n\n'.join([
        header_game('mtmccarthy14', '1. e4 {Notes:\n' + COMMENTED_TAGS + '\n} e5 1-0'),
        header_game('second', '1. d4 {\n\n\n' + COMMENTED_TAGS + '\n} d5 1-0'),
    ])

    def render(archive):
        def fake_get(url, **kwargs):
            if url.endswith('/games/archives'):
                return FakeResponse(json_data={'archives': ['https://api.chess.com/pub/player/x/games/2024/03']})
            if url.endswith('/2024/03/pgn'):
                return FakeResponse(text=archive)
            if url.startswith('https://lichess.org/'):
                return FakeResponse(text='')
            raise AssertionError(f'unexpected URL {url}')

        monkeypatch.setattr(site.requests, 'get', fake_get)
        site._games_cache.update(data=None, timestamp=0)
        return client.get('/chess').get_data(as_text=True)

    page = render(commented)

    assert page == render('\n\n\n'.join([header_game('mtmccarthy14'), header_game('second')]))
    assert page.count('Italian Game') == 2 and page.count('text-green-600') >= 1
    for injected in ('Comment White', 'Comment Black', '2099.01.01', 'Comment Opening', 'live/111'):
        assert injected not in page


@pytest.mark.parametrize('newline', ['\n', '\r\n'])
def test_percent_escape_line_inside_multiline_comment_does_not_close_comment(newline):
    pgn = (
        '[White "A"]\n'
        '[Black "B"]\n'
        '{notes\n'
        '% }\n'
        '[White "Fake"]\n'
        '}\n'
        '1. e4\n'
    ).replace('\n', newline)

    games = site.parse_pgn_games(pgn)

    assert len(games) == 1
    assert games[0]['white'] == 'A'
    assert games[0]['black'] == 'B'


@pytest.mark.parametrize('newline', ['\n', '\r\n'])
def test_percent_escape_line_inside_multiline_comment_does_not_fabricate_game(newline):
    pgn = (
        '[White "A"]\n'
        '[Black "B"]\n'
        '[Result "1-0"]\n'
        '{notes\n'
        '% }\n'
        '\n'
        '\n'
        '[White "Ghost"]\n'
        '[Black "Phantom"]\n'
        '[Result "0-1"]\n'
        '}\n'
        '1. e4 1-0\n'
    ).replace('\n', newline)

    games = site.parse_pgn_games(pgn)

    assert [(g['white'], g['black'], g['result']) for g in games] == [('A', 'B', '1-0')]


def test_get_lichess_result():
    assert site.get_lichess_result({'winner': 'white'}) == '1-0'
    assert site.get_lichess_result({'winner': 'black'}) == '0-1'
    assert site.get_lichess_result({}) == '1/2-1/2'
