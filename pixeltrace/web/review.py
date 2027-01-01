from datetime import datetime, timezone
import json

from ..storage.catalog import (
    active_groups, current_suggestion, effective_decision, media_root,
    require_grouped,
)
from ..agents.evidence.rules import FIELDS, infer_rules
from ..storage.evidence import get_clues, place_map
from ..storage.approvals import sort_buckets
from ..storage.content import group_content
from ..storage.grouping_review import is_ready
from ..storage.labelling import original_file, scene_notes
from ..storage.review import append_decision, check_completed, complete_check, group_row, review_details
from ..storage.review_tags import list_tags
from ..agents.grouping.vision import photo_path
from ..identity import key

QUEUE_ORDER = {"suggested": 0, "conflict": 1, "unsure": 2, "unknown": 3}


def version_for(group, latest, suggestion):
    return key(group["signature"], group["evidence_version"], latest["id"] if latest else None,
               suggestion["id"] if suggestion else None)


def get_group(db, group_id, *, preview=False):
    group = group_row(db, group_id)
    latest, decision = effective_decision(db, group)
    suggestion = current_suggestion(db, group_id)
    cited = json.loads(suggestion["evidence_ids"]) if suggestion else []
    members, unsure, usage = review_details(db, group_id)
    clues = get_clues(db, group)
    agreement = infer_rules(clues, place_map(db))
    if suggestion and (suggestion["reason"] == "conflict" or agreement["reason"] == "conflict"):
        category = "conflict"
    elif unsure:
        category = "unsure"
    elif suggestion and any(suggestion[field] for field in FIELDS):
        category = "suggested"
    else:
        category = "unknown"
    item = {
        "id": group_id, "original_file": group["original_file"],
        "signature": group["signature"],
        "version": version_for(group, latest, suggestion),
        "decision": dict(decision) if decision else None,
        "suggestion": dict(suggestion) if suggestion else None,
        "category": category, "members": members, "unsure_matches": unsure,
        "usage": dict(usage) if usage else None, "tags": list_tags(db, group_id),
        "agreement": agreement["agreement"],
        "can_undo": latest is not None and (latest["action"] != "undo" or decision is not None),
        "grouping_ready": is_ready(db, group_id),
    }
    if preview:
        row = db.execute("SELECT c.estimates_json FROM photo_conditions c JOIN files f USING(sha256) "
                         "WHERE f.path=?", (group["original_file"],)).fetchone()
        item["conditions"] = json.loads(row[0]) if row else {}
    else:
        item.update(clues=get_clues(db, group, cited), scene=scene_notes(db, group_id),
                    content=group_content(db, group_id))
    return item


def decide(db, group_id, payload):
    require_grouped(db)
    group = group_row(db, group_id)
    if not is_ready(db, group_id):
        raise ValueError("Choose the main photo in Grouping before reviewing this group.")
    latest, current = effective_decision(db, group)
    suggestion = current_suggestion(db, group_id)
    if payload.get("version") != version_for(group, latest, suggestion):
        raise ValueError("review changed. Reload the photo before saving.")
    action = payload.get("action")
    if action not in ("approve", "correct", "reject", "skip", "undo"):
        raise ValueError("choose a valid review action")
    basis = payload.get("basis", "")
    actor = payload.get("actor", "owner")
    if not isinstance(basis, str) or len(basis) > 1000:
        raise ValueError("review basis must contain at most 1000 characters")
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 100:
        raise ValueError("reviewer name must contain 1–100 characters")
    basis = basis.strip()
    labels = [None] * len(FIELDS)
    restores_id = None
    rights = "unknown"
    people = "unknown"
    release = False
    if action == "undo":
        if current is None:
            raise ValueError("nothing to undo")
        restores_id = current["previous_id"]
    if action == "approve":
        if suggestion is None or not any(suggestion[field] for field in FIELDS):
            raise ValueError("there is no supported suggestion to approve")
        labels = [suggestion[field] for field in FIELDS]
        basis = basis or "Approved suggestion"
    elif action == "correct":
        labels = [payload.get(field) or None for field in FIELDS]
        # The guided path can confirm a photo that shows no listed place.
        if not basis or not (any(labels) or payload.get("no_place") is True):
            raise ValueError("a correction needs at least one place and a short basis")
    if action in ("approve", "correct"):
        original = original_file(db, group)
        photo_path(media_root(db), original)
        places = place_map(db)
        for field, place in zip(FIELDS, labels):
            if place is not None and (
                not isinstance(place, str) or place not in places
                or ((field == "trek") != (places[place]["type"] == "trek"))
            ):
                raise ValueError(f"invalid place for {field}")
        rights = payload.get("rights", current["rights"] if current else "unknown")
        people = payload.get("people", current["people"] if current else "unknown")
        release = payload.get("public_release", bool(current["public_release"]) if current else False)
        if rights not in ("unknown", "owned", "licensed") or people not in (
            "unknown", "none", "consented", "uncleared"
        ) or not isinstance(release, bool):
            raise ValueError("invalid release settings")
        if release and (rights == "unknown" or people not in ("none", "consented")):
            raise ValueError("public release requires cleared rights and people")
    append_decision(
        db, group, suggestion, current, restores_id, action, actor.strip(),
        datetime.now(timezone.utc).isoformat(), basis, labels, rights, people, release,
    )
    return {"group_id": group_id, "action": action}


