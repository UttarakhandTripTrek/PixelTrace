from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from ..identity import dump, key
from .connection import open_catalog, validate_catalog
from .schema import schema

@contextmanager
def access(path):
    path = path.resolve()
    if not path.is_file():
        raise ValueError("catalog does not exist. Run scan first.")
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as existing:
        if not existing.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive'").fetchone():
            raise ValueError("file is not a PixelTrace catalog")
        registered = existing.execute("SELECT media_root FROM archive WHERE id=1").fetchone()
        if not registered:
            raise ValueError("catalog has no registered media folder")
    validate_catalog(path, Path(registered[0]), set())
    with open_catalog(path) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("CREATE TABLE IF NOT EXISTS stage_state (stage TEXT PRIMARY KEY, revision TEXT NOT NULL)")
        refresh_ready_view(db)
        retire_earlier_choices(db)
        db.executescript(schema("catalog"))
        yield db


def refresh_ready_view(db):
    # Older catalogs release copy groups by earlier rules.
    row = db.execute("SELECT sql FROM sqlite_master WHERE type='view' AND name='workflow_ready_groups'").fetchone()
    if row and "'generated_size'" not in row[0]:
        db.execute("DROP VIEW workflow_ready_groups")


def retire_earlier_choices(db):
    """Set aside main photos that were chosen before copies were joined fully.

    Those choices often kept a file that the website had only stretched, and they would split the
    new groups. They stay in earlier_group_overrides. A catalog with photos kept separate is not touched.
    """
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "group_approvals" in tables or "group_overrides" not in tables:
        return
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS earlier_group_overrides AS SELECT * FROM group_overrides WHERE 0")
        if db.execute("SELECT 1 FROM group_overrides WHERE kind='separate'").fetchone():
            return
        db.execute("INSERT INTO earlier_group_overrides SELECT * FROM group_overrides")
        db.execute("DELETE FROM group_overrides")
        db.execute("DELETE FROM grouping_rejections")


@contextmanager
def read_catalog(path):
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        yield db


def media_root(db):
    return Path(db.execute("SELECT media_root FROM archive WHERE id = 1").fetchone()[0])


def record_run(db, step, duration_ms, report):
    with db:
        db.execute("INSERT INTO pipeline_runs(step, created_at, duration_ms, metrics_json) "
                   "VALUES (?, datetime('now'), ?, ?)", (step, duration_ms, dump(report)))


def revision(db, stage):
    row = db.execute("SELECT revision FROM stage_state WHERE stage=?", (stage,)).fetchone()
    return row["revision"] if row else None


def require_scanned(db):
    scan_revision = revision(db, "scan")
    if not scan_revision or revision(db, "scan_in_progress"):
        raise ValueError("complete the inventory with scan before continuing")
    return scan_revision


def require_grouped(db):
    if require_scanned(db) != revision(db, "group"):
        raise ValueError("run group for the current inventory before continuing")


def active_groups(db, limit):
    return db.execute("SELECT * FROM photo_groups WHERE active ORDER BY id LIMIT ?", (limit or -1,))


def current_suggestion(db, group_id):
    return db.execute(
        "SELECT s.* FROM current_suggestions c JOIN suggestions s ON s.id=c.suggestion_id "
        "JOIN photo_groups g ON g.id=c.group_id "
        "WHERE c.group_id=? AND s.evidence_version=g.evidence_version",
        (group_id,),
    ).fetchone()


def effective_decision(db, group):
    latest = db.execute(
        "SELECT * FROM decisions WHERE group_id=? AND signature=? ORDER BY id DESC LIMIT 1",
        (group["id"], group["signature"]),
    ).fetchone()
    if latest and latest["action"] == "undo":
        return latest, db.execute("SELECT * FROM decisions WHERE id=?", (latest["restores_id"],)).fetchone()
    return latest, latest
