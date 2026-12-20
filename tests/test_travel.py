"""The /travel page, its data file, and the add_trip ingestion script."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from conftest import PROJECT_ROOT

import app as site

sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
import add_trip  # noqa: E402


def real_trips():
    return json.loads((PROJECT_ROOT / 'content' / 'travel.json').read_text(encoding='utf-8'))


# ---------------------------------------------------------------- page

def test_travel_page_lists_every_trip(client):
    html = client.get('/travel').get_data(as_text=True)
    trips = real_trips()
    assert trips, 'expected seed trips in content/travel.json'
    for trip in trips:
        assert trip['name'] in html
        assert f'data-trip="{trip["slug"]}"' in html
    countries = {t['country'] for t in trips}
    assert f'{len(trips)} places across {len(countries)} countr' in html
    assert 'id="travel-map"' in html
    assert 'vendor/leaflet/leaflet.js' in html
    assert 'js/travel-map.js' in html


def test_travel_page_marks_sample_trips(client):
    html = client.get('/travel').get_data(as_text=True)
    assert any(t.get('sample') for t in real_trips())
    assert '>sample</span>' in html


def test_travel_page_has_no_cdn_or_api_dependencies(client):
    body = client.get('/travel').data
    for token in (b'unpkg.com', b'cdn.jsdelivr', b'leafletjs.com/dist', b'googleapis.com/photos',
                  b'api_key', b'apiKey'):
        assert token not in body


def test_travel_in_sitemap_and_nav(client):
    assert f'{site.SITE_URL}/travel</loc>' in client.get('/sitemap.xml').get_data(as_text=True)
    home = client.get('/').get_data(as_text=True)
    assert home.count('href="/travel"') >= 2  # desktop + mobile nav


def test_travel_meta_description_present(client):
    html = client.get('/travel').get_data(as_text=True)
    assert site.PAGE_META_DESCRIPTIONS['travel'] in html


# ------------------------------------------------------------- loading

def test_load_trips_sorts_newest_first_and_adds_thumb():
    trips = site.load_trips()
    starts = [t['start'] for t in trips]
    assert starts == sorted(starts, reverse=True)
    for trip in trips:
        assert trip['thumb'].startswith('images/travel/')
        assert trip['dates'] if 'dates' in trip else True


def test_format_trip_dates():
    def trip(start, end=None):
        return {'start': site.datetime(*start), 'end': site.datetime(*end) if end else None}
    assert site.format_trip_dates(trip((2025, 5, 10), (2025, 5, 17))) == 'May 10 – 17, 2025'
    assert site.format_trip_dates(trip((2024, 12, 28), (2025, 1, 3))) == 'Dec 28, 2024 – Jan 3, 2025'
    assert site.format_trip_dates(trip((2025, 4, 28), (2025, 5, 2))) == 'Apr 28 – May 2, 2025'
    assert site.format_trip_dates(trip((2025, 5, 10))) == 'May 10, 2025'


@pytest.mark.parametrize('mutate, message', [
    (lambda t: t.pop('lat'), 'missing lat'),
    (lambda t: t.update(lat=123.4), 'out-of-range lat'),
    (lambda t: t.update(date_start='10/05/2025'), 'ISO date'),
    (lambda t: t.update(date_end='2020-01-01'), 'ends before it starts'),
    (lambda t: t.update(photos=[]), 'at least one photo'),
    (lambda t: t.update(photos=[{'alt': 'x'}]), 'without a src'),
    (lambda t: t.update(photos=[{'src': '/static/images/x.webp'}]), 'relative to static/'),
    (lambda t: t.update(slug='Bad Slug'), 'invalid slug'),
    (lambda t: t.update(album_url='photos.google.com/x'), 'absolute http'),
])
def test_invalid_trip_is_rejected(tmp_path, monkeypatch, mutate, message):
    trip = json.loads(json.dumps(real_trips()[0]))
    mutate(trip)
    path = tmp_path / 'travel.json'
    path.write_text(json.dumps([trip]), encoding='utf-8')
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(path))
    with pytest.raises(ValueError, match=message):
        site.load_trips()


def test_duplicate_slug_is_rejected(tmp_path, monkeypatch):
    trip = real_trips()[0]
    path = tmp_path / 'travel.json'
    path.write_text(json.dumps([trip, trip]), encoding='utf-8')
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(path))
    with pytest.raises(ValueError, match='duplicate slug'):
        site.load_trips()


def test_missing_travel_file_renders_empty_page(tmp_path, monkeypatch, client):
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(tmp_path / 'nope.json'))
    html = client.get('/travel').get_data(as_text=True)
    assert '0 places across 0 countries' in html
    assert 'No trips yet' in html


# -------------------------------------------------------- add_trip.py

def make_photo(path, size=(3000, 2000), gps=None, taken=None, orientation=None, color=(120, 40, 200)):
    img = Image.new('RGB', size, color)
    exif = Image.Exif()
    exif[0x010F] = 'TestCam'
    exif[0x0110] = 'Model X'
    if orientation:
        exif[0x0112] = orientation
    if taken:
        exif.get_ifd(add_trip.EXIF_IFD)[add_trip.DATETIME_ORIGINAL] = taken
    if gps:
        ifd = exif.get_ifd(add_trip.GPS_IFD)
        lat, lng = gps
        ifd[1] = 'N' if lat >= 0 else 'S'
        ifd[2] = _dms(abs(lat))
        ifd[3] = 'E' if lng >= 0 else 'W'
        ifd[4] = _dms(abs(lng))
    img.save(path, exif=exif.tobytes())
    return path


def _dms(value):
    degrees = int(value)
    minutes = int((value - degrees) * 60)
    seconds = round((value - degrees - minutes / 60) * 3600, 2)
    return (float(degrees), float(minutes), seconds)


@pytest.fixture
def repo(tmp_path):
    """A fake repo root with the folders add_trip writes to."""
    (tmp_path / 'static' / 'images' / 'travel').mkdir(parents=True)
    (tmp_path / 'content').mkdir()
    return tmp_path


def run(repo, *args, photos):
    argv = ['--root', str(repo), *args, *[str(p) for p in photos]]
    assert add_trip.main(argv) == 0
    return json.loads((repo / 'content' / 'travel.json').read_text(encoding='utf-8'))


def test_add_trip_resizes_and_strips_exif(repo, tmp_path):
    src = make_photo(tmp_path / 'big.jpg', size=(3200, 2000),
                     gps=(38.7223, -9.1393), taken='2025:05:11 10:00:00')
    trips = run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
                '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10', '--end', '2025-05-17',
                '--summary', 'Tiles.', photos=[src])

    (trip,) = trips
    (photo,) = trip['photos']
    full = repo / 'static' / photo['src']
    thumb = repo / 'static' / photo['thumb']
    assert full.is_file() and thumb.is_file()
    assert photo['src'] == 'images/travel/lisbon-2025/01.webp'
    with Image.open(full) as out:
        assert out.format == 'WEBP'
        assert out.size == (1600, 1000)
        assert dict(out.getexif()) == {}
        assert not out.getexif().get_ifd(add_trip.GPS_IFD)
        assert 'exif' not in out.info and 'icc_profile' not in out.info and 'xmp' not in out.info
    with Image.open(thumb) as out:
        assert out.size[0] == 400
        assert dict(out.getexif()) == {}
    assert b'TestCam' not in full.read_bytes()
    assert trip['date_start'] == '2025-05-10' and trip['date_end'] == '2025-05-17'
    assert trip['lat'] == 38.72 and trip['lng'] == -9.14
    assert 'sample' not in trip


def test_add_trip_does_not_upscale_small_photos(repo, tmp_path):
    src = make_photo(tmp_path / 'small.jpg', size=(800, 600))
    trips = run(repo, '--slug', 'tiny', '--name', 'Tiny', '--country', 'X', '--lat', '1', '--lng', '2',
                '--start', '2024-01-01', '--summary', 's', photos=[src])
    with Image.open(repo / 'static' / trips[0]['photos'][0]['src']) as out:
        assert out.size == (800, 600)
    assert 'date_end' not in trips[0]


# The upright photo a viewer should see: a landscape frame split into four
# solid quadrants, one colour per corner, so any rotation or mirror moves a
# colour to a different corner. Solid quadrants survive resizing and JPEG/WebP
# compression, which is what CORNER_TOLERANCE allows for.
UPRIGHT_SIZE = (2000, 1200)
CORNER_COLORS = {
    'TL': (220, 30, 30),
    'TR': (30, 200, 30),
    'BL': (30, 30, 220),
    'BR': (230, 220, 30),
}
CORNER_TOLERANCE = 40

# Which upright corner each stored corner holds, written out from the EXIF
# definition of tag 0x0112 (where the stored 0th row and 0th column sit in the
# upright view) rather than computed with Pillow, so the expected result does
# not come from the code under test. Keys are stored corners.
STORED_CORNERS = {
    1: {'TL': 'TL', 'TR': 'TR', 'BL': 'BL', 'BR': 'BR'},  # as stored
    2: {'TL': 'TR', 'TR': 'TL', 'BL': 'BR', 'BR': 'BL'},  # mirrored left-right
    3: {'TL': 'BR', 'TR': 'BL', 'BL': 'TR', 'BR': 'TL'},  # rotated 180
    4: {'TL': 'BL', 'TR': 'BR', 'BL': 'TL', 'BR': 'TR'},  # mirrored top-bottom
    5: {'TL': 'TL', 'TR': 'BL', 'BL': 'TR', 'BR': 'BR'},  # row 0 = left side, col 0 = top
    6: {'TL': 'TR', 'TR': 'BR', 'BL': 'TL', 'BR': 'BL'},  # row 0 = right side, col 0 = top
    7: {'TL': 'BR', 'TR': 'TR', 'BL': 'BL', 'BR': 'TL'},  # row 0 = right side, col 0 = bottom
    8: {'TL': 'BL', 'TR': 'TL', 'BL': 'BR', 'BR': 'TR'},  # row 0 = left side, col 0 = bottom
}


def make_oriented_photo(path, orientation):
    """Save a camera-style JPEG whose pixels show the upright quadrants once tag 0x0112 is applied."""
    width, height = UPRIGHT_SIZE
    if orientation >= 5:  # these four store the frame on its side
        width, height = height, width
    img = Image.new('RGB', (width, height))
    half_w, half_h = width // 2, height // 2
    boxes = {
        'TL': (0, 0, half_w, half_h),
        'TR': (half_w, 0, width, half_h),
        'BL': (0, half_h, half_w, height),
        'BR': (half_w, half_h, width, height),
    }
    for stored, upright in STORED_CORNERS[orientation].items():
        img.paste(CORNER_COLORS[upright], boxes[stored])
    exif = Image.Exif()
    exif[0x010F] = 'TestCam'
    exif[0x0110] = 'Model X'
    exif[0x0112] = orientation
    img.save(path, 'JPEG', quality=90, exif=exif.tobytes())
    return path


def corner_colors(img):
    """The colour at the centre of each quadrant, keyed by corner."""
    rgb = img.convert('RGB')
    width, height = rgb.size
    left, right = width // 4, width * 3 // 4
    top, bottom = height // 4, height * 3 // 4
    return {
        'TL': rgb.getpixel((left, top)),
        'TR': rgb.getpixel((right, top)),
        'BL': rgb.getpixel((left, bottom)),
        'BR': rgb.getpixel((right, bottom)),
    }


def assert_upright(img, label):
    for corner, actual in corner_colors(img).items():
        expected = CORNER_COLORS[corner]
        assert all(abs(a - e) <= CORNER_TOLERANCE for a, e in zip(actual, expected)), (
            f'{label} {corner} is {actual}, expected about {expected}')


@pytest.mark.parametrize('orientation', range(1, 9))
def test_add_trip_applies_every_exif_orientation(repo, tmp_path, orientation):
    src = make_oriented_photo(tmp_path / f'orient-{orientation}.jpg', orientation)
    with Image.open(src) as stored:
        assert stored.getexif()[0x0112] == orientation  # the fixture really carries the tag
    trips = run(repo, '--slug', 'rot', '--name', 'Rot', '--country', 'X', '--lat', '1', '--lng', '2',
                '--start', '2024-01-01', '--summary', 's', photos=[src])
    (photo,) = trips[0]['photos']
    full = repo / 'static' / photo['src']
    thumb = repo / 'static' / photo['thumb']

    # Upright 2000x1200: the gallery copy is capped at 1600 on the long edge,
    # and the thumbnail is 400 wide with the same upright aspect.
    for path, size, label in ((full, (1600, 960), 'gallery'), (thumb, (400, 240), 'thumbnail')):
        with Image.open(path) as out:
            assert out.format == 'WEBP'
            assert out.size == size, f'orientation {orientation} {label} size'
            assert_upright(out, f'orientation {orientation} {label}')
            assert dict(out.getexif()) == {}, f'orientation {orientation} {label} kept EXIF tags'
            assert 'exif' not in out.info and 'xmp' not in out.info
        assert b'TestCam' not in path.read_bytes()


def test_add_trip_uses_exif_gps_and_dates_when_flags_omitted(repo, tmp_path):
    first = make_photo(tmp_path / 'a.jpg', gps=(42.3601, -71.0589), taken='2024:10:05 09:00:00')
    second = make_photo(tmp_path / 'b.jpg', gps=(42.4, -71.1), taken='2024:10:04 18:30:00')
    third = make_photo(tmp_path / 'c.jpg', taken='2024:10:06 12:00:00')
    trips = run(repo, '--slug', 'boston-2024', '--name', 'Boston', '--country', 'United States',
                '--summary', 's', photos=[first, second, third])
    trip = trips[0]
    assert trip['lat'] == pytest.approx(42.3601, abs=1e-4)
    assert trip['lng'] == pytest.approx(-71.0589, abs=1e-4)
    assert trip['date_start'] == '2024-10-04'
    assert trip['date_end'] == '2024-10-06'
    assert [p['src'] for p in trip['photos']] == [
        f'images/travel/boston-2024/0{i}.webp' for i in (1, 2, 3)]


def test_add_trip_requires_coordinates_without_gps(repo, tmp_path):
    src = make_photo(tmp_path / 'nogps.jpg', taken='2024:10:05 09:00:00')
    with pytest.raises(SystemExit, match='pass --lat and --lng'):
        add_trip.main(['--root', str(repo), '--slug', 'x', '--name', 'X', '--country', 'Y',
                       '--summary', 's', str(src)])


def test_add_trip_replaces_sample_entry_and_stale_photos(repo, tmp_path):
    sample_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    sample_dir.mkdir()
    (sample_dir / '01.webp').write_bytes(b'old')
    (sample_dir / '01-thumb.webp').write_bytes(b'old')
    (sample_dir / '02.webp').write_bytes(b'old')
    sample = {'slug': 'lisbon-2025', 'name': 'Lisbon', 'country': 'Portugal', 'lat': 1, 'lng': 2,
              'date_start': '2025-05-10', 'summary': 'Sample', 'sample': True,
              'photos': [{'src': 'images/travel/lisbon-2025/01.webp'},
                         {'src': 'images/travel/lisbon-2025/02.webp'}]}
    other = {'slug': 'boston-2024', 'name': 'Boston', 'country': 'United States', 'lat': 42, 'lng': -71,
             'date_start': '2024-10-04', 'summary': 'Keep me', 'sample': True,
             'photos': [{'src': 'images/travel/boston-2024/01.webp'}]}
    (repo / 'content' / 'travel.json').write_text(json.dumps([other, sample]), encoding='utf-8')

    src = make_photo(tmp_path / 'real.jpg')
    trips = run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
                '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
                '--summary', 'Real trip.', '--album-url', 'https://photos.app.goo.gl/abc', photos=[src])

    assert [t['slug'] for t in trips] == ['boston-2024', 'lisbon-2025']
    assert trips[0] == other  # untouched
    lisbon = trips[1]
    assert lisbon['sample' if 'sample' in lisbon else 'summary'] == 'Real trip.'
    assert lisbon['album_url'] == 'https://photos.app.goo.gl/abc'
    assert sorted(p.name for p in sample_dir.iterdir()) == ['01-thumb.webp', '01.webp']
    assert (sample_dir / '01.webp').read_bytes() != b'old'


def test_add_trip_output_validates_with_the_site_loader(repo, tmp_path, monkeypatch):
    src = make_photo(tmp_path / 'p.jpg')
    run(repo, '--slug', 'ok-trip', '--name', 'Ok', '--country', 'Nowhere', '--lat', '0', '--lng', '0',
        '--start', '2024-01-01', '--end', '2024-01-02', '--summary', 's', photos=[src])
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(repo / 'content' / 'travel.json'))
    (trip,) = site.load_trips()
    assert trip['slug'] == 'ok-trip'
    assert trip['sample'] is False


def _snapshot_tree(directory):
    return {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in sorted(directory.rglob('*'))
        if p.is_file()
    }


def _assert_no_temp_leftovers(repo, expected_slugs):
    travel_dir = repo / 'static' / 'images' / 'travel'
    assert sorted(p.name for p in travel_dir.iterdir()) == sorted(expected_slugs)
    content_dir = repo / 'content'
    expected_content = ['travel.json'] if (content_dir / 'travel.json').exists() else []
    assert sorted(p.name for p in content_dir.iterdir()) == expected_content


def _seed_two_trips(repo, tmp_path):
    boston_src = make_photo(tmp_path / 'boston.jpg', size=(320, 240), color=(40, 120, 220))
    lisbon_1 = make_photo(tmp_path / 'lisbon-old-1.jpg', size=(320, 240), color=(210, 40, 40))
    lisbon_2 = make_photo(tmp_path / 'lisbon-old-2.jpg', size=(320, 240), color=(40, 190, 60))
    run(repo, '--slug', 'boston-2024', '--name', 'Boston', '--country', 'United States',
        '--lat', '42.36', '--lng', '-71.06', '--start', '2024-10-04',
        '--summary', 'Keep me.', photos=[boston_src])
    run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
        '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
        '--summary', 'Original Lisbon.', photos=[lisbon_1, lisbon_2])


@pytest.mark.parametrize('replace', [False, True], ids=['new', 'replacement'])
@pytest.mark.parametrize('names', [
    ('missing.jpg', 'z.jpg'),
    ('z.jpg', 'missing.jpg', 'a.jpg'),
    ('z.jpg', 'a.jpg', 'missing.jpg'),
    ('z.jpg', 'folder'),
    ('z.jpg', 'missing.jpg', 'folder'),
    ('missing.jpg', 'folder'),
], ids=['first', 'middle', 'last', 'directory', 'multiple', 'all-invalid'])
def test_add_trip_rejects_incomplete_batch_before_exif(repo, tmp_path, monkeypatch, replace, names):
    if replace:
        _seed_two_trips(repo, tmp_path)
    first = make_photo(tmp_path / 'z.jpg', size=(160, 90))
    second = make_photo(tmp_path / 'a.jpg', size=(220, 90))
    (tmp_path / 'folder').mkdir()
    paths = [str(tmp_path / name) for name in names]
    args = ['--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
            '--lat', '1', '--lng', '2', '--start', '2025-01-01', '--summary', 'Test.']
    before = _snapshot_tree(repo)

    def unexpected_work(path):
        pytest.fail(f'Incomplete batch reached EXIF or write lock: {path}')

    with monkeypatch.context() as patch:
        patch.setattr(add_trip, 'read_exif', unexpected_work)
        patch.setattr(add_trip, '_root_write_lock', unexpected_work)
        with pytest.raises(SystemExit) as error:
            add_trip.main(['--root', str(repo), *args, *paths])

    message = str(error.value)
    for name in ('missing.jpg', 'folder'):
        if name in names:
            assert str(tmp_path / name) in message
    assert str(first) not in message and str(second) not in message
    assert _snapshot_tree(repo) == before
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'] if replace else [])

    trips = run(repo, *args, photos=[first, second])
    photos = trips[-1]['photos']
    assert len(photos) == 2
    for photo, width in zip(photos, (160, 220)):
        with Image.open(repo / 'static' / photo['src']) as out:
            assert out.width == width
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'] if replace else ['lisbon-2025'])


def test_add_trip_preserves_gallery_and_manifest_on_later_image_failure(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    boston_dir = repo / 'static' / 'images' / 'travel' / 'boston-2024'
    manifest_file = repo / 'content' / 'travel.json'

    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_boston_bytes = _snapshot_tree(boston_dir)
    old_manifest_bytes = manifest_file.read_bytes()

    new_1 = make_photo(tmp_path / 'new-1.jpg', size=(320, 240), color=(20, 50, 220))
    new_2 = make_photo(tmp_path / 'new-2.jpg', size=(320, 240), color=(230, 200, 30))

    real_process = add_trip.process_photo

    def fail_on_second(src, dest_dir, index):
        if index == 2:
            raise OSError('simulated conversion failure on photo 2')
        return real_process(src, dest_dir, index)

    monkeypatch.setattr(add_trip, 'process_photo', fail_on_second)
    with pytest.raises(OSError, match='simulated conversion failure on photo 2'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Replacement.',
            str(new_1), str(new_2),
        ])

    assert _snapshot_tree(lisbon_dir) == old_lisbon_bytes
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    assert manifest_file.read_bytes() == old_manifest_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])

    # Retry cleanly with fewer photos and confirm stale photo 02 files are removed.
    monkeypatch.setattr(add_trip, 'process_photo', real_process)
    trips = run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
                '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
                '--summary', 'Single photo retry.', photos=[new_1])
    assert [t['slug'] for t in trips] == ['boston-2024', 'lisbon-2025']
    assert sorted(p.name for p in lisbon_dir.iterdir()) == ['01-thumb.webp', '01.webp']
    assert (lisbon_dir / '01.webp').read_bytes() != old_lisbon_bytes['01.webp']
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(manifest_file))
    assert len(site.load_trips()) == 2


@pytest.mark.parametrize('bad_manifest', [
    '{not valid json',
    json.dumps({'slug': 'lisbon-2025'}),
    json.dumps(['not-a-trip-object']),
    json.dumps([{'slug': 'lisbon-2025'}]),
    json.dumps([
        {'slug': 'lisbon-2025', 'name': 'Lisbon', 'country': 'Portugal', 'lat': 38.72, 'lng': -9.14,
         'date_start': '2025-05-10', 'summary': 'A', 'photos': [{'src': 'images/travel/lisbon-2025/01.webp'}]},
        {'slug': 'lisbon-2025', 'name': 'Lisbon', 'country': 'Portugal', 'lat': 38.72, 'lng': -9.14,
         'date_start': '2025-05-10', 'summary': 'B', 'photos': [{'src': 'images/travel/lisbon-2025/01.webp'}]},
    ]),
])
def test_add_trip_preserves_gallery_on_malformed_manifest(repo, tmp_path, bad_manifest):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    boston_dir = repo / 'static' / 'images' / 'travel' / 'boston-2024'
    manifest_file = repo / 'content' / 'travel.json'

    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_boston_bytes = _snapshot_tree(boston_dir)
    manifest_file.write_text(bad_manifest, encoding='utf-8')
    bad_manifest_bytes = manifest_file.read_bytes()

    new_1 = make_photo(tmp_path / 'new-1.jpg', size=(320, 240), color=(20, 50, 220))
    with pytest.raises(ValueError):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Replacement.', str(new_1),
        ])

    assert _snapshot_tree(lisbon_dir) == old_lisbon_bytes
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    assert manifest_file.read_bytes() == bad_manifest_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])


def test_add_trip_restores_same_count_gallery_on_manifest_replace_error(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    boston_dir = repo / 'static' / 'images' / 'travel' / 'boston-2024'
    manifest_file = repo / 'content' / 'travel.json'

    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_boston_bytes = _snapshot_tree(boston_dir)
    old_manifest_bytes = manifest_file.read_bytes()

    # Same photo count (2), completely different image bytes.
    new_1 = make_photo(tmp_path / 'blue-1.jpg', size=(320, 240), color=(15, 35, 235))
    new_2 = make_photo(tmp_path / 'yellow-2.jpg', size=(320, 240), color=(240, 220, 25))

    real_replace = os.replace

    def fail_manifest_replace(src, dst):
        if Path(dst) == manifest_file:
            raise OSError('simulated atomic manifest replace failure')
        return real_replace(src, dst)

    monkeypatch.setattr(os, 'replace', fail_manifest_replace)
    with pytest.raises(OSError, match='simulated atomic manifest replace failure'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Failed replacement.',
            str(new_1), str(new_2),
        ])

    assert _snapshot_tree(lisbon_dir) == old_lisbon_bytes
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    assert manifest_file.read_bytes() == old_manifest_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])

    # Retry with fewer photos succeeds after the fault clears.
    monkeypatch.setattr(os, 'replace', real_replace)
    trips = run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
                '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
                '--summary', 'Retry after commit error.', photos=[new_1])
    assert [t['slug'] for t in trips] == ['boston-2024', 'lisbon-2025']
    assert sorted(p.name for p in lisbon_dir.iterdir()) == ['01-thumb.webp', '01.webp']
    assert (lisbon_dir / '01.webp').read_bytes() != old_lisbon_bytes['01.webp']
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])


def test_add_trip_cleans_up_new_trip_gallery_on_manifest_replace_error(repo, tmp_path, monkeypatch):
    boston_src = make_photo(tmp_path / 'boston.jpg', size=(320, 240), color=(40, 120, 220))
    run(repo, '--slug', 'boston-2024', '--name', 'Boston', '--country', 'United States',
        '--lat', '42.36', '--lng', '-71.06', '--start', '2024-10-04',
        '--summary', 'Keep me.', photos=[boston_src])
    manifest_file = repo / 'content' / 'travel.json'
    boston_dir = repo / 'static' / 'images' / 'travel' / 'boston-2024'
    old_boston_bytes = _snapshot_tree(boston_dir)
    old_manifest_bytes = manifest_file.read_bytes()

    tokyo_src = make_photo(tmp_path / 'tokyo.jpg', size=(320, 240), color=(230, 80, 140))
    real_replace = os.replace

    def fail_manifest_replace(src, dst):
        if Path(dst) == manifest_file:
            raise OSError('simulated replace error on new trip')
        return real_replace(src, dst)

    monkeypatch.setattr(os, 'replace', fail_manifest_replace)
    with pytest.raises(OSError, match='simulated replace error on new trip'):
        add_trip.main([
            '--root', str(repo), '--slug', 'tokyo-2025', '--name', 'Tokyo',
            '--country', 'Japan', '--lat', '35.68', '--lng', '139.65',
            '--start', '2025-04-01', '--summary', 'New trip.', str(tokyo_src),
        ])

    assert not (repo / 'static' / 'images' / 'travel' / 'tokyo-2025').exists()
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    assert manifest_file.read_bytes() == old_manifest_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024'])


def test_add_trip_retains_committed_files_when_post_commit_cleanup_fails(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    boston_dir = repo / 'static' / 'images' / 'travel' / 'boston-2024'
    manifest_file = repo / 'content' / 'travel.json'

    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_boston_bytes = _snapshot_tree(boston_dir)
    new_1 = make_photo(tmp_path / 'committed-blue.jpg', size=(320, 240), color=(15, 40, 235))

    events = []
    real_replace = os.replace
    real_rmtree = shutil.rmtree

    def record_replace(src, dst):
        result = real_replace(src, dst)
        if Path(dst) == manifest_file:
            events.append('commit')
        return result

    def fail_backup_cleanup(path, *args, **kwargs):
        if 'backup-' in Path(path).name:
            events.append('cleanup')
            raise OSError('simulated backup cleanup failure')
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(os, 'replace', record_replace)
    monkeypatch.setattr(shutil, 'rmtree', fail_backup_cleanup)

    with pytest.raises(OSError, match='simulated backup cleanup failure'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Committed before cleanup.',
            str(new_1),
        ])

    assert events == ['commit', 'cleanup']
    trips = json.loads(manifest_file.read_text(encoding='utf-8'))
    assert [t['slug'] for t in trips] == ['boston-2024', 'lisbon-2025']
    assert trips[1]['summary'] == 'Committed before cleanup.'
    assert len(trips[1]['photos']) == 1
    assert sorted(p.name for p in lisbon_dir.iterdir()) == ['01-thumb.webp', '01.webp']
    assert (lisbon_dir / '01.webp').read_bytes() != old_lisbon_bytes['01.webp']
    assert _snapshot_tree(boston_dir) == old_boston_bytes
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(manifest_file))
    assert len(site.load_trips()) == 2


def test_add_trip_serializes_competing_writers_across_threads(repo, tmp_path, monkeypatch):
    lisbon_src = make_photo(tmp_path / 'lisbon.jpg', size=(320, 240), color=(210, 40, 40))
    tokyo_src = make_photo(tmp_path / 'tokyo.jpg', size=(320, 240), color=(30, 180, 110))

    writer1_entered = threading.Event()
    release_writer1 = threading.Event()
    active_lock = threading.Lock()
    active_count = 0
    overlap_detected = False
    errors = []

    real_process = add_trip.process_photo

    def guarded_process(src, dest_dir, index):
        nonlocal active_count, overlap_detected
        with active_lock:
            active_count += 1
            if active_count > 1:
                overlap_detected = True
        try:
            if Path(src) == lisbon_src:
                writer1_entered.set()
                release_writer1.wait(timeout=5)
            return real_process(src, dest_dir, index)
        finally:
            with active_lock:
                active_count -= 1

    monkeypatch.setattr(add_trip, 'process_photo', guarded_process)

    def run_writer(argv):
        try:
            assert add_trip.main(argv) == 0
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run_writer, args=([
        '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
        '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
        '--start', '2025-05-10', '--summary', 'Writer 1.', str(lisbon_src),
    ],))
    t2 = threading.Thread(target=run_writer, args=([
        '--root', str(repo), '--slug', 'tokyo-2025', '--name', 'Tokyo',
        '--country', 'Japan', '--lat', '35.68', '--lng', '139.65',
        '--start', '2025-04-01', '--summary', 'Writer 2.', str(tokyo_src),
    ],))

    t1.start()
    assert writer1_entered.wait(timeout=5)
    t2.start()
    time.sleep(0.15)
    assert t2.is_alive()
    release_writer1.set()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert not errors
    assert not overlap_detected
    trips = json.loads((repo / 'content' / 'travel.json').read_text(encoding='utf-8'))
    assert [t['slug'] for t in trips] == ['lisbon-2025', 'tokyo-2025']
    _assert_no_temp_leftovers(repo, ['lisbon-2025', 'tokyo-2025'])

    # Competing writers for the same slug must also leave manifest and gallery consistent.
    monkeypatch.setattr(add_trip, 'process_photo', real_process)
    same_1 = make_photo(tmp_path / 'same-1.jpg', size=(320, 240), color=(20, 20, 220))
    same_2 = make_photo(tmp_path / 'same-2.jpg', size=(320, 240), color=(220, 180, 20))
    same_errors = []

    def run_same(argv):
        try:
            assert add_trip.main(argv) == 0
        except BaseException as exc:
            same_errors.append(exc)

    s1 = threading.Thread(target=run_same, args=([
        '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
        '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
        '--start', '2025-05-10', '--summary', 'Two photos.', str(same_1), str(same_2),
    ],))
    s2 = threading.Thread(target=run_same, args=([
        '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
        '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
        '--start', '2025-05-10', '--summary', 'One photo.', str(same_1),
    ],))
    s1.start()
    s2.start()
    s1.join(timeout=10)
    s2.join(timeout=10)

    assert not same_errors
    trips = json.loads((repo / 'content' / 'travel.json').read_text(encoding='utf-8'))
    lisbon = next(t for t in trips if t['slug'] == 'lisbon-2025')
    lisbon_files = sorted(p.name for p in (repo / 'static' / 'images' / 'travel' / 'lisbon-2025').iterdir())
    expected_files = sorted(
        name
        for photo in lisbon['photos']
        for name in (Path(photo['src']).name, Path(photo['thumb']).name)
    )
    assert lisbon_files == expected_files
    _assert_no_temp_leftovers(repo, ['lisbon-2025', 'tokyo-2025'])
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(repo / 'content' / 'travel.json'))
    assert len(site.load_trips()) == 2


def test_add_trip_serializes_competing_writers_across_processes(repo, tmp_path, monkeypatch):
    lisbon_src = make_photo(tmp_path / 'proc-lisbon.jpg', size=(320, 240), color=(200, 50, 50))
    tokyo_src = make_photo(tmp_path / 'proc-tokyo.jpg', size=(320, 240), color=(50, 170, 90))
    ready_flag = tmp_path / 'writer1.ready'
    go_flag = tmp_path / 'writer1.go'

    worker1_code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(PROJECT_ROOT / 'scripts')!r})\n"
        "import add_trip\n"
        "real_process = add_trip.process_photo\n"
        "def paused_process(src, dest_dir, index):\n"
        f"    Path({str(ready_flag)!r}).write_text('ready', encoding='utf-8')\n"
        "    deadline = time.monotonic() + 10\n"
        f"    while not Path({str(go_flag)!r}).exists() and time.monotonic() < deadline:\n"
        "        time.sleep(0.02)\n"
        "    return real_process(src, dest_dir, index)\n"
        "add_trip.process_photo = paused_process\n"
        "sys.exit(add_trip.main([\n"
        f"    '--root', {str(repo)!r}, '--slug', 'lisbon-2025', '--name', 'Lisbon',\n"
        "    '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',\n"
        f"    '--start', '2025-05-10', '--summary', 'Process 1.', {str(lisbon_src)!r},\n"
        "]))\n"
    )

    proc1 = subprocess.Popen([sys.executable, '-c', worker1_code],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    proc2 = None
    try:
        deadline = time.monotonic() + 10
        while not ready_flag.exists() and time.monotonic() < deadline:
            assert proc1.poll() is None, proc1.communicate()[1]
            time.sleep(0.02)
        assert ready_flag.exists(), 'process 1 did not reach process_photo'

        proc2 = subprocess.Popen(
            [
                sys.executable, str(PROJECT_ROOT / 'scripts' / 'add_trip.py'),
                '--root', str(repo), '--slug', 'tokyo-2025', '--name', 'Tokyo',
                '--country', 'Japan', '--lat', '35.68', '--lng', '139.65',
                '--start', '2025-04-01', '--summary', 'Process 2.', str(tokyo_src),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(0.25)
        assert proc2.poll() is None, 'second process overlapped instead of waiting for lock'

        go_flag.write_text('go', encoding='utf-8')
        out1, err1 = proc1.communicate(timeout=15)
        out2, err2 = proc2.communicate(timeout=15)
        assert proc1.returncode == 0, f'{out1}\n{err1}'
        assert proc2.returncode == 0, f'{out2}\n{err2}'
    finally:
        go_flag.write_text('go', encoding='utf-8')
        for proc in (proc1, proc2):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    trips = json.loads((repo / 'content' / 'travel.json').read_text(encoding='utf-8'))
    assert [t['slug'] for t in trips] == ['lisbon-2025', 'tokyo-2025']
    _assert_no_temp_leftovers(repo, ['lisbon-2025', 'tokyo-2025'])
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(repo / 'content' / 'travel.json'))
    assert len(site.load_trips()) == 2


def test_add_trip_serializes_same_slug_competing_writers_across_processes(repo, tmp_path, monkeypatch):
    p1 = make_photo(tmp_path / 'same-proc-1.jpg', size=(320, 240), color=(210, 40, 40))
    p2 = make_photo(tmp_path / 'same-proc-2.jpg', size=(320, 240), color=(40, 200, 70))
    p3 = make_photo(tmp_path / 'same-proc-3.jpg', size=(320, 240), color=(30, 60, 230))
    ready_flag = tmp_path / 'same-writer1.ready'
    go_flag = tmp_path / 'same-writer1.go'

    worker1_code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(PROJECT_ROOT / 'scripts')!r})\n"
        "import add_trip\n"
        "real_process = add_trip.process_photo\n"
        "def paused_process(src, dest_dir, index):\n"
        "    if index == 1:\n"
        f"        Path({str(ready_flag)!r}).write_text('ready', encoding='utf-8')\n"
        "        deadline = time.monotonic() + 10\n"
        f"        while not Path({str(go_flag)!r}).exists() and time.monotonic() < deadline:\n"
        "            time.sleep(0.02)\n"
        "    return real_process(src, dest_dir, index)\n"
        "add_trip.process_photo = paused_process\n"
        "sys.exit(add_trip.main([\n"
        f"    '--root', {str(repo)!r}, '--slug', 'lisbon-2025', '--name', 'Lisbon',\n"
        "    '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',\n"
        f"    '--start', '2025-05-10', '--summary', 'Two photos.', {str(p1)!r}, {str(p2)!r},\n"
        "]))\n"
    )

    proc1 = subprocess.Popen([sys.executable, '-c', worker1_code],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    proc2 = None
    try:
        deadline = time.monotonic() + 10
        while not ready_flag.exists() and time.monotonic() < deadline:
            assert proc1.poll() is None, proc1.communicate()[1]
            time.sleep(0.02)
        assert ready_flag.exists(), 'process 1 did not reach process_photo'

        proc2 = subprocess.Popen(
            [
                sys.executable, str(PROJECT_ROOT / 'scripts' / 'add_trip.py'),
                '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
                '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
                '--start', '2025-05-10', '--summary', 'One photo.', str(p3),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(0.25)
        assert proc2.poll() is None, 'second same-slug process overlapped instead of waiting for lock'

        go_flag.write_text('go', encoding='utf-8')
        out1, err1 = proc1.communicate(timeout=15)
        out2, err2 = proc2.communicate(timeout=15)
        assert proc1.returncode == 0, f'{out1}\n{err1}'
        assert proc2.returncode == 0, f'{out2}\n{err2}'
    finally:
        go_flag.write_text('go', encoding='utf-8')
        for proc in (proc1, proc2):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    trips = json.loads((repo / 'content' / 'travel.json').read_text(encoding='utf-8'))
    assert [t['slug'] for t in trips] == ['lisbon-2025']
    assert trips[0]['summary'] == 'One photo.'
    assert len(trips[0]['photos']) == 1
    lisbon_files = sorted(p.name for p in (repo / 'static' / 'images' / 'travel' / 'lisbon-2025').iterdir())
    assert lisbon_files == ['01-thumb.webp', '01.webp']
    _assert_no_temp_leftovers(repo, ['lisbon-2025'])
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(repo / 'content' / 'travel.json'))
    assert len(site.load_trips()) == 1


def test_add_trip_refuses_writes_when_process_locking_unavailable(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    manifest_file = repo / 'content' / 'travel.json'
    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_manifest_bytes = manifest_file.read_bytes()

    new_1 = make_photo(tmp_path / 'no-lock.jpg', size=(320, 240), color=(20, 60, 220))
    monkeypatch.setattr(add_trip, 'fcntl', None)
    with pytest.raises(RuntimeError, match='locking'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Blocked.', str(new_1),
        ])

    assert _snapshot_tree(lisbon_dir) == old_lisbon_bytes
    assert manifest_file.read_bytes() == old_manifest_bytes
    _assert_no_temp_leftovers(repo, ['boston-2024', 'lisbon-2025'])


def test_add_trip_restores_gallery_even_when_temp_manifest_cleanup_fails(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    manifest_file = repo / 'content' / 'travel.json'
    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    old_manifest_bytes = manifest_file.read_bytes()

    new_1 = make_photo(tmp_path / 'unlink-fail-1.jpg', size=(320, 240), color=(15, 35, 235))
    new_2 = make_photo(tmp_path / 'unlink-fail-2.jpg', size=(320, 240), color=(240, 220, 25))

    real_replace = os.replace

    def fail_manifest_replace(src, dst):
        if Path(dst) == manifest_file:
            raise OSError('simulated replace error')
        return real_replace(src, dst)

    def fail_temp_unlink(path):
        raise OSError('simulated temp manifest unlink error')

    monkeypatch.setattr(os, 'replace', fail_manifest_replace)
    monkeypatch.setattr(add_trip, '_unlink_if_exists', fail_temp_unlink)

    with pytest.raises(OSError, match='simulated replace error'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Failed replace.', str(new_1), str(new_2),
        ])

    assert _snapshot_tree(lisbon_dir) == old_lisbon_bytes
    assert manifest_file.read_bytes() == old_manifest_bytes


def test_add_trip_retains_committed_gallery_on_interrupt_after_manifest_replace(repo, tmp_path, monkeypatch):
    _seed_two_trips(repo, tmp_path)
    lisbon_dir = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    manifest_file = repo / 'content' / 'travel.json'
    old_lisbon_bytes = _snapshot_tree(lisbon_dir)
    new_1 = make_photo(tmp_path / 'interrupt-blue.jpg', size=(320, 240), color=(15, 45, 235))

    real_replace = os.replace

    def interrupt_right_after_replace(src, dst):
        real_replace(src, dst)
        if Path(dst) == manifest_file:
            raise KeyboardInterrupt('simulated interrupt right after os.replace')

    monkeypatch.setattr(os, 'replace', interrupt_right_after_replace)
    with pytest.raises(KeyboardInterrupt, match='simulated interrupt right after os.replace'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Interrupted post-commit.', str(new_1),
        ])

    trips = json.loads(manifest_file.read_text(encoding='utf-8'))
    assert trips[1]['summary'] == 'Interrupted post-commit.'
    assert sorted(p.name for p in lisbon_dir.iterdir()) == ['01-thumb.webp', '01.webp']
    assert (lisbon_dir / '01.webp').read_bytes() != old_lisbon_bytes['01.webp']


def test_add_trip_handles_slug_named_static(repo, tmp_path, monkeypatch):
    src = make_photo(tmp_path / 'static-slug.jpg', size=(320, 240), color=(90, 140, 200))
    trips = run(repo, '--slug', 'static', '--name', 'Static', '--country', 'Testland',
                '--lat', '10', '--lng', '20', '--start', '2025-05-10',
                '--summary', 'Slug named static.', photos=[src])
    assert trips[0]['photos'][0]['src'] == 'images/travel/static/01.webp'
    assert trips[0]['photos'][0]['thumb'] == 'images/travel/static/01-thumb.webp'
    monkeypatch.setattr(site, 'TRAVEL_FILE', str(repo / 'content' / 'travel.json'))
    (trip,) = site.load_trips()
    assert trip['slug'] == 'static'


def test_add_trip_preserves_nested_symlinks_without_dereferencing(repo, tmp_path):
    old_src = make_photo(tmp_path / 'old.jpg', size=(320, 240), color=(180, 40, 40))
    run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
        '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
        '--summary', 'Original.', photos=[old_src])

    outside = tmp_path / 'outside-secret.txt'
    outside.write_text('do not copy contents', encoding='utf-8')
    nested = repo / 'static' / 'images' / 'travel' / 'lisbon-2025' / 'notes'
    nested.mkdir()
    link = nested / 'ref.txt'
    link.symlink_to(outside)

    new_src = make_photo(tmp_path / 'new.jpg', size=(320, 240), color=(40, 80, 220))
    run(repo, '--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
        '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
        '--summary', 'Replaced.', photos=[new_src])

    preserved = repo / 'static' / 'images' / 'travel' / 'lisbon-2025' / 'notes' / 'ref.txt'
    assert preserved.is_symlink()
    assert os.readlink(preserved) == str(outside)


def test_add_trip_rejects_symlinked_gallery_directory(repo, tmp_path):
    target_dir = tmp_path / 'external-gallery'
    target_dir.mkdir()
    sentinel = target_dir / 'keep.txt'
    sentinel.write_text('untouched', encoding='utf-8')
    gallery_link = repo / 'static' / 'images' / 'travel' / 'lisbon-2025'
    gallery_link.symlink_to(target_dir)

    src = make_photo(tmp_path / 'symlink-gallery.jpg', size=(320, 240), color=(60, 120, 210))
    with pytest.raises(ValueError, match='symlinked gallery'):
        add_trip.main([
            '--root', str(repo), '--slug', 'lisbon-2025', '--name', 'Lisbon',
            '--country', 'Portugal', '--lat', '38.72', '--lng', '-9.14',
            '--start', '2025-05-10', '--summary', 'Blocked.', str(src),
        ])

    assert gallery_link.is_symlink()
    assert sentinel.read_text(encoding='utf-8') == 'untouched'
    _assert_no_temp_leftovers(repo, ['lisbon-2025'])


# ------------------------------------------- re-import keeps photo text

TEXT_TRIP = ['--slug', 'lisbon-2025', '--name', 'Lisbon', '--country', 'Portugal',
             '--lat', '38.72', '--lng', '-9.14', '--start', '2025-05-10',
             '--summary', 'A week in Lisbon.']


def _text_photos(tmp_path):
    colors = {'A': (210, 40, 40), 'B': (40, 190, 60), 'C': (40, 60, 220), 'D': (230, 200, 30)}
    return {key: make_photo(tmp_path / f'{key}.jpg', size=(160, 120), color=color)
            for key, color in colors.items()}


def _describe(repo, slug, texts):
    """Give the trip's photos, in gallery order, the alt/caption pairs in texts."""
    travel_file = repo / 'content' / 'travel.json'
    trips = json.loads(travel_file.read_text(encoding='utf-8'))
    trip = next(t for t in trips if t['slug'] == slug)
    for photo, (alt, caption) in zip(trip['photos'], texts):
        photo['alt'], photo['caption'] = alt, caption
    travel_file.write_text(json.dumps(trips, indent=2) + '\n', encoding='utf-8')


