"""Find existing photos using exact hashes followed by verified visual matches."""

from collections import defaultdict
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2

from ..agents.grouping.matching import review_visual_match, verify
from ..agents.grouping.vision import extract_features, hamming, load_photo, open_dino, photo_path, read_features, small_rgb
from ..storage.catalog import effective_decision, read_catalog
from ..storage.content import file_content
from ..storage.intake import archive_records, has_feature_cache
from ..storage.library import file_data
from ..storage.review import group_row
from ..storage.review_tags import list_tags
from .sources import Photo, paths_in, read_photo, source_photos


class Matcher:
    def __init__(self, references, db, settings):
        self.references = references
        self.db = db if has_feature_cache(db) else None
        self.dino_path = settings.dino_model
        self.dino = None
        self.matching = settings.matching.model_dump()
        self.limit = settings.intake.candidates
        self._summaries = None
        self.exact = defaultdict(list)
        self.pixels = defaultdict(list)
        for photo in references:
            self.exact[photo.row["sha256"]].append(photo)
            if photo.row["pixel_sha256"]:
                self.pixels[photo.row["pixel_sha256"]].append(photo)
        self.features = lru_cache(maxsize=max(64, self.limit))(self._features)
        self.thumbnails = lru_cache(maxsize=40)(self._thumbnail)

    def _features(self, photo):
        if self.dino is None and self.dino_path:
            self.dino, _ = open_dino(self.dino_path)
            self.dino_path = self.dino and self.dino_path
        cached = read_features(self.db, photo.row["sha256"], self.dino) if self.db else None
        return cached if cached is not None else extract_features(photo.root, photo.row, self.dino)

    @staticmethod
    def _thumbnail(photo):
        with load_photo(photo.root, photo.row) as image:
            return small_rgb(image)

    @staticmethod
    def _path(photo):
        return photo_path(photo.root, photo.row)

    def candidates(self, query):
        candidates = [reference for reference in self.references if reference.path != query.path]
        if len(candidates) <= self.limit:
            return candidates
        feature = self.features(query)
        if self._summaries is None:
            self._summaries = {photo: (data.dhash, data.embedding) for photo in self.references
                               for data in (self.features(photo),)}
        by_hash = sorted(candidates, key=lambda item: hamming(feature.dhash, self._summaries[item][0]))
        if feature.embedding is None:
            return by_hash[:self.limit]
        by_embedding = sorted(candidates, key=lambda item: -float(feature.embedding @ self._summaries[item][1]))
        return list(dict.fromkeys([*by_hash[:self.limit // 2], *by_embedding[:self.limit]]))[:self.limit]

    def compare(self, query, reference):
        query_area = query.row["width"] * query.row["height"]
        reference_area = reference.row["width"] * reference.row["height"]
        smaller, larger = (query, reference) if query_area <= reference_area else (reference, query)
        result = verify(self.thumbnails, smaller, larger, self.features(smaller),
                        self.features(larger), self.matching, path_for=self._path)
        result = review_visual_match(result, smaller.row, larger.row)
        if result:
            relation, method, score = result
            return self.result(reference, relation, method, score)

    @staticmethod
    def result(photo, relation, method, score):
        return {"archive_file": photo.row["path"], "original_file": photo.row.get("original_file"),
                "group_id": photo.row.get("group_id"), "relation": relation, "method": method,
                "score": round(score, 4)}

    def match(self, query):
        exact = [self.result(photo, "exact", "sha256", 1.0) for photo in self.exact[query.row["sha256"]]
                 if photo.path != query.path]
        if not exact and query.row["pixel_sha256"]:
            exact = [self.result(photo, "exact", "identical_pixels", 1.0)
                     for photo in self.pixels[query.row["pixel_sha256"]] if photo.path != query.path]
        if exact:
            groups = {hit["group_id"] for hit in exact if hit["group_id"]}
            status = "needs_review" if len(groups) > 1 else "matched"
            return {"source": query.source, "status": status, "matches": exact}
        matches = [result for photo in self.candidates(query) if (result := self.compare(query, photo))]
        matches.sort(key=lambda result: (result["relation"] == "unsure", -result["score"], result["archive_file"]))
        confirmed = {(hit["group_id"] or hit["archive_file"]) for hit in matches if hit["relation"] != "unsure"}
        status = "matched" if len(confirmed) == 1 else "needs_review" if matches else "no_match_found"
        return {"source": query.source, "status": status, "matches": matches}


def comparison_details(photo, previews, db=None):
    row = photo.row
    details = {"file": file_data(row), "preview": previews.add(photo)}
    if db is not None:
        details["content"] = file_content(db, row["path"], row["sha256"])
        if group_id := row.get("group_id"):
            _, decision = effective_decision(db, group_row(db, group_id))
            details["decision"] = dict(decision) if decision else None
            details["tags"] = list_tags(db, group_id)
    return details


def match_source(source, settings, progress=None, *, upload=None, estimate=False, previews=None):
    archive = settings.media
    if not archive.is_dir():
        raise ValueError(f"archive does not exist: {archive}")
    cv2.setNumThreads(1)
    cv2.setRNGSeed(17)
    database = read_catalog(settings.db) if settings.db.is_file() else nullcontext()
    with TemporaryDirectory(prefix="pixeltrace-match-") as scratch, database as db:
        root = Path(scratch).resolve()
        if upload is None:
            incoming = source_photos(source, root, settings.intake, progress)
        else:
            path = root / ("upload" + (Path(source).suffix or ".jpg"))
            path.write_bytes(upload)
            incoming = [read_photo(root, path, source=source)]
            if progress:
                progress("source", 1, 1)
        known = archive_records(db, archive)
        archive_paths = paths_in(archive)
        scanned = []
        for done, path in enumerate(archive_paths):
            relative = path.relative_to(archive).as_posix()
            if progress:
                progress("archive", done, len(archive_paths), relative)
            scanned.append(read_photo(archive, path, known.get(relative)))
        if progress:
            progress("archive", len(scanned), len(scanned))
        references = [photo for photo in scanned if isinstance(photo, Photo)]
        errors = [error for error in scanned if not isinstance(error, Photo)]
        matcher = Matcher(references, db, settings)
        results = []
        reference_details = {}
        by_path = {photo.row["path"]: photo for photo in references}
        for done, photo in enumerate(incoming):
            if progress:
                progress("compare", done, len(incoming), photo.source if isinstance(photo, Photo) else photo["source"])
            if not isinstance(photo, Photo):
                results.append(photo)
                continue
            try:
                result = {**matcher.match(photo), "source_sha256": photo.row["sha256"]}
                if previews:
                    result["details"] = comparison_details(photo, previews)
                    for hit in result["matches"]:
                        path = hit["archive_file"]
                        if path not in reference_details:
                            reference_details[path] = comparison_details(by_path[path], previews, db)
                results.append(result)
            except (OSError, ValueError) as exc:
                results.append({"source": photo.source, "status": "error", "error": str(exc), "matches": []})
        if progress:
            progress("compare", len(results), len(results))
        if estimate:
            from .conditions import estimate_conditions

            estimate_conditions(incoming, results, db, settings, progress)
        return {"archive": str(archive), "archive_images": len(references), "archive_errors": errors,
                "source_images": len(incoming), "results": results, **({"reference_details": reference_details} if previews else {})}
