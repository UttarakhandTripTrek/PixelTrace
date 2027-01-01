"""Keep choices for comparisons between two distinct archive files."""

from collections import defaultdict


def reviewed_neighbors(db):
    return pair_neighbors(db.execute(
        "SELECT r.first_path,r.second_path FROM similar_photo_choices r "
        "JOIN files a ON a.path=r.first_path AND a.sha256=r.first_sha256 "
        "JOIN files b ON b.path=r.second_path AND b.sha256=r.second_sha256"
    ))


def separate_neighbors(db):
    return pair_neighbors(db.execute("SELECT first_path,second_path FROM current_keep_both"))


def pair_neighbors(pairs):
    neighbors = defaultdict(set)
    for left, right in pairs:
        neighbors[left].add(right)
        neighbors[right].add(left)
    return neighbors


def save_choice(db, path, candidate, source_sha256, candidate_sha256, choice):
    if choice not in ("left", "right", "both"):
        raise ValueError("Choose the left photo, right photo, or both.")
    pair = db.execute(
        "SELECT a.sha256 AS source_sha256,b.sha256 AS candidate_sha256 FROM unsure_matches u "
        "JOIN files a ON a.path=u.path JOIN files b ON b.path=u.candidate "
        "JOIN group_members ma ON ma.path=u.path JOIN photo_groups ga ON ga.id=ma.group_id AND ga.active "
        "JOIN group_members mb ON mb.path=u.candidate JOIN photo_groups gb ON gb.id=mb.group_id AND gb.active "
        "AND ga.id!=gb.id "
        "WHERE u.path=? AND u.candidate=?", (path, candidate),
    ).fetchone()
    if pair is None or tuple(pair) != (source_sha256, candidate_sha256):
        raise ValueError("This comparison changed. Reopen it before saving.")
    first, second = sorted(((path, source_sha256), (candidate, candidate_sha256)))
    if choice != "both" and db.execute(
        "SELECT 1 FROM current_keep_both WHERE first_path=? AND second_path=?", (first[0], second[0])
    ).fetchone():
        raise ValueError("These photos have already been kept separate.")
    selected = {"left": path, "right": candidate, "both": None}[choice]
    db.execute(
        "INSERT INTO similar_photo_choices VALUES (?,?,?,?,?) "
        "ON CONFLICT(first_path,second_path) DO UPDATE SET "
        "first_sha256=excluded.first_sha256,second_sha256=excluded.second_sha256,"
        "selected_path=excluded.selected_path",
        (first[0], second[0], first[1], second[1], selected),
    )
