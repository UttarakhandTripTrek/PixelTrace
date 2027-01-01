"""Read and record catalog export and evaluation data."""

import json

from ..identity import dump


def place_names(db):
    return {row["id"]: row["name"] for row in db.execute("SELECT id,name FROM places")}


def cited_evidence(db, suggestion_id):
    if not suggestion_id:
        return
    suggestion = db.execute("SELECT evidence_ids FROM suggestions WHERE id=?", (suggestion_id,)).fetchone()
    for evidence_id in json.loads(suggestion["evidence_ids"]):
        row = db.execute("SELECT source,raw_text,path FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        if row:
            yield row


def copy_count(db, group_id):
    return db.execute("SELECT count(*)-1 FROM group_members WHERE group_id=?", (group_id,)).fetchone()[0]


def original_for_group(db, group_id):
    return db.execute("SELECT f.* FROM photo_groups g JOIN files f ON f.path=g.original_file "
                      "WHERE g.id=?", (group_id,)).fetchone()


def active_paths(db):
    return dict(db.execute(
        "SELECT path,group_id FROM group_members m JOIN photo_groups g ON g.id=m.group_id WHERE g.active"
    ))


def latest_model_suggestion(db, group):
    return db.execute(
        "SELECT * FROM suggestions WHERE group_id=? AND evidence_version=? "
        "AND mode='agent' AND model_version!='none' ORDER BY rowid DESC LIMIT 1",
        (group["id"], group["evidence_version"]),
    ).fetchone()


def stage_runs(db):
    return [dict(row) for row in db.execute("SELECT step,created_at,duration_ms FROM pipeline_runs ORDER BY id")]


def save_evaluation(db, suite, report):
    with db:
        db.execute("INSERT INTO eval_runs(suite,set_version,set_sha256,created_at,report_json) "
                   "VALUES (?,?,?,datetime('now'),?)", (suite, report["set_version"], report["set_sha256"], dump(report)))
