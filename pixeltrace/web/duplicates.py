"""Review actions for membership in a duplicate group."""

from ..storage.catalog import require_grouped
from ..storage.group_overrides import assign
from ..storage.grouping_review import save_primary, set_group_main
from ..storage.review import group_for_path, group_row, review_details
from ..storage.similarity_review import separate_neighbors


def choose_main(db, group_id, path):
    assign(db, save_primary(db, group_id, path), path)
    return set_group_main(db, group_id, path)


def update_group(db, payload):
    require_grouped(db)
    group = group_row(db, payload["group_id"])
    if payload.get("signature") != group["signature"]:
        raise ValueError("This group changed. Reopen it before saving.")
    path = payload.get("path")
    members, _, _ = review_details(db, group["id"])
    paths = [member["path"] for member in members]
    if path not in paths:
        raise ValueError("Select a photo in the current group.")
    action = payload.get("action")
    if action == "select_main":
        choose_main(db, group["id"], path)
        return
    if action == "keeper":
        assign(db, paths, path)
        return
    remaining = [member for member in paths if member != path]
    keeper = group["original_file"] if group["original_file"] in remaining else next(iter(remaining), None)
    if action == "separate":
        if not remaining:
            raise ValueError("This photo already has its own group.")
        assign(db, remaining, keeper)
        assign(db, [path], path, separate=True)
    elif action == "duplicate":
        target = group_for_path(db, payload.get("target_path", ""))
        if not target or target["id"] == group["id"]:
            raise ValueError("Choose a photo in a different group.")
        destination = group_row(db, target["id"])
        target_members, _, _ = review_details(db, target["id"])
        target_paths = [member["path"] for member in target_members]
        if separate_neighbors(db).get(path, set()).intersection(target_paths):
            raise ValueError("A saved Keep both choice keeps these photos in separate groups.")
        assign(db, remaining, keeper)
        assign(db, target_paths + [path], destination["original_file"])
    else:
        raise ValueError("Choose a duplicate action.")