def _texts(trips, slug='lisbon-2025'):
    trip = next(t for t in trips if t['slug'] == slug)
    return [(p['alt'], p['caption']) for p in trip['photos']]


TEXT = {key: (f'{key} alt', f'{key} caption') for key in 'ABC'}
BLANK = ('', '')


@pytest.mark.parametrize('order', ['ABC', 'CAB', 'AC', 'ADC'])
def test_reimport_keeps_each_photos_own_text(repo, tmp_path, capsys, order):
    photos = _text_photos(tmp_path)
    run(repo, *TEXT_TRIP, photos=[photos[k] for k in 'ABC'])
    _describe(repo, 'lisbon-2025', [TEXT[k] for k in 'ABC'])
    capsys.readouterr()

    trips = run(repo, *TEXT_TRIP, photos=[photos[k] for k in order])

    assert _texts(trips) == [TEXT.get(k, BLANK) for k in order]
    dropped = 3 - len(set(order) & set('ABC'))
    assert f'{dropped} described photo(s) were not carried over' in capsys.readouterr().out


def test_reimport_leaves_identical_photos_blank_and_reports_them(repo, tmp_path, capsys):
    photos = _text_photos(tmp_path)
    twin = make_photo(tmp_path / 'A-again.jpg', size=(160, 120), color=(210, 40, 40))
    run(repo, *TEXT_TRIP, photos=[photos['A'], twin, photos['B']])
    _describe(repo, 'lisbon-2025', [TEXT['A'], ('twin alt', 'twin caption'), TEXT['B']])
    capsys.readouterr()

    trips = run(repo, *TEXT_TRIP, photos=[photos['A'], twin, photos['B']])

    assert _texts(trips) == [BLANK, BLANK, TEXT['B']]
    out = capsys.readouterr().out
    assert 'Kept the alt text and caption of 1 photo(s)' in out
    assert '2 described photo(s) were not carried over' in out


