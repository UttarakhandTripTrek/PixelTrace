"""SQLite reads and writes for places, gathered evidence and suggestions."""

from ..identity import dump
from .catalog import revision


VISUAL_SOURCES = ("scene_description", "similar_verified")


def replace_places(db, places, aliases, version):
    with db:
        if revision(db, "places") != version:
            db.execute("UPDATE photo_groups SET evidence_version=NULL WHERE active")
            db.execute("INSERT OR REPLACE INTO stage_state VALUES ('places',?)", (version,))
        db.execute("UPDATE places SET active=0")
        db.execute("DELETE FROM place_aliases")
        db.executemany(
            "INSERT INTO places VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET "
            "name=excluded.name,type=excluded.type,parent_place=excluded.parent_place,"
            "latitude=excluded.latitude,longitude=excluded.longitude,radius_m=excluded.radius_m,active=1",
            [(place, *fields) for place, fields in places.items()],
        )
        db.executemany("INSERT OR IGNORE INTO place_aliases VALUES (?,?)", aliases)


def aliases_by_length(db):
    return db.execute("SELECT alias,place_id FROM place_aliases ORDER BY length(alias) DESC,alias,place_id")


def coordinates(db):
    return list(db.execute("SELECT * FROM places WHERE active AND latitude IS NOT NULL"))


def member_files(db, group_id):
    return list(db.execute(
        "SELECT f.* FROM group_members m JOIN files f USING(path) WHERE m.group_id=? ORDER BY f.path",
        (group_id,),
    ))


def evidence_counts(db, group_id, version):
    clues = db.execute(
        "SELECT count(*) FROM evidence WHERE group_id=? AND version=? AND source NOT IN (?,?)",
        (group_id, version, *VISUAL_SOURCES),
    ).fetchone()[0]
    usages = db.execute("SELECT count(*) FROM usages WHERE group_id=?", (group_id,)).fetchone()[0]
    return clues, usages


def replace_evidence(db, group_id, version, usages, clues):
    with db:
        db.execute("DELETE FROM usages WHERE group_id=?", (group_id,))
        db.executemany("INSERT OR IGNORE INTO usages VALUES (?,?,?,?,?,?,?,?,?)", usages)
        db.executemany("INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?,?,?,?,?)", clues)
        db.execute("UPDATE photo_groups SET evidence_version=? WHERE id=?", (version, group_id))


def place_map(db):
    return {row["id"]: dict(row) for row in db.execute("SELECT * FROM places WHERE active")}


def get_clues(db, group, cited=()):
    return [dict(row) for row in db.execute(
        "SELECT * FROM evidence WHERE group_id=? AND version=? ORDER BY strength DESC,id",
        (group["id"], group["evidence_version"]),
    ) if row["source"] not in VISUAL_SOURCES or row["id"] in cited]


def store_suggestion(db, suggestion_id, group, mode, labels, evidence_ids, output, model, prompt):
    with db:
        db.execute("INSERT OR IGNORE INTO suggestions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            suggestion_id, group["id"], group["evidence_version"], mode, *labels,
            evidence_ids[0] if evidence_ids else None, dump(evidence_ids),
            "supported" if any(labels) else "unknown", output["reason"], model, prompt,
        ))
        db.execute(
            "INSERT INTO current_suggestions VALUES (?,?) ON CONFLICT(group_id) "
            "DO UPDATE SET suggestion_id=excluded.suggestion_id", (group["id"], suggestion_id),
        )


def gps_points(db):
    return [tuple(row) for row in db.execute(
        "SELECT gps_latitude,gps_longitude FROM files JOIN latest_inventory USING(path) "
        "WHERE gps_latitude IS NOT NULL AND gps_longitude IS NOT NULL")]


def place_name(db, point):
    """The saved name of a GPS point. None means it was never looked up."""
    row = db.execute("SELECT name FROM place_lookups WHERE point=?", (point,)).fetchone()
    return row[0] if row else None


def save_place_name(db, point, name, address_json):
    with db:
        db.execute("INSERT OR REPLACE INTO place_lookups VALUES (?,?,?)", (point, name, address_json))
