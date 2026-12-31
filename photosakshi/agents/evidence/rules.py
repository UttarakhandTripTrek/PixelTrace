"""Infer a label from clues and validate the citations before saving."""

from collections import defaultdict

from ...identity import key
from ...storage.evidence import get_clues, store_suggestion
from .places import trek_for

RULES_VERSION = "rules-v1"
FIELDS = ("trek", "camera_location", "subject")


def infer_rules(clues, places, filename_only=False):
    alternatives = {field: defaultdict(dict) for field in FIELDS}
    for clue in clues:
        place = clue["place_id"]
        if (place not in places or not clue["strength"]
                or (filename_only and clue["source"] != "filename")):
            continue
        entry = places[place]
        trek = trek_for(place, places)
        if trek:
            alternatives["trek"][trek].setdefault(clue["origin_id"], clue["id"])
        if filename_only:
            continue
        if clue["source"] == "exif_gps" and entry["type"] != "trek":
            alternatives["camera_location"][place].setdefault(clue["origin_id"], clue["id"])
        if clue["source"] in ("filename", "alt_text", "attachment_alt", "caption", "description"):
            if entry["type"] not in ("trek", "camp", "village"):
                alternatives["subject"][place].setdefault(clue["origin_id"], clue["id"])
    output = {field: None for field in FIELDS}
    selected_ids = []
    conflicting = False
    for field, choices in alternatives.items():
        if len(choices) > 1:
            conflicting = True
        if len(choices) != 1:
            continue
        place, origins = next(iter(choices.items()))
        threshold = 1 if field == "camera_location" or filename_only else 2
        if len(origins) >= threshold:
            output[field] = place
            selected_ids.extend(origins.values())
    output["evidence_ids"] = sorted(set(selected_ids))
    output["reason"] = "conflict" if conflicting else ("rules_agree" if selected_ids else "insufficient_evidence")
    output["agreement"] = {field: {place: len(origins) for place, origins in values.items()}
                           for field, values in alternatives.items()}
    return output



def save_suggestion(db, group, output, mode, model, prompt):
    evidence_ids = list(dict.fromkeys(output["evidence_ids"]))
    known_ids = {clue["id"] for clue in get_clues(db, group, evidence_ids)}
    labels = [output[field] for field in FIELDS]
    if set(evidence_ids) - known_ids or (any(labels) and not evidence_ids):
        raise ValueError("a suggestion must cite current evidence from its own group")
    suggestion_id = "s_" + key(group["id"], group["evidence_version"], mode, model, prompt, output)
    store_suggestion(db, suggestion_id, group, mode, labels, evidence_ids, output, model, prompt)
    return suggestion_id

