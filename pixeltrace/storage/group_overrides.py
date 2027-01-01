"""Persist a reviewer's grouping choices against a specific file revision."""

from .inventory import file_record


def overrides(db):
    return list(db.execute("SELECT path,sha256,keeper,keeper_sha256,kind FROM group_overrides"))


def assign(db, paths, keeper, *, separate=False):
    if not paths:
        return
    canonical = file_record(db, keeper)
    records = [file_record(db, path) for path in paths]
    if canonical is None or any(row is None for row in records):
        raise ValueError("a photo in this group is no longer in the catalog")
    values = [
        (row["path"], row["sha256"], keeper, canonical["sha256"],
         "separate" if separate else "keeper" if row["path"] == keeper else "member")
        for row in records
    ]
    db.executemany(
        "INSERT INTO group_overrides(path,sha256,keeper,keeper_sha256,kind) VALUES (?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, keeper=excluded.keeper, "
        "keeper_sha256=excluded.keeper_sha256, kind=excluded.kind", values,
    )
