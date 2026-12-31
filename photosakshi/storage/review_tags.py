"""Store reviewer tags on the keeper and surface tags from all group members."""


def list_tags(db, group_id):
    return [row[0] for row in db.execute(
        "SELECT DISTINCT tag FROM photo_review_tags JOIN group_members USING(path) "
        "WHERE group_id=? ORDER BY tag", (group_id,),
    )]


def save_tags(db, group, raw):
    if not isinstance(raw, list) or len(raw) > 12 or any(
        not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > 40 or "," in tag for tag in raw
    ):
        raise ValueError("Add up to 12 comma-separated tags, each 1–40 characters.")
    tags = {tag.strip().casefold(): tag.strip() for tag in raw}
    with db:
        db.execute("DELETE FROM photo_review_tags WHERE path IN (SELECT path FROM group_members WHERE group_id=?)",
                   (group["id"],))
        db.executemany("INSERT INTO photo_review_tags VALUES (?,?)",
                       ((group["original_file"], tag) for tag in tags.values()))
    return list_tags(db, group["id"])
