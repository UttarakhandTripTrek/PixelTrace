"""Main photos that a reviewer approved, and the photos that still need a look."""

from collections import defaultdict

from ..identity import key
from .grouping_review import held_ids

# The decision that holds now. An undo brings back the one before it.
DECISION = ("coalesce((SELECT CASE WHEN x.action='undo' THEN (SELECT p.action FROM decisions p WHERE p.id=x.restores_id) "
            "ELSE x.action END FROM decisions x WHERE x.group_id=g.id AND x.signature=g.signature "
            "ORDER BY x.id DESC LIMIT 1),'')")
# A decision made before approvals existed also counts as an approval.
APPROVED = (f"(EXISTS(SELECT 1 FROM group_approvals a WHERE a.signature=g.signature) OR {DECISION} "
            "IN ('approve','correct','skip'))")


def similar_sets(db):
    """Sets of photos that look the same but were not joined for certain."""
    links = defaultdict(set)
    for left, right in db.execute(
        "SELECT DISTINCT a.id,b.id FROM unresolved_similarity u "
        "JOIN group_members ma ON ma.path=u.path JOIN photo_groups a ON a.id=ma.group_id AND a.active "
        "JOIN group_members mb ON mb.path=u.candidate JOIN photo_groups b ON b.id=mb.group_id AND b.active "
        f"WHERE a.id!=b.id AND {DECISION.replace('g.', 'a.')}!='reject' AND {DECISION.replace('g.', 'b.')}!='reject'"
    ):
        links[left].add(right)
        links[right].add(left)
    sets, seen = [], set()
    for start in sorted(links):
        if start in seen:
            continue
        found, queue = set(), [start]
        while queue:
            group = queue.pop()
            if group not in found:
                found.add(group)
                queue.extend(links[group] - found)
        seen |= found
        sets.append(sorted(found))
    return sets


# Approved in the sorting step, and without a decision about its details.
TO_CONFIRM = (APPROVED + " AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.id=(SELECT id FROM decisions "
              "WHERE group_id=g.id AND signature=g.signature ORDER BY id DESC LIMIT 1) "
              "AND NOT (d.action='undo' AND d.restores_id IS NULL))")


def sort_buckets(db):
    """Every group of photos under the one thing it waits for."""
    similar = similar_sets(db)
    unsure = {group for found in similar for group in found}
    held = set(held_ids(db))
    buckets = {"similar": similar, "choose": [], "copies": [], "single": [], "done": [], "rejected": []}
    for group_id, approved, decision, size in db.execute(
        f"SELECT g.id,{APPROVED},{DECISION},(SELECT count(*) FROM group_members m WHERE m.group_id=g.id) "
        "FROM photo_groups g WHERE g.active ORDER BY g.original_file"
    ):
        if decision == "reject":
            buckets["rejected"].append(group_id)
            continue
        if group_id in unsure:
            continue
        buckets["choose" if group_id in held else "done" if approved
                else "copies" if size > 1 else "single"].append(group_id)
    return buckets


def approval_totals(db):
    buckets = sort_buckets(db)
    return {"to_sort": sum(len(buckets[name]) for name in ("similar", "choose", "copies", "single")),
            "sorted": len(buckets["done"]),
            "to_confirm": db.execute(
                f"SELECT count(*) FROM workflow_ready_groups g WHERE {TO_CONFIRM}").fetchone()[0]}


def approve_signature(db, signature):
    db.execute("INSERT OR IGNORE INTO group_approvals VALUES (?,datetime('now'))", (signature,))


def withdraw(db, signature):
    db.execute("DELETE FROM group_approvals WHERE signature=?", (signature,))


def keep_apart(db, groups):
    """Record that the photos of these groups are different, so they are not compared again."""
    marks = ",".join("?" * len(groups))
    db.execute(
        "INSERT OR REPLACE INTO similar_photo_choices "
        "SELECT min(u.path,u.candidate),max(u.path,u.candidate),"
        "CASE WHEN u.path<u.candidate THEN a.sha256 ELSE b.sha256 END,"
        "CASE WHEN u.path<u.candidate THEN b.sha256 ELSE a.sha256 END,NULL "
        "FROM unresolved_similarity u JOIN files a ON a.path=u.path JOIN files b ON b.path=u.candidate "
        "JOIN group_members ma ON ma.path=u.path JOIN photo_groups ga ON ga.id=ma.group_id AND ga.active "
        "JOIN group_members mb ON mb.path=u.candidate JOIN photo_groups gb ON gb.id=mb.group_id AND gb.active "
        f"WHERE ga.id!=gb.id AND ga.id IN ({marks}) AND gb.id IN ({marks})", (*groups, *groups),
    )


def merge_groups(db, groups):
    """Put all photos of these groups into the first one."""
    target, *others = groups
    for other in others:
        db.execute("UPDATE group_members SET group_id=?,relation='duplicate',match_method='manual_review',match_score=1 "
                   "WHERE group_id=?", (target, other))
        db.execute("UPDATE photo_groups SET active=0 WHERE id=?", (other,))
    files = db.execute("SELECT path,sha256 FROM group_members JOIN files USING(path) WHERE group_id=?", (target,))
    # The next full grouping gives the same signature, so an approval stays valid.
    signature = key(sorted((path, sha) for path, sha in files))
    db.execute("UPDATE photo_groups SET signature=?,evidence_version=NULL WHERE id=?", (signature, target))
    db.execute("DELETE FROM unsure_matches WHERE path IN (SELECT path FROM group_members WHERE group_id=?) "
               "AND candidate IN (SELECT path FROM group_members WHERE group_id=?)", (target, target))
    return target
