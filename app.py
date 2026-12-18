from flask import Flask, render_template, abort, redirect, request, Response, url_for
import os
import markdown
from datetime import datetime, timezone
from email.utils import format_datetime
import json
import glob
from urllib.parse import quote
import re
import requests
import secrets
import time
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Lock
from urllib.parse import unquote

# Last successful games by platform and the time of the latest refresh attempt.
_games_cache = {'data': None, 'timestamp': 0}
_games_cache_lock = Lock()
CACHE_TTL = 300  # 5 minutes
CHESS_API_TIMEOUT = 3  # seconds per external request
CHESS_FETCH_DEADLINE = 8  # max seconds a page load waits for game data overall

app = Flask(__name__)

_secret_key = os.environ.get('SECRET_KEY')
if not _secret_key:
    if __name__ == '__main__':
        # Local dev (`python app.py`): use a throwaway key. Sessions won't
        # survive a restart, which is fine for development.
        _secret_key = secrets.token_hex(32)
    else:
        # Production servers (e.g. `gunicorn app:app`) import this module,
        # so fail loudly instead of running with a missing key.
        raise RuntimeError(
            'SECRET_KEY environment variable is not set. '
            'Set it before starting the server in production.'
        )
app.config['SECRET_KEY'] = _secret_key

@app.errorhandler(404)
def page_not_found(error):
    if request.method in ('GET', 'HEAD') and request.path.endswith('/'):
        # Redirect only to an address the site itself lists, never to one
        # built from the request, so `//other.example/` cannot leave the site.
        path = request.path[:-1]
        if any(page['path'] == path for page in public_pages()):
            query = request.query_string.decode(errors='replace')
            path = url_path(path)
            return redirect(f'{path}?{query}' if query else path, code=301)
    return render_template('404.html'), 404


def url_path(path):
    """Percent-encode a decoded path the way `url_for` encodes a route argument.

    Post slugs are file names, so `#`, `?` or a literal `%23` in one would
    otherwise end or change the address a link opens.
    """
    return quote(path, safe="!$&'()*+,/:;=@")


@app.context_processor
def inject_ga_measurement_id():
    return {'ga_measurement_id': os.environ.get('GA_MEASUREMENT_ID')}

# Configuration
BLOG_DIR = 'content/blog'
PROJECTS_FILE = 'content/projects.json'
TRAVEL_FILE = 'content/travel.json'

BLOG_SERIES = {
    'astroai-building-for-trust': {
        'title': 'Building AstroAI for Trust and User Value',
        'eyebrow': 'A {count_word}-part product-building series',
        'description': ('How I approached trust, delivery evidence, human-reviewed content, '
                        'product valuation, and beta-first growth while building AstroAI.'),
        'post_slugs': [
            'building-astroai-for-trust-not-ai-slop',
            'review-system-that-proves-what-shipped',
            'building-a-private-social-content-studio',
            'valuing-software-before-traction-is-proven',
            'from-feature-output-to-user-value',
        ],
    },
}

_SERIES_COUNT_WORDS = {
    1: 'one',
    2: 'two',
    3: 'three',
    4: 'four',
    5: 'five',
    6: 'six',
    7: 'seven',
    8: 'eight',
    9: 'nine',
    10: 'ten',
}

# Parsed blog posts keyed by file path, invalidated per-file by mtime so
# edits show up without a restart. Values are (mtime, post_dict_or_None).
_post_cache = {}

class BlogPostDateError(ValueError):
    """Raised when a post has a missing or invalid publication date."""


def _parse_blog_post(file_path):
    """Parse a single markdown blog post, or return None if it has no front matter."""
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # Parse front matter
    if not content.startswith('---'):
        return None
    parts = content.split('---', 2)
    if len(parts) < 3:
        return None
    front_matter = parts[1].strip()
    body = parts[2].strip()

    # Simple front matter parsing
    metadata = {}
    for line in front_matter.split('\n'):
        if ':' in line:
            key, value = line.split(':', 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1]:
                if value[0] == '"':
                    value = re.sub(r'\\(["\\])', r'\1', value[1:-1])
                elif value[0] == "'":
                    value = value[1:-1].replace("''", "'")
            metadata[key.strip()] = value

    date = metadata.get('date')
    shown_date = '(missing)' if date is None else repr(date)
    date_error = f'{file_path}: date must be a valid YYYY-MM-DD date, got {shown_date}'
    if date is None or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date):
        raise BlogPostDateError(date_error)
    try:
        metadata['date'] = datetime.strptime(date, '%Y-%m-%d')
    except ValueError as exc:
        raise BlogPostDateError(date_error) from exc

    metadata['slug'] = os.path.splitext(os.path.basename(file_path))[0]
    # Configure markdown with extensions
    md = markdown.Markdown(extensions=[
        'fenced_code',
        'tables',
        'codehilite',
        'nl2br',
        'sane_lists'
    ], extension_configs={
        'codehilite': {
            'css_class': 'codehilite',
            'use_pygments': True,
            'noclasses': False
        }
    })
    metadata['body'] = md.convert(body)
    return metadata

