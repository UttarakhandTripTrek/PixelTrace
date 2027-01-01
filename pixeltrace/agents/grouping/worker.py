from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import PurePosixPath
import re

import cv2
import numpy as np
from PIL import Image, ImageOps

from ...configuration.defaults import load_defaults
from ...identity import key
from ...storage.catalog import media_root, require_scanned
from ...storage.group_overrides import overrides
from ...storage.grouping_review import ready_count
from ...storage.grouping import cached_comparisons, group_key, inventory_images, replace_groups, store_comparisons
from ...storage.similarity_review import reviewed_neighbors, separate_neighbors
from .. import QUEUE
from ..inventory.inputs import WP_FILE
from ..inventory.image import pixel_digest
from .matching import adds_no_detail, is_size_variant, review_visual_match, verify
from .overrides import apply_overrides, preserve_separations
from .vision import (
    FEATURE_VERSION, EmbeddingIndex, hamming, load_features, load_photo, open_dino, photo_path, small_rgb,
)


COMPARISON_VERSION = f"pixels-and-affine-v2:{FEATURE_VERSION}"
RESIZED_NAME = re.compile(r"-(?:\d+x\d+|scaled|rotated)(?=\.[^.]+$)", re.I)

SIZE_SUFFIX = re.compile(r"-(\d+)x(\d+)(?=\.[^.]+$)")
SCALED_SUFFIX = re.compile(r"-scaled(?=\.[^.]+$)")
# WordPress limits the long side of a "-scaled" file to this many pixels.
SCALED_SIDE = 2560
# A size found on this many different photos is one that the site generates.
SITE_SIZE_PHOTOS = 3


def wp_relationships(rows):
    originals = {}
    variants = {}
    for row in rows:
        record = json.loads(row["wordpress_json"] or "{}")
        if not record.get("path"):
            continue
        original = record["path"]
        parent = PurePosixPath(original).parent
        # The WXR attachment's serialized file entries are used only as literal
        # basenames in its original directory. No PHP deserialization is needed.
        original_image = re.search(r's:\d+:"original_image";s:\d+:"([^"/\\]+)";',
                                   record.get("attachment_metadata", ""))
        full_size = str(parent / original_image[1]) if original_image else record.get("original_file")
        if full_size:
            variants[original] = full_size
            original = full_size
        originals[row["path"]] = original
        for basename in WP_FILE.findall(record.get("attachment_metadata", "")):
            path = str(parent / basename)
            if path != original:
                variants[path] = original
        for path in record.get("sizes") or ():
            if path != original:
                variants[path] = original
    return variants, originals


