"""Read image bytes, dimensions and EXIF without changing the source."""

from dataclasses import dataclass
import hashlib
import json
import os
import warnings

from PIL import Image, ImageOps, __version__ as PILLOW_VERSION


SCAN_VERSION = 1
METADATA_ERRORS = (OSError, TypeError, ValueError, SyntaxError, ArithmeticError)


@dataclass
class FileScan:
    size_bytes: int
    sha256: str = None
    status: str = "unsupported"
    format: str = None
    width: int = None
    height: int = None
    exif_json: str = None
    captured_at: str = None
    gps_latitude: float = None
    gps_longitude: float = None
    error: str = None
    exif_error: str = None
    pixel_sha256: str = ""


def signature(stat):
    return json.dumps([SCAN_VERSION, PILLOW_VERSION, stat.st_dev, stat.st_ino,
                       stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])


def pixel_digest(image):
    if getattr(image, "n_frames", 1) != 1:
        return ""
    pixels = ImageOps.exif_transpose(image)
    if not pixels.mode.startswith(("I", "F")):
        pixels = pixels.convert("RGBA")
    digest = hashlib.sha256(f"{pixels.mode}:{pixels.width}x{pixels.height}:".encode())
    digest.update(pixels.tobytes())
    return digest.hexdigest()


def scan_file(path):
    result = FileScan(size_bytes=0)
    try:
        with path.open("rb") as handle:
            start = os.fstat(handle.fileno())
            result.size_bytes = start.st_size
            digest = hashlib.sha256()
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
            result.sha256 = digest.hexdigest()
            format_name = Image.registered_extensions().get(path.suffix.lower())
            if format_name in Image.OPEN:
                handle.seek(0)
                with warnings.catch_warnings():
                    warnings.simplefilter("error", Image.DecompressionBombWarning)
                    with Image.open(handle) as image:
                        image.load()
                        result.format = image.format
                        result.width, result.height = image.size
                        result.status = "decoded"
                        try:
                            result.pixel_sha256 = pixel_digest(image)
                        except METADATA_ERRORS as exc:
                            result.exif_error = str(exc)
                        try:
                            read_exif(image, result)
                        except METADATA_ERRORS as exc:
                            result.exif_error = str(exc)
            if signature(start) != signature(os.fstat(handle.fileno())):
                raise OSError("file changed during scan")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        result.status = "error"
        result.error = str(exc)
    return result


def read_exif(image, result):
    exif = image.getexif()
    if not exif:
        return
    gps = exif.get_ifd(34853)
    sub_ifd = exif.get_ifd(34665)
    captured_at = sub_ifd.get(36867) or exif.get(36867)
    if isinstance(captured_at, str) and captured_at.strip():
        result.captured_at = captured_at
    result.exif_json = json.dumps({"ifd0": dict(exif), "exif": sub_ifd, "gps": gps}, default=str)
    latitude = coordinate(gps.get(2), gps.get(1), "N", "S", 90)
    longitude = coordinate(gps.get(4), gps.get(3), "E", "W", 180)
    if latitude is not None and longitude is not None:
        result.gps_latitude = latitude
        result.gps_longitude = longitude


def coordinate(parts, reference, positive, negative, maximum):
    if not isinstance(parts, (tuple, list)) or len(parts) != 3:
        return None
    if reference not in (positive, negative):
        return None
    degrees, minutes, seconds = map(float, parts)
    if not (0 <= degrees <= maximum and 0 <= minutes < 60 and 0 <= seconds < 60):
        return None
    value = degrees + minutes / 60 + seconds / 3600
    if value <= maximum:
        return value if reference == positive else -value
    return None
