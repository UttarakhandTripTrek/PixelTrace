"""Release only singletons and explicitly chosen main photos to the pipeline."""


def ready_groups(db, limit=None):
    return db.execute("SELECT * FROM workflow_ready_groups ORDER BY id LIMIT ?", (limit or -1,))


def ready_files(db):
    return list(db.execute("SELECT f.* FROM workflow_ready_groups g JOIN files f ON f.path=g.original_file "
                           "JOIN latest_inventory i ON i.path=f.path ORDER BY f.path"))


def is_ready(db, group_id):
    return db.execute("SELECT 1 FROM workflow_ready_groups WHERE id=?", (group_id,)).fetchone() is not None


def ready_count(db):
    return db.execute("SELECT count(*) FROM workflow_ready_groups").fetchone()[0]


def rejected_copies(db):
    return [dict(row) for row in db.execute(
        "SELECT r.path,r.main_path,g.id AS group_id, selected.id AS main_group FROM grouping_rejections r "
        "JOIN files f ON f.path=r.path AND f.sha256=r.sha256 "
        "JOIN group_members m ON m.path=r.path JOIN photo_groups g ON g.id=m.group_id AND g.active "
        "LEFT JOIN files original ON original.path=r.main_path AND original.sha256=r.main_sha256 "
        "LEFT JOIN photo_groups selected ON selected.original_file=original.path AND selected.active "
        "ORDER BY r.main_path,r.path"
    )]


def save_primary(db, group_id, path):
    files = dict(db.execute("SELECT f.path,f.sha256 FROM group_members m JOIN files f USING(path) WHERE m.group_id=?",
                            (group_id,)))
    if len(files) < 2 or path not in files:
        raise ValueError("Choose a main photo from this copy group.")
    db.execute("DELETE FROM grouping_rejections WHERE path=? AND sha256=?", (path, files[path]))
    db.executemany(
        "INSERT INTO grouping_rejections VALUES (?,?,?,?) ON CONFLICT(path,sha256) "
        "DO UPDATE SET main_path=excluded.main_path,main_sha256=excluded.main_sha256",
        [(other, sha, path, files[path]) for other, sha in files.items() if other != path],
    )
    return list(files)
