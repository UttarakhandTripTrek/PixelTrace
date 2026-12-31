"""Photo inspection and verified-neighbour tools for proposed labels."""

from base64 import b64encode

from ...storage.catalog import active_groups, effective_decision, media_root
from ...storage.labelling import original_file as original_row
from ..grouping.vision import hamming, image_bytes, load_features, load_photo
from .prompts import SCENE_PROMPT
from .references import rank_references


def scene(db, group, client, vision_model):
    with load_photo(media_root(db), original_row(db, group)) as image:
        image.thumbnail((1024, 1024))
        encoded = b64encode(image_bytes(image)).decode()
    response = client.chat(vision_model, [{"role": "user", "content": SCENE_PROMPT, "images": [encoded]}])
    return {"visible_content": response.get("content", "")[:1800]}


def similar_verified(db, group, dino, verified_set=None):
    root = media_root(db)
    if verified_set is not None:
        return rank_references(db, root, original_row(db, group), dino, verified_set, group["id"])
    reference = load_features(db, root, original_row(db, group), dino)
    ranked = []
    for other in active_groups(db, None):
        if other["id"] == group["id"]:
            continue
        _, decision = effective_decision(db, other)
        if not decision or decision["action"] not in ("approve", "correct"):
            continue
        features = load_features(db, root, original_row(db, other), dino)
        if dino:
            score = float(reference.embedding @ features.embedding)
        else:
            score = 1 - hamming(reference.dhash, features.dhash) / 64
        if score >= (0.82 if dino else 0.85):
            ranked.append({"score": score, "reference_group": other["id"],
                           "decision_id": decision["id"],
                           **{field: decision[field] for field in ("trek", "subject")}})
    return sorted(ranked, key=lambda item: -item["score"])[:5]
