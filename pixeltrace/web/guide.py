"""Data and actions for the guided path: sort copies, then confirm details."""

from ..agents.evidence.places import trek_for
from ..agents.evidence.rules import FIELDS, infer_rules
from ..identity import key
from ..storage.approvals import approve_signature, keep_apart, merge_groups, sort_buckets, withdraw
from ..storage.catalog import current_suggestion, effective_decision, require_grouped
from ..storage.evidence import get_clues, place_map
from ..storage.grouping_review import is_ready
from ..storage.merged import merged_details, save_texts
from ..storage.review_tags import save_photo_tags
from ..storage.review import group_row, review_details, undecided_groups
from ..storage.similarity_review import separate_neighbors
from .duplicates import choose_main
from .review import decide, get_group, version_for

PAGE = 12
SETS = 4
GENERATED = ("generated_size", "wordpress_attachment_metadata")
BATCH = 60
BUCKETS = ("similar", "choose", "copies", "single")


def card(db, group_id):
    group = get_group(db, group_id, preview=True)
    row = group_row(db, group_id)
    return {**group, **explain(group), **merged_details(db, row), "version": page_version(db, row)}


def sort_page(db, params):
    require_grouped(db)
    buckets = sort_buckets(db)
    wanted = params.get("bucket", [""])[0]
    bucket = wanted if buckets.get(wanted) else next((name for name in BUCKETS if buckets[name]), "")
    offset = max(0, int(params.get("offset", ["0"])[0]))
    page = {"bucket": bucket, "counts": {name: len(items) for name, items in buckets.items()},
            "files": db.execute("SELECT count(*) FROM group_members m JOIN photo_groups g ON g.id=m.group_id "
                                "WHERE g.active").fetchone()[0],
            "photos": db.execute("SELECT count(*) FROM photo_groups WHERE active").fetchone()[0], "sets": [], "groups": []}
    if bucket == "similar":
        for group_ids in buckets[bucket][:SETS]:
            groups = [card(db, group_id) for group_id in group_ids]
            best = max(groups, key=main_quality)
            page["sets"].append({"groups": groups, "best": best["id"]})
    elif bucket:
        size = PAGE
        page["offset"] = offset if offset < len(buckets[bucket]) else 0
        page["groups"] = [card(db, group_id) for group_id in
                          buckets[bucket][page["offset"]:page["offset"] + size]]
        page["size"] = size
    return page


def main_quality(group):
    main = next(member for member in group["members"] if member["path"] == group["original_file"])
    return main["width"] * main["height"], "taken" in group["details"], len(group["details"])


def counted(count, one, many=None):
    return f"{count} {one if count == 1 else many or one + 's'}"


def best_photo(members, original):
    """The original photo, or a larger full copy that was not generated from it."""
    main = next(member for member in members if member["path"] == original)
    return max([main, *(member for member in members if member["relation"] == "scaled"
                        and member["match_method"] not in GENERATED)],
               key=lambda member: (member["width"] * member["height"], member is main))


def explain(group):
    """Say in plain words what a copy group holds and why its photo was suggested."""
    members = group["members"]
    chosen = group["grouping_ready"]
    main = (next(member for member in members if member["path"] == group["original_file"]) if chosen
            else best_photo(members, group["original_file"]))
    area = main["width"] * main["height"]
    kinds = {}
    for member in members:
        size = member["width"] * member["height"]
        if member is main:
            kind = "main"
        elif size > area:
            kind = "stretched" if member["match_method"] in GENERATED else "bigger"
        elif member["relation"] in ("exact", "crop"):
            kind = member["relation"]
        else:
            kind = "smaller" if size < area else "same"
        kinds.setdefault(kind, []).append(member)
        member["kind"] = kind
    bigger, stretched = kinds.get("bigger", []), kinds.get("stretched", [])
    if len(members) == 1:
        reason = "This photo has no other copies."
    elif bigger:
        reason = "This looks like the original photo."
    else:
        reason = "This is the largest real photo."
    if stretched:
        reason += f" The website stretched it to {counted(len(stretched), 'bigger size')}, which {'is' if len(stretched) == 1 else 'are'} not sharper."
    check = ""
    if bigger and not chosen:
        largest = max(bigger, key=lambda member: member["width"] * member["height"])
        check = f"Another copy is bigger ({largest['width']} × {largest['height']}). Which one looks better?"
    elif not chosen and "crop" in kinds:
        check = "One copy is cropped. Which one should be the main photo?"
    rest = [counted(len(kinds[kind]), *names) for kind, names in (
        ("exact", ("identical file",)), ("same", ("copy of the same size", "copies of the same size")),
        ("crop", ("cropped version",)), ("bigger", ("bigger file",)), ("stretched", ("stretched size",)),
        ("smaller", ("smaller size",))) if kind in kinds]
    others = f"It stands for {counted(len(members) - 1, 'other file')}: {', '.join(rest)}." if rest else ""
    rival = max(bigger or kinds.get("crop", []), key=lambda member: member["width"] * member["height"], default=None)
    return {"pick": main["path"], "reason": reason, "check": check, "others": others,
            "rival": rival["path"] if check else None}


