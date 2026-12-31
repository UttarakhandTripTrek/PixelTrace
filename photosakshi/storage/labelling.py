"""Store model runs and read the records available to labelling tools."""

import json

from ..identity import dump


def original_file(db, group):
    return db.execute("SELECT * FROM files WHERE path=?", (group["original_file"],)).fetchone()


def group_hashes(db, group_id):
    return {row[0] for row in db.execute(
        "SELECT f.sha256 FROM files f JOIN group_members g USING(path) WHERE g.group_id=?", (group_id,)
    )}


def page_context(db, group_id):
    return [dict(row) for row in db.execute(
        "SELECT page_url, title, substr(context,1,1500) AS context FROM usages "
        "WHERE group_id=? ORDER BY id LIMIT 8", (group_id,),
    )]


def alias_place_ids(db, alias):
    return [row["place_id"] for row in db.execute(
        "SELECT place_id FROM place_aliases WHERE alias=?", (alias,),
    )]


def reference_revisions(db):
    return [tuple(row) for row in db.execute(
        "SELECT group_id, MAX(id) FROM decisions GROUP BY group_id ORDER BY group_id"
    )]


def cached_output(db, run_id):
    row = db.execute("SELECT output_json FROM model_runs WHERE id=?", (run_id,)).fetchone()
    return json.loads(row["output_json"]) if row else None


def scene_notes(db, group_id):
    for row in db.execute(
        "SELECT trace_json,model_version FROM model_runs WHERE group_id=? ORDER BY rowid DESC", (group_id,)
    ):
        notes = [
            event["result"]["visible_content"] for event in json.loads(row["trace_json"])
            if event.get("tool") == "describe_scene" and event.get("result", {}).get("visible_content")
        ]
        if notes:
            return {"text": notes[-1], "model": row["model_version"].split(";")[-1].split("@")[0]}
    return None


def record_model_run(db, run_id, group_id, model_version, prompt, input_hash, trace, output, duration_ms, visual):
    with db:
        db.executemany(
            "INSERT OR IGNORE INTO evidence VALUES (:id,:group_id,:version,:path,"
            ":source,:raw_text,:place_id,:strength,:origin_id)", visual,
        )
        db.execute("INSERT OR IGNORE INTO model_runs VALUES (?,?,?,?,?,?,?,?)",
                   (run_id, group_id, model_version, prompt, input_hash, dump(trace), dump(output), duration_ms))
