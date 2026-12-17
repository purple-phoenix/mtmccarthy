#!/usr/bin/env python3
"""Add or update a trip on the /travel page from a folder of exported photos.

Usage (from the repo root, with the dev requirements installed):

    python scripts/add_trip.py --slug lisbon-2025 --name "Lisbon" --country "Portugal" \
        --lat 38.72 --lng -9.14 --start 2025-05-10 --end 2025-05-17 \
        --summary "A week of pastel de nata and tiled streets." \
        [--album-url https://photos.app.goo.gl/...] ~/Downloads/lisbon/*.jpg

Getting photos out of Google Photos: open photos.google.com, select the photos
for the trip (shift-click for a range), click the three-dot menu -> Download.
Unzip the download if needed and point this script at the files.
If any path is missing or is not a regular file, the script lists all such
paths and stops before reading EXIF or changing the gallery or travel.json.

What it does, per photo (in command-line order):
  * applies the EXIF orientation, then resizes to at most 1600px on the long
    edge and saves a WebP (quality 82) plus a 400px-wide thumbnail;
  * strips ALL metadata (EXIF GPS, camera make/model, timestamps, XMP, ICC),
    so nothing about where or how a photo was taken ships publicly;
  * writes them into a temporary staging folder next to
    static/images/travel/<slug>/ as NN.webp and NN-thumb.webp after reading
    and validating content/travel.json, swaps the gallery in place, and
    atomically replaces content/travel.json (the commit point) while holding
    an exclusive advisory lock on the target --root;
  * restores the prior gallery and manifest if photo conversion, manifest
    validation, or manifest replacement fails before the commit point, retains
    the committed files if post-commit backup cleanup fails, and removes stale
    .webp files on successful replacement (including shipped "sample"
    placeholders);
  * appends the trip to content/travel.json, or replaces the entry with the
    same slug in place (sample entries lose their "sample" flag when replaced).

Crash recovery limits: handled errors before atomic manifest replacement restore
the prior gallery and manifest and remove temporary staging/manifest files on a
best-effort basis (so a temp-file cleanup failure cannot block gallery
recovery). Post-commit cleanup failures leave the committed trip intact (at
most leaving a hidden .<slug>.backup-* folder to delete manually). Because
POSIX cannot combine a directory rename and a separate file replacement into
one kernel transaction, an abrupt process kill (SIGKILL) or power loss between
the gallery directory swap and os.replace on content/travel.json cannot run
rollback; recover by restoring static/images/travel/.<slug>.backup-* or
re-running this script. The root lock serializes competing add_trip runs but
does not coordinate with manual edits to content/travel.json.

--lat/--lng default to the first photo's EXIF GPS; --start defaults to the
earliest EXIF capture date and --end to the latest (omitted when equal).
Captions and alt text default to blank; edit content/travel.json afterwards
to add them. When re-running for a saved trip that is not a sample, a photo
keeps its alt text and caption if its full-size picture comes out byte for
byte identical and occurs exactly once in both the old and new galleries;
the script prints how many described photos did not keep theirs (removed,
changed, or duplicated photos, or a Pillow upgrade that changes the output).
The trip's own summary, album link and end date are not kept: they are set
from this run, so an omitted --album-url clears the link and an omitted --end
falls back to the latest EXIF capture date (no end date if that is missing or
the same day as the start).
Run the test suite (pytest -m "not e2e") to confirm every referenced file exists.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - friendlier than a traceback
    sys.exit('Pillow is required: pip install -r requirements-dev.txt')

REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_LONG_EDGE = 1600
THUMB_WIDTH = 400
WEBP_QUALITY = 82
SLUG_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
ISO_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
REQUIRED_MANIFEST_FIELDS = (
    'slug', 'name', 'country', 'lat', 'lng', 'date_start', 'summary', 'photos',
)

_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[Path, threading.Lock] = {}
_HELD_LOCKS = threading.local()

EXIF_IFD = 0x8769
GPS_IFD = 0x8825
GPS_LAT_REF, GPS_LAT, GPS_LNG_REF, GPS_LNG = 1, 2, 3, 4
DATETIME_ORIGINAL, DATETIME = 36867, 306


def _dms_to_decimal(dms, ref) -> float:
    degrees, minutes, seconds = (float(v) for v in dms)
    value = degrees + minutes / 60 + seconds / 3600
    return -value if ref in ('S', 'W') else value


def read_exif(path: Path) -> dict:
    """Return {'lat', 'lng', 'taken'} where available (values may be None)."""
    info = {'lat': None, 'lng': None, 'taken': None}
    with Image.open(path) as img:
        exif = img.getexif()
        gps = exif.get_ifd(GPS_IFD)
        if all(k in gps for k in (GPS_LAT_REF, GPS_LAT, GPS_LNG_REF, GPS_LNG)):
            try:
                info['lat'] = round(_dms_to_decimal(gps[GPS_LAT], gps[GPS_LAT_REF]), 5)
                info['lng'] = round(_dms_to_decimal(gps[GPS_LNG], gps[GPS_LNG_REF]), 5)
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        raw = exif.get_ifd(EXIF_IFD).get(DATETIME_ORIGINAL) or exif.get(DATETIME)
        if isinstance(raw, str):
            try:
                info['taken'] = datetime.strptime(raw[:19], '%Y:%m:%d %H:%M:%S')
            except ValueError:
                pass
    return info


def _clean_copy(img: Image.Image) -> Image.Image:
    """Orientation applied, RGB, and no metadata at all."""
    img = ImageOps.exif_transpose(img)
    img = img.convert('RGB')
    img.info = {}
    return img


def _save_webp(img: Image.Image, dest: Path) -> None:
    # exif/icc/xmp are only written when passed explicitly; img.info is empty.
    with dest.open('wb') as handle:
        img.save(handle, 'WEBP', quality=WEBP_QUALITY, method=6)
        handle.flush()
        os.fsync(handle.fileno())


def _static_rel(dest_dir: Path, static_root: Path | None = None) -> Path:
    """Return the path of dest_dir relative to static/."""
    if static_root is not None:
        return dest_dir.relative_to(static_root)
    parent_parts = dest_dir.parent.parts
    static_idx = len(parent_parts) - 1 - parent_parts[::-1].index('static')
    return Path(*dest_dir.parts[static_idx + 1:])


def process_photo(src: Path, dest_dir: Path, index: int) -> dict:
    """Write NN.webp and NN-thumb.webp for one source photo; return its JSON entry."""
    with Image.open(src) as original:
        img = _clean_copy(original)
    full = img.copy()
    full.thumbnail((MAX_LONG_EDGE, MAX_LONG_EDGE), Image.Resampling.LANCZOS)
    thumb = img.copy()
    thumb_height = max(1, round(img.height * THUMB_WIDTH / img.width))
    thumb.thumbnail((THUMB_WIDTH, thumb_height), Image.Resampling.LANCZOS)

    stem = f'{index:02d}'
    full_path = dest_dir / f'{stem}.webp'
    thumb_path = dest_dir / f'{stem}-thumb.webp'
    _save_webp(full, full_path)
    _save_webp(thumb, thumb_path)
    # Paths in travel.json are relative to static/ (like url_for('static', ...)).
    rel = _static_rel(dest_dir)
    return {
        'src': (rel / full_path.name).as_posix(),
        'thumb': (rel / thumb_path.name).as_posix(),
        'alt': '',
        'caption': '',
    }


def _validate_trip_entry(trip, index: int) -> None:
    """Raise ValueError if a travel.json entry is structurally invalid."""
    where = f'travel.json trip #{index}'
    if not isinstance(trip, dict):
        raise ValueError(f'{where} must be an object')
    missing = [key for key in REQUIRED_MANIFEST_FIELDS if key not in trip]
    if missing:
        raise ValueError(f"{where} is missing {', '.join(missing)}")
    slug = trip['slug']
    where = f"travel.json trip '{slug}'"
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise ValueError(f'{where} has an invalid slug')
    for key in ('name', 'country', 'summary'):
        if not isinstance(trip[key], str) or not trip[key].strip():
            raise ValueError(f'{where} needs a non-empty {key}')
    for key, limit in (('lat', 90), ('lng', 180)):
        value = trip[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or abs(value) > limit):
            raise ValueError(f'{where} has an out-of-range {key}: {value!r}')
    for key in ('date_start', 'date_end'):
        value = trip.get(key)
        if key == 'date_end' and value is None:
            continue
        if not isinstance(value, str) or not ISO_DATE_RE.match(value):
            raise ValueError(f'{where} {key} must be an ISO date (YYYY-MM-DD), got {value!r}')
        datetime.strptime(value, '%Y-%m-%d')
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


def _validate_manifest(data) -> list:
    if not isinstance(data, list):
        raise ValueError('travel.json must be a list of trips')
    seen = set()
    for index, entry in enumerate(data, start=1):
        _validate_trip_entry(entry, index)
        slug = entry['slug']
        if slug in seen:
            raise ValueError(f"travel.json has duplicate slug '{slug}'")
        seen.add(slug)
    return data


def _read_manifest(travel_file: Path) -> list:
    if not travel_file.exists():
        return []
    return _validate_manifest(json.loads(travel_file.read_text(encoding='utf-8')))


def _get_thread_lock(root: Path) -> threading.Lock:
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(root)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[root] = lock
        return lock


@contextmanager
def _root_write_lock(root: Path):
    """Serialize read-through-commit updates on the same --root without leaving lock files."""
    if fcntl is None:
        raise RuntimeError('cross-process locking requires fcntl; refusing write without lock')
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    held = getattr(_HELD_LOCKS, 'roots', None)
    if held is None:
        held = _HELD_LOCKS.roots = set()
    if root in held:
        # import_takeout --apply holds the lock across a whole batch and calls
        # main() inside it; flock on a second descriptor would deadlock.
        yield
        return
    with _get_thread_lock(root):
        # Locking the root directory descriptor avoids leaving untracked lock files in the repo.
        flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0)
        fd = os.open(str(root), flags)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            held.add(root)
            try:
                yield
            finally:
                held.discard(root)
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _unused_sibling_path(parent: Path, prefix: str) -> Path:
    for _ in range(100):
        candidate = parent / f'{prefix}{secrets.token_hex(6)}'
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise RuntimeError(f'could not allocate unique backup path under {parent}')


def _unlink_if_exists(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _copy_non_webp_entries(src_dir: Path, stage_dir: Path) -> None:
    """Keep any non-.webp files from an existing gallery folder when replacing its photos."""
    for item in src_dir.iterdir():
        if item.suffix.lower() == '.webp' and not item.is_dir():
            continue
        target = stage_dir / item.name
        if item.is_dir() and not item.is_symlink():
            shutil.copytree(item, target, symlinks=True)
        else:
            shutil.copy2(item, target, follow_symlinks=False)


def _write_manifest_temp(travel_file: Path, payload: str) -> Path:
    travel_file.parent.mkdir(parents=True, exist_ok=True)
    mode = (
        stat.S_IMODE(travel_file.stat().st_mode)
        if travel_file.exists()
        else stat.S_IMODE(travel_file.parent.stat().st_mode) & 0o666
    )
    fd, tmp_name = tempfile.mkstemp(prefix='.travel.json.tmp-', dir=travel_file.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
    except BaseException:
        _unlink_if_exists(tmp_path)
        raise
    return tmp_path


PHOTO_TEXT_FIELDS = ('alt', 'caption')


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def carry_photo_text(previous: dict | None, entries: list, stage_dir: Path,
                     static_root: Path) -> tuple[int, int]:
    """Copy alt/caption from the trip being replaced onto identical new photos.

    A photo's text moves only when its full-size file occurs exactly once in
    the old gallery and exactly once in the new one, so duplicates never get
    another photo's text. Samples pass nothing on, and so does a gallery with
    an old picture that cannot be read, since that picture could be a twin of
    one that looks unique. Must run before the gallery
    swap, while the old files are still in place. Returns (photos given text,
    old photos whose text was not carried over).
    """
    if not previous or previous.get('sample'):
        return 0, 0
    old_by_digest: dict[str, list] = {}
    described = []
    unreadable = False
    for photo in previous.get('photos', []):
        if any(photo.get(key) for key in PHOTO_TEXT_FIELDS):
            described.append(photo)
        try:
            digest = _file_digest(static_root / photo['src'])
        except OSError:
            unreadable = True
            continue
        old_by_digest.setdefault(digest, []).append(photo)
    if unreadable:
        return 0, len(described)
    new_by_digest: dict[str, list] = {}
    for entry in entries:
        digest = _file_digest(stage_dir / Path(entry['src']).name)
        new_by_digest.setdefault(digest, []).append(entry)

    carried = set()
    for digest, new_photos in new_by_digest.items():
        old_photos = old_by_digest.get(digest, [])
        if len(new_photos) != 1 or len(old_photos) != 1:
            continue
        old = old_photos[0]
        if not any(old.get(key) for key in PHOTO_TEXT_FIELDS):
            continue
        for key in PHOTO_TEXT_FIELDS:
            new_photos[0][key] = old.get(key) or ''
        carried.add(id(old))
    return len(carried), sum(1 for photo in described if id(photo) not in carried)


def merge_trip(trips: list, trip: dict) -> list:
    """Replace the entry with the same slug (dropping its sample flag) or append."""
    merged = []
    replaced = False
    for existing in trips:
        if existing.get('slug') == trip['slug']:
            merged.append(trip)
            replaced = True
        else:
            merged.append(existing)
    if not replaced:
        merged.append(trip)
    return merged


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split('\n\n', 1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split('\n\n', 1)[1])
    parser.add_argument('--slug', required=True, help='URL-safe id, e.g. lisbon-2025')
    parser.add_argument('--name', required=True, help='Place name shown on the card')
    parser.add_argument('--country', required=True)
    parser.add_argument('--lat', type=float, help='Defaults to the first photo\'s EXIF GPS')
    parser.add_argument('--lng', type=float, help='Defaults to the first photo\'s EXIF GPS')
    parser.add_argument('--start', help='ISO date; defaults to the earliest EXIF capture date')
    parser.add_argument('--end', help='ISO date; defaults to the latest EXIF capture date')
    parser.add_argument('--summary', required=True, help='One or two sentences')
    parser.add_argument('--album-url', help='Optional Google Photos shared-album link')
    parser.add_argument('--root', type=Path, default=REPO_ROOT,
                        help='Repo root containing static/ and content/ (default: this repo)')
    parser.add_argument('photos', nargs='+', type=Path, help='Original photo files')
    return parser


def _iso(value: str, flag: str) -> str:
    try:
        return datetime.strptime(value, '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        raise SystemExit(f'{flag} must be an ISO date (YYYY-MM-DD), got {value!r}')


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not SLUG_RE.match(args.slug):
        raise SystemExit('--slug must be lowercase letters, digits and hyphens')
    if (args.lat is None) != (args.lng is None):
        raise SystemExit('pass both --lat and --lng, or neither')
    photos = args.photos
    invalid = [str(path) for path in photos if not path.is_file()]
    if invalid:
        raise SystemExit('Missing or non-file photo paths:\n  ' + '\n  '.join(invalid))

    exif_infos = [read_exif(p) for p in photos]
    lat, lng = args.lat, args.lng
    if lat is None:
        first = exif_infos[0]
        if first['lat'] is None:
            raise SystemExit('no EXIF GPS in the first photo; pass --lat and --lng')
        lat, lng = first['lat'], first['lng']
    dates = sorted(info['taken'] for info in exif_infos if info['taken'])
    start = _iso(args.start, '--start') if args.start else (dates[0].strftime('%Y-%m-%d') if dates else None)
    if start is None:
        raise SystemExit('no EXIF dates in the photos; pass --start')
    end = _iso(args.end, '--end') if args.end else (dates[-1].strftime('%Y-%m-%d') if dates else None)
    if end == start:
        end = None
    if end and end < start:
        raise SystemExit('--end is before --start')

    root = args.root.resolve()
    travel_images_dir = root / 'static' / 'images' / 'travel'
    dest_dir = travel_images_dir / args.slug
    travel_file = root / 'content' / 'travel.json'

    with _root_write_lock(root):
        existing = _read_manifest(travel_file)
        if dest_dir.is_symlink():
            raise ValueError(f'refusing to replace symlinked gallery directory: {dest_dir}')
        if dest_dir.exists() and not dest_dir.is_dir():
            raise ValueError(f'gallery path is not a directory: {dest_dir}')
        travel_images_dir.mkdir(parents=True, exist_ok=True)
        dest_mode = (
            stat.S_IMODE(dest_dir.stat().st_mode)
            if dest_dir.exists()
            else stat.S_IMODE(travel_images_dir.stat().st_mode)
        )
        stage_dir = Path(tempfile.mkdtemp(prefix=f'.{args.slug}.staging-', dir=travel_images_dir))
        manifest_tmp: Path | None = None
        backup_dir: Path | None = None
        swap_started = False
        replace_started = False
        committed = False

        try:
            os.chmod(stage_dir, dest_mode)
            if dest_dir.exists():
                _copy_non_webp_entries(dest_dir, stage_dir)
            entries = [process_photo(path, stage_dir, index) for index, path in enumerate(photos, start=1)]
            rel_dest = _static_rel(dest_dir, static_root=root / 'static')
            for entry in entries:
                entry['src'] = (rel_dest / Path(entry['src']).name).as_posix()
                entry['thumb'] = (rel_dest / Path(entry['thumb']).name).as_posix()
            previous = next((t for t in existing if t['slug'] == args.slug), None)
            kept_text, lost_text = carry_photo_text(previous, entries, stage_dir, root / 'static')

            trip = {
                'slug': args.slug,
                'name': args.name,
                'country': args.country,
                'lat': lat,
                'lng': lng,
                'date_start': start,
            }
            if end:
                trip['date_end'] = end
            trip['summary'] = args.summary
            if args.album_url:
                trip['album_url'] = args.album_url
            trip['photos'] = entries

            merged = _validate_manifest(merge_trip(existing, trip))
            manifest_text = json.dumps(merged, indent=2, ensure_ascii=False) + '\n'
            manifest_tmp = _write_manifest_temp(travel_file, manifest_text)

            swap_started = True
            if dest_dir.exists():
                backup_dir = _unused_sibling_path(travel_images_dir, f'.{args.slug}.backup-')
                dest_dir.rename(backup_dir)
            stage_dir.rename(dest_dir)
            # Commit point: atomic replacement of content/travel.json.
            replace_started = True
            os.replace(manifest_tmp, travel_file)
            committed = True
        except BaseException:
            # os.replace atomically removes manifest_tmp on commit, so checking its
            # absence avoids rolling back if an interrupt lands right after os.replace.
            is_committed = committed or (
                replace_started and manifest_tmp is not None and not manifest_tmp.exists()
            )
            if not is_committed:
                if swap_started:
                    # Restore the prior gallery first so temp cleanup errors cannot block recovery.
                    if not stage_dir.exists() and dest_dir.exists():
                        dest_dir.rename(stage_dir)
                    if backup_dir is not None and backup_dir.exists() and not dest_dir.exists():
                        backup_dir.rename(dest_dir)
                try:
                    _unlink_if_exists(manifest_tmp)
                except OSError:
                    pass
                if stage_dir.exists():
                    shutil.rmtree(stage_dir, ignore_errors=True)
            raise

        # Post-commit cleanup runs outside rollback so committed files are always retained.
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir)

    print(f"Wrote {len(entries)} photo(s) to {dest_dir.relative_to(root)} and "
          f"updated {travel_file.relative_to(root)} ({args.slug}).")
    if previous is not None and not previous.get('sample'):
        print(f'Kept the alt text and caption of {kept_text} photo(s); '
              f'{lost_text} described photo(s) were not carried over, because they were '
              'removed, changed, or appear more than once. Re-add that text in '
              f'{travel_file.relative_to(root)} if needed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