def approve(db, payload):
    """Approve main photos, and change the main photo where the reviewer picked another copy."""
    require_grouped(db)
    buckets = sort_buckets(db)
    if "all" in payload:
        if payload["all"] not in BUCKETS[1:]:
            raise ValueError("Choose which photos to approve.")
        items = [{"group_id": group_id} for group_id in buckets[payload["all"]]]
    else:
        items = payload.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= BATCH:
            raise ValueError(f"Select 1–{BATCH} photos.")
    unsure = {group_id for found in buckets["similar"] for group_id in found}
    signatures, changed = [], False
    for item in items:
        group = group_row(db, item["group_id"])
        if "all" not in payload and item.get("signature") != group["signature"]:
            raise ValueError("This group changed. Open the page again before approving.")
        if group["id"] in unsure:
            raise ValueError("First say whether this photo is the same as the ones that look like it.")
        ready = is_ready(db, group["id"])
        path = item.get("path")
        if path is None and not ready:
            members, _, _ = review_details(db, group["id"])
            path = best_photo(members, group["original_file"])["path"]
        if not ready or path not in (None, group["original_file"]):
            choose_main(db, group["id"], path)
            changed = True
        approve_signature(db, group["signature"])
        signatures.append(group["signature"])
    return {"signatures": signatures, "changed": changed}


def reject(db, payload):
    """Leave photos out of the next steps and put all their files on the delete list. No file is changed."""
    require_grouped(db)
    items = payload.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= BATCH:
        raise ValueError(f"Select 1–{BATCH} photos.")
    changed, rejected = False, []
    for item in items:
        group = group_row(db, item["group_id"])
        if item.get("signature") != group["signature"]:
            raise ValueError("This group changed. Open the page again before rejecting.")
        if not is_ready(db, group["id"]):
            members, _, _ = review_details(db, group["id"])
            group = group_row(db, choose_main(db, group["id"], best_photo(members, group["original_file"])["path"]))
            changed = True
        decide(db, group["id"], {"action": "reject", "version": current_version(db, group)})
        rejected.append(group["id"])
    return {"rejected": rejected, "changed": changed}


def unreject(db, payload):
    for group_id in payload["rejected"]:
        group = group_row(db, group_id)
        decide(db, group_id, {"action": "undo", "version": current_version(db, group)})
    return {"changed": False}


def current_version(db, group):
    latest, _ = effective_decision(db, group)
    return version_for(group, latest, current_suggestion(db, group["id"]))


def page_version(db, group):
    """Changes with a decision or the files, but not when an agent improves a suggestion meanwhile."""
    latest, _ = effective_decision(db, group)
    return key(group["signature"], latest["id"] if latest else None)


def unapprove(db, payload):
    signatures = payload.get("signatures")
    if not isinstance(signatures, list) or not all(isinstance(item, str) for item in signatures):
        raise ValueError("Choose the photos to open again.")
    for signature in signatures:
        withdraw(db, signature)
    return {"signatures": signatures, "changed": False}


def settle_similar(db, payload):
    """Join the chosen look-alikes under one main photo and keep the others apart."""
    require_grouped(db)
    shown = payload.get("groups")
    current = next((found for found in sort_buckets(db)["similar"]
                    if isinstance(shown, dict) and set(found) == set(shown)), None)
    if current is None or any(group_row(db, group_id)["signature"] != shown[group_id] for group_id in current):
        raise ValueError("These photos changed. Open the page again.")
    join = payload.get("join") or []
    if not set(join) <= set(current) or len(set(join)) != len(join) or len(join) == 1:
        raise ValueError("Choose at least two photos to join.")
    joined = []
    if join:
        best = payload.get("best")
        if best not in join:
            raise ValueError("Choose the main photo from the photos you join.")
        path = group_row(db, best)["original_file"]
        members = {group_id: {row["path"] for row in review_details(db, group_id)[0]} for group_id in join}
        apart = separate_neighbors(db)
        for group_id, paths in members.items():
            others = set().union(*(other for name, other in members.items() if name != group_id))
            if any(apart.get(member, set()) & others for member in paths):
                raise ValueError("You kept two of these photos apart earlier, so they can't be joined.")
        merged = choose_main(db, merge_groups(db, [best, *(item for item in join if item != best)]), path)
        joined = [merged]
    keep_apart(db, [*joined, *(group_id for group_id in current if group_id not in join)])
    return {"signatures": [], "changed": True,
            "joined": [{"group_id": item, "signature": group_row(db, item)["signature"]} for item in joined]}


