"""Turn a table (CSV) with one line per photo into a PixelTrace site file."""

import csv
import io
import re

from .site_file import FORMAT, VERSION

TEXT = ("id", "file", "url", "title", "alt_text", "caption", "description", "uploaded")
CAMERA = {"taken": "taken", "camera": "model", "photographer": "photographer"}
PAGE = {"page_url": "url", "page_title": "title", "page_keywords": "keywords"}
COLUMNS = ("file", "url", "title", "alt_text", "caption", "description", "taken", "photographer", "page_url",
           "page_title", "page_keywords")
# What other programs call the same column.
NAMES = {"filename": "file", "file_name": "file", "path": "file", "image_url": "url", "photo_url": "url", "src": "url",
         "name": "title", "alt": "alt_text", "alternative_text": "alt_text", "site_alt_text": "alt_text",
         "source_page": "page_url", "page": "page_url", "date_taken": "taken", "upload_date": "uploaded"}


def table(text):
    first = text.partition("\n")[0]
    separator = max(",;\t", key=first.count)
    return csv.reader(io.StringIO(text, newline=""), delimiter=separator)


def convert(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("The table is not saved as UTF-8 text. In Excel, save it as “CSV UTF-8”.") from None
    reader = table(text)
    heads = [head.strip() for head in next(reader, [])]
    plain = [re.sub(r"[\s-]+", "_", head.lower()) for head in heads]
    columns = [NAMES.get(name, name) for name in plain]
    known = [name for name in columns if name in (*TEXT, *CAMERA, *PAGE)]
    if not {"file", "url"} & set(columns):
        raise ValueError("The first line must name the columns, and one of them must be “file” or “url”.")
    if double := next((name for name in known if known.count(name) > 1), None):
        raise ValueError(f"Two columns mean “{double}”: {', '.join(h for h, c in zip(heads, columns) if c == double)}. Keep one.")
    photos, pages = {}, {}
    for cells in reader:
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) > len(heads):
            raise ValueError(f"Line {reader.line_num} has {len(cells)} cells, but the first line names {len(heads)} columns. "
                             "Put quotes around text that holds a comma.")
        row = {name: cell.strip() for name, cell in zip(columns, cells) if cell.strip()}
        if not (row.get("file") or row.get("url")):
            raise ValueError(f"Line {reader.line_num} names no photo. Fill in “file” or “url”.")
        # A photo that is used on several pages can have several lines.
        photo = photos.setdefault(row.get("file") or row["url"], {})
        for name in TEXT:
            if name in row:
                photo.setdefault(name, row[name])
        for name, field in CAMERA.items():
            if name in row:
                photo.setdefault("camera", {}).setdefault(field, row[name])
        for head, name in zip(heads, columns):
            if head and name not in known and name in row:
                photo.setdefault("extra", {}).setdefault(head, row[name])
        page = {field: row[name] for name, field in PAGE.items() if name in row}
        if page.get("url") or page.get("title"):
            key = page.get("url") or page["title"]
            entry = pages.setdefault(key, {"id": key})
            if "keywords" in page:
                page["keywords"] = [word.strip() for word in re.split("[,;|]", page["keywords"]) if word.strip()]
            entry.update(page)
            uses = photo.setdefault("used_on", [])
            if {"page": key} not in uses:
                uses.append({"page": key})
    if not photos:
        raise ValueError("The table has no photos below the first line.")
    return {"format": FORMAT, "version": VERSION, "site": {"connector": "csv"}, "pages": list(pages.values()),
            "photos": list(photos.values())}