def grouped(db, limit=None, dino_path=None, progress=None, *, matching=None):
    scan_revision = require_scanned(db)
    defaults = load_defaults()["matching"]
    matching = {**defaults, **(matching or {})}
    similarity_review = matching["similarity_review"]
    comparison_version = COMPARISON_VERSION if matching == defaults else key(COMPARISON_VERSION, matching)
    cv2.setNumThreads(1)
    cv2.setRNGSeed(17)
    root = media_root(db)
    rows = inventory_images(db, limit)
    variants, wp_originals = wp_relationships(rows)
    paths = {row["path"]: row for row in rows}
    reviewed = reviewed_neighbors(db)
    separated = separate_neighbors(db)

    def path_for(path):
        return photo_path(root, paths[path])

    @lru_cache(maxsize=40)
    def pixels_for(path):
        with load_photo(root, paths[path]) as image:
            return small_rgb(image)

    @lru_cache(maxsize=4096)
    def preview_for(path):
        with Image.open(photo_path(root, paths[path])) as source:
            image = ImageOps.exif_transpose(source)
            if image.mode == "P" or "A" in image.getbands():
                # Hidden colours under transparent pixels differ between sizes of one picture.
                image = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
            image = image.convert("RGB")
            image.thumbnail((192, 192), Image.Resampling.LANCZOS)
            return np.asarray(image)

    def named_size(path):
        # A photo uploaded under a size-like name has its own attachment record.
        return None if wp_originals.get(path) == path else SIZE_SUFFIX.search(path)

    sized = [(path, match) for path in paths if (match := named_size(path))]
    site_sizes = Counter(size for _, size in {(path[:match.start()], match[0]) for path, match in sized})
    site_widths = Counter(width for _, width in {(path[:match.start()], match[1]) for path, match in sized})

    def is_site_size(size, row, full):
        if size.re is SCALED_SUFFIX or site_sizes[size[0]] >= SITE_SIZE_PHOTOS:
            return True
        # Sizes with a fixed width follow the proportions of each photo.
        same_shape = abs(row["width"] * full["height"] / full["width"] - row["height"]) <= 1.5
        return same_shape and site_widths[size[1]] >= SITE_SIZE_PHOTOS

    def original_by_name(row):
        """Find the original of a generated size that the WordPress metadata does not list."""
        path = row["path"]
        size = named_size(path)
        if size:
            if (int(size[1]), int(size[2])) != (row["width"], row["height"]):
                return None
        else:
            size = SCALED_SUFFIX.search(path)
            if not size or wp_originals.get(path) == path or max(row["width"], row["height"]) != SCALED_SIDE:
                return None
        for suffix in ("", "-scaled") if size.re is SIZE_SUFFIX else ("",):
            named = path[:size.start()] + suffix + path[size.end():]
            if named not in membership:
                continue
            full = paths[named]
            site_size = is_site_size(size, row, full)
            if not is_size_variant(preview_for(path), preview_for(named), site_size=site_size):
                continue
            scale = min(full["width"] / row["width"], full["height"] / row["height"])
            if scale < 1 and not site_size:
                # Some themes enlarge small uploads. A larger file with real extra detail still needs a choice.
                with load_photo(root, row) as image:
                    if not adds_no_detail(np.asarray(image.convert("L")), scale):
                        continue
            return membership[named]
        return None

    rows.sort(key=lambda row: (bool(named_size(row["path"])), bool(SCALED_SUFFIX.search(row["path"])),
                              row["path"] in variants,
                              bool(RESIZED_NAME.search(row["path"])) and row["path"] not in wp_originals,
                              -(row["width"] * row["height"]), row["path"] not in wp_originals,
                              not bool(row["exif_json"]), row["path"]))
    dino, dino_error = open_dino(dino_path)
    large = len(rows) > 300
    features = {}
    exact = {}
    pixels = {}
    membership = {}
    originals = []
    buckets = defaultdict(list)
    embedding_index = EmbeddingIndex() if dino and large else None
    unsure = []
    verified = defaultdict(list)
    comparisons_computed = comparisons_reused = 0

    for index, row in enumerate(rows, start=1):
        path = row["path"]
        kept_apart = separated.get(path, set())
        if progress:
            progress(item=path, done=index, total=len(rows), queue=[item["path"] for item in rows[index:index + QUEUE]])
        parent = exact.get(row["sha256"])
        relation, method, score = "exact", "sha256", 1.0
        if "pixel_sha256" in row.keys() and row["pixel_sha256"] is not None:
            pixel_hash = row["pixel_sha256"]
        else:
            # A standalone group command can open an inventory made before pixel hashes.
            with Image.open(photo_path(root, row)) as image:
                pixel_hash = pixel_digest(image)
        if parent is None and pixel_hash in pixels:
            parent = pixels[pixel_hash]
            method = "identical_pixels"
        if parent is None and variants.get(path) in membership:
            parent = membership[variants[path]]
            relation, method = "scaled", "wordpress_attachment_metadata"
        if parent is None and (parent := original_by_name(row)):
            relation, method = "scaled", "generated_size"
        if parent is not None and kept_apart.intersection(member[0] for member in verified[parent]):
            parent = None
        if parent is None:
            feature = load_features(db, root, row, dino)
            features[path] = feature
            parts = [(index, (feature.dhash >> (16 * index)) & 65535) for index in range(4)]
            candidates = originals if not large else set(
                candidate for part in parts for candidate in buckets[part][-80:]
            )
            if dino and originals:
                if embedding_index:
                    neighbors = embedding_index.candidates(feature.embedding, features)
                else:
                    neighbors = sorted(originals, key=lambda item: -float(
                        feature.embedding @ features[item].embedding
                    ))[:12]
                candidates = set(candidates).union(neighbors)
            named_path = RESIZED_NAME.sub("", path)
            named_parent = membership.get(named_path) if named_path != path else None
            candidates = sorted(candidates, key=lambda item: (
                hamming(feature.dhash, features[item].dhash), item))
            if large:
                candidates = candidates[:80]
            if named_parent and named_parent not in candidates:
                candidates.insert(0, named_parent)
            if kept_apart:
                candidates = [candidate for candidate in candidates if not kept_apart.intersection(
                    member[0] for member in verified[candidate]
                )]
            positives = []
            completed = []
            pair_start = len(unsure)
            cached = cached_comparisons(db, row["sha256"], comparison_version)
            for candidate_path in candidates:
                target_sha = paths[candidate_path]["sha256"]
                if target_sha in cached:
                    comparisons_reused += 1
                    match = json.loads(cached[target_sha])
                else:
                    comparisons_computed += 1
                    match = verify(pixels_for, path, candidate_path, feature, features[candidate_path],
                                   matching, path_for=path_for)
                    completed.append((row["sha256"], target_sha, comparison_version, json.dumps(match)))
                match = review_visual_match(match, row, paths[candidate_path])
                retained = reviewed.get(path)
                if match and match[0] != "unsure" and retained and any(
                    member[0] in retained for member in verified[candidate_path]
                ):
                    match = "unsure", "distinct_by_review", match[2]
                if match and match[0] == "unsure":
                    unsure.append((path, candidate_path, match[1], match[2]))
                elif match:
                    positives.append((candidate_path, *match))
                elif candidate_path == named_parent:
                    unsure.append((path, candidate_path, "wordpress_filename_needs_review", 0.0))
            if completed:
                store_comparisons(db, completed)
            if len(positives) == 1:
                parent, relation, method, score = positives[0]
            elif len(positives) > 1:
                unsure.extend((path, item[0], "multiple_confirmed_candidates", item[3])
                              for item in positives)
            if parent is None:
                if dino and originals:
                    seen = {other for _, other, _, _ in unsure[pair_start:]}
                    for candidate_path in neighbors[:3]:
                        similarity = float(feature.embedding @ features[candidate_path].embedding)
                        if similarity >= similarity_review and candidate_path not in seen:
                            unsure.append((path, candidate_path, "visual_similarity", min(1.0, similarity)))
                parent = path
                relation, method, score = "original", "canonical", 1.0
                originals.append(path)
                for part in parts:
                    buckets[part].append(path)
                if embedding_index:
                    embedding_index.add(path, feature.embedding)
        exact.setdefault(row["sha256"], parent)
        if pixel_hash:
            pixels.setdefault(pixel_hash, parent)
        membership[path] = parent
        verified[parent].append((path, relation, method, score))

    with db:
        # Read the latest decisions under the writer lock before committing the graph.
        db.execute("BEGIN IMMEDIATE")
        separated = separate_neighbors(db)
        verified = preserve_separations(apply_overrides(verified, paths, overrides(db)), separated)
        membership = {path: original for original, members in verified.items() for path, *_ in members}
        groups = [
            (group_key(original, paths[original]["sha256"]), original,
             key(sorted((path, paths[path]["sha256"]) for path, *_ in members)), members)
            for original, members in verified.items()
        ]
        uncertain_pairs = [item for item in unsure if membership[item[0]] != membership[item[1]]
                           and item[1] not in separated.get(item[0], ())]
        replace_groups(db, groups, uncertain_pairs, scan_revision)
    relations = Counter(member[1] for members in verified.values() for member in members)
    ready = ready_count(db)
    return {"files": len(rows), "groups": len(verified), "relations": dict(relations),
            "ready_groups": ready, "held_groups": len(verified) - ready,
            "unsure_pairs": len(uncertain_pairs),
            "unresolved_files": len({path for pair in uncertain_pairs for path in pair[:2]}),
            "comparisons_computed": comparisons_computed, "comparisons_reused": comparisons_reused,
            "visual_candidates": dino.version if dino else "perceptual_hash_and_local_features",
            **({"dino_unavailable": dino_error} if dino_error else {})}