def apply_review(db, payload, checks):
    if not isinstance(payload, dict):
        raise ValueError("expected a review object")
    check_id = payload.get("check_id")
    if check_id:
        expected = checks.get(check_id)
        if not expected or expected["group_id"] != payload.get("group_id"):
            raise ValueError("invalid review check")
        action = payload.get("action")
        if action not in ("approve", "correct", "reject", "skip"):
            raise ValueError("invalid review check action")
        complete_check(db, check_id, expected["group_id"], action)
        return {"practice": True, "approved_wrong_suggestion": action == "approve"}
    items = payload.get("batch")
    with db:
        if items is not None:
            if not isinstance(items, list) or not 1 <= len(items) <= 20:
                raise ValueError("select 1–20 photos for approval")
            groups = [get_group(db, item["group_id"]) for item in items]
            if len({group["id"] for group in groups}) != len(groups):
                raise ValueError("each group can appear only once in a batch")
            if any(group["category"] != "suggested" or group["decision"] for group in groups):
                raise ValueError("batch approval requires clear, pending suggestions")
            treks = {group["suggestion"]["trek"] for group in groups}
            pages = {group["usage"]["page_url"] if group["usage"] else None for group in groups}
            if len(groups) > 1 and not (
                (len(treks) == 1 and None not in treks) or (treks == {None} and len(pages) == 1 and None not in pages)
            ):
                raise ValueError("batch photos must share a suggested place or the same source page")
            return [decide(db, item["group_id"], {**item, "action": "approve"}) for item in items]
        return decide(db, payload["group_id"], payload)


def queue(db, limit, include_reviewed=False, checks=None, *, all_items=False, include_held=False, approved_only=False):
    require_grouped(db)
    pending = []
    completed = []
    approved = set(sort_buckets(db)["done"]) if approved_only else ()
    for row in active_groups(db, None):
        latest, decision = effective_decision(db, row)
        destination = completed if decision else pending
        if destination is pending and not include_held and not is_ready(db, row["id"]):
            continue
        if destination is pending and approved_only and row["id"] not in approved:
            continue
        if destination is completed and not include_reviewed:
            continue
        item = get_group(db, row["id"], preview=all_items)
        destination.append(item)
    pending.sort(key=lambda item: (QUEUE_ORDER[item["category"]], item["original_file"]))
    completed.sort(key=lambda item: item["decision"]["id"], reverse=True)
    checks = checks or {}
    reviewable_checks = []
    for check_id, check in checks.items():
        already_checked = check_completed(db, check_id)
        if already_checked or not is_ready(db, check["group_id"]):
            continue
        group = get_group(db, check["group_id"], preview=all_items)
        group["suggestion"] = {**(group["suggestion"] or {}), **check["labels"]}
        group["check_id"] = check_id
        reviewable_checks.append(group)
    if reviewable_checks:
        pending[1:1] = reviewable_checks
    if all_items:
        return {"pending": pending, "reviewed": completed,
                "places": list(place_map(db).values()), "pending_total": len(pending)}
    return {"pending": pending[:limit], "reviewed": completed[:limit],
            "places": list(place_map(db).values()), "pending_total": len(pending)}


def load_checks(path, db):
    if not path:
        return {}
    data = json.loads(path.read_text())
    if not isinstance(data, list):
        raise ValueError("review checks must be a JSON list")
    checks = {}
    places = place_map(db)
    for check in data:
        group_row(db, check["group_id"])
        labels = check["known_wrong_labels"]
        if (not isinstance(labels, dict) or not set(labels).issubset(FIELDS)
                or not labels.get("trek") or labels["trek"] not in places
                or places[labels["trek"]]["type"] != "trek"):
            raise ValueError("an owner-supplied review check needs a known wrong place")
        checks[key(check)] = {"group_id": check["group_id"], "labels": labels}
    return checks
