"""Read local photos and stage a direct image URL in temporary storage."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image

from ..agents.inventory.image import scan_file, signature
from ..agents.inventory.worker import discover


@dataclass(eq=False)
class Photo:
    root: Path
    row: dict
    source: str

    @property
    def path(self):
        return self.root / self.row["path"]


def is_photo(path):
    return Image.registered_extensions().get(path.suffix.lower()) in Image.OPEN


def paths_in(folder):
    errors = []
    paths = [path for path in discover(folder, set(), errors) if is_photo(path)]
    if errors:
        raise OSError(errors[0]["error"])
    return paths


def read_photo(root, path, cached=None, *, source=None):
    relative = path.relative_to(root).as_posix()
    try:
        fingerprint = signature(path.stat())
        if (cached and cached["fingerprint"] == fingerprint and cached["status"] == "decoded"
                and cached.get("pixel_sha256") is not None):
            record = dict(cached)
        else:
            scan = scan_file(path)
            if signature(path.stat()) != fingerprint:
                raise OSError("file changed during scan")
            if scan.status != "decoded":
                raise ValueError(scan.error or "file does not contain a supported image")
            record = {**vars(scan), "fingerprint": fingerprint, "path": relative}
            if cached and cached["sha256"] == record["sha256"]:
                record.update(group_id=cached.get("group_id"), original_file=cached.get("original_file"))
        return Photo(root, record, source or relative)
    except (OSError, ValueError) as exc:
        return {"source": source or relative, "status": "error", "error": str(exc), "matches": []}


def web_url(raw):
    url = urlsplit(raw)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("provide a direct HTTP or HTTPS image URL without embedded credentials")
    return url


class WebRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        web_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def stage_url(raw, root, settings):
    url = web_url(raw)
    max_bytes = settings.download_max_mb * 1024 * 1024
    request = Request(raw, headers={"User-Agent": "PixelTrace/0.1", "Accept": "image/*"})
    with build_opener(WebRedirect()).open(request, timeout=settings.download_timeout_seconds) as response:
        if int(response.headers.get("Content-Length", "0")) > max_bytes:
            raise ValueError("image exceeds the configured URL download limit")
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("image exceeds the configured URL download limit")
    # Pillow identifies the actual content. The suffix selects the image scanner.
    path = root / "remote.jpg"
    path.write_bytes(data)
    return path, url._replace(query="", fragment="").geturl()


def source_photos(raw, temporary, settings, progress=None):
    if raw.casefold().startswith(("http://", "https://")):
        if progress:
            progress("source", 0, 1, "Downloading photo")
        path, name = stage_url(raw, temporary, settings)
        result = [read_photo(temporary, path, source=name)]
    else:
        path = Path(raw).expanduser().resolve(strict=True)
        if not (path.is_dir() or path.is_file()):
            raise ValueError("source must be a photo folder, image file, or direct image URL")
        root, paths = (path, paths_in(path)) if path.is_dir() else (path.parent, [path])
        result = []
        for done, item in enumerate(paths):
            if progress:
                progress("source", done, len(paths), str(item.relative_to(root)))
            result.append(read_photo(root, item))
    if progress:
        progress("source", len(result), len(result))
    return result
