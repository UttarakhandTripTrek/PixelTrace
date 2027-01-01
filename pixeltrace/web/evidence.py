"""Where the details of each photo came from, and how PixelTrace used what the website knew."""

import json

from ..agents.evidence.places import trek_for
from ..storage.catalog import require_scanned
from ..storage.evidence import get_clues, place_map
from ..storage.merged import clean, group_files, merged_details
from ..storage.review import group_row

PAGE = 12
TEXTS = (("title", "Name"), ("alt_text", "Alt text"), ("caption", "Caption"), ("description", "Description"))
CAMERA = (("taken", "Taken on"), ("camera", "Camera"), ("exposure", "Settings"), ("credit", "Photographer"))
# The evidence sources that come from the website's export, in the words of this page.
SITE_CLUES = {"attachment_title": "Name", "attachment_alt": "Alt text", "caption": "Caption", "description": "Description",
              "upload_page": "Uploaded for page", "focus_keyword": "Page keyword", "page_title": "Shown on page",
              "alt_text": "Alt text on page", "nearby_text": "Text near the photo", "post_term": "Page categories"}
OTHER_CLUES = {"filename": "File name", "gps_address": "GPS place", "exif_gps": "GPS", "source_url": "Web address"}


def site_records(files):
    found = {}
    for row in files:
        record = json.loads(row["wordpress_json"] or "null")
        if record:
            found.setdefault(record["id"], record)
    return list(found.values())


def site_rows(records, details, clues, places):
    """Each thing the website knew, and what it was used for."""
    named = {}
    for clue in clues:
        if clue["place_id"] in places and clue["source"] in SITE_CLUES:
            named.setdefault(SITE_CLUES[clue["source"]], places[clue["place_id"]]["name"])
    rows = []

    def add(label, value, use, used=True):
        if label in named:
            use = f"{use}. " if use else ""
            use, used = f"{use}Points to {named[label]}", True
        rows.append({"label": label, "value": value, "use": use, "used": used})

    for field, label in TEXTS:
        values = [record.get(field) for record in records if (record.get(field) or "").strip()]
        useful = next((value for value in map(clean, values) if value), None)
        detail = details.get(field)
        if useful and detail and detail["source"] == "Website":
            add(label, detail["value"], f"Kept as the {label.lower()}")
        elif useful:
            add(label, useful, "You wrote a new one" if detail and detail["source"] == "You" else "Given to the AI", True)
        elif values:
            add(label, values[0], "Not used, it is only a file name", False)
        elif field != "description":
            use = ("Empty on the website. The AI wrote one" if (detail or {}).get("draft") else
                   f"Empty on the website. Taken from: {detail['source'].lower()}" if detail else "Empty on the website")
            add(label, None, use, bool(detail))
    pages = [record["uploaded_to"] for record in records if record.get("uploaded_to")]
    if pages:
        add("Uploaded for page", pages[0]["title"] or pages[0]["source_page"], "Tells which trip it belongs to")
    shown = {usage["source_page"]: usage for record in records for usage in record.get("usages") or []
             if usage.get("source_page")}
    if shown:
        titles = [clean(usage.get("title")) or url for url, usage in shown.items()]
        add("Shown on page", ", ".join(titles[:3]) + (f" and {len(titles) - 3} more" if len(titles) > 3 else ""),
            "Goes in your report with the photo")
    sites = [*pages, *shown.values()]
    keywords = list(dict.fromkeys(page["focus"] for page in sites if page.get("focus")))
    if keywords:
        add("Page keyword", ", ".join(keywords[:3]), "Given to the AI")
    terms = list(dict.fromkeys(term for page in sites for term in page.get("terms") or []))
    if terms:
        add("Page categories", ", ".join(terms[:6]), "Given to the AI")
    for name, value in (item for record in records for item in (record.get("extra") or {}).items()):
        if value not in (None, ""):
            add(name.replace("_", " ").capitalize(), str(value), "Given to the AI")
    for field, label in CAMERA:
        if (details.get(field) or {}).get("source") == "Website":
            add(label, details[field]["value"], "Missing in the file, so taken from the website")
    if "uploaded" in details:
        add("Uploaded on", details["uploaded"]["value"], "Shown with the photo")
    return rows


def disagreement(clues, places):
    """The treks that strong clues name, when they do not name the same one."""
    treks = {trek_for(clue["place_id"], places) for clue in clues if clue["place_id"] in places and clue["strength"] >= 2}
    names = sorted(places[trek]["name"] for trek in treks if trek)
    return names if len(names) > 1 else []


def other_rows(details, clues, places, original):
    rows = []
    for source, label in OTHER_CLUES.items():
        found = sorted((clue for clue in clues if clue["source"] == source),
                       key=lambda clue: (clue["path"] != original, clue["path"]))
        best = next((clue for clue in found if clue["place_id"] in places), found[0] if found else None)
        if best:
            place = places.get(best["place_id"])
            rows.append({"label": label, "value": best["raw_text"], "used": bool(place),
                         "use": f"Points to {place['name']}" if place else "Names no known place"})
    for field, label in CAMERA:
        if (details.get(field) or {}).get("source") == "Photo data (EXIF)":
            rows.append({"label": label, "value": details[field]["value"], "use": "Shown with the photo", "used": True})
    return rows


def evidence_page(db, params):
    require_scanned(db)
    places = place_map(db)
    site_only = params.get("site", ["1"])[0] == "1"
    offset = max(0, int(params.get("offset", ["0"])[0]))
    photos, with_site, counts, kept = [], 0, {}, {"text": 0, "place": 0, "camera": 0}
    for (group_id, original) in db.execute("SELECT id,original_file FROM photo_groups WHERE active ORDER BY original_file").fetchall():
        group = group_row(db, group_id)
        records = site_records(group_files(db, group_id, original))
        clues = get_clues(db, group) if group["evidence_version"] else []
        details = merged_details(db, group)["details"]
        rows = site_rows(records, details, clues, places) if records else []
        with_site += bool(records)
        for label in {row["label"] for row in rows if row["value"] and not row["use"].startswith("Not used")}:
            counts[label] = counts.get(label, 0) + 1
        kept["text"] += any(row["use"].startswith("Kept") for row in rows)
        kept["place"] += any("Points to" in row["use"] for row in rows)
        kept["camera"] += any("so taken from the website" in row["use"] for row in rows)
        if records or not site_only:
            photos.append({"group_id": group_id, "path": original, "title": (details.get("title") or {}).get("value")
                           or original.rsplit("/", 1)[-1], "site": rows, "disagree": disagreement(clues, places), "other": other_rows(details, clues, places, original)})
    photos.sort(key=lambda photo: -sum(bool(row["value"]) and row["used"] for row in photo["site"]))
    order = [label for _, label in TEXTS] + ["Uploaded for page", "Shown on page", "Page keyword", "Page categories",
                                             *(label for _, label in CAMERA)]
    return {"photos": with_site, "all": db.execute("SELECT count(*) FROM photo_groups WHERE active").fetchone()[0],
            "total": len(photos), "offset": offset, "size": PAGE, "used": kept,
            "fields": [[label, counts[label]] for label in order if label in counts], "items": photos[offset:offset + PAGE]}