def reopen(db, payload):
    """Forget the reviewer's choice for one group. The next grouping sorts its files again and asks again."""
    require_grouped(db)
    group = group_row(db, payload["group_id"])
    if payload.get("signature") != group["signature"]:
        raise ValueError("This group changed. Open the page again.")
    forgotten = db.execute("DELETE FROM group_overrides WHERE path IN (SELECT path FROM group_members WHERE group_id=?)",
                           (group["id"],)).rowcount
    if not forgotten:
        raise ValueError("PixelTrace grouped these files without a choice from you, so there is nothing to undo.")
    db.execute("DELETE FROM grouping_rejections WHERE path IN (SELECT path FROM group_members WHERE group_id=?)", (group["id"],))
    withdraw(db, group["signature"])
    return {"changed": True, "regroup": True}


def bucket_for(db, row, places):
    if row["reason"] == "conflict":
        return "conflict"
    if row["trek"]:
        return row["trek"]
    # One clue is too little for a suggestion, but it is a good guess for a person to check.
    treks = infer_rules(get_clues(db, group_row(db, row["id"])), places)["agreement"]["trek"]
    return next(iter(treks)) if len(treks) == 1 else "none"


def confirm_page(db, params, *, approved_only=True):
    require_grouped(db)
    rows = undecided_groups(db, approved_only=approved_only)
    places = place_map(db)
    aside = {item for item in params.get("aside", [""])[0].split(",") if item}
    waiting = {}
    for row in rows:
        bucket = "aside" if row["id"] in aside else bucket_for(db, row, places)
        waiting.setdefault(bucket, []).append(row["id"])
    order = {"conflict": 1, "none": 2, "aside": 3}
    keys = sorted(waiting, key=lambda item: (order.get(item, 0), -len(waiting[item]), item))
    names = {"conflict": "Clues disagree", "none": "No place found", "aside": "Set aside"}
    wanted = params.get("bucket", [""])[0]
    bucket = wanted if wanted in waiting else next(iter(keys), None)
    return {"total": len(rows), "bucket": bucket,
            "buckets": [{"id": item, "name": names.get(item) or places[item]["name"], "count": len(waiting[item])}
                        for item in keys],
            "groups": [card(db, group_id) for group_id in waiting.get(bucket, [])[:PAGE]],
            "places": list(places.values())}


def confirm(db, payload):
    """Save one decision, and any edited text, for up to 60 photos picked on the confirm page."""
    require_grouped(db)
    items, action, trek = payload.get("items"), payload.get("action"), payload.get("trek")
    if not isinstance(items, list) or not 1 <= len(items) <= BATCH:
        raise ValueError(f"Select 1–{BATCH} photos.")
    if action not in ("confirm", "reject", "undo"):
        raise ValueError("Choose a valid review action.")
    if len({item["group_id"] for item in items}) != len(items):
        raise ValueError("Each photo can appear only once.")
    places = place_map(db)
    saved = []
    for item in items:
        before = group_row(db, item["group_id"])
        if item["version"] != page_version(db, before):
            raise ValueError("This photo changed. Open the page again before saving.")
        decision = {"version": current_version(db, before), "action": action}
        if action == "confirm":
            decision.update(confirmed_labels(current_suggestion(db, item["group_id"]), trek, places))
        decide(db, item["group_id"], decision)
        group = group_row(db, item["group_id"])
        if action == "confirm" and item.get("texts"):
            save_texts(db, group, item["texts"])
        if action == "confirm" and item.get("tags") is not None:
            save_photo_tags(db, group, item["tags"])
        saved.append({"group_id": group["id"], "version": page_version(db, group)})
    return saved


def confirmed_labels(suggestion, trek, places):
    if suggestion and suggestion["trek"] == trek and any(suggestion[field] for field in FIELDS):
        return {"action": "approve"}
    labels = {"trek": trek}
    if trek and suggestion:
        # Keep a suggested subject or camera location only where it belongs to the chosen trek.
        for field in ("camera_location", "subject"):
            if suggestion[field] and trek_for(suggestion[field], places) in (None, trek):
                labels[field] = suggestion[field]
    return {"action": "correct", "no_place": trek is None, **labels,
            "basis": "Chosen on the confirm page" if trek else "Confirmed without a place"}
