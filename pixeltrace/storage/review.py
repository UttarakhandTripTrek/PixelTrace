"""SQLite records used by review and image endpoints."""

from .approvals import APPROVED


def group_row(db, group_id):
    group = db.execute("SELECT * FROM photo_groups WHERE id=? AND active", (group_id,)).fetchone()
    if group is None:
        raise ValueError("photo group is not available")
    return group


def review_details(db, group_id):
    members = [dict(row) for row in db.execute(
        "SELECT m.path,m.relation,m.match_method,m.match_score,f.width,f.height, "
        "(f.gps_latitude IS NOT NULL AND f.gps_longitude IS NOT NULL) AS has_gps "
        "FROM group_members m JOIN files f USING(path) WHERE m.group_id=? "
        "ORDER BY relation != 'original',path", (group_id,),
    )]
    unsure = [dict(row) for row in db.execute(
        "SELECT u.path,u.candidate,u.method,u.score, src.group_id AS source_group, "
        "dst.group_id AS candidate_group FROM unresolved_similarity u "
        "JOIN group_members src ON src.path=u.path JOIN photo_groups sg ON sg.id=src.group_id AND sg.active "
        "JOIN group_members dst ON dst.path=u.candidate JOIN photo_groups dg ON dg.id=dst.group_id AND dg.active "
        "WHERE src.group_id=? OR dst.group_id=? ORDER BY u.path,u.candidate",
        (group_id, group_id),
    )]
    usage = db.execute("SELECT page_url,title FROM usages WHERE group_id=? AND page_url != '' "
                       "ORDER BY page_url LIMIT 1", (group_id,)).fetchone()
    return members, unsure, usage



def group_for_path(db, path):
    return db.execute(
        "SELECT g.id FROM group_members m JOIN photo_groups g ON g.id=m.group_id "
        "WHERE g.active AND m.path=?", (path,),
    ).fetchone()


def member_for_path(db, group_id, path):
    return db.execute(
        "SELECT f.* FROM files f JOIN group_members m USING(path) WHERE m.group_id=? AND f.path=?",
        (group_id, path),
    ).fetchone()


def check_completed(db, check_id):
    return db.execute("SELECT 1 FROM review_checks WHERE check_id=?", (check_id,)).fetchone()


def complete_check(db, check_id, group_id, action):
    with db:
        db.execute("INSERT OR IGNORE INTO review_checks VALUES (?,?,?,datetime('now'))",
                   (check_id, group_id, action))


def append_decision(db, group, suggestion, current, restores_id, action, actor,
                    decided_at, basis, labels, rights, people, release):
    db.execute(
        "INSERT INTO decisions(group_id,signature,suggestion_id,previous_id,restores_id,"
        "action,actor,decided_at,basis,trek,camera_location,subject,rights,people,public_release) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (group["id"], group["signature"], suggestion["id"] if suggestion else None,
         current["id"] if current else None, restores_id, action, actor,
         decided_at, basis, *labels, rights, people, int(release)),
    )


def undecided_groups(db, *, approved_only=False):
    """Released photos with a finished place suggestion and no current decision."""
    return db.execute(
        "SELECT g.id,s.trek,s.reason FROM workflow_ready_groups g "
        "JOIN current_suggestions c ON c.group_id=g.id "
        "JOIN suggestions s ON s.id=c.suggestion_id AND s.evidence_version=g.evidence_version "
        "LEFT JOIN decisions d ON d.id=(SELECT id FROM decisions WHERE group_id=g.id AND signature=g.signature "
        "ORDER BY id DESC LIMIT 1) "
        "WHERE (d.id IS NULL OR (d.action='undo' AND d.restores_id IS NULL)) "
        + (f"AND {APPROVED} " if approved_only else "") + "ORDER BY g.original_file"
    ).fetchall()
