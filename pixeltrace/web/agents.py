"""What each agent found, for the live workflow."""

import json

from ..storage.approvals import DECISION, TO_CONFIRM, sort_buckets
from ..storage.catalog import require_scanned
from ..storage.merged import camera, clean, location, name_from_file, taken_at
from ..storage.review import group_row

SHOWN = 12
MAIN = "FROM photo_groups g JOIN files f ON f.path=g.original_file WHERE g.active "


def one(db, query):
    return db.execute(query).fetchone()[0]


def item(path, title, text, group_id=None):
    return {"path": path, "title": title, "text": text, "group_id": group_id}


def file_name(path):
    return path.rsplit("/", 1)[-1]


def scanned(db):
    files = db.execute("SELECT f.*,g.id AS group_id " + MAIN +
                       "ORDER BY f.gps_latitude IS NULL,f.captured_at IS NULL,f.exif_json IS NULL,f.path").fetchall()
    shown = []
    for row in files[:SHOWN]:
        facts = [taken_at(row), camera(row), location(row) or "no GPS saved"]
        shown.append(item(row["path"], file_name(row["path"]), " · ".join(fact for fact in facts if fact), row["group_id"]))
    latest = "FROM files f JOIN latest_inventory i USING(path) "
    return [["Files read", one(db, "SELECT count(*) " + latest)],
            ["With camera", one(db, "SELECT count(*) " + latest + "WHERE exif_json LIKE '%\"271\"%'")],
            ["With a date", one(db, "SELECT count(*) " + latest + "WHERE captured_at IS NOT NULL")],
            ["With GPS", one(db, "SELECT count(*) " + latest + "WHERE gps_latitude IS NOT NULL")]], shown


def matched(db):
    rows = db.execute("SELECT f.path,f.wordpress_json,g.id " + MAIN + "AND f.wordpress_json IS NOT NULL").fetchall()
    records = [(path, json.loads(record), group_id) for path, record, group_id in rows]
    records.sort(key=lambda entry: (not clean(entry[1].get("alt_text")), not entry[1].get("usages"), entry[0]))
    shown = []
    for path, record, group_id in records[:SHOWN]:
        pages = len(record.get("usages") or [])
        text = [f"Alt text: {record['alt_text']}" if clean(record.get("alt_text")) else "No alt text",
                f"used on {pages} page{'' if pages == 1 else 's'}" if pages else "no page uses it"]
        shown.append(item(path, record.get("title") or file_name(path), " · ".join(text), group_id))
    return [["Files matched", one(db, "SELECT count(*) FROM files JOIN latest_inventory USING(path) "
                                      "WHERE wordpress_json IS NOT NULL OR sources_json!='[]'")],
            ["Photos matched", len(records)],
            ["With alt text", sum(bool(clean(record.get("alt_text"))) for _, record, _ in records)],
            ["With a caption", sum(bool(clean(record.get("caption"))) for _, record, _ in records)],
            ["Used on a page", sum(bool(record.get("usages")) for _, record, _ in records)]], shown


def grouped(db):
    rows = db.execute("SELECT g.original_file,g.id,count(*) AS files,sum(m.match_method IN "
                      "('generated_size','wordpress_attachment_metadata')) AS sizes FROM photo_groups g "
                      "JOIN group_members m ON m.group_id=g.id WHERE g.active GROUP BY g.id ORDER BY files DESC").fetchall()
    return [["Files", sum(row["files"] for row in rows)], ["Real photos", len(rows)],
            ["Website sizes", sum(row["sizes"] for row in rows)]], [
        item(row["original_file"], file_name(row["original_file"]),
             f"Stands for {row['files'] - 1} other files" if row["files"] > 2 else
             "Stands for 1 other file" if row["files"] == 2 else "No copies", row["id"]) for row in rows[:SHOWN]]


def evidence(db):
    rows = db.execute("SELECT g.original_file,g.id,e.raw_text,e.source,p.name FROM photo_groups g JOIN evidence e ON "
                      "e.group_id=g.id AND e.version=g.evidence_version LEFT JOIN places p ON p.id=e.place_id "
                      "WHERE g.active ORDER BY e.strength DESC,g.original_file").fetchall()
    found = {}
    for row in rows:
        if row["name"]:
            found.setdefault(row["id"], row)
    return [["Clues", len(rows)], ["Photos with a place clue", len(found)],
            ["Places from GPS", one(db, "SELECT count(*) FROM place_lookups WHERE name!=''")]], [
        item(row["original_file"], row["name"], f"“{row['raw_text'][:110]}” · {row['source'].replace('_', ' ')}", row["id"])
        for row in list(found.values())[:SHOWN]]


REASONS = {"rules_agree": "two clues agree", "agent": "decided by the AI"}


