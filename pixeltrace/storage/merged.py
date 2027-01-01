"""Combine the best name, text and camera data from every copy of a photo."""

from datetime import datetime, timezone
from html import unescape
import json
from pathlib import PurePosixPath
import re

from .content import file_content
from .evidence import place_name
from .review_tags import photo_tags

TEXTS = ("title", "alt_text", "caption", "description")
LIMITS = {"title": 160, "alt_text": 300, "caption": 1000, "description": 4000}
LABELS = {"title": "name", "alt_text": "alt text", "caption": "caption", "description": "description"}
CAMERA_WORDS = {"img", "dsc", "dscn", "dscf", "pic", "image", "photo", "picture", "untitled", "screenshot",
                "whatsapp", "sam", "gopr", "dji", "mvi", "vid", "new", "copy", "edit", "final", "scaled"}
SIZE_NAME = re.compile(r"(?:-\d+x\d+|-scaled)?$")


def clean(value):
    """Plain text, or None for text that says nothing about the photo."""
    if not isinstance(value, str):
        return None
    text = " ".join(unescape(re.sub(r"<[^>]*>|\[/?[a-z_]+[^\]]*\]", " ", value)).split())
    if not text or re.fullmatch(r"(?:https?://|www\.)\S+", text, re.I):
        return None
    if any(char.isalpha() and not char.isascii() for char in text):
        return text
    words = re.findall(r"[^\W\d_]{3,}", text)
    return text if any(word.casefold() not in CAMERA_WORDS for word in words) else None


def name_from_file(path):
    stem = SIZE_NAME.sub("", PurePosixPath(path).stem)
    # A short number at the end only keeps uploads with one name apart.
    return clean(re.sub(r"( \d{1,2})+$", "", " ".join(re.sub(r"[-_]+", " ", stem).split())))


def taken_at(row):
    try:
        return datetime.strptime(row["captured_at"].strip(), "%Y:%m:%d %H:%M:%S").isoformat(" ", "minutes")
    except (AttributeError, ValueError):
        return None


def camera(row):
    tags = (json.loads(row["exif_json"] or "null") or {}).get("ifd0") or {}
    make, model = (str(tags.get(tag) or "").strip("\x00 ") for tag in ("271", "272"))
    if make and model.casefold().startswith(make.split()[0].casefold()):
        make = ""
    return f"{make} {model}".strip() or None


def location(row):
    if row["gps_latitude"] is None or row["gps_longitude"] is None:
        return None
    return f"{row['gps_latitude']:.5f}, {row['gps_longitude']:.5f}"


def exposure(row):
    return exposure_text((json.loads(row["exif_json"] or "null") or {}).get("exif") or {})


def exposure_text(tags):
    """Shutter, aperture, ISO and focal length, as far as the camera saved them."""

    def number(tag):
        try:
            return float(tags[tag])
        except (KeyError, TypeError, ValueError):
            return 0

    shutter = number("33434")
    found = [shutter and (f"1/{round(1 / shutter)} s" if shutter < 1 else f"{shutter:g} s"),
             number("33437") and f"f/{number('33437'):g}", number("34855") and f"ISO {number('34855'):g}",
             number("37386") and f"{number('37386'):g} mm"]
    return " · ".join(value for value in found if value) or None


def wordpress_meta(record):
    """The image_meta that WordPress saved at upload."""
    if "image_meta" in record:
        return record["image_meta"]
    _, marker, text = (record.get("attachment_metadata") or "").partition('"image_meta";')
    return {name: value or number for name, value, number in re.findall(
        r's:\d+:"(\w+)";(?:s:\d+:"([^"]*)"|[id]:([\d.]+))', text)} if marker else {}


def site_camera(record):
    """Camera data that the website read at upload. It stays there when a plugin later strips it from the file."""
    known = record.get("camera")
    meta = known if known is not None else wordpress_meta(record)

    def number(name):
        try:
            return float(meta[name])
        except (KeyError, TypeError, ValueError):
            return 0

    shown = {"33434": number("shutter_speed"), "33437": number("aperture"), "34855": number("iso"),
             "37386": number("focal_length")}
    if known is not None:
        return {"taken": (known.get("taken") or "")[:16].replace("T", " ") or None, "camera": known.get("model") or None,
                "exposure": exposure_text(shown), "credit": known.get("photographer") or None}
    taken = None
    if 0 < number("created_timestamp") < 4102444800:
        taken = datetime.fromtimestamp(number("created_timestamp"), timezone.utc).strftime("%Y-%m-%d %H:%M")
    return {"taken": taken, "camera": (meta.get("camera") or "").strip() or None, "exposure": exposure_text(shown),
            "credit": (meta.get("credit") or meta.get("copyright") or "").strip() or None}


def group_files(db, group_id, original):
    """Files of a group, the main photo first and then the largest."""
    return db.execute(
        "SELECT f.*,m.relation,m.match_method FROM group_members m JOIN files f USING(path) WHERE m.group_id=? "
        "ORDER BY f.path!=?,f.width*f.height DESC,f.path", (group_id, original),
    ).fetchall()


