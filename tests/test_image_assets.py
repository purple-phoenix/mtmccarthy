"""Keep committed image downloads small and free of capture metadata."""

from pathlib import Path
from xml.etree import ElementTree

from PIL import ExifTags, Image, IptcImagePlugin


IMAGE_DIR = Path(__file__).resolve().parents[1] / 'static' / 'images'
MAX_IMAGE_BYTES = 500_000
# Pin existing large assets to their current sizes so they can only get smaller.
LEGACY_BYTE_LIMITS = {
    'astrology-insights-feature.png': 509_409,
    'profile.jpg': 1_711_505,
    'thrive-beyond-coaching-feature.png': 1_238_031,
}
CAPTURE_EXIF_TAGS = {
    ExifTags.Base.Make,
    ExifTags.Base.Model,
    ExifTags.Base.DateTime,
    ExifTags.Base.DateTimeOriginal,
    ExifTags.Base.DateTimeDigitized,
    ExifTags.Base.GPSInfo,
    ExifTags.Base.Software,
    ExifTags.Base.LensMake,
    ExifTags.Base.LensModel,
}
CAPTURE_METADATA_KEYS = {
    'make', 'model', 'datetimeoriginal', 'datetimedigitized', 'gpsinfo',
    'gpslatitude', 'gpslongitude', 'xmp', 'xmpmeta', 'xml:com.adobe.xmp',
    'raw profile type exif', 'raw profile type iptc',
}


def _capture_metadata(path):
    if path.suffix.lower() == '.svg':
        metadata = ElementTree.parse(path).findall('.//{*}metadata')
        names = {
            name.rsplit('}', 1)[-1].casefold()
            for block in metadata
            for element in block.iter()
            for name in (element.tag, *element.attrib)
        }
        return names & CAPTURE_METADATA_KEYS

    with Image.open(path) as image:
        image.load()  # PNG text and EXIF can follow the image data.
        exif = image.getexif()
        tags = set(exif) | set(exif.get_ifd(ExifTags.IFD.Exif))
        metadata = {tag.name for tag in CAPTURE_EXIF_TAGS & tags}
        metadata.update(CAPTURE_METADATA_KEYS & {key.casefold() for key in image.info})
        if IptcImagePlugin.getiptcinfo(image) is not None:
            metadata.add('IPTC')
        return metadata


def test_static_images_fit_byte_limits_and_omit_capture_metadata():
    failures = []
    for path in sorted(IMAGE_DIR.rglob('*')):
        if not path.is_file():
            continue
        name = path.relative_to(IMAGE_DIR).as_posix()
        size = path.stat().st_size
        limit = LEGACY_BYTE_LIMITS.get(name, MAX_IMAGE_BYTES)
        if size > limit:
            failures.append(f'{name}: {size:,} bytes exceeds the {limit:,}-byte limit.')
        if metadata := _capture_metadata(path):
            failures.append(f'{name}: strip metadata ({", ".join(sorted(metadata))}).')

    assert not failures, '\n' + '\n'.join(failures)
