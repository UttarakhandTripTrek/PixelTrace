import csv
from io import StringIO
from pathlib import Path
import tempfile

from ..identity import dump
from ..storage.catalog import effective_decision, media_root, require_grouped
from ..storage.grouping_review import ready_groups
from ..storage.reports import cited_evidence, copy_count, original_for_group, place_names
from ..agents.evidence.rules import FIELDS
from ..agents.grouping.vision import image_bytes, load_photo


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
            **{field: names.get(decision[field], "unknown") for field in FIELDS},
            "status": "verified",
            "verified_on": decision["decided_at"],
            "evidence": evidence,
            "rights": decision["rights"],
            "public_release": bool(decision["public_release"]),
        }
        if not public:
            record.update(verified_by=decision["actor"], basis=decision["basis"])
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
    with tempfile.TemporaryDirectory(prefix=".photosakshi-", dir=destination.parent) as temp:
        staged = Path(temp) / "images"
        staged.mkdir()
        for record in records:
            row = original_for_group(db, record["group_id"])
            with load_photo(root, row) as image:
                (staged / record["original_file"]).write_bytes(image_bytes(image))
        staged.rename(destination)


def render_csv(records):
    columns = ["group_id", "original_file", "copies", *FIELDS, "status", "verified_by",
               "verified_on", "basis", "evidence", "rights", "public_release"]
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    for record in records:
        row = {**record, "evidence": dump(record["evidence"])}
        # Spreadsheet applications can interpret exported cell text as formulas.
        for field, value in row.items():
            if isinstance(value, str) and (value.startswith(("\t", "\r", "\n"))
                                           or value.lstrip().startswith(("=", "+", "-", "@"))):
                row[field] = "'" + value
        writer.writerow(row)
    return buffer.getvalue()