def test_reimport_over_a_sample_drops_its_text_and_leaves_other_trips(repo, tmp_path, capsys):
    photos = _text_photos(tmp_path)
    other = make_photo(tmp_path / 'boston.jpg', size=(160, 120), color=(90, 90, 90))
    run(repo, '--slug', 'boston-2024', '--name', 'Boston', '--country', 'United States',
        '--lat', '42.36', '--lng', '-71.06', '--start', '2024-10-04',
        '--summary', 'Keep me.', photos=[other])
    _describe(repo, 'boston-2024', [('Boston alt', 'Boston caption')])
    run(repo, *TEXT_TRIP, photos=[photos['A'], photos['B']])
    _describe(repo, 'lisbon-2025', [TEXT['A'], TEXT['B']])
    travel_file = repo / 'content' / 'travel.json'
    trips = json.loads(travel_file.read_text(encoding='utf-8'))
    trips[1]['sample'] = True
    travel_file.write_text(json.dumps(trips), encoding='utf-8')
    boston_before = trips[0]
    capsys.readouterr()

    trips = run(repo, *TEXT_TRIP, photos=[photos['A'], photos['B']])

    assert _texts(trips) == [BLANK, BLANK]
    assert 'sample' not in trips[1]
    assert trips[0] == boston_before
    assert 'not carried over' not in capsys.readouterr().out


