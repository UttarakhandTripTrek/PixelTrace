"""Paginated views of duplicate groups and approved photos."""

import json

from .approvals import approval_totals
from .grouping_review import ready_count

DECIDED = """
FROM photo_groups g
JOIN decisions latest ON latest.id=(
    SELECT id FROM decisions WHERE group_id=g.id AND signature=g.signature ORDER BY id DESC LIMIT 1
)
JOIN decisions approved ON approved.id=CASE WHEN latest.action='undo' THEN latest.restores_id ELSE latest.id END
WHERE g.active
"""
APPROVED = DECIDED + " AND approved.action IN ('approve','correct')"


def approved_ids(db, limit, offset):
    total = db.execute("SELECT count(*) " + APPROVED).fetchone()[0]
    rows = db.execute("SELECT g.id " + APPROVED + " ORDER BY approved.id DESC LIMIT ? OFFSET ?", (limit, offset))
    return total, [row[0] for row in rows]


def duplicate_ids(db, limit, offset):
    grouped = (
        "FROM group_members m JOIN photo_groups g ON g.id=m.group_id WHERE g.active "
        "GROUP BY g.id HAVING count(*) > 1"
    )
    total = db.execute("SELECT count(*) FROM (SELECT g.id " + grouped + ")").fetchone()[0]
    rows = db.execute("SELECT g.id " + grouped + " ORDER BY g.id IN (SELECT id FROM workflow_ready_groups),g.original_file "
                      "LIMIT ? OFFSET ?", (limit, offset))
    return total, [row[0] for row in rows]


def possible_pairs(db, limit, offset):
    query = (
        "FROM unresolved_similarity u "
        "JOIN group_members src ON src.path=u.path "
        "JOIN photo_groups sg ON sg.id=src.group_id AND sg.active "
        "JOIN group_members dst ON dst.path=u.candidate "
        "JOIN photo_groups dg ON dg.id=dst.group_id AND dg.active "
        "JOIN files a ON a.path=u.path JOIN files b ON b.path=u.candidate "
        "LEFT JOIN similar_photo_choices r ON r.first_path=min(u.path,u.candidate) "
        "AND r.second_path=max(u.path,u.candidate) "
        "AND r.first_sha256=CASE WHEN u.path<u.candidate THEN a.sha256 ELSE b.sha256 END "
        "AND r.second_sha256=CASE WHEN u.path<u.candidate THEN b.sha256 ELSE a.sha256 END "
        "WHERE sg.id!=dg.id"
    )
    total = db.execute("SELECT count(*) " + query).fetchone()[0]
    rows = db.execute(
        "SELECT u.*, sg.id AS source_group, dg.id AS candidate_group, sg.signature, "
        "a.sha256 AS source_sha256,b.sha256 AS candidate_sha256,"
        "CASE WHEN r.first_path IS NULL THEN NULL WHEN r.selected_path IS NULL THEN 'both' "
        "WHEN r.selected_path=u.path THEN 'left' ELSE 'right' END AS choice " + query +
        " ORDER BY u.path,u.candidate LIMIT ? OFFSET ?", (limit, offset),
    )
    return total, [dict(row) for row in rows]


def group_data(db, group_id):
    files = [file_data(row) for row in db.execute(
        "SELECT f.* FROM files f JOIN group_members m USING(path) WHERE m.group_id=? ORDER BY f.path", (group_id,)
    )]
    usages = [dict(row) for row in db.execute("SELECT * FROM usages WHERE group_id=? ORDER BY id", (group_id,))]
    return {"files": files, "source_usages": usages}


def file_data(row):
    file = {name: value for name, value in dict(row).items() if name != "fingerprint"}
    for name in ("exif_json", "wordpress_json", "sources_json"):
        file[name.removesuffix("_json")] = json.loads(file.pop(name, None) or "null")
    return file


def review_totals(db):
    active = db.execute("SELECT count(*) FROM photo_groups WHERE active").fetchone()[0]
    counts = dict(db.execute("SELECT approved.action,count(*) " + DECIDED + " GROUP BY approved.action"))
    ready = ready_count(db)
    decided_ready = db.execute("SELECT count(*) " + DECIDED
                               + " AND g.id IN (SELECT id FROM workflow_ready_groups)").fetchone()[0]
    rejected_before_review = db.execute(
        "SELECT count(*) FROM grouping_rejections r JOIN files f ON f.path=r.path AND f.sha256=r.sha256 "
        "JOIN latest_inventory i ON i.path=f.path"
    ).fetchone()[0]
    possible, unresolved = db.execute(
        "SELECT (SELECT count(*) FROM unresolved_similarity), "
        "(SELECT count(*) FROM (SELECT path FROM unresolved_similarity UNION SELECT candidate FROM unresolved_similarity))"
    ).fetchone()
    return {"approved": counts.get("approve", 0) + counts.get("correct", 0),
            "rejected": counts.get("reject", 0), "skipped": counts.get("skip", 0),
            "grouping_rejected": rejected_before_review, "held_groups": active - ready,
            "ready_groups": ready, "waiting_review": ready - decided_ready, "reviewed_ready": decided_ready,
            "possible_copies": possible, "unresolved_files": unresolved,
            **approval_totals(db)}
