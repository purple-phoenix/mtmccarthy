#!/usr/bin/env python3
"""Propose trips from a Google Takeout export (or any photo folder), then ingest them.

Google Photos has no API a website can read, but Google Takeout
(https://takeout.google.com -> deselect all -> Google Photos -> export) gives
you every photo plus a JSON sidecar per photo carrying the capture time and GPS
even when the image's own EXIF has been stripped. This script turns such a
folder into trips without any network access:

    python scripts/import_takeout.py ~/Downloads/Takeout/Google\\ Photos
    #   -> writes content/travel-proposal.json; review and edit it
    python scripts/import_takeout.py --apply
    #   -> runs scripts/add_trip.py for every proposed trip

Step by step:
  1. For every photo (jpg/jpeg/png/webp/tif), read the capture time and location
     from a verified Takeout sidecar first, then fall back to the image EXIF:
     - exact sidecars (<photo>.json, then <photo>.supplemental-metadata.json)
       when title is absent or matches the exported name;
     - stem sidecar (<stem>.json) when title matches the exported name,
       or when title is absent and no other photo in the folder shares that stem
       or has that stem as its filename;
     - truncated sidecars (same-folder .json starting literally with the first
       40 characters of the stem) only when exactly one usable candidate has a
       title matching the exported name.
     Compare NFC names case-insensitively, allowing replacement characters and
     46/47-character stems. Only exact matches allow an omitted extension.
     Match copy numbers on the JSON and photo. Ignore invalid optional geoDataExif values.
     Sidecars with conflicting titles, malformed JSON, invalid time/geoData objects, or
     no usable timestamp/GPS are ignored; ambiguous matches fall back to EXIF,
     and photos with no location or time are skipped ("skipped" in the proposal).
  2. Reverse-geocode OFFLINE to the nearest of ~400 bundled places
     (scripts/places.json: major cities, capitals, well-known destinations).
  3. Sort by time and cluster into trips: a photo joins the current trip when it
     is within 150 km of the trip's first photo and at most 5 days after the
     previous photo. Otherwise it starts a new trip.
  4. Write content/travel-proposal.json: one entry per trip with a suggested
     slug, name, country, lat/lng, dates, photo count, a few sample filenames,
     a placeholder summary, and the full photo list used by --apply.
     Edit names, summaries, slugs, or delete trips you don't want, then:
  5. --apply reads the proposal and calls add_trip for each trip, which resizes
     the photos, strips metadata, and updates content/travel.json. Sample trips
     with a matching slug are replaced.

Options: --proposal PATH (default content/travel-proposal.json), --root PATH
(repo root for --apply), --max-km (default 150), --gap-days (default 5).
Both grouping limits accept finite, non-negative numbers, including fractions.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import stat
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import add_trip  # noqa: E402  (same folder; shared EXIF reader and ingestion)

REPO_ROOT = SCRIPT_DIR.parent
PLACES_FILE = SCRIPT_DIR / 'places.json'
DEFAULT_PROPOSAL = REPO_ROOT / 'content' / 'travel-proposal.json'
PHOTO_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff'}
DEFAULT_MAX_KM = 150.0
DEFAULT_GAP_DAYS = 5.0
EARTH_RADIUS_KM = 6371.0
TRUNCATED_PREFIX_LEN = 40


# ------------------------------------------------------------ geography

def haversine_km(lat1, lng1, lat2, lng2) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def load_places(path: Path = PLACES_FILE) -> list:
    return json.loads(path.read_text(encoding='utf-8'))


def nearest_place(lat: float, lng: float, places: list) -> dict:
    """The bundled place closest to (lat, lng), with its distance in km."""
    best = min(places, key=lambda p: haversine_km(lat, lng, p['lat'], p['lng']))
    return dict(best, distance_km=round(haversine_km(lat, lng, best['lat'], best['lng']), 1))


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '-', ascii_text.lower()).strip('-') or 'trip'


# ------------------------------------------------------------- metadata

def _file_identity(path: Path, *, follow_symlinks: bool = True) -> tuple[int, int] | None:
    try:
        st = path.stat(follow_symlinks=follow_symlinks)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return (st.st_dev, st.st_ino)


def _stem_sidecar_is_ambiguous(photo: Path) -> bool:
    """True when another supported photo in the folder can also claim <stem>.json.

    Another photo collides if it shares photo.stem (e.g. IMG_1.jpg and IMG_1.png)
    or if its full filename equals photo.stem (e.g. IMG.jpg alongside IMG.jpg.png,
    where IMG.jpg.json is IMG.jpg's exact sidecar). Fails closed (returns True)
    if the folder cannot be listed.
    """
    stem_lower = photo.stem.lower()
    photo_id = _file_identity(photo)
    try:
        entries = list(photo.parent.iterdir())
    except OSError:
        return True
    for entry in entries:
        if entry.name == photo.name:
            continue
        if entry.suffix.lower() not in PHOTO_EXTENSIONS:
            continue
        if entry.stem.lower() != stem_lower and entry.name.lower() != stem_lower:
            continue
        entry_id = _file_identity(entry)
        if entry_id is not None and entry_id != photo_id:
            return True
    return False


_TAKEOUT_REPLACEMENTS = frozenset('''&?*:"<>|/\\'%''')
_COPY_NUMBER = re.compile(r'\([0-9]+\)\Z')


def _split_copy(stem: str) -> tuple[str, str]:
    match = _COPY_NUMBER.search(stem)
    return (stem[:match.start()], match.group()) if match else (stem, '')


def _extension(suffix: str) -> str:
    suffix = suffix.casefold()
    return '.jpg' if suffix == '.jpeg' else suffix


def _stem_matches(exported: str, original: str) -> bool:
    """Each exported underscore can stand for one punctuation mark or symbol."""
    return len(exported) == len(original) and all(
        left.casefold() == right.casefold()
        or (left == '_' and (right in _TAKEOUT_REPLACEMENTS
                             or unicodedata.category(right)[0] in 'PS'))
        for left, right in zip(exported, original)
    )


def _title_matches(title: str, photo_name: str, *, exact: bool) -> bool:
    """Compare the original title with the exported name, never as a pattern."""
    photo = Path(unicodedata.normalize('NFC', photo_name))
    original = unicodedata.normalize('NFC', title)
    if exact and _stem_matches(photo.stem, original):
        return True
    # A title can contain a slash replaced by an underscore in the export.
    titled_stem, dot, extension = original.rpartition('.')
    if not dot or _extension(dot + extension) != _extension(photo.suffix):
        return False
    stem, number = _split_copy(photo.stem)
    titled_stem, titled_number = _split_copy(titled_stem)
    if titled_number and titled_number != number:
        return False
    # Takeout can add the copy number after truncating the original stem.
    if len(stem) in (46, 47):
        titled_stem = titled_stem[:len(stem)]
    elif number and not titled_number and not exact:
        return False
    return _stem_matches(stem, titled_stem)


def _parse_sidecar(
    path: Path, photo_name: str, *, require_title: bool, exact: bool = False,
) -> dict | None:
    """Parse one candidate sidecar; return None if invalid, conflicting, or unusable."""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None

    if 'title' in data:
        title = data['title']
        if not isinstance(title, str) or not _title_matches(title, photo_name, exact=exact):
            return None
    elif require_title:
        return None

    taken_obj = None
    if 'photoTakenTime' in data:
        taken_obj = data['photoTakenTime']
        if not isinstance(taken_obj, dict):
            return None
    geo_objs = []
    for key in ('geoData', 'geoDataExif'):
        if key in data:
            geo_obj = data[key]
            if not isinstance(geo_obj, dict):
                if key == 'geoDataExif':
                    continue
                return None
            geo_objs.append(geo_obj)

    taken = None
    if taken_obj is not None:
        stamp = taken_obj.get('timestamp')
        if stamp is not None and not isinstance(stamp, bool):
            try:
                taken = datetime.fromtimestamp(int(stamp), tz=timezone.utc).replace(tzinfo=None)
            except (TypeError, ValueError, OverflowError, OSError):
                taken = None

    lat = lng = None
    for geo in geo_objs:
        glat, glng = geo.get('latitude'), geo.get('longitude')
        # Check coordinate bounds before math.isfinite so huge JSON integers cannot OverflowError.
        if (isinstance(glat, (int, float)) and not isinstance(glat, bool)
                and isinstance(glng, (int, float)) and not isinstance(glng, bool)
                and -90.0 <= glat <= 90.0 and -180.0 <= glng <= 180.0
                and math.isfinite(glat) and math.isfinite(glng)
                and (glat, glng) != (0, 0)):
            lat, lng = float(glat), float(glng)
            break

    if taken is None and lat is None:
        return None
    return {'lat': lat, 'lng': lng, 'taken': taken}


def read_sidecar(photo: Path) -> dict | None:
    """Capture time and GPS from a verified Google Takeout JSON sidecar, if one exists.

    Matching order:
      1. Exact sidecars (<photo>.json, then <photo>.supplemental-metadata.json),
         requiring title to match photo.name when present.
      2. Stem sidecar (<stem>.json), accepting a matching title or an absent title
         when no other photo in the folder shares that stem or has that stem as its
         filename.
      3. Truncated sidecars in the same folder whose filename starts literally with
         the first 40 characters of the stem and ends with .json, requiring a unique
         usable candidate whose title matches the exported name.
    """
    seen_ids: set[tuple[int, int]] = set()

    for candidate in (
        photo.with_name(photo.name + '.json'),
        photo.with_name(photo.name + '.supplemental-metadata.json'),
    ):
        file_id = _file_identity(candidate, follow_symlinks=False)
        if file_id is None or file_id in seen_ids:
            continue
        seen_ids.add(file_id)
        parsed = _parse_sidecar(candidate, photo.name, require_title=False, exact=True)
        if parsed is not None:
            return parsed

    stem_candidate = photo.with_suffix('.json')
    file_id = _file_identity(stem_candidate, follow_symlinks=False)
    if file_id is not None and file_id not in seen_ids:
        seen_ids.add(file_id)
        parsed = _parse_sidecar(
            stem_candidate,
            photo.name,
            require_title=_stem_sidecar_is_ambiguous(photo),
        )
        if parsed is not None:
            return parsed

    prefix = photo.stem[:TRUNCATED_PREFIX_LEN]
    if not prefix:
        return None
    try:
        entries = sorted(photo.parent.iterdir(), key=lambda p: p.name)
    except OSError:
        return None

    # Literal prefix comparison avoids glob wildcard expansion on [, ], ?, and *.
    photo_base, photo_number = _split_copy(photo.stem)
    matches = []
    for candidate in entries:
        if not (candidate.name.startswith(prefix) and candidate.name.endswith('.json')):
            continue
        # A neighbour's exact JSON can carry this photo's title (numbered copies).
        owner = candidate.stem.removesuffix('.supplemental-metadata')
        base, trailing_number = _split_copy(owner)
        if trailing_number and (base.endswith('.supplemental-metadata')
                                or Path(base).suffix.lower() in PHOTO_EXTENSIONS):
            continue  # Unsupported number after the extension or metadata tag.
        named_photo = Path(owner)
        if named_photo.suffix.lower() in PHOTO_EXTENSIONS:
            if candidate.with_name(owner).exists():
                continue
            if _extension(named_photo.suffix) != _extension(photo.suffix):
                continue
            base, trailing_number = _split_copy(named_photo.stem)
            if not photo_base.startswith(base):
                continue
        if trailing_number != photo_number:
            continue
        file_id = _file_identity(candidate, follow_symlinks=False)
        if file_id is None or file_id in seen_ids:
            continue
        seen_ids.add(file_id)
        parsed = _parse_sidecar(candidate, photo.name, require_title=True)
        if parsed is not None:
            matches.append(parsed)
            if len(matches) > 1:
                return None

    return matches[0] if len(matches) == 1 else None


def read_photo_metadata(photo: Path) -> dict:
    """{'path', 'lat', 'lng', 'taken'}: sidecar values first, EXIF fills the gaps."""
    meta = {'path': photo, 'lat': None, 'lng': None, 'taken': None}
    sidecar = read_sidecar(photo)
    if sidecar:
        meta.update({k: v for k, v in sidecar.items() if v is not None})
    if meta['lat'] is None or meta['taken'] is None:
        try:
            exif = add_trip.read_exif(photo)
        except Exception:  # unreadable/unsupported image: keep whatever the sidecar gave
            exif = {}
        if meta['lat'] is None and exif.get('lat') is not None:
            meta['lat'], meta['lng'] = exif['lat'], exif['lng']
        if meta['taken'] is None and exif.get('taken'):
            meta['taken'] = exif['taken']
    return meta


def scan_folder(folder: Path) -> list:
    photos = sorted(p for p in folder.rglob('*') if p.is_file() and p.suffix.lower() in PHOTO_EXTENSIONS)
    return [read_photo_metadata(p) for p in photos]


# ------------------------------------------------------------ clustering

def _validate_limit(value: float, name: str) -> None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if value >= 0 and math.isfinite(value):
                return
        except OverflowError:
            pass  # The integer is too large to represent as a float.
    raise ValueError(f'{name} must be a finite, non-negative number')


def cluster_trips(photos: list, max_km: float = DEFAULT_MAX_KM, gap_days: float = DEFAULT_GAP_DAYS) -> list:
    """Group located, dated photo metadata into trips.

    Photos are sorted by capture time. A photo joins the open trip when it is
    within max_km of that trip's first photo and no more than gap_days after
    the trip's previous photo; otherwise it starts a new trip. Photos without
    a location or time are left out (callers report them as skipped).
    """
    _validate_limit(max_km, 'max_km')
    _validate_limit(gap_days, 'gap_days')
    usable = sorted((p for p in photos if p.get('lat') is not None and p.get('taken')),
                    key=lambda p: p['taken'])
    trips = []
    for photo in usable:
        if trips:
            trip = trips[-1]
            anchor = trip[0]
            same_place = haversine_km(photo['lat'], photo['lng'], anchor['lat'], anchor['lng']) <= max_km
            recent = (photo['taken'] - trip[-1]['taken']).total_seconds() <= gap_days * 86400
            if same_place and recent:
                trip.append(photo)
                continue
        trips.append([photo])
    return trips


def _centroid(photos: list) -> tuple:
    lat = sum(p['lat'] for p in photos) / len(photos)
    lng = sum(p['lng'] for p in photos) / len(photos)
    return round(lat, 5), round(lng, 5)


def build_proposal(photos: list, places: list, max_km: float = DEFAULT_MAX_KM,
                   gap_days: float = DEFAULT_GAP_DAYS, base: Path | None = None) -> dict:
    """Trip proposals (newest first) plus the photos that could not be placed."""
    clusters = cluster_trips(photos, max_km=max_km, gap_days=gap_days)
    trips = []
    used_slugs = set()
    for cluster in clusters:
        lat, lng = _centroid(cluster)
        place = nearest_place(lat, lng, places)
        start, end = cluster[0]['taken'], cluster[-1]['taken']
        slug = f"{slugify(place['name'])}-{start.year}"
        candidate, n = slug, 2
        while candidate in used_slugs:
            candidate = f'{slug}-{n}'
            n += 1
        used_slugs.add(candidate)
        files = [_display_path(p['path'], base) for p in cluster]
        trip = {
            'slug': candidate,
            'name': place['name'],
            'country': place['country'],
            'lat': lat,
            'lng': lng,
            'date_start': start.strftime('%Y-%m-%d'),
            'date_end': end.strftime('%Y-%m-%d') if end.date() != start.date() else None,
            'summary': f"TODO: a sentence or two about {place['name']}.",
            'nearest_place_km': place['distance_km'],
            'photo_count': len(cluster),
            'sample_photos': files[:3],
            'photos': files,
        }
        trips.append(trip)
    trips.sort(key=lambda t: t['date_start'], reverse=True)
    skipped = [_display_path(p['path'], base) for p in photos
               if p.get('lat') is None or not p.get('taken')]
    return {'generated': datetime.now().strftime('%Y-%m-%d %H:%M'),
            'base_folder': str(base) if base else None,
            'max_km': max_km, 'gap_days': gap_days,
            'trips': trips, 'skipped': skipped}


def _display_path(path: Path, base: Path | None) -> str:
    if base:
        try:
            return path.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            pass
    return str(path)


# ------------------------------------------------------------------ apply

def apply_proposal(proposal: dict, root: Path) -> int:
    """Run add_trip for every proposed trip; returns the number ingested."""
    base = Path(proposal.get('base_folder') or '.')
    count = 0
    for trip in proposal.get('trips', []):
        photos = [str(base / p) if not Path(p).is_absolute() else p for p in trip['photos']]
        argv = ['--root', str(root), '--slug', trip['slug'], '--name', trip['name'],
                '--country', trip['country'], '--lat', str(trip['lat']), '--lng', str(trip['lng']),
                '--start', trip['date_start'], '--summary', trip['summary']]
        if trip.get('date_end'):
            argv += ['--end', trip['date_end']]
        if trip.get('album_url'):
            argv += ['--album-url', trip['album_url']]
        add_trip.main(argv + photos)
        count += 1
    return count


def _limit_arg(raw: str) -> float:
    try:
        value = float(raw)
        _validate_limit(value, 'limit')
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.split('\n\n', 1)[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split('\n\n', 1)[1])
    parser.add_argument('folder', nargs='?', type=Path,
                        help='Unzipped Takeout "Google Photos" folder (or any folder of photos)')
    parser.add_argument('--apply', action='store_true',
                        help='Ingest every trip in the proposal file via add_trip.py')
    parser.add_argument('--proposal', type=Path, default=DEFAULT_PROPOSAL,
                        help='Proposal file to write, or to read with --apply')
    parser.add_argument('--root', type=Path, default=REPO_ROOT,
                        help='Repo root containing static/ and content/ (default: this repo)')
    parser.add_argument('--max-km', type=_limit_arg, default=DEFAULT_MAX_KM,
                        help='Photos farther than this from a trip start a new trip')
    parser.add_argument('--gap-days', type=_limit_arg, default=DEFAULT_GAP_DAYS,
                        help='A gap longer than this between photos starts a new trip')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.apply:
        if not args.proposal.is_file():
            raise SystemExit(f'no proposal at {args.proposal}; run without --apply first')
        proposal = json.loads(args.proposal.read_text(encoding='utf-8'))
        count = apply_proposal(proposal, args.root.resolve())
        print(f'Ingested {count} trip(s) from {args.proposal}.')
        return 0
    if not args.folder or not args.folder.is_dir():
        raise SystemExit('pass the unzipped Takeout "Google Photos" folder (or --apply)')
    photos = scan_folder(args.folder)
    if not photos:
        raise SystemExit(f'no photos found under {args.folder}')
    proposal = build_proposal(photos, load_places(), max_km=args.max_km,
                              gap_days=args.gap_days, base=args.folder)
    try:
        contents = json.dumps(proposal, indent=2, ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise SystemExit(f'Cannot write proposal: {exc}') from None
    args.proposal.parent.mkdir(parents=True, exist_ok=True)
    args.proposal.write_text(contents + '\n', encoding='utf-8')
    print(f"{len(photos)} photo(s) scanned, {len(proposal['trips'])} trip(s) proposed, "
          f"{len(proposal['skipped'])} skipped (no location/time).")
    for trip in proposal['trips']:
        span = trip['date_start'] + (f" – {trip['date_end']}" if trip['date_end'] else '')
        print(f"  {trip['slug']:<28} {trip['name']}, {trip['country']} ({span}, {trip['photo_count']} photos)")
    print(f'Review/edit {args.proposal}, then run: python scripts/import_takeout.py --apply')
    return 0


if __name__ == '__main__':
    sys.exit(main())