# Canonical production origin (see content/projects.json entry for this site).
# Override with the SITE_URL environment variable if the deployed origin changes.
SITE_URL = os.environ.get('SITE_URL', 'https://mattmccarthy.dev').rstrip('/')

DEFAULT_META_DESCRIPTION = ('Software engineer focused on automation, reliability, and thoughtful '
                            'system design. Interested in building durable software, teaching, and '
                            'long-term growth.')

# Per-endpoint meta descriptions; blog posts and project pages derive theirs
# from their own content instead.
PAGE_META_DESCRIPTIONS = {
    'index': 'Personal site of Matt McCarthy, a software engineer writing about automation, '
             'reliability, AI tooling, and thoughtful system design.',
    'about': 'About Matt McCarthy: software engineering background, experience, and the '
             'interests that shape how he builds software.',
    'blog': 'Articles by Matt McCarthy on software engineering, AI tooling, algorithms, and '
            'lessons learned building real systems.',
    'projects': 'Case studies by Matt McCarthy on evaluation and test infrastructure and on '
                'shipping real software with coding agents: problem, constraints, build, '
                'verification, and results.',
    'resume': 'Resume of Matt McCarthy: professional experience, skills, and education in '
              'software engineering.',
    'chess': 'Matt McCarthy on chess: recent rated games from Chess.com and Lichess.',
    'jiu_jitsu': 'Matt McCarthy on Brazilian Jiu Jitsu: training, progress, and what the mat '
                 'teaches about learning hard things.',
    'strength_training': 'Matt McCarthy on strength training: programming, consistency, and '
                         'long-term physical development.',
    'study': 'Interactive, browser-based study tools for constraint satisfaction, Bayesian '
             'networks, game theory, and first-order logic.',
    'travel': 'Places Matt McCarthy has traveled, on an interactive world map with a photo '
              'gallery for each trip.',
}

STUDY_TOOLS = {
    'constraint-satisfaction': {
        'title': 'Constraint Satisfaction',
        'short_title': 'CSPs',
        'description': 'Practice arc consistency, search heuristics, and cycle-cutset reasoning.',
        'accent': '#7c3aed',
    },
    'bayesian-networks': {
        'title': 'Bayesian Networks',
        'short_title': 'Bayes nets',
        'description': 'Count parameters, test d-separation, and factor a conditional query.',
        'accent': '#2563eb',
    },
    'bayes-nash-equilibrium': {
        'title': 'Bayes–Nash Equilibrium',
        'short_title': 'Bayes–Nash',
        'description': 'Build the normal form of an incomplete-information game and find its equilibria.',
        'accent': '#0f766e',
    },
    'first-order-logic': {
        'title': 'First-Order Logic',
        'short_title': 'FOL',
        'description': 'Translate statements to FOL and CNF, then follow a resolution proof.',
        'accent': '#be123c',
    },
}

@app.context_processor
def inject_seo():
    """Expose the canonical origin and a per-page meta description to templates."""
    description = PAGE_META_DESCRIPTIONS.get(request.endpoint, DEFAULT_META_DESCRIPTION)
    return {'site_url': SITE_URL, 'page_description': description}

def load_blog_posts():
    """Load all blog posts from markdown files"""
    posts = []
    if not os.path.exists(BLOG_DIR):
        return posts

    for file_path in glob.glob(os.path.join(BLOG_DIR, '*.md')):
        try:
            mtime = os.path.getmtime(file_path)
        except OSError:
            continue  # file removed between glob and stat
        cached = _post_cache.get(file_path)
        if cached is None or cached[0] != mtime:
            try:
                cached = (mtime, _parse_blog_post(file_path))
            except BlogPostDateError as exc:
                app.logger.warning('Skipping blog post with invalid date: %s', exc)
                cached = (mtime, None)
            except OSError:
                continue  # file removed between stat and open
            _post_cache[file_path] = cached
        if cached[1] is not None:
            posts.append(cached[1])

    # Stable sorting preserves ascending slugs among posts with the same date.
    posts.sort(key=lambda post: post['slug'])
    posts.sort(key=lambda post: post['date'], reverse=True)
    return posts

@app.template_filter('category_slug')
def category_slug(name):
    """Normalize a category name to a URL slug ('AI & Machine Learning' -> 'ai-machine-learning')."""
    return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')

