import csv
from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath

from ...identity import key
from ...storage.labelling import group_hashes
from ..evidence.rules import FIELDS
from ..grouping.vision import hamming, load_features
from ..inventory.inputs import relative_key
from ..inventory.image import signature

IMAGE_FORMATS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".avif"}


@dataclass
class ReferenceSet:
    root: Path
    photos: list
    revision: str


def read_references(manifest, root, places, excluded_trips=()):
    root = (root or manifest.parent).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("reference media must be a folder")
    photos = {}
    with manifest.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, strict=True)
        required = {"filename", "trip_id", "owner_verified"}
        if not required.issubset(reader.fieldnames or ()) or not set(FIELDS).intersection(reader.fieldnames):
            raise ValueError("reference CSV needs filename, trip_id, owner_verified and label columns")
        for row in reader:
            verified = row.get("owner_verified")
            if verified == "false":
                continue
            trip = (row.get("trip_id") or "").strip()
            relative = relative_key(row.get("filename") or "")
            if verified != "true" or not trip or not relative:
                raise ValueError(f"{manifest}:{reader.line_num}: expected a verified reference with a trip and a relative path")
            if trip in excluded_trips:
                continue
            labels = {field: row.get(field) or None for field in FIELDS}
            labels = {field: None if value == "unknown" else value for field, value in labels.items()}
            for field, place in labels.items():
                if place is not None and (place not in places
                                          or ((field == "trek") != (places[place]["type"] == "trek"))):
                    raise ValueError(f"{manifest}:{reader.line_num}: invalid {field} place ID")
            if not labels["trek"] and not labels["subject"]:
                raise ValueError(f"{manifest}:{reader.line_num}: a search reference needs a trek or subject")
            if PurePosixPath(relative).suffix.lower() not in IMAGE_FORMATS:
                raise ValueError(f"{manifest}:{reader.line_num}: expected an image filename")
            path = (root / relative).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError(f"{manifest}:{reader.line_num}: reference must be a file inside the media folder")
            fingerprint = signature(path.stat())
            digest = hashlib.sha256()
            with path.open("rb") as image:
                for chunk in iter(lambda: image.read(1024 * 1024), b""):
                    digest.update(chunk)
            if signature(path.stat()) != fingerprint:
                raise ValueError(f"reference changed while it was being read: {relative}")
            sha = digest.hexdigest()
            if sha in photos:
                if photos[sha]["labels"] != labels or photos[sha]["trip_id"] != trip:
                    raise ValueError(f"{manifest}:{reader.line_num}: the same image has conflicting reference records")
                continue
            photos[sha] = {"path": relative, "sha256": sha, "trip_id": trip,
                           "labels": labels, "fingerprint": fingerprint}
    revision = key(sorted((sha, item["trip_id"], item["labels"]) for sha, item in photos.items()))
    return ReferenceSet(root, list(photos.values()), revision)


def rank_references(db, root, original, dino, references, group_id):
    query = load_features(db, root, original, dino)
    excluded_hashes = group_hashes(db, group_id)
    ranked = []
    for item in references.photos:
        if item["sha256"] in excluded_hashes:
            continue
        features = load_features(db, references.root, item, dino)
        score = float(query.embedding @ features.embedding) if dino else 1 - hamming(query.dhash, features.dhash) / 64
        if score >= (0.82 if dino else 0.85):
            ranked.append({
                "score": score, "reference_group": "csv_" + item["sha256"][:24],
                "reference_trip": item["trip_id"], "decision_id": references.revision,
                **{field: item["labels"][field] for field in ("trek", "subject")},
            })
    return sorted(ranked, key=lambda item: (-item["score"], item["reference_group"]))[:5]
