"""Save reviewer edits without replacing generated content or approval records."""

from ..agents.seo.worker import SeoMetadata
from ..identity import dump, key
from ..storage.catalog import require_grouped
from ..storage.content import file_content
from ..storage.review import group_row, member_for_path


def update_details(db, payload):
    require_grouped(db)
    group = group_row(db, payload["group_id"])
    file = member_for_path(db, group["id"], payload["path"])
    if group["signature"] != payload.get("signature") or file is None:
        raise ValueError("This group changed. Reopen the photo before editing details.")
    current = file_content(db, file["path"], file["sha256"])
    if current["edit_revision"] != payload.get("edit_revision"):
        raise ValueError("Another edit was saved. Reopen the photo before editing details.")
    description = payload.get("description")
    if description is not None:
        if not isinstance(description, str) or len(description) > 4000:
            raise ValueError("Write a description of up to 4,000 characters.")
        description = description.strip() or None
    raw_seo = payload.get("seo")
    drafted = {"title": None, **current["seo"]} if current["seo"] else None
    if raw_seo is not None and drafted and "title" not in raw_seo:
        raw_seo = {**raw_seo, "title": drafted["title"]}
    seo = SeoMetadata.model_validate(raw_seo).model_dump() if raw_seo is not None else None
    # Preserve existing overrides for fields the reviewer did not change.
    old = db.execute("SELECT description, seo_json FROM photo_detail_edits WHERE path=? AND sha256=?",
                     (file["path"], file["sha256"])).fetchone()
    saved_description = description
    saved_seo = dump(seo) if seo is not None else None
    if description == current["description"]:
        saved_description = old["description"] if old else None
    if seo == drafted:
        saved_seo = old["seo_json"] if old else None
    revision = key(current["edit_revision"], saved_description, saved_seo)
    db.execute("INSERT OR REPLACE INTO photo_detail_edits VALUES (?,?,?,?,?)",
               (file["path"], file["sha256"], revision, saved_description, saved_seo))
    return file_content(db, file["path"], file["sha256"])