def archive_details(files):
    """What the archive itself knows: the WordPress export, the pages and the EXIF of every copy."""
    found = {}

    def use(field, value, source, path):
        if value and field not in found:
            found[field] = {"value": value, "source": source, "file": path}

    records, usages = [], []
    for row in files:
        record = json.loads(row["wordpress_json"] or "null")
        if record:
            records.append((row["path"], record))
        for usage in [*json.loads(row["sources_json"] or "[]"), *((record or {}).get("usages") or [])]:
            if usage not in usages:
                usages.append(usage)
                records.append((row["path"], {"alt_text": usage.get("site_alt_text"), "caption": usage.get("caption"),
                                              "page": True}))
        for field, read in (("taken", taken_at), ("camera", camera), ("exposure", exposure),
                            ("location", location)):
            use(field, read(row), "Photo data (EXIF)", row["path"])
    for path, record in records:
        if record.get("page"):
            continue
        for field, value in site_camera(record).items():
            use(field, value, "Website", path)
        use("uploaded", (record.get("uploaded_at") or "")[:10], "Website", path)
        use("uploaded_to", clean((record.get("uploaded_to") or {}).get("title")), "Website", path)
    # The attachment text describes the photo itself, so it comes before text on a page that shows it.
    for path, record in sorted(records, key=lambda item: bool(item[1].get("page"))):
        for field in TEXTS:
            use(field, clean(record.get(field)), "Website page" if record.get("page") else "Website", path)
    for row in files:
        use("title", name_from_file(row["path"]), "File name", row["path"])
    pages = {}
    for usage in usages:
        page = usage.get("source_page")
        if page:
            pages.setdefault(page, clean(usage.get("title")) or page)
    return found, [{"url": url, "title": title} for url, title in pages.items()]


def web_address(row, records):
    """Address of a file on the site, taken from an attachment in the same folder."""
    record = json.loads(row["wordpress_json"] or "null") or records.get(PurePosixPath(row["path"]).parent)
    url = (record or {}).get("url") or ""
    return f"{url.rsplit('/', 1)[0]}/{PurePosixPath(row['path']).name}" if "/" in url else None


def merged_details(db, group):
    """The details that the main photo gives to every size of it."""
    files = group_files(db, group["id"], group["original_file"])
    main = files[0]
    details, pages = archive_details(files)
    content = file_content(db, main["path"], main["sha256"]) or {}
    seo = content.get("seo") or {}
    drafts = {field: seo[field] for field in ("title", "alt_text", "caption") if seo.get(field)}
    for field, value, model in (("title", seo.get("title"), content.get("seo_model")), ("alt_text", seo.get("alt_text"), content.get("seo_model")),
                                ("caption", seo.get("caption"), content.get("seo_model")),
                                ("description", content.get("description"), content.get("vision_model"))):
        if value and model == "Edited by reviewer":
            details[field] = {"value": value, "source": "You", "file": main["path"]}
        elif value and field not in details:
            details[field] = {"value": value, "source": f"AI draft ({model})", "file": main["path"], "draft": True}
    for row in reversed(files):
        for text in db.execute("SELECT field,value FROM photo_texts WHERE sha256=?", (row["sha256"],)):
            details[text["field"]] = {"value": text["value"], "source": "You", "file": row["path"]}
    for row in files:
        if "place" not in details and row["gps_latitude"] is not None and row["gps_longitude"] is not None:
            name = place_name(db, f"{row['gps_latitude']:.3f},{row['gps_longitude']:.3f}")
            if name:
                details["place"] = {"value": name, "source": "GPS lookup, © OpenStreetMap contributors", "file": row["path"]}
    records = {}
    for row in files:
        record = json.loads(row["wordpress_json"] or "null")
        if record:
            records.setdefault(PurePosixPath(row["path"]).parent, record)
    return {"details": details, "pages": pages,
            "ai_description": content.get("description") if content.get("vision_model") != "Edited by reviewer" else None,
            "tags": photo_tags(db, group["id"], seo.get("tags") or []), "drafts": drafts,
            "attachment_ids": sorted({row["wp_attachment_id"] for row in files if row["wp_attachment_id"]}),
            "missing": [field for field in ("title", "alt_text", "caption") if field not in details],
            "sizes": [{"path": row["path"], "width": row["width"], "height": row["height"],
                       "bytes": row["size_bytes"],
                       "url": web_address(row, records)} for row in files]}


def save_texts(db, group, texts):
    """Keep the text a reviewer wrote or accepted. It belongs to the main photo and so to all its sizes."""
    if not isinstance(texts, dict) or set(texts) - set(TEXTS):
        raise ValueError("Edit the name, alt text, caption or description.")
    sha = db.execute("SELECT sha256 FROM files WHERE path=?", (group["original_file"],)).fetchone()[0]
    for field, value in texts.items():
        if not isinstance(value, str) or len(value) > LIMITS[field]:
            raise ValueError(f"Write a {LABELS[field]} of up to {LIMITS[field]:,} characters.")
        # An emptied field falls back to what the archive holds.
        db.execute("DELETE FROM photo_texts WHERE field=? AND sha256 IN (SELECT f.sha256 FROM group_members m "
                   "JOIN files f USING(path) WHERE m.group_id=?)", (field, group["id"]))
        if value.strip():
            db.execute("INSERT OR REPLACE INTO photo_texts VALUES (?,?,?)", (sha, field, " ".join(value.split())))