def labelled(db):
    rows = db.execute("SELECT g.original_file,g.id,s.reason,coalesce(t.name,p.name,c.name) AS name FROM photo_groups g "
                      "JOIN current_suggestions x ON x.group_id=g.id JOIN suggestions s ON s.id=x.suggestion_id "
                      "LEFT JOIN places t ON t.id=s.trek LEFT JOIN places p ON p.id=s.subject "
                      "LEFT JOIN places c ON c.id=s.camera_location WHERE g.active "
                      "ORDER BY s.reason!='agent',g.original_file").fetchall()
    named = [row for row in rows if row["name"]]
    return [["Places found", len(named)], ["By the AI", sum(row["reason"] == "agent" for row in named)],
            ["Still unknown", len(rows) - len(named)]], [
        item(row["original_file"], row["name"], f"{file_name(row['original_file'])} · "
             f"{REASONS.get(row['reason'], row['reason'].replace('_', ' '))}", row["id"]) for row in named[:SHOWN]]


def described(db):
    photos = one(db, "SELECT count(*) FROM photo_groups WHERE active")
    rows = db.execute("SELECT f.path,g.id,d.description FROM photo_descriptions d JOIN files f USING(sha256) "
                      "JOIN photo_groups g ON g.original_file=f.path AND g.active ORDER BY d.rowid DESC").fetchall()
    return [["Described", len(rows)], ["Not yet", max(0, photos - len(rows))]], [
        item(row["path"], file_name(row["path"]), row["description"], row["id"]) for row in rows[:SHOWN]]


def drafted(db):
    photos = one(db, "SELECT count(*) FROM photo_groups WHERE active")
    rows = db.execute("SELECT f.path,g.id,s.metadata_json FROM photo_seo s JOIN files f ON f.path=s.path "
                      "AND f.sha256=s.sha256 JOIN photo_groups g ON g.original_file=f.path AND g.active "
                      "ORDER BY s.rowid DESC").fetchall()
    shown = []
    for row in rows[:SHOWN]:
        draft = json.loads(row["metadata_json"])
        shown.append(item(row["path"], draft["alt_text"], draft["caption"], row["id"]))
    return [["Drafted", len(rows)], ["Not yet", max(0, photos - len(rows))]], shown


def waiting(db, table, condition):
    return [item(path, file_name(path), "", group_id) for path, group_id in db.execute(
        f"SELECT g.original_file,g.id FROM {table} g WHERE {condition} ORDER BY g.original_file LIMIT ?", (SHOWN,))]


def your_photos(db):
    """The photos in each step that waits for the reviewer."""
    buckets = sort_buckets(db)
    to_sort = [group_id for found in buckets["similar"] for group_id in found]
    to_sort += [group_id for name in ("choose", "copies", "single") for group_id in buckets[name]]

    def photos(group_ids):
        return [item(row["original_file"], file_name(row["original_file"]), "", row["id"])
                for row in (group_row(db, group_id) for group_id in group_ids[:SHOWN])]

    added = [item(row[0], file_name(row[0]), "", row[1]) for row in db.execute(
        "SELECT f.path,g.id " + MAIN + "ORDER BY f.path DESC LIMIT ?", (SHOWN,))]
    return {"add": added, "sort": photos(to_sort), "confirm": waiting(db, "workflow_ready_groups", TO_CONFIRM),
            "export": waiting(db, "photo_groups", f"g.active AND {DECISION} IN ('approve','correct')"),
            "rejected": photos(buckets["rejected"])}


def summary(db):
    """Where every file of the folder went, for the top of the main page."""
    rows = db.execute("SELECT m.path,m.group_id,m.relation,m.match_method,f.sha256,g.original_file,o.sha256 AS main_sha "
                      "FROM group_members m JOIN photo_groups g ON g.id=m.group_id AND g.active JOIN files f ON f.path=m.path "
                      "JOIN files o ON o.path=g.original_file ORDER BY m.group_id,m.path!=g.original_file").fetchall()
    counts = {"photos": 0, "sizes": 0, "exact": 0, "crops": 0, "joined": 0}
    seen = set()
    for row in rows:
        known = (row["group_id"], row["sha256"]) in seen
        seen.add((row["group_id"], row["sha256"]))
        if row["path"] == row["original_file"]:
            kind = "photos"
        elif known or row["relation"] == "exact":
            kind = "exact"
        elif row["relation"] == "crop":
            kind = "crops"
        elif row["relation"] == "duplicate" and name_from_file(row["path"]) != name_from_file(row["original_file"]):
            kind = "joined"
        else:
            kind = "sizes"
        counts[kind] += 1
    files = one(db, "SELECT count(*) FROM files JOIN latest_inventory USING(path)")
    return {"files": files, "left": files - len(rows), **counts}


AGENTS = {"scan": scanned, "wordpress": matched, "group": grouped, "evidence": evidence, "label": labelled,
          "describe": described, "seo": drafted}


def agent_results(db):
    require_scanned(db)
    found = {name: dict(zip(("facts", "items"), read(db))) for name, read in AGENTS.items()}
    return {**found, "summary": summary(db), **{name: {"facts": [], "items": items} for name, items in your_photos(db).items()}}
