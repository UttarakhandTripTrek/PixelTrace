"""Store per-image descriptions and per-file SEO drafts."""

from contextlib import closing, contextmanager
from collections import defaultdict
import json
import sqlite3

from ..identity import dump

CONTENT_FIELDS = """
coalesce(o.description, d.description) AS description,
CASE WHEN o.description IS NOT NULL THEN 'Edited by reviewer' ELSE d.model END AS vision_model,
CASE WHEN o.seo_json IS NOT NULL THEN 'Edited by reviewer' ELSE s.model END AS seo_model,
coalesce(o.seo_json, s.metadata_json) AS metadata_json, c.estimates_json, o.revision AS edit_revision
"""
CONTENT_JOINS = """
LEFT JOIN photo_descriptions d ON d.sha256=f.sha256
LEFT JOIN photo_conditions c ON c.sha256=f.sha256
LEFT JOIN photo_seo s ON s.path=f.path AND s.sha256=f.sha256 AND s.description_revision=d.revision
LEFT JOIN photo_detail_edits o ON o.path=f.path AND o.sha256=f.sha256
"""

@contextmanager
def write_content(db_path):
    # Content rows use short SQLite transactions alongside the archive stages.
    with closing(sqlite3.connect(db_path, timeout=30)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def description(db, sha256):
    return db.execute("SELECT * FROM photo_descriptions WHERE sha256=?", (sha256,)).fetchone()


def seo_draft(db, path):
    return db.execute("SELECT * FROM photo_seo WHERE path=?", (path,)).fetchone()


def conditions(db, sha256):
    return db.execute("SELECT * FROM photo_conditions WHERE sha256=?", (sha256,)).fetchone()


def save_conditions(db_path, sha256, revision, estimates):
    with write_content(db_path) as db:
        db.execute("INSERT OR REPLACE INTO photo_conditions VALUES (?,?,?)",
                   (sha256, revision, dump(estimates)))


def save_description(db_path, sha256, revision, model, text):
    with write_content(db_path) as db:
        db.execute("INSERT OR REPLACE INTO photo_descriptions VALUES (?,?,?,?)",
                   (sha256, revision, model, text))


def save_seo(db_path, file, revision, scene, model, metadata):
    with write_content(db_path) as db:
        db.execute("INSERT OR REPLACE INTO photo_seo VALUES (?,?,?,?,?,?)", (
            file["path"], file["sha256"], revision, scene["revision"], model, dump(metadata),
        ))


def group_content(db, group_id):
    rows = db.execute(
        f"SELECT f.path, {CONTENT_FIELDS} FROM group_members m JOIN files f USING(path) "
        + CONTENT_JOINS + "WHERE m.group_id=? ORDER BY m.relation != 'original',f.path", (group_id,),
    )
    return [_content(row) for row in rows]


def file_content(db, path, sha256):
    row = db.execute(f"SELECT f.path, {CONTENT_FIELDS} FROM files f " + CONTENT_JOINS
                     + "WHERE f.path=? AND f.sha256=?", (path, sha256)).fetchone()
    return _content(row) if row else None


def _content(row):
    return dict(path=row["path"], description=row["description"], vision_model=row["vision_model"],
                seo_model=row["seo_model"], seo=json.loads(row["metadata_json"] or "null"),
                conditions=json.loads(row["estimates_json"] or "null"), edit_revision=row["edit_revision"])


def review_content(db):
    content = defaultdict(list)
    rows = db.execute(f"SELECT m.group_id, {CONTENT_FIELDS} FROM group_members m JOIN files f USING(path) "
                      + CONTENT_JOINS + "JOIN photo_groups g ON g.id=m.group_id AND g.active")
    for row in rows:
        content[row["group_id"]].append((
            row["description"] or "", json.loads(row["metadata_json"] or "{}"),
            json.loads(row["estimates_json"] or "{}"),
        ))
    return content
