"""Turn a WordPress database dump or WXR export into a PixelTrace site file."""

from pathlib import PurePosixPath
import re

from ..agents.inventory.inputs import WP_FILE, read_wordpress
from ..storage.merged import site_camera, wordpress_meta
from .site_file import FORMAT, VERSION

ORIGINAL = re.compile(r's:\d+:"original_image";s:\d+:"([^"/\\]+)";')


def filled(entry):
    return {name: value for name, value in entry.items() if value not in ("", None, [], {})}


def number(value):
    try:
        return float(value) or None
    except (TypeError, ValueError):
        return None


def convert(path, prefix=None):
    """The site file of a WordPress site. It holds photos and the pages that use them, and no users or orders."""
    attachments, _ = read_wordpress(path, prefix)
    return site_file({record["id"]: record for matches in attachments.values() for record in matches.values()}.values())


def site_file(records):
    """The site file of WordPress photo records, from an export or from the website itself."""
    pages = {}

    def page_id(page):
        url = page["source_page"]
        key = url, page["title"]
        if key not in pages:
            pages[key] = {"id": str(len(pages) + 1)}
        pages[key].update(filled({
            "title": page["title"], "url": url if url.startswith(("http://", "https://")) else "",
            "slug": page.get("slug"), "summary": page.get("summary"),
            "keywords": [page["focus"]] if page.get("focus") else [], "categories": page.get("terms")}))
        return pages[key]["id"]

    photos = []
    for record in sorted(records, key=lambda record: record["id"]):
        folder = PurePosixPath(record["path"]).parent
        metadata = record["attachment_metadata"]
        original = ORIGINAL.search(metadata)
        original = str(folder / original[1]) if original else record.get("original_file", "")
        sizes = {str(folder / name) for name in WP_FILE.findall(metadata)} | set(record.get("sizes", ()))
        sizes -= {record["path"], original}
        meta, camera = wordpress_meta(record), site_camera(record)
        url = record["url"]
        photos.append(filled({
            "id": str(record["id"]), "file": record["path"],
            "url": url if url.startswith(("http://", "https://")) else "",
            "sizes": sorted(sizes), "original_file": original,
            "title": record["title"], "alt_text": record["alt_text"], "caption": record["caption"],
            "description": record["description"],
            "uploaded": "" if record["uploaded_at"].startswith("0000") else record["uploaded_at"],
            "uploaded_for": page_id(record["uploaded_to"]) if record.get("uploaded_to") else "",
            "used_on": [filled({"page": page_id(usage), "alt_text": usage.get("site_alt_text"),
                                "caption": usage.get("caption"), "nearby_text": usage.get("context"),
                                "image_url": usage.get("image_url")}) for usage in record["usages"]],
            "camera": filled({"taken": camera["taken"], "model": camera["camera"], "photographer": camera["credit"],
                              **{name: number(meta.get(name)) for name in
                                 ("shutter_speed", "aperture", "iso", "focal_length")}}),
        }))
    return {"format": FORMAT, "version": VERSION, "site": {"connector": "wordpress"},
            "pages": list(pages.values()), "photos": photos}
