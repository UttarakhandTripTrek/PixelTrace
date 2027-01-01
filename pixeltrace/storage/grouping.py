"""SQLite queries and transactions for image features and groups."""

import json

from ..identity import key
from .catalog import revision


def group_key(original, sha256):
    return "g_" + key(original, sha256)[:24]


def inventory_images(db, limit):
    return list(db.execute(
        "SELECT f.* FROM latest_inventory i JOIN files f USING(path) "
        "WHERE status='decoded' ORDER BY path LIMIT ?", (limit or -1,),
    ))


def cached_features(db, sha256, version):
    return db.execute("SELECT * FROM image_features WHERE sha256=? AND version=?",
                      (sha256, version)).fetchone()


def store_features(db, sha256, version, dhash, locations, descriptors, embedding):
    with db:
        db.execute("INSERT OR IGNORE INTO image_features VALUES (?,?,?,?,?,?)",
                   (sha256, version, dhash, locations, descriptors, embedding))


def cached_comparisons(db, sha256, version):
    return dict(db.execute(
        "SELECT target_sha256,result_json FROM grouping_comparisons "
        "WHERE source_sha256=? AND version=?", (sha256, version),
    ))


def store_comparisons(db, comparisons):
    with db:
        db.executemany("INSERT OR IGNORE INTO grouping_comparisons VALUES (?,?,?,?)", comparisons)


def replace_groups(db, groups, unsure, scan_revision):
    with db:
        if revision(db, "group") != scan_revision:
            db.execute("UPDATE photo_groups SET evidence_version=NULL")
        db.execute("UPDATE photo_groups SET active=0 WHERE active")
        db.execute("DELETE FROM unsure_matches")
        db.executemany("INSERT INTO unsure_matches VALUES (?,?,?,?)",
                       unsure)
        for group_id, original, group_signature, members in groups:
            db.execute(
                "INSERT INTO photo_groups(id,original_file,signature,active) VALUES (?,?,?,1) "
                "ON CONFLICT(id) DO UPDATE SET active=1, "
                "evidence_version=CASE WHEN signature=excluded.signature THEN evidence_version ELSE NULL END,"
                "signature=excluded.signature", (group_id, original, group_signature),
            )
            db.execute("DELETE FROM group_members WHERE group_id=?", (group_id,))
            db.executemany("INSERT INTO group_members VALUES (?,?,?,?,?)",
                           [(group_id, *member) for member in members])
        db.execute("INSERT OR REPLACE INTO stage_state VALUES ('group',?)", (scan_revision,))