def get_blog_categories(posts=None):
    """Group posts by category, keyed by slug, sorted by display name.

    Categories are derived from post front matter; a slug with no posts
    simply doesn't exist. Post lists inherit newest-first order.
    """
    if posts is None:
        posts = load_blog_posts()
    categories = {}
    for post in posts:
        name = post.get('category')
        slug = category_slug(name)
        if not slug:
            continue
        entry = categories.setdefault(slug, {'name': name, 'slug': slug, 'posts': []})
        entry['posts'].append(post)
    return dict(sorted(categories.items(), key=lambda item: item[1]['name'].lower()))

def get_blog_series(slug, posts=None):
    """Return series metadata with available posts in editorial order, or None if empty."""
    config = BLOG_SERIES.get(slug)
    if not config:
        return None
    if posts is None:
        posts = load_blog_posts()
    posts_by_slug = {post['slug']: post for post in posts}
    available_posts = [posts_by_slug[post_slug] for post_slug in config['post_slugs']
                       if post_slug in posts_by_slug]
    if not available_posts:
        return None
    count_word = _SERIES_COUNT_WORDS.get(len(available_posts), str(len(available_posts)))
    series = dict(config)
    series['slug'] = slug
    series['posts'] = available_posts
    series['count_word'] = count_word
    eyebrow = config.get('eyebrow', '')
    if '{count_word}' in eyebrow:
        series['eyebrow'] = eyebrow.replace('{count_word}', count_word)
    return series

# Strengths a case study can demonstrate, keyed as used in projects.json.
CASE_STUDY_STRENGTHS = {
    'evaluation': 'Evaluation & test infrastructure',
    'agents': 'Delivery with coding agents',
}
CASE_STUDY_SECTIONS = ('problem', 'constraints', 'built', 'verification', 'results')
REPO_VISIBILITIES = ('public', 'private', 'local')

def _validate_project(project, slugs):
    """Raise ValueError describing the first problem with one projects.json entry."""
    where = f"projects.json project '{project.get('slug') or project.get('title')}'"
    visibility = project.get('repo_visibility')
    if visibility is not None and visibility not in REPO_VISIBILITIES:
        raise ValueError(f'{where} has an unknown repo_visibility: {visibility!r}')
    # Only link code that is actually public; private/local repos are described, not linked.
    if project.get('github_url') and visibility != 'public':
        raise ValueError(f"{where} links github_url but repo_visibility is {visibility!r}, not 'public'")
    for related in project.get('related', []):
        if related not in slugs or related == project.get('slug'):
            raise ValueError(f'{where} has an unknown related slug: {related!r}')
    study = project.get('case_study')
    if study is None:
        return
    if 'related' in study:
        raise ValueError(f'{where} puts related inside case_study; it belongs at the top level')
    if not project.get('slug'):
        raise ValueError(f'{where} is a case study and needs a slug')
    if visibility is None:
        raise ValueError(f'{where} is a case study and needs a repo_visibility')
    if not isinstance(study.get('summary'), str) or not study['summary'].strip():
        raise ValueError(f'{where} case_study needs a summary')
    for section in CASE_STUDY_SECTIONS:
        items = study.get(section)
        if not isinstance(items, list) or not items or not all(
                isinstance(item, str) and item.strip() for item in items):
            raise ValueError(f'{where} case_study.{section} must be a non-empty list of strings')
    strengths = study.get('strengths')
    if not strengths or any(s not in CASE_STUDY_STRENGTHS for s in strengths):
        raise ValueError(f'{where} case_study.strengths must use {sorted(CASE_STUDY_STRENGTHS)}')
    for metric in study.get('metrics', []):
        if not (isinstance(metric, dict) and metric.get('value') and metric.get('label')):
            raise ValueError(f'{where} case_study.metrics entries need a value and a label')

def load_projects():
    """Load projects from content/projects.json, validating every entry.

    A malformed case study (missing section, unknown strength, a code link
    for a repo that isn't public) raises, so tests catch it before deploy.
    """
    if not os.path.exists(PROJECTS_FILE):
        return []
    
    with open(PROJECTS_FILE, 'r', encoding='utf-8') as f:
        projects = json.load(f)
    slugs = {p.get('slug') for p in projects if p.get('slug')}
    for project in projects:
        _validate_project(project, slugs)
    return projects

TRAVEL_REQUIRED_FIELDS = ('slug', 'name', 'country', 'lat', 'lng', 'date_start', 'summary', 'photos')
_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SLUG = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')

