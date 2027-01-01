"""Store reviewer tags on the keeper and surface tags from all group members."""

import json


def list_tags(db, group_id):
    return [row[0] for row in db.execute(
        "SELECT DISTINCT tag FROM photo_review_tags JOIN group_members USING(path) "
        "WHERE group_id=? ORDER BY tag", (group_id,),
    )]


def checked_tags(raw):
    if not isinstance(raw, list) or len(raw) > 12 or any(
        not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 40 or "," in tag for tag in raw
    ):
        raise ValueError("Add up to 12 comma-separated tags, each 1–40 characters.")
    return {tag.strip().casefold(): tag.strip() for tag in raw}


def photo_tags(db, group_id, drafted):
    """The tags a reviewer confirmed for the photo, or else the drafted ones and the reviewer's own."""
    saved = db.execute("SELECT t.tags FROM group_members m JOIN files f USING(path) JOIN photo_tags t USING(sha256) "
                       "JOIN photo_groups g ON g.id=m.group_id WHERE m.group_id=? ORDER BY f.path!=g.original_file LIMIT 1",
                       (group_id,)).fetchone()
    if saved:
        return json.loads(saved[0])
    return list({tag.casefold(): tag for tag in [*list_tags(db, group_id), *drafted]}.values())[:12]


def save_photo_tags(db, group, raw):
    """Keep the exact list, so that a removed tag does not come back from a draft."""
    tags = list(checked_tags(raw).values())
    db.execute("DELETE FROM photo_tags WHERE sha256 IN (SELECT f.sha256 FROM group_members m JOIN files f USING(path) "
               "WHERE m.group_id=?)", (group["id"],))
    db.execute("INSERT INTO photo_tags SELECT sha256,? FROM files WHERE path=?",
               (json.dumps(tags, ensure_ascii=False), group["original_file"]))


def save_tags(db, group, raw):
    tags = checked_tags(raw)
    with db:
        db.execute("DELETE FROM photo_review_tags WHERE path IN (SELECT path FROM group_members WHERE group_id=?)",
                   (group["id"],))
        db.executemany("INSERT INTO photo_review_tags VALUES (?,?)",
                       ((group["original_file"], tag) for tag in tags.values()))
    return list_tags(db, group["id"])
