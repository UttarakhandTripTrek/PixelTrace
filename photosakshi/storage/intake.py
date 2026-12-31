"""Read existing archive metadata for a comparison without writing to the catalog."""

from .catalog import media_root, revision


def archive_records(db, archive):
    if db is None:
        return {}
    if media_root(db) != archive:
        raise ValueError("the configured catalog belongs to a different archive")
    records = {row["path"]: dict(row) for row in db.execute("SELECT * FROM files")}
    scan_revision = revision(db, "scan")
    if (not scan_revision or scan_revision != revision(db, "group")
            or revision(db, "scan_in_progress")):
        return records
    for row in db.execute(
        "SELECT m.path, g.id, g.original_file FROM group_members m "
        "JOIN photo_groups g ON g.id=m.group_id WHERE g.active"
    ):
        records[row["path"]].update(group_id=row["id"], original_file=row["original_file"])
    return records


def has_feature_cache(db):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_features'"
    ).fetchone() is not None
