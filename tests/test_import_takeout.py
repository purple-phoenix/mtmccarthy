"""Clustering, sidecar parsing, offline reverse geocoding, and --apply for import_takeout.py."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from conftest import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
import import_takeout as takeout  # noqa: E402
import add_trip  # noqa: E402

PLACES = takeout.load_places()


def meta(lat, lng, when, name='p.jpg'):
    return {'path': Path(name), 'lat': lat, 'lng': lng, 'taken': when}


T0 = datetime(2025, 5, 10, 9, 0)


# ------------------------------------------------------------ clustering

def test_cluster_groups_by_place_and_splits_on_time_gap():
    photos = [
        meta(38.72, -9.14, T0, 'lisbon1.jpg'),
        meta(38.70, -9.20, T0 + timedelta(days=2), 'lisbon2.jpg'),      # same trip
        meta(41.15, -8.61, T0 + timedelta(days=3), 'porto.jpg'),        # 270 km away -> new trip
        meta(42.36, -71.06, T0 + timedelta(days=40), 'boston1.jpg'),    # new trip
        meta(42.40, -71.00, T0 + timedelta(days=41), 'boston2.jpg'),
        meta(42.36, -71.06, T0 + timedelta(days=50), 'boston3.jpg'),    # 9-day gap -> new trip
    ]
    trips = takeout.cluster_trips(photos)
    assert [[p['path'].name for p in t] for t in trips] == [
        ['lisbon1.jpg', 'lisbon2.jpg'], ['porto.jpg'], ['boston1.jpg', 'boston2.jpg'], ['boston3.jpg']]


def test_cluster_sorts_by_time_and_skips_unlocated_or_undated():
    photos = [
        meta(42.36, -71.06, T0 + timedelta(days=1), 'later.jpg'),
        meta(42.36, -71.06, T0, 'earlier.jpg'),
        meta(None, None, T0, 'nogps.jpg'),
        meta(42.36, -71.06, None, 'notime.jpg'),
    ]
    (trip,) = takeout.cluster_trips(photos)
    assert [p['path'].name for p in trip] == ['earlier.jpg', 'later.jpg']


def test_cluster_distance_is_measured_from_the_trips_first_photo():
    # A slow drift of 100 km/day must not chain into one endless trip.
    photos = [meta(40.0, -3.7 + 1.2 * i, T0 + timedelta(days=i), f'{i}.jpg') for i in range(4)]
    trips = takeout.cluster_trips(photos, max_km=150)
    assert len(trips) == 2 and len(trips[0]) == 2


def test_cluster_thresholds_are_configurable():
    photos = [meta(38.72, -9.14, T0), meta(38.72, -9.14, T0 + timedelta(days=3))]
    assert len(takeout.cluster_trips(photos, gap_days=5)) == 1
    assert len(takeout.cluster_trips(photos, gap_days=2)) == 2


@pytest.mark.parametrize('function, args', [(takeout.cluster_trips, ()), (takeout.build_proposal, (PLACES,))])
@pytest.mark.parametrize('name', ['max_km', 'gap_days'])
@pytest.mark.parametrize('value', [-0.1, float('nan'), float('inf'), float('-inf'),
                                   True, '1', pytest.param(10**400, id='overflow')])
def test_invalid_limits_rejected_even_without_photos(function, args, name, value):
    with pytest.raises(ValueError, match=name):
        function([], *args, **{name: value})


@pytest.mark.parametrize('flag', ['--max-km', '--gap-days'])
@pytest.mark.parametrize('value', ['-0.1', 'nan', 'inf', '-inf', '1e309'])
def test_invalid_limits_stop_before_scan_or_apply(tmp_path, capsys, monkeypatch, flag, value):
    proposal = tmp_path / 'proposal.json'
    proposal.write_text('{"trips": []}')
    monkeypatch.setattr(takeout, 'scan_folder', lambda folder: pytest.fail('scanned photos'))
    for mode in (str(tmp_path), '--apply'):
        with pytest.raises(SystemExit) as error:
            takeout.main([mode, '--proposal', str(proposal), f'{flag}={value}'])
        assert error.value.code == 2
        message = capsys.readouterr().err
        assert flag in message and 'finite' in message and 'non-negative' in message
        assert proposal.read_text() == '{"trips": []}'


@pytest.mark.parametrize('limits, expected', [
    ({}, [['a', 'b', 'c', 'd']]),
    ({'max_km': 0}, [['a', 'b'], ['c', 'd']]),
    ({'gap_days': 0}, [['a', 'b'], ['c'], ['d']]),
    ({'max_km': 0.5, 'gap_days': 0.5}, [['a', 'b', 'c'], ['d']]),
])
def test_valid_limits_preserve_groups_and_strict_json(tmp_path, monkeypatch, limits, expected):
    photos = [meta(1, 1, T0, 'a'), meta(1, 1, T0, 'b'),
              meta(1, 1.003, T0 + timedelta(hours=12), 'c'),
              meta(1, 1.003, T0 + timedelta(days=5, hours=12), 'd')]
    groups = takeout.cluster_trips(photos, **limits)
    assert [[p['path'].name for p in group] for group in groups] == expected
    proposal = takeout.build_proposal(photos, PLACES, **limits)
    assert sorted(t['photos'] for t in proposal['trips']) == expected

    monkeypatch.setattr(takeout, 'scan_folder', lambda folder: photos)
    output = tmp_path / 'proposal.json'
    flags = [f"--{key.replace('_', '-')}={value}" for key, value in limits.items()]
    assert takeout.main([str(tmp_path), '--proposal', str(output), *flags]) == 0
    saved = json.loads(output.read_text(), parse_constant=pytest.fail)
    assert saved['trips'] == proposal['trips']
    assert saved['max_km'] == limits.get('max_km', 150)
    assert saved['gap_days'] == limits.get('gap_days', 5)


def test_nonfinite_proposal_does_not_create_output_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(takeout, 'scan_folder', lambda folder: [meta(float('nan'), 1, T0)])
    output = tmp_path / 'new' / 'proposal.json'
    with pytest.raises(SystemExit, match='proposal'):
        takeout.main([str(tmp_path), '--proposal', str(output)])
    assert not output.parent.exists()


# ----------------------------------------------------------- geography

def test_haversine_and_offline_reverse_geocode():
    assert takeout.haversine_km(38.72, -9.14, 41.15, -8.61) == pytest.approx(274, abs=5)
    place = takeout.nearest_place(42.34, -71.10, PLACES)
    assert (place['name'], place['country']) == ('Boston', 'United States')
    assert place['distance_km'] < 10
    place = takeout.nearest_place(38.75, -9.10, PLACES)
    assert (place['name'], place['country']) == ('Lisbon', 'Portugal')


def test_bundled_places_are_well_formed():
    assert len(PLACES) >= 300
    assert len({(p['name'], p['country']) for p in PLACES}) == len(PLACES)
    for p in PLACES:
        assert -90 <= p['lat'] <= 90 and -180 <= p['lng'] <= 180
        assert p['name'] and p['country']


def test_slugify_strips_accents_and_punctuation():
    assert takeout.slugify("Xi'an") == 'xi-an'
    assert takeout.slugify('São Paulo') == 'sao-paulo'
    assert takeout.slugify('Kraków') == 'krakow'


# ------------------------------------------------------------ proposal

def test_build_proposal_names_trips_and_dedupes_slugs(tmp_path):
    photos = [
        meta(38.72, -9.14, T0, 'a.jpg'), meta(38.72, -9.14, T0 + timedelta(days=4), 'b.jpg'),
        meta(38.72, -9.14, T0 + timedelta(days=60), 'c.jpg'),   # Lisbon again, same year
        meta(None, None, T0, 'nogps.jpg'),
    ]
    for p in photos:
        p['path'] = tmp_path / p['path'].name
    proposal = takeout.build_proposal(photos, PLACES, base=tmp_path)
    assert [t['slug'] for t in proposal['trips']] == ['lisbon-2025-2', 'lisbon-2025']  # newest first
    first = proposal['trips'][1]
    assert first['name'] == 'Lisbon' and first['country'] == 'Portugal'
    assert first['date_start'] == '2025-05-10' and first['date_end'] == '2025-05-14'
    assert first['photo_count'] == 2 and first['sample_photos'] == ['a.jpg', 'b.jpg']
    assert first['photos'] == ['a.jpg', 'b.jpg']
    assert 'TODO' in first['summary']
    assert proposal['trips'][0]['date_end'] is None
    assert proposal['skipped'] == ['nogps.jpg']


# ------------------------------------------------------------- sidecars

def write_photo(path, size=(1200, 800), **exif_kwargs):
    img = Image.new('RGB', size, (10, 120, 90))
    exif = Image.Exif()
    if exif_kwargs.get('taken'):
        exif.get_ifd(add_trip.EXIF_IFD)[add_trip.DATETIME_ORIGINAL] = exif_kwargs['taken']
    if exif_kwargs.get('gps'):
        lat, lng = exif_kwargs['gps']
        ifd = exif.get_ifd(add_trip.GPS_IFD)
        ifd[1], ifd[2] = ('N' if lat >= 0 else 'S'), (float(int(abs(lat))), 0.0, (abs(lat) % 1) * 3600)
        ifd[3], ifd[4] = ('E' if lng >= 0 else 'W'), (float(int(abs(lng))), 0.0, (abs(lng) % 1) * 3600)
    img.save(path, exif=exif.tobytes())
    return path


def test_sidecar_is_preferred_over_exif_and_zero_geo_is_ignored(tmp_path):
    photo = write_photo(tmp_path / 'IMG_1.jpg', gps=(1.0, 1.0), taken='2020:01:01 00:00:00')
    stamp = int(datetime(2025, 5, 10, 12, 0, tzinfo=timezone.utc).timestamp())
    (tmp_path / 'IMG_1.jpg.json').write_text(json.dumps({
        'photoTakenTime': {'timestamp': str(stamp)},
        'geoData': {'latitude': 0.0, 'longitude': 0.0},
        'geoDataExif': {'latitude': 38.72, 'longitude': -9.14},
    }))
    m = takeout.read_photo_metadata(photo)
    assert (m['lat'], m['lng']) == (38.72, -9.14)
    assert m['taken'] == datetime(2025, 5, 10, 12, 0)


def test_supplemental_metadata_sidecar_and_exif_fallback(tmp_path):
    photo = write_photo(tmp_path / 'IMG_2.jpg', gps=(42.36, -71.06), taken='2024:10:05 09:00:00')
    (tmp_path / 'IMG_2.jpg.supplemental-metadata.json').write_text(json.dumps({
        'photoTakenTime': {'timestamp': '1728118800'}}))  # 2024-10-05 09:00 UTC, no geo
    m = takeout.read_photo_metadata(photo)
    assert m['taken'] == datetime(2024, 10, 5, 9, 0)
    assert m['lat'] == pytest.approx(42.36, abs=1e-3) and m['lng'] == pytest.approx(-71.06, abs=1e-3)


def test_photo_without_any_metadata_is_unlocated(tmp_path):
    m = takeout.read_photo_metadata(write_photo(tmp_path / 'plain.jpg'))
    assert m['lat'] is None and m['taken'] is None


PARIS_GPS = (48 + 51 / 60 + 24 / 3600, 2 + 21 / 60)
PARIS_TAKEN = '2023:05:01 12:00:00'
LISBON_STAMP = '1704067200'  # 2024-01-01 00:00:00 UTC
TOKYO_STAMP = '1735689600'   # 2025-01-01 00:00:00 UTC


def write_sidecar(path, *, title=None, stamp=None, geo=None, geo_exif=None, extra=None):
    payload = {}
    if title is not None:
        payload['title'] = title
    if stamp is not None:
        payload['photoTakenTime'] = {'timestamp': str(stamp)}
    if geo is not None:
        payload['geoData'] = {'latitude': geo[0], 'longitude': geo[1]}
    if geo_exif is not None:
        payload['geoDataExif'] = {'latitude': geo_exif[0], 'longitude': geo_exif[1]}
    if extra:
        payload.update(extra)
    path.write_text(json.dumps(payload), encoding='utf-8')
    return path


def propose(folder):
    return takeout.build_proposal(takeout.scan_folder(folder), PLACES, base=folder)


LONG_STEM = 'a5025662-cb40-45dd-be98-684ee48aa226_IMG_202108'


@pytest.mark.parametrize(('filename', 'title'), [
    (LONG_STEM + '.jpg', LONG_STEM + '18_122959697_HDR.jpg'),
    (LONG_STEM[:-1] + '.jpg', LONG_STEM + '18_122959697_HDR.jpg'),
    ('Us _ friends.jpg', 'Us & friends.jpg'),
    ('Who_.jpg', 'Who?.jpg'),
    ('Cafe\u0301.jpg', 'Café.jpg'),
    ('Sunset.jpg', 'Sunset'),
    ('Sunset.jpg', 'SUNSET.JPG'),
    ('IMG_1(1).jpg', 'IMG_1.jpg'),
])
def test_exported_title(tmp_path, filename, title):
    photo = tmp_path / filename
    write_sidecar(tmp_path / (filename + '.json'), title=title, stamp=LISBON_STAMP)
    assert takeout.read_sidecar(photo)['taken'] == datetime(2024, 1, 1)


@pytest.mark.parametrize('ending', ['.json', '.jpg.json'])
def test_exported_title_short_json_name(tmp_path, ending):
    write_sidecar(tmp_path / (LONG_STEM[:40] + ending),
                  title=LONG_STEM + '18_122959697_HDR.jpg', stamp=LISBON_STAMP)
    assert takeout.read_sidecar(tmp_path / (LONG_STEM + '.jpg')) is not None


@pytest.mark.parametrize('bad_exif', [None, 'invalid', []])
def test_optional_geo_exif(tmp_path, bad_exif):
    write_sidecar(tmp_path / 'IMG.jpg.json', title='IMG.jpg', stamp=LISBON_STAMP,
                  geo=(38.72, -9.14), extra={'geoDataExif': bad_exif})
    assert takeout.read_sidecar(tmp_path / 'IMG.jpg') == {
        'taken': datetime(2024, 1, 1), 'lat': 38.72, 'lng': -9.14,
    }


@pytest.mark.parametrize(('filename', 'title'), [
    ('IMG_1.jpg', 'IMG_2.jpg'),
    ('IMG_1.jpg', 'IMG_10.jpg'),
    ('trip[1].jpg', 'trip1.jpg'),
    (LONG_STEM[:40] + '.jpg', LONG_STEM + '.jpg'),
    (LONG_STEM + '.jpg', LONG_STEM[:-1] + '9_more.jpg'),
    (LONG_STEM + '.jpg', LONG_STEM + '18.png'),
])
def test_conflicting_exact_title(tmp_path, filename, title):
    write_sidecar(tmp_path / (filename + '.json'), title=title, stamp=LISBON_STAMP)
    assert takeout.read_sidecar(tmp_path / filename) is None


@pytest.mark.parametrize('sidecar', [
    'IMG_1(1).jpg.json', 'IMG_1(1).jpg.supplemental-metadata.json', 'IMG_1.jpg(1).json',
])
def test_duplicate_sidecar_does_not_supply_original(tmp_path, sidecar):
    write_sidecar(tmp_path / sidecar, title='IMG_1.jpg', stamp=LISBON_STAMP)
    assert takeout.read_sidecar(tmp_path / 'IMG_1.jpg') is None


@pytest.mark.parametrize('broken', [True, False])
def test_ignore_symlink_sidecar(tmp_path, broken):
    target = tmp_path / 'other.json'
    if not broken:
        write_sidecar(target, title='IMG.jpg', stamp=LISBON_STAMP)
    (tmp_path / 'IMG.jpg.json').symlink_to(target)
    assert takeout.read_sidecar(tmp_path / 'IMG.jpg') is None


def test_short_stem_ignores_neighbour_sidecar_and_separates_trips(tmp_path):
    solo = tmp_path / 'solo'
    solo.mkdir()
    write_photo(solo / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(solo / 'IMG_10.jpg.json', title='IMG_10.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(solo)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]
    assert proposal['skipped'] == []

    pair = tmp_path / 'pair'
    pair.mkdir()
    write_photo(pair / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_photo(pair / 'IMG_10.jpg', size=(8, 8))
    write_sidecar(pair / 'IMG_10.jpg.json', title='IMG_10.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(pair)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('tokyo-2025', '2025-01-01', ['IMG_10.jpg']),
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]
    assert proposal['skipped'] == []

    blank = tmp_path / 'blank'
    blank.mkdir()
    write_photo(blank / 'IMG_1.jpg', size=(8, 8))
    write_sidecar(blank / 'IMG_10.jpg.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(blank)
    assert proposal['trips'] == []
    assert proposal['skipped'] == ['IMG_1.jpg']


def test_shared_long_prefix_matches_unique_title_and_ignores_neighbour(tmp_path):
    prefix = 'a' * 40
    photo_name = f'{prefix}B.jpg'

    matched = tmp_path / 'matched'
    matched.mkdir()
    write_photo(matched / photo_name, size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(matched / f'{prefix}A.jpg.json', title=f'{prefix}A.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    write_sidecar(matched / f'{prefix}B-extra.json', title=photo_name, stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(matched)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', [photo_name]),
    ]

    unmatched = tmp_path / 'unmatched'
    unmatched.mkdir()
    write_photo(unmatched / photo_name, size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(unmatched / f'{prefix}A.jpg.json', title=f'{prefix}A.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(unmatched)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', [photo_name]),
    ]

    stem_control = tmp_path / 'stem_control'
    stem_control.mkdir()
    write_photo(stem_control / photo_name, size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(stem_control / f'{prefix}A.jpg.json', title=f'{prefix}A.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    write_sidecar(stem_control / f'{prefix}B.json', title=photo_name, stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(stem_control)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', [photo_name]),
    ]


def test_duplicate_matching_titles_for_truncated_sidecars_are_ambiguous(tmp_path):
    with_exif = tmp_path / 'with_exif'
    with_exif.mkdir()
    write_photo(with_exif / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(with_exif / 'IMG_1-a.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    write_sidecar(with_exif / 'IMG_1-b.json', title='IMG_1.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(with_exif)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]

    identical_dupes = tmp_path / 'identical_dupes'
    identical_dupes.mkdir()
    write_photo(identical_dupes / 'IMG_1.jpg', size=(8, 8))
    write_sidecar(identical_dupes / 'IMG_1-a.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    write_sidecar(identical_dupes / 'IMG_1-b.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(identical_dupes)
    assert proposal['trips'] == []
    assert proposal['skipped'] == ['IMG_1.jpg']


def test_same_stem_different_extensions_require_title_on_stem_sidecar(tmp_path):
    untitled = tmp_path / 'untitled'
    untitled.mkdir()
    write_photo(untitled / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_photo(untitled / 'IMG_1.png', size=(8, 8))
    write_sidecar(untitled / 'IMG_1.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(untitled)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]
    assert proposal['skipped'] == ['IMG_1.png']

    titled = tmp_path / 'titled'
    titled.mkdir()
    write_photo(titled / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_photo(titled / 'IMG_1.png', size=(8, 8))
    write_sidecar(titled / 'IMG_1.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(titled)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]
    assert proposal['skipped'] == ['IMG_1.png']

    single_owner = tmp_path / 'single_owner'
    single_owner.mkdir()
    write_photo(single_owner / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(single_owner / 'IMG_1.json', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    write_sidecar(single_owner / 'IMG_10.jpg.json', title='IMG_10.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(single_owner)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    nested_ext = tmp_path / 'nested_ext'
    nested_ext.mkdir()
    write_photo(nested_ext / 'IMG.jpg', size=(8, 8))
    write_photo(nested_ext / 'IMG.jpg.png', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(nested_ext / 'IMG.jpg.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(nested_ext)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('tokyo-2025', '2025-01-01', ['IMG.jpg']),
        ('paris-2023', '2023-05-01', ['IMG.jpg.png']),
    ]


def test_exact_and_supplemental_priority_and_conflicting_titles(tmp_path):
    exact_wins = tmp_path / 'exact_wins'
    exact_wins.mkdir()
    write_photo(exact_wins / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(exact_wins / 'IMG_1.jpg.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    write_sidecar(exact_wins / 'IMG_1.jpg.supplemental-metadata.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    write_sidecar(exact_wins / 'IMG_1.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(exact_wins)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    supp_fills_exif = tmp_path / 'supp_fills_exif'
    supp_fills_exif.mkdir()
    write_photo(supp_fills_exif / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(supp_fills_exif / 'IMG_1.jpg.supplemental-metadata.json', stamp=LISBON_STAMP)
    write_sidecar(supp_fills_exif / 'IMG_1.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(supp_fills_exif)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    conflict_falls_through = tmp_path / 'conflict_falls_through'
    conflict_falls_through.mkdir()
    write_photo(conflict_falls_through / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(conflict_falls_through / 'IMG_1.jpg.json', title='OTHER.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    write_sidecar(
        conflict_falls_through / 'IMG_1.jpg.supplemental-metadata.json',
        title='IMG_1.jpg',
        stamp=LISBON_STAMP,
        geo=(38.72, -9.14),
    )
    proposal = propose(conflict_falls_through)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    non_string_title = tmp_path / 'non_string_title'
    non_string_title.mkdir()
    write_photo(non_string_title / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(non_string_title / 'IMG_1.jpg.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69), extra={'title': 42})
    proposal = propose(non_string_title)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]


@pytest.mark.parametrize('bad_field', ['photoTakenTime', 'geoData'])
def test_malformed_nested_string_field_is_rejected_without_throwing(tmp_path, bad_field):
    with_siblings = tmp_path / 'with_siblings'
    with_siblings.mkdir()
    write_photo(with_siblings / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    payload = {
        'title': 'IMG_1.jpg',
        'photoTakenTime': {'timestamp': TOKYO_STAMP},
        'geoData': {'latitude': 35.68, 'longitude': 139.69},
        bad_field: 'oops',
    }
    (with_siblings / 'IMG_1.jpg.json').write_text(json.dumps(payload), encoding='utf-8')
    write_sidecar(
        with_siblings / 'IMG_1.jpg.supplemental-metadata.json',
        title='IMG_1.jpg',
        stamp=LISBON_STAMP,
        geo=(38.72, -9.14),
    )
    proposal = propose(with_siblings)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    solo_bad = tmp_path / 'solo_bad'
    solo_bad.mkdir()
    write_photo(solo_bad / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    (solo_bad / 'IMG_1.jpg.json').write_text(json.dumps({bad_field: 'oops'}), encoding='utf-8')
    proposal = propose(solo_bad)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]


def test_malformed_json_wrong_types_and_unusable_objects_fall_through(tmp_path):
    broken = tmp_path / 'broken'
    broken.mkdir()
    write_photo(broken / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    (broken / 'IMG_1.jpg.json').write_text('{', encoding='utf-8')
    (broken / 'IMG_1.jpg.supplemental-metadata.json').write_text('[]', encoding='utf-8')
    write_sidecar(broken / 'IMG_10.jpg.json', title='IMG_10.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(broken)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]

    unusable = tmp_path / 'unusable'
    unusable.mkdir()
    write_photo(unusable / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    (unusable / 'IMG_1.jpg.json').write_text(
        json.dumps({'title': 'IMG_1.jpg', 'geoData': {'latitude': 0.0, 'longitude': 0.0}}),
        encoding='utf-8',
    )
    write_sidecar(unusable / 'IMG_1.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(unusable)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]

    invalid_values = tmp_path / 'invalid_values'
    invalid_values.mkdir()
    write_photo(invalid_values / 'IMG_1.jpg', size=(8, 8))
    (invalid_values / 'IMG_1.jpg.json').write_text(
        json.dumps({
            'title': 'IMG_1.jpg',
            'photoTakenTime': {'timestamp': True},
            'geoData': {'latitude': True, 'longitude': 10.0},
            'geoDataExif': {'latitude': 95.0, 'longitude': 10.0},
        }),
        encoding='utf-8',
    )
    proposal = propose(invalid_values)
    assert proposal['trips'] == []
    assert proposal['skipped'] == ['IMG_1.jpg']


@pytest.mark.parametrize('null_field', ['title', 'photoTakenTime', 'geoData'])
def test_explicit_json_null_field_is_rejected_and_falls_through(tmp_path, null_field):
    write_photo(tmp_path / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    payload = {
        'title': 'IMG_1.jpg',
        'photoTakenTime': {'timestamp': TOKYO_STAMP},
        'geoData': {'latitude': 35.68, 'longitude': 139.69},
        null_field: None,
    }
    (tmp_path / 'IMG_1.jpg.json').write_text(json.dumps(payload), encoding='utf-8')
    write_sidecar(
        tmp_path / 'IMG_1.jpg.supplemental-metadata.json',
        title='IMG_1.jpg',
        stamp=LISBON_STAMP,
        geo=(38.72, -9.14),
    )
    proposal = propose(tmp_path)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]


def test_huge_integer_coordinates_and_deeply_nested_json_do_not_crash(tmp_path):
    huge = tmp_path / 'huge'
    huge.mkdir()
    write_photo(huge / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    (huge / 'IMG_1.jpg.json').write_text(
        json.dumps({
            'title': 'IMG_1.jpg',
            'geoData': {'latitude': 10**400, 'longitude': 0},
        }),
        encoding='utf-8',
    )
    proposal = propose(huge)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['IMG_1.jpg']),
    ]

    deep = tmp_path / 'deep'
    deep.mkdir()
    write_photo(deep / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    depth = sys.getrecursionlimit() + 500
    (deep / 'IMG_1.jpg.json').write_text('[' * depth + ']' * depth, encoding='utf-8')
    write_sidecar(
        deep / 'IMG_1.jpg.supplemental-metadata.json',
        title='IMG_1.jpg',
        stamp=LISBON_STAMP,
        geo=(38.72, -9.14),
    )
    proposal = propose(deep)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['IMG_1.jpg']),
    ]


def test_unreadable_directory_fails_closed_for_untitled_stem_sidecar(tmp_path, monkeypatch):
    photo = write_photo(tmp_path / 'IMG_1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(tmp_path / 'IMG_1.json', stamp=TOKYO_STAMP, geo=(35.68, 139.69))

    def failing_iterdir(self):
        def _gen():
            raise OSError('permission denied')
            yield  # pragma: no cover
        return _gen()

    monkeypatch.setattr(Path, 'iterdir', failing_iterdir)
    assert takeout.read_sidecar(photo) is None

    write_sidecar(tmp_path / 'IMG_1.json', title='IMG_1.jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    parsed = takeout.read_sidecar(photo)
    assert parsed is not None and (parsed['lat'], parsed['lng']) == (38.72, -9.14)


def test_truncated_prefix_matching_treats_glob_metacharacters_literally(tmp_path):
    brackets = tmp_path / 'brackets'
    brackets.mkdir()
    write_photo(brackets / 'trip[1].jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(brackets / 'trip1.json', title='trip[1].jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(brackets)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['trip[1].jpg']),
    ]

    write_sidecar(brackets / 'trip[1]-trunc.json', title='trip[1].jpg', stamp=LISBON_STAMP, geo=(38.72, -9.14))
    proposal = propose(brackets)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('lisbon-2024', '2024-01-01', ['trip[1].jpg']),
    ]

    wildcards = tmp_path / 'wildcards'
    wildcards.mkdir()
    write_photo(wildcards / 'trip?1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(wildcards / 'tripX1.json', title='trip?1.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(wildcards)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['trip?1.jpg']),
    ]

    asterisks = tmp_path / 'asterisks'
    asterisks.mkdir()
    write_photo(asterisks / 'trip*1.jpg', size=(8, 8), gps=PARIS_GPS, taken=PARIS_TAKEN)
    write_sidecar(asterisks / 'tripXYZ1.json', title='trip*1.jpg', stamp=TOKYO_STAMP, geo=(35.68, 139.69))
    proposal = propose(asterisks)
    assert [(t['slug'], t['date_start'], t['photos']) for t in proposal['trips']] == [
        ('paris-2023', '2023-05-01', ['trip*1.jpg']),
    ]


# -------------------------------------------------------------- end to end

def test_main_writes_proposal_then_apply_ingests_trips(tmp_path):
    export = tmp_path / 'Takeout' / 'Google Photos' / 'Photos from 2025'
    export.mkdir(parents=True)
    for i, day in enumerate((10, 11, 12)):
        write_photo(export / f'lisbon_{i}.jpg', gps=(38.72, -9.14), taken=f'2025:05:{day} 10:00:00')
    write_photo(export / 'boston.jpg', gps=(42.36, -71.06), taken='2024:10:05 10:00:00')
    write_photo(export / 'nowhere.jpg')
    repo = tmp_path / 'repo'
    (repo / 'static' / 'images' / 'travel').mkdir(parents=True)
    (repo / 'content').mkdir()
    (repo / 'content' / 'travel.json').write_text(json.dumps([{
        'slug': 'lisbon-2025', 'name': 'Lisbon', 'country': 'Portugal', 'lat': 1, 'lng': 2,
        'date_start': '2025-05-10', 'summary': 'Sample', 'sample': True,
        'photos': [{'src': 'images/travel/lisbon-2025/01.webp'}]}]))
    proposal_path = repo / 'content' / 'travel-proposal.json'

    assert takeout.main([str(export.parent), '--proposal', str(proposal_path), '--root', str(repo)]) == 0
    proposal = json.loads(proposal_path.read_text())
    assert [t['slug'] for t in proposal['trips']] == ['lisbon-2025', 'boston-2024']
    assert proposal['skipped'] == ['Photos from 2025/nowhere.jpg']
    assert proposal['trips'][0]['photos'] == [f'Photos from 2025/lisbon_{i}.jpg' for i in range(3)]

    # The captain edits the proposal, then applies it.
    proposal['trips'][0]['summary'] = 'A week in Lisbon.'
    proposal_path.write_text(json.dumps(proposal))
    assert takeout.main(['--apply', '--proposal', str(proposal_path), '--root', str(repo)]) == 0

    trips = json.loads((repo / 'content' / 'travel.json').read_text())
    assert [t['slug'] for t in trips] == ['lisbon-2025', 'boston-2024']
    lisbon = trips[0]
    assert lisbon['summary'] == 'A week in Lisbon.' and 'sample' not in lisbon
    assert lisbon['date_start'] == '2025-05-10' and lisbon['date_end'] == '2025-05-12'
    assert len(lisbon['photos']) == 3
    for trip in trips:
        for photo in trip['photos']:
            assert (repo / 'static' / photo['src']).is_file()
            with Image.open(repo / 'static' / photo['src']) as out:
                assert dict(out.getexif()) == {}


def test_apply_without_proposal_fails_clearly(tmp_path):
    with pytest.raises(SystemExit, match='no proposal'):
        takeout.main(['--apply', '--proposal', str(tmp_path / 'missing.json')])


@pytest.mark.parametrize('ending', ['.json', '.supplemental-metadata.json'])
@pytest.mark.parametrize(('filename', 'title'), [
    ('Mum_s trip.jpg', "Mum's trip.jpg"),
    ('100_ fun.jpg', '100% fun.jpg'),
    ('Photo_1.jpg', 'Photo#1.jpg'),
])
def test_sanitized_punctuation(tmp_path, filename, title, ending):
    write_sidecar(tmp_path / (filename + ending), title=title, stamp=LISBON_STAMP)
    assert takeout.read_sidecar(tmp_path / filename) is not None


@pytest.mark.parametrize('title', ['IMG 1.jpg', 'IMGa1.jpg', 'IMG21.jpg', 'IMG##1.jpg', 'other.jpg'])
def test_underscore_is_not_a_wildcard(tmp_path, title):
    write_sidecar(tmp_path / 'IMG_1.jpg.json', title=title, stamp=LISBON_STAMP)
    assert takeout.read_sidecar(tmp_path / 'IMG_1.jpg') is None


@pytest.mark.parametrize('title', ['IMG_1234.jpg', 'IMG_1234.JPEG'])
@pytest.mark.parametrize('neighbour', [False, True])
def test_jpeg_sidecar_owner(tmp_path, title, neighbour):
    jpg = tmp_path / 'IMG_1234.jpg'
    jpeg = tmp_path / 'IMG_1234.jpeg'
    jpg.touch()
    if neighbour:
        jpeg.touch()
    write_sidecar(tmp_path / 'IMG_1234.jpeg.json', title=title, stamp=LISBON_STAMP)
    assert (takeout.read_sidecar(jpg) is None) == neighbour
    if neighbour:
        assert takeout.read_sidecar(jpeg) is not None


@pytest.mark.parametrize('sidecar', [LONG_STEM + '(1).jpg.json', LONG_STEM[:46] + '(1).json'])
@pytest.mark.parametrize('number', ['', '(1)', '(2)'])
def test_long_copy_owner(tmp_path, sidecar, number):
    write_sidecar(tmp_path / sidecar, title=LONG_STEM + '18_HDR.jpg', stamp=LISBON_STAMP)
    assert (takeout.read_sidecar(tmp_path / (LONG_STEM + number + '.jpg')) is not None) == (number == '(1)')


@pytest.mark.parametrize('ending', ['.jpg(1).json', '.jpg.supplemental-metadata(1).json'])
def test_unsupported_copy_layout(tmp_path, ending):
    write_sidecar(tmp_path / ('IMG_1' + ending), title='IMG_1.jpg', stamp=LISBON_STAMP)
    for name in ('IMG_1.jpg', 'IMG_1(1).jpg'):
        assert takeout.read_sidecar(tmp_path / name) is None
