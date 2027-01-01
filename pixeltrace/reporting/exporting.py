import csv
from io import StringIO
from pathlib import Path
import tempfile

from ..identity import dump
from ..storage.catalog import effective_decision, media_root, require_grouped
from ..storage.grouping_review import ready_groups
from ..storage.review import group_row
from ..storage.reports import cited_evidence, copy_count, original_for_group, place_names
from ..agents.evidence.rules import FIELDS
from ..storage.approvals import sort_buckets
from ..storage.merged import TEXTS, merged_details
from ..agents.grouping.vision import image_bytes, load_photo

# The names in the exported files.
COLUMNS = {"trek": "main_place", "camera_location": "camera_location", "subject": "subject"}
DETAILS = (*TEXTS, "taken", "camera", "exposure", "location", "place", "credit", "uploaded", "uploaded_to")


def export_records(db, limit=None, public=False):
    require_grouped(db)
    names = place_names(db)
    records = []
    for group in ready_groups(db):
        _, decision = effective_decision(db, group)
        if not decision or decision["action"] not in ("approve", "correct"):
            continue
        if public and (not decision["public_release"] or decision["rights"] == "unknown"
                       or decision["people"] not in ("none", "consented")):
            continue
        evidence = []
        for clue in cited_evidence(db, decision["suggestion_id"]):
            if not public or clue["source"] in ("caption", "description", "alt_text", "page_title"):
                evidence.append({"source": clue["source"], "text": clue["raw_text"],
                                 **({"path": clue["path"]} if not public else {})})
        copies = copy_count(db, group["id"])
        record = {
            "group_id": group["id"],
            "original_file": f"{group['id']}.jpg" if public else group["original_file"],
            "copies": copies,
            **{COLUMNS[field]: names.get(decision[field], "unknown") for field in FIELDS},
            "status": "verified",
            "verified_on": decision["decided_at"],
            "evidence": evidence,
            "rights": decision["rights"],
            "public_release": bool(decision["public_release"]),
        }
        if not public:
            merged = merged_details(db, group)
            values = {field: item["value"] for field, item in merged["details"].items()}
            record.update(verified_by=decision["actor"], basis=decision["basis"],
                          **{field: values.get(field) for field in DETAILS}, tags=merged["tags"],
                          website_ids=merged["attachment_ids"], pages=merged["pages"], sizes=merged["sizes"])
        records.append(record)
        if limit and len(records) >= limit:
            break
    return records


def output_path(db, path):
    destination = path.resolve()
    if destination.is_relative_to(media_root(db)):
        raise ValueError("output must be outside the media folder")
    if destination.exists():
        raise ValueError(f"output already exists: {destination}")
    return destination


def emit_images(db, records, path):
    destination = output_path(db, path)
    root = media_root(db)
    with tempfile.TemporaryDirectory(prefix=".pixeltrace-", dir=destination.parent) as temp:
        staged = Path(temp) / "images"
        staged.mkdir()
        for record in records:
            row = original_for_group(db, record["group_id"])
            with load_photo(root, row) as image:
                (staged / record["original_file"]).write_bytes(image_bytes(image))
        staged.rename(destination)


def render_csv(records):
    columns = ["group_id", "original_file", "copies", *COLUMNS.values(), *DETAILS, "tags", "website_ids", "pages", "sizes",
               "status", "verified_by", "verified_on", "basis", "evidence", "rights", "public_release"]
    lists = ("tags", "website_ids", "pages", "sizes", "evidence")
    return write_csv(columns, ({**record, **{field: dump(record[field]) for field in lists if field in record}}
                               for record in records))


def rejected_files(db):
    """Every file of the rejected photos, for deleting them from the server later."""
    require_grouped(db)
    rows = []
    for group_id in sort_buckets(db)["rejected"]:
        group = group_row(db, group_id)
        merged = merged_details(db, group)
        rows += [{"file": size["path"], "url": size["url"], "main_file": group["original_file"],
                  "website_ids": " ".join(map(str, merged["attachment_ids"])), "bytes": size["bytes"],
                  "uploaded_for_page": merged["details"].get("uploaded_to", {}).get("value", ""),
                  "used_on_pages": " ".join(page["url"] for page in merged["pages"])} for size in merged["sizes"]]
    return rows


def render_rejected(rows):
    return write_csv(["file", "url", "main_file", "website_ids", "bytes", "uploaded_for_page", "used_on_pages"], rows)


def render_sizes(records):
    """One line for every file, so that each size carries the details of its main photo."""
    columns = ["file", "url", "width", "height", "main_file", "is_main", *DETAILS, "tags", *COLUMNS.values()]
    return write_csv(columns, (
        {"file": size["path"], "url": size["url"], "width": size["width"], "height": size["height"],
         "main_file": record["original_file"], "is_main": size["path"] == record["original_file"],
         "tags": ", ".join(record["tags"]), **{field: record[field] for field in (*DETAILS, *COLUMNS.values())}}
        for record in records for size in record["sizes"]))


def write_csv(columns, rows):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    for row in rows:
        # Spreadsheet applications can interpret exported cell text as formulas.
        for field, value in row.items():
            if isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                           or value.lstrip().startswith(("=", "+", "-", "@"))):
                row[field] = "'" + value
        writer.writerow(row)
    return buffer.getvalue()