def test_interrupted_reimport_keeps_the_old_gallery_and_its_text(repo, tmp_path, monkeypatch):
    photos = _text_photos(tmp_path)
    run(repo, *TEXT_TRIP, photos=[photos[k] for k in 'ABC'])
    _describe(repo, 'lisbon-2025', [TEXT[k] for k in 'ABC'])
    before = _snapshot_tree(repo)

    def fail_replace(*_args):
        raise OSError('disk went away')

    monkeypatch.setattr(add_trip.os, 'replace', fail_replace)
    with pytest.raises(OSError, match='disk went away'):
        add_trip.main(['--root', str(repo), *TEXT_TRIP,
                       *[str(photos[k]) for k in 'CAB']])

    assert _snapshot_tree(repo) == before
    _assert_no_temp_leftovers(repo, ['lisbon-2025'])


def test_reimport_carries_no_text_when_an_old_photo_cannot_be_read(repo, tmp_path, monkeypatch, capsys):
    photos = _text_photos(tmp_path)
    twin = make_photo(tmp_path / 'A-again.jpg', size=(160, 120), color=(210, 40, 40))
    run(repo, *TEXT_TRIP, photos=[photos['A'], twin, photos['B']])
    _describe(repo, 'lisbon-2025', [TEXT['A'], ('twin alt', 'twin caption'), TEXT['B']])
    twin_file = repo / 'static' / 'images' / 'travel' / 'lisbon-2025' / '02.webp'
    real_read = Path.read_bytes

    def unreadable_twin(path):
        if path == twin_file:
            raise PermissionError(path)
        return real_read(path)

    monkeypatch.setattr(Path, 'read_bytes', unreadable_twin)
    capsys.readouterr()

    trips = run(repo, *TEXT_TRIP, photos=[photos['A'], photos['B']])

    # With the twin unreadable, A only looks unique; it must not take either text.
    assert _texts(trips) == [BLANK, BLANK]
    assert '3 described photo(s) were not carried over' in capsys.readouterr().out
