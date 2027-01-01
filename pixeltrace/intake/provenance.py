"""Preserve the original web address alongside a URL import."""

import json
from urllib.parse import urlsplit


SOURCE_MANIFEST = ".photo-sources.json"


def remember_import_url(photo, url):
    manifest = photo.parent / SOURCE_MANIFEST
    manifest.write_text(json.dumps({photo.name: url}), encoding="utf-8")


def imported_source(photo):
    manifest = photo.parent / SOURCE_MANIFEST
    if manifest.is_symlink() or not manifest.is_file():
        return None
    try:
        entries = json.loads(manifest.read_text(encoding="utf-8"))
        url = entries.get(photo.name) if isinstance(entries, dict) else None
        if isinstance(url, str):
            parts = urlsplit(url)
            if parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc:
                return {"kind": "url_import", "image_url": parts._replace(query="", fragment="").geturl()}
    except (OSError, ValueError):
        return None
    return None
