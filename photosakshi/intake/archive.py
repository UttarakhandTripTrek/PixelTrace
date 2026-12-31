"""Link local folders and download direct image URLs into the watched archive."""

from contextlib import contextmanager
from pathlib import Path
import re
from secrets import token_hex
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from PIL import Image

from .provenance import remember_import_url
from .sources import Photo, is_photo, paths_in, read_photo, stage_url


@contextmanager
def staged_batch(archive):
    with TemporaryDirectory(prefix=".intake-", dir=archive) as temporary:
        staging = Path(temporary).resolve()
        batch = staging / "photos"
        batch.mkdir()
        destination = archive / ("incoming-" + staging.name.removeprefix(".intake-"))
        yield batch, destination
        batch.rename(destination)


def count_photo(batch, target):
    if isinstance(read_photo(batch, target), Photo):
        return 1
    target.unlink()
    return 0


def import_result(added, skipped, destination):
    if not added:
        raise ValueError("No readable photos were found in the folder.")
    return {"added": added, "skipped": skipped, "directory": destination.name}


def url_filename(url, image_format):
    segment = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    name = re.sub(r"[/\\\x00-\x1f\x7f]", "_", segment).strip().lstrip(".")
    name = Path(name or "photo")
    extensions = Image.registered_extensions()
    suffix = name.suffix
    if extensions.get(suffix.lower()) != image_format:
        suffix = ".jpg" if image_format == "JPEG" else next(
            extension for extension, fmt in extensions.items() if fmt == image_format
        )
    stem = name.stem.rstrip(". ") or "photo"
    stem = stem.encode("utf-8")[:240].decode("utf-8", errors="ignore")
    return stem + suffix


def add_to_archive(source, archive, settings):
    if not isinstance(source, str) or not source.strip() or len(source) > 4096:
        raise ValueError("Enter a local folder path or a direct image URL.")
    source = source.strip()
    archive = archive.resolve(strict=True)
    remote = source.lower().startswith(("http://", "https://"))
    if not remote:
        folder = Path(source).expanduser().resolve(strict=True)
        if not folder.is_dir():
            raise ValueError("Enter a folder path or a direct image URL.")
        if folder.is_relative_to(archive) or archive.is_relative_to(folder):
            raise ValueError("Choose a source folder outside the watched archive.")
        files = paths_in(folder)
        if not files:
            raise ValueError("No readable photos were found in the folder.")
        destination = archive / ("incoming-" + token_hex(4))
        while destination.exists() or destination.is_symlink():
            destination = archive / ("incoming-" + token_hex(4))
        destination.symlink_to(folder, target_is_directory=True)
        return import_result(len(files), 0, destination)

    with staged_batch(archive) as (batch, destination):
        photo, url = stage_url(source, batch.parent, settings)
        decoded = read_photo(batch.parent, photo)
        if not isinstance(decoded, Photo):
            raise ValueError("The URL did not return a readable photo.")
        target = batch / url_filename(url, decoded.row["format"])
        photo.rename(target)
        remember_import_url(target, url)
        return import_result(1, 0, destination)


def add_uploaded_folder(files, archive):
    archive = archive.resolve(strict=True)
    with staged_batch(archive) as (batch, destination):
        added = skipped = 0
        for name, stream in files:
            parts = (name or "").split("/")
            if len(parts) < 2 or any(
                part in ("", ".", "..") or "\\" in part or "\x00" in part for part in parts
            ):
                raise ValueError("The selected folder contains an invalid relative path.")
            target = batch.joinpath(*parts)
            if any(part.startswith(".") for part in parts) or not is_photo(target):
                skipped += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                copyfileobj(stream, output)
            valid = count_photo(batch, target)
            added += valid
            skipped += 1 - valid
        return import_result(added, skipped, destination)