def _validate_trip(trip, index):
    """Raise ValueError describing the first problem with one travel.json entry."""
    where = f'travel.json trip #{index}'
    if not isinstance(trip, dict):
        raise ValueError(f'{where} must be an object')
    missing = [key for key in TRAVEL_REQUIRED_FIELDS if key not in trip]
    if missing:
        raise ValueError(f"{where} is missing {', '.join(missing)}")
    where = f"travel.json trip '{trip['slug']}'"
    if not isinstance(trip['slug'], str) or not _SLUG.match(trip['slug']):
        raise ValueError(f'{where} has an invalid slug (use lowercase letters, digits, hyphens)')
    for key in ('name', 'country', 'summary'):
        if not isinstance(trip[key], str) or not trip[key].strip():
            raise ValueError(f'{where} needs a non-empty {key}')
    for key, limit in (('lat', 90), ('lng', 180)):
        value = trip[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > limit:
            raise ValueError(f'{where} has an out-of-range {key}: {value!r}')
    for key in ('date_start', 'date_end'):
        value = trip.get(key)
        if key == 'date_end' and value is None:
            continue
        if not isinstance(value, str) or not _ISO_DATE.match(value):
            raise ValueError(f'{where} {key} must be an ISO date (YYYY-MM-DD), got {value!r}')
        datetime.strptime(value, '%Y-%m-%d')  # rejects e.g. month 13
    if trip.get('date_end') and trip['date_end'] < trip['date_start']:
        raise ValueError(f'{where} ends before it starts')
    photos = trip['photos']
    if not isinstance(photos, list) or not photos:
        raise ValueError(f'{where} needs at least one photo')
    for photo in photos:
        if not isinstance(photo, dict) or not isinstance(photo.get('src'), str) or not photo['src']:
            raise ValueError(f'{where} has a photo without a src')
        if photo['src'].startswith('/') or '..' in photo['src']:
            raise ValueError(f"{where} photo src must be relative to static/, got {photo['src']!r}")
    album_url = trip.get('album_url')
    if album_url is not None and not (isinstance(album_url, str)
                                      and album_url.startswith(('http://', 'https://'))):
        raise ValueError(f'{where} album_url must be an absolute http(s) URL')

def load_trips():
    """Load and validate trips from content/travel.json, newest first.

    Every trip is checked on load so a malformed entry fails loudly (and in
    tests) instead of rendering a broken map. Each trip gains a 'thumb'
    (first photo's thumbnail or full image) and parsed start/end dates.
    """
    if not os.path.exists(TRAVEL_FILE):
        return []
    with open(TRAVEL_FILE, 'r', encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError('travel.json must be a list of trips')
    trips = []
    seen = set()
    for index, raw in enumerate(data, start=1):
        _validate_trip(raw, index)
        if raw['slug'] in seen:
            raise ValueError(f"travel.json has duplicate slug '{raw['slug']}'")
        seen.add(raw['slug'])
        trip = dict(raw)
        trip['sample'] = bool(raw.get('sample', False))
        trip['start'] = datetime.strptime(raw['date_start'], '%Y-%m-%d')
        trip['end'] = datetime.strptime(raw['date_end'], '%Y-%m-%d') if raw.get('date_end') else None
        first = raw['photos'][0]
        trip['thumb'] = first.get('thumb') or first['src']
        trips.append(trip)
    trips.sort(key=lambda t: t['start'], reverse=True)
    return trips

def format_trip_dates(trip):
    """'May 10 – 17, 2025', 'Dec 28, 2024 – Jan 3, 2025', or 'May 10, 2025'."""
    start, end = trip['start'], trip.get('end')
    if not end or end == start:
        return start.strftime('%b %-d, %Y')
    if start.year != end.year:
        return f"{start.strftime('%b %-d, %Y')} – {end.strftime('%b %-d, %Y')}"
    if start.month != end.month:
        return f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
    return f"{start.strftime('%b %-d')} – {end.strftime('%-d, %Y')}"

def format_time_control(time_control_str):
    """Show a clock given in seconds as minutes, or minutes:seconds if uneven.

    '900+10' -> '15+10', '90+3' -> '1:30+3'. Increments stay in seconds.
    Leading zeros are dropped.
    Any other form (such as '1/86400' or '40/9000:300') is returned unchanged.
    """
    if not time_control_str:
        return 'Unknown'
    match = re.fullmatch(r'0*(0|[1-9][0-9]{0,8})(?:\+0*(0|[1-9][0-9]*))?', time_control_str)
    if not match:
        return time_control_str
    minutes, seconds = divmod(int(match[1]), 60)
    base = f'{minutes}:{seconds:02}' if seconds else str(minutes)
    return f'{base}+{match[2]}' if match[2] else base

def format_lichess_clock(clock):
    """Format a Lichess clock object, or return 'Unknown' if it is incomplete."""
    if not isinstance(clock, dict):
        return 'Unknown'
    initial, increment = clock.get('initial'), clock.get('increment', 0)
    # type() rather than isinstance(), because JSON true and false are ints too.
    if any(type(value) is not int or value < 0 for value in (initial, increment)):
        return 'Unknown'
    return format_time_control(f'{initial}+{increment}')

def _chess_game_sort_key(game):
    # Dates and times are real and zero-padded, so as text they sort
    # chronologically. An undated game's '' comes after every dated game
    # in the newest-first order.
    return game.get('date', ''), game.get('utc_time', '')

def fetch_chess_com_games(username='mtmccarthy14', max_games=10):
    """Fetch recent games from Chess.com, or return None on failure."""
    try:
        # Get available archives
        archives_url = f'https://api.chess.com/pub/player/{username}/games/archives'
        headers = {'User-Agent': 'MattMcCarthy.dev/1.0'}
        response = requests.get(archives_url, headers=headers, timeout=CHESS_API_TIMEOUT)

        if response.status_code != 200:
            return None

        archives = response.json()['archives']
        if not isinstance(archives, list):
            return None

        if not archives:
            return []

        # The newest archive is required. The older one only fills spare slots.
        all_games = _fetch_chess_com_archive(archives[-1], headers)
        if all_games is None:
            return None
        if len(all_games) < max_games and len(archives) > 1:
            older_games = _fetch_chess_com_archive(archives[-2], headers) or []
            all_games = older_games + all_games

        all_games.sort(key=_chess_game_sort_key, reverse=True)
        return all_games[:max_games]
    except Exception as e:
        print(f"Error fetching Chess.com games: {e}")
        return None

def _fetch_chess_com_archive(archive_url, headers):
    try:
        response = requests.get(f'{archive_url}/pgn', headers=headers, timeout=CHESS_API_TIMEOUT)
        if response.status_code != 200:
            return None
        games = parse_pgn_games(response.text)
        if not games and response.text.strip():
            return None
        return games
    except Exception as e:
        print(f"Error fetching Chess.com archive: {e}")
        return None

def _valid_pgn_value(value, pattern, time_format):
    """Return a date or time tag if it is zero-padded and real, else ''."""
    # The pattern is needed too: strptime accepts unpadded fields and
    # non-ASCII digits, and both would break the text sort order.
    if not re.fullmatch(pattern, value):
        return ''
    try:
        datetime.strptime(value, time_format)
    except ValueError:
        return ''
    return value

def _valid_pgn_date(value):
    return _valid_pgn_value(value, r'[0-9]{4}\.[0-9]{2}\.[0-9]{2}', '%Y.%m.%d')

def _valid_pgn_time(value):
    return _valid_pgn_value(value, r'[0-9]{2}:[0-9]{2}:[0-9]{2}', '%H:%M:%S')

def _pgn_scan_line(line, in_comment):
    """Scan one PGN line, starting inside a {...} comment if in_comment.

    Return whether a {...} comment is still open at the end of the line, and
    whether the line holds anything outside comments (that is, movetext).
    """
    i, movetext = 0, False
    while i < len(line):
        if in_comment:
            end = line.find('}', i)
            if end < 0:
                return True, movetext
            in_comment, i = False, end + 1
        elif line[i] == ';':
            # A ; comment runs to the end of the line, so a { inside it opens nothing.
            return False, movetext
        elif line[i] == '{':
            in_comment, i = True, i + 1
        else:
            movetext = movetext or not line[i].isspace()
            i += 1
    return in_comment, movetext

def _pgn_game_headers(pgn_text):
    """Return each game's header tags from a PGN archive, in order."""
    # Tags count only before a game's first move. Movetext, and above all a
    # {...} comment spanning lines, can hold tag-shaped lines and blank lines;
    # neither may set a tag or end the game. Games end at three newlines in a
    # row outside a comment, the separator Chess.com archives use. Comments
    # and % escape lines may also sit among the tags without ending the header.
    headers = []
    tags, in_moves, in_comment, blank_lines = {}, False, False, 0
    # A byte order mark may open the file or a game; it is not part of any tag.
    for line in pgn_text.replace('\r\n', '\n').split('\n'):
        if not in_comment:
            line = line.lstrip('\ufeff')
        if line == '' and not in_comment:
            blank_lines += 1
            if blank_lines == 2:
                headers.append(tags)
                tags, in_moves = {}, False
            continue
        blank_lines = 0
        if line.startswith('%'):
            continue
        if not in_moves and not in_comment and line.strip().startswith('['):
            # Quotes inside a value are PGN-escaped, so the tag ends at its
            # first unescaped "]; whatever follows on the line may open a
            # comment, or start the moves.
            stripped = line.strip()
            match = re.match(r'\[(\w+) "((?:[^"\\]|\\.)*)"\]', stripped)
            rest = stripped[match.end():] if match else ''
            match = match or re.fullmatch(r'\[(\w+) "(.*)"\]', stripped)
            if match:
                tags[match[1]] = match[2]
            in_comment, movetext = _pgn_scan_line(rest, False)
        else:
            # Anything outside a comment, even right after a closing }, is the
            # first move: from then on no line can set a tag.
            in_comment, movetext = _pgn_scan_line(line, in_comment)
        in_moves = in_moves or movetext
    headers.append(tags)
    return headers

def parse_pgn_games(pgn_text):
    """Parse game metadata from a Chess.com PGN archive."""
    games = []

    for tags in _pgn_game_headers(pgn_text):
        if 'White' not in tags or 'Black' not in tags:
            continue

        utc_date = _valid_pgn_date(tags.get('UTCDate', ''))
        utc_time = _valid_pgn_time(tags.get('UTCTime', ''))
        game = {
            'platform': 'Chess.com',
            'white': tags['White'],
            'black': tags['Black'],
            'result': tags.get('Result', ''),
            'date': utc_date or _valid_pgn_date(tags.get('Date', '')),
            'time_control': format_time_control(tags.get('TimeControl')),
            'eco': tags.get('ECO', ''),
            'opening': tags.get('Opening', 'Unknown'),
        }
        # A UTC time only belongs with its own UTC date, not the fallback Date.
        if utc_date and utc_time:
            game['utc_time'] = f'{utc_time}.000'

        link = tags.get('Link', '')
        if re.fullmatch(r'https://(?:www\.)?chess\.com/game/(?:live|daily)/[0-9]+(?:[?#]\S*)?', link):
            game['url'] = link
        else:
            legacy = re.fullmatch(r'https?://(?:www\.)?chess\.com/(?:game/)?live/([0-9]+)(?:[?#]\S*)?',
                                  tags.get('Site', ''))
            if legacy:
                game['url'] = f'https://www.chess.com/game/live/{legacy[1]}'

        opening = re.fullmatch(r'https://(?:www\.)?chess\.com/openings/([^/?#\s]+)/?(?:[?#]\S*)?',
                               tags.get('ECOUrl', ''))
        if opening:
            game['opening'] = unquote(opening[1]).replace('-', ' ')

        games.append(game)

    return games

def fetch_lichess_games(username='midnightconquer', max_games=10):
    """Fetch recent games from Lichess, or return None on failure."""
    try:
        # Lichess public API endpoint
        url = f'https://lichess.org/api/games/user/{username}'
        headers = {
            'Accept': 'application/x-ndjson',
            'User-Agent': 'MattMcCarthy.dev/1.0'
        }
        params = {
            'max': max_games,
            'rated': 'true',
            'perfType': 'blitz,rapid,classical',
            'opening': 'true',
        }

        response = requests.get(url, headers=headers, params=params, timeout=CHESS_API_TIMEOUT)

        if response.status_code != 200:
            return None

        games = []
        for line in response.text.split('\n'):
            if not line.strip():
                continue
            game_data = json.loads(line)
            game_id = game_data.get('id')
            if not isinstance(game_id, str) or not game_id:
                return None
            created_at = game_data.get('createdAt')
            started = datetime.fromtimestamp(created_at / 1000, tz=timezone.utc) if created_at else None
            game = {
                'platform': 'Lichess',
                'white': game_data.get('players', {}).get('white', {}).get('user', {}).get('name', 'Unknown'),
                'black': game_data.get('players', {}).get('black', {}).get('user', {}).get('name', 'Unknown'),
                'result': get_lichess_result(game_data),
                'date': started.strftime('%Y.%m.%d') if started else '',
                'utc_time': started.time().isoformat(timespec='milliseconds') if started else '',
                'time_control': format_lichess_clock(game_data.get('clock')),
                'opening': game_data.get('opening', {}).get('name', 'Unknown') if game_data.get('opening') else 'Unknown',
                'url': f'https://lichess.org/{game_id}',
            }
            games.append(game)

        return games
    except Exception as e:
        print(f"Error fetching Lichess games: {e}")
        return None

def get_lichess_result(game_data):
    """Extract result from Lichess game data"""
    winner = game_data.get('winner')
    if winner == 'white':
        return '1-0'
    elif winner == 'black':
        return '0-1'
    else:
        return '1/2-1/2'

@app.route('/')
def index():
    posts = load_blog_posts()[:3]  # Latest 3 posts
    all_projects = load_projects()
    projects = [p for p in all_projects if p.get('featured', False)]  # All featured projects
    astroai_series = get_blog_series('astroai-building-for-trust')
    return render_template('index.html', posts=posts, projects=projects,
                           astroai_series=astroai_series)

@app.route('/about')
def about():
    return render_template('about.html')

@app.route('/blog')
def blog():
    posts = load_blog_posts()
    categories = get_blog_categories(posts)
    astroai_series = get_blog_series('astroai-building-for-trust', posts)
    return render_template('blog.html', posts=posts, categories=categories,
                           astroai_series=astroai_series)

@app.route('/blog/category/<slug>')
def blog_category(slug):
    categories = get_blog_categories()
    category = categories.get(slug)
    if not category:
        abort(404)
    return render_template('blog_category.html', category=category,
                           posts=category['posts'], categories=categories)

@app.route('/blog/series/<slug>')
def blog_series(slug):
    series = get_blog_series(slug)
    if not series:
        abort(404)
    return render_template('blog_series.html', series=series)

@app.route('/blog/<slug>')
def blog_post(slug):
    posts = load_blog_posts()
    post = next((p for p in posts if p['slug'] == slug), None)
    
    if not post:
        abort(404)
    
    # Get previous and next posts
    current_index = next((i for i, p in enumerate(posts) if p['slug'] == slug), -1)
    prev_post = posts[current_index + 1] if current_index < len(posts) - 1 else None
    next_post = posts[current_index - 1] if current_index > 0 else None

    series = None
    series_part = None
    series_prev = None
    series_next = None
    for series_slug, config in BLOG_SERIES.items():
        if slug not in config['post_slugs']:
            continue
        series = get_blog_series(series_slug, posts)
        if not series:
            continue
        series_index = next((i for i, item in enumerate(series['posts'])
                             if item['slug'] == slug), None)
        if series_index is None:
            series = None
            continue
        series_part = series_index + 1
        if series_index > 0:
            series_prev = series['posts'][series_index - 1]
        if series_index < len(series['posts']) - 1:
            series_next = series['posts'][series_index + 1]
        break

    return render_template('blog_post.html', post=post, prev_post=prev_post,
                           next_post=next_post, series=series,
                           series_part=series_part, series_prev=series_prev,
                           series_next=series_next)

@app.route('/projects')
def projects():
    projects_list = load_projects()
    case_studies = [p for p in projects_list if p.get('case_study')]
    other_projects = [p for p in projects_list if not p.get('case_study')]
    return render_template('projects.html', case_studies=case_studies,
                           other_projects=other_projects,
                           strengths=CASE_STUDY_STRENGTHS)

@app.route('/projects/<slug>')
def project_detail(slug):
    projects_list = load_projects()
    project = next((p for p in projects_list if p.get('slug') == slug), None)
    if not project:
        abort(404)
    by_slug = {p['slug']: p for p in projects_list if p.get('slug')}
    related = [by_slug[s] for s in project.get('related', [])]
    return render_template('project_detail.html', project=project, related=related,
                           strengths=CASE_STUDY_STRENGTHS)

@app.route('/study')
def study():
    return render_template('study.html', tools=STUDY_TOOLS)

@app.route('/study/<slug>')
def study_tool(slug):
    tool = STUDY_TOOLS.get(slug)
    if not tool:
        abort(404)
    return render_template('study_tool.html', slug=slug, tool=tool, tools=STUDY_TOOLS)

@app.route('/travel')
def travel():
    trips = load_trips()
    countries = sorted({trip['country'] for trip in trips})
    for trip in trips:
        trip['dates'] = format_trip_dates(trip)
    # Only what the map and gallery need; photo paths are made absolute here
    # so the JS never has to know about Flask's static URL layout.
    map_data = [{
        'slug': t['slug'], 'name': t['name'], 'country': t['country'],
        'lat': t['lat'], 'lng': t['lng'], 'dates': t['dates'], 'summary': t['summary'],
        'sample': t['sample'], 'album_url': t.get('album_url'),
        'photos': [{
            'src': url_for('static', filename=p['src']),
            'thumb': url_for('static', filename=p.get('thumb') or p['src']),
            'alt': p.get('alt', ''), 'caption': p.get('caption', ''),
        } for p in t['photos']],
    } for t in trips]
    return render_template('travel.html', trips=trips, countries=countries,
                           map_data=map_data)

@app.route('/resume')
def resume():
    return render_template('resume.html')

def fetch_recent_games():
    """Return each platform's games, using None for failures and missed deadlines."""
    executor = ThreadPoolExecutor(max_workers=2)
    try:
        futures = {
            'Chess.com': executor.submit(fetch_chess_com_games, max_games=5),
            'Lichess': executor.submit(fetch_lichess_games, max_games=5),
        }
        completed, _ = wait(futures.values(), timeout=CHESS_FETCH_DEADLINE)
        results = dict.fromkeys(futures)
        for platform, future in futures.items():
            if future in completed:
                try:
                    results[platform] = future.result()
                except Exception as e:
                    print(f"Error fetching {platform} games: {e}")
        return results
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

@app.route('/chess')
def chess():
    # Concurrent page loads share one refresh, even during an outage.
    with _games_cache_lock:
        cached_games = _games_cache['data']
        if cached_games is None or time.time() - _games_cache['timestamp'] >= CACHE_TTL:
            previous_games = cached_games or {}
            cached_games = {
                platform: games if games is not None else previous_games.get(platform, [])
                for platform, games in fetch_recent_games().items()
            }
            _games_cache.update(data=cached_games, timestamp=time.time())

    recent_games = sorted(
        (game for games in cached_games.values() for game in games),
        key=_chess_game_sort_key, reverse=True,
    )
    return render_template('chess.html', recent_games=recent_games)

@app.route('/jiu-jitsu')
def jiu_jitsu():
    return render_template('jiu-jitsu.html')

@app.route('/strength-training')
def strength_training():
    return render_template('strength-training.html')

# Endpoints that should not appear in the sitemap
SITEMAP_EXCLUDED_ENDPOINTS = {'static', 'robots_txt', 'sitemap_xml', 'feed_xml'}

@app.route('/robots.txt')
def robots_txt():
    body = f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n"
    return Response(body, mimetype='text/plain')

def public_pages():
    """Every public page's path and last-modified date, as listed in the sitemap."""
    posts = load_blog_posts()
    latest = posts[0]['date'].strftime('%Y-%m-%d') if posts else None

    pages = []
    # Fixed public pages, discovered from the routing table (zero-argument GET rules)
    static_paths = sorted(
        str(rule) for rule in app.url_map.iter_rules()
        if rule.endpoint not in SITEMAP_EXCLUDED_ENDPOINTS
        and 'GET' in rule.methods and not rule.arguments
    )
    for path in static_paths:
        # Homepage and blog index surface the latest posts, so use the newest post date
        lastmod = latest if path in ('/', '/blog') else None
        pages.append({'path': path, 'lastmod': lastmod})

    for project in load_projects():
        if project.get('slug'):
            pages.append({'path': f"/projects/{project['slug']}", 'lastmod': None})

    for slug in STUDY_TOOLS:
        pages.append({'path': f'/study/{slug}', 'lastmod': None})

    for post in posts:
        pages.append({'path': f"/blog/{post['slug']}",
                      'lastmod': post['date'].strftime('%Y-%m-%d')})

    # Category listing pages change when their newest post does
    for slug, category in get_blog_categories(posts).items():
        newest = max(p['date'] for p in category['posts'])
        pages.append({'path': f"/blog/category/{slug}",
                      'lastmod': newest.strftime('%Y-%m-%d')})

    for slug in BLOG_SERIES:
        series = get_blog_series(slug, posts)
        if not series:
            continue
        newest = max(p['date'] for p in series['posts'])
        pages.append({'path': f'/blog/series/{slug}',
                      'lastmod': newest.strftime('%Y-%m-%d')})

    return pages

@app.route('/sitemap.xml')
def sitemap_xml():
    # public_pages() keeps decoded paths so the slash redirect can compare
    # them with request.path; encode only where an address is written out.
    pages = [{'loc': f"{SITE_URL}{url_path(page['path'])}", 'lastmod': page['lastmod']}
             for page in public_pages()]
    xml = render_template('sitemap.xml', pages=pages)
    return Response(xml, mimetype='application/xml')

@app.route('/feed.xml')
def feed_xml():
    posts = load_blog_posts()
    items = []
    for post in posts:
        items.append({
            'title': post.get('title', post['slug']),
            'link': SITE_URL + url_for('blog_post', slug=post['slug']),
            'description': post.get('excerpt', ''),
            'category': post.get('category'),
            'pub_date': format_datetime(post['date'].replace(tzinfo=timezone.utc)),
        })
    last_build = items[0]['pub_date'] if items else format_datetime(datetime.now(timezone.utc))
    xml = render_template('feed.xml', items=items, last_build=last_build)
    return Response(xml, mimetype='application/rss+xml')

if __name__ == '__main__':
    # Create necessary directories
    os.makedirs(BLOG_DIR, exist_ok=True)
    os.makedirs('content', exist_ok=True)
    os.makedirs('templates', exist_ok=True)
    os.makedirs('static/css', exist_ok=True)
    os.makedirs('static/js', exist_ok=True)
    
    app.run(debug=True, host='0.0.0.0', port=8000)
