"""Prepare available photo and archive context for the local SEO model."""

import json

from ...storage.catalog import current_suggestion, effective_decision
from ...storage.merged import archive_details, group_files
from ...storage.review import group_for_path, group_row
from ..evidence.places import trek_for


def wordpress_text(record):
    """The readable fields. The size list would only fill the prompt."""
    return {field: value for field, value in record.items() if field not in ("attachment_metadata", "uploaded_at", "sizes", "original_file", "camera") and not (field in ("uploaded_to", "extra") and not value)} if record else None


def photo_context(db, file, places):
    path = file["path"]
    info = {
        "filename_and_archive_folder": path, "width": file["width"], "height": file["height"],
        "format": file["format"], "capture_date": file["captured_at"],
        "gps": [file["gps_latitude"], file["gps_longitude"]],
        "wordpress_metadata": wordpress_text(json.loads(file["wordpress_json"] or "null")),
        "source_metadata": json.loads(file["sources_json"] or "null"),
    }
    membership = group_for_path(db, path)
    if not membership:
        return info
    group = group_row(db, membership["id"])
    details, _ = archive_details(group_files(db, group["id"], group["original_file"]))
    info["best_details_from_all_copies"] = {field: item["value"] for field, item in details.items() if field not in ("location", "uploaded", "credit")}
    _, decision = effective_decision(db, group)
    suggestion = current_suggestion(db, group["id"])
    for key, labels in (("approved_places", decision), ("suggested_places", suggestion)):
        if labels and (key != "approved_places" or decision["action"] in ("approve", "correct")):
            info[key] = {field: places[labels[field]]["name"]
                         for field in ("trek", "subject", "camera_location") if labels[field] in places}
    if any(source.get("kind") == "url_import" for source in info["source_metadata"] or ()):
        clues = db.execute(
            "SELECT place_id FROM evidence WHERE group_id=? AND version=? AND path=? "
            "AND source='source_url' AND strength>0",
            (group["id"], group["evidence_version"], path),
        )
        routes = {trek_for(row["place_id"], places) for row in clues} - {None}
        if len(routes) == 1:
            info["source_url_trek_clue"] = places[routes.pop()]["name"]
    rows = db.execute(
        "SELECT path, title, alt_text, caption, substr(context,1,600) AS context FROM usages "
        "WHERE group_id=? ORDER BY path!=?, id LIMIT 5", (group["id"], path),
    )
    info["source_pages"] = [dict(row) for row in rows]
    return info
