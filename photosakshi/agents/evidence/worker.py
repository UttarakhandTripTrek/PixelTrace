"""Collect, deduplicate, and store evidence for each photo group."""

from collections import defaultdict
import json
from pathlib import PurePosixPath
import re
from urllib.parse import unquote, urlsplit

from ...identity import key
from ...storage.catalog import require_grouped
from ...storage.grouping_review import ready_groups
from ...storage.evidence import (
    aliases_by_length, coordinates, evidence_counts, get_clues, place_map, replace_evidence,
)
from .places import distance_m, find_places, load_places, normalize, trek_for
from .rules import FIELDS, RULES_VERSION, infer_rules, save_suggestion

EVIDENCE_VERSION = "evidence-v4"
INSTRUCTION_TEXT = re.compile(
    r"\b(?:ignore (?:all |any |the )?(?:previous |prior )?instructions|"
    r"system prompt|call (?:the )?\w+ tool|"
    r"(?:label|classify|tag) (?:this|the) (?:photo |image )?as|"
    r"(?:output|return|submit) (?:only |the label ))\b",
    re.I,
)


def filename_text(path):
    name = PurePosixPath(path).stem
    name = re.sub(r"^-?\d+[-_ ]+|[-_]\d+x\d+$", "", name)
    return re.sub(r"[-_]+", " ", name)



def text_origin(text):
    normalized = normalize(text)
    # The sample includes site-name prefixes added automatically to image alt text.
    if ":" in text:
        prefix, _, suffix = text.partition(":")
        if prefix.strip() and len(prefix.split()) <= 5 and normalize(suffix):
            normalized = normalize(suffix)
    return key(normalized)



def collect(db, path=None, limit=None, progress=None):
    require_grouped(db)
    place_version = load_places(db, path)
    by_alias = defaultdict(list)
    for alias, place in aliases_by_length(db):
        by_alias[alias].append(place)
    aliases = list(by_alias.items())
    coords = coordinates(db)
    groups = list(ready_groups(db, limit))
    clue_count = usage_count = reused = groups_with_clues = 0
    for index, group in enumerate(groups, start=1):
        if progress:
            progress(item=group["original_file"], done=index, total=len(groups))
        # Rejected copies keep their provenance in the catalog. Only the main
        # photo supplies evidence for the place labeller.
        members = [db.execute("SELECT * FROM files WHERE path=?", (group["original_file"],)).fetchone()]
        version = key(EVIDENCE_VERSION, place_version, group["signature"], [
            (m["wordpress_json"], m["sources_json"], m["gps_latitude"], m["gps_longitude"])
            for m in members
        ])
        if group["evidence_version"] == version:
            reused += 1
            existing_clues, existing_usages = evidence_counts(db, group["id"], version)
            clue_count += existing_clues
            groups_with_clues += bool(existing_clues)
            usage_count += existing_usages
            continue
        clues = {}
        usages = []
        for member in members:
            file_path = member["path"]

            def add(source, text, strength, origin=None, explicit=None, match_text=None):
                if not isinstance(text, str) or not text.strip():
                    return
                text = text.strip()
                if source != "exif_gps" and INSTRUCTION_TEXT.search(normalize(text)):
                    strength = 0
                origin_id = origin or text_origin(text)
                matches = explicit if explicit is not None else find_places(match_text or text, aliases)
                for place in matches or [None]:
                    evidence_id = "e_" + key(group["id"], version, file_path, source, text, place)
                    clues[evidence_id] = (evidence_id, group["id"], version, file_path, source,
                                          text, place, strength, origin_id)

            filename_clue = filename_text(file_path)
            add("filename", PurePosixPath(file_path).name, 2,
                origin=text_origin(filename_clue), match_text=filename_clue)
            if member["gps_latitude"] is not None:
                lat, lon = member["gps_latitude"], member["gps_longitude"]
                add("exif_gps", f"{lat:.6f}, {lon:.6f}", 3, explicit=[
                    place["id"] for place in coords if distance_m(
                        lat, lon, place["latitude"], place["longitude"]) <= place["radius_m"]
                ])
            wp = json.loads(member["wordpress_json"] or "{}")
            add("attachment_title", wp.get("title"), 1)
            add("attachment_alt", wp.get("alt_text"), 2)
            add("caption", wp.get("caption"), 2)
            add("description", wp.get("description"), 2)
            sources = json.loads(member["sources_json"])
            sources.extend(wp.get("usages", []))
            for source in sources:
                if source.get("kind") == "url_import":
                    url = source["image_url"]
                    url_path = PurePosixPath(unquote(urlsplit(url).path))
                    path_clue = " ".join([*url_path.parts[1:-1], filename_text(url_path)])
                    add("source_url", url, 1, origin=text_origin(filename_clue), match_text=path_clue)
                page = source.get("source_page") or ""
                slug = PurePosixPath(unquote(urlsplit(page).path)).name.replace("-", " ") if page else ""
                title = source.get("title") or slug
                caption = source.get("caption")
                alt = source.get("site_alt_text")
                context = source.get("context")
                usage_id = key(group["id"], file_path, source)
                usages.append((usage_id, group["id"], file_path, page, alt, caption, title,
                               context, source.get("image_url")))
                add("alt_text", alt, 2)
                add("caption", caption, 2)
                add("page_title", title, 1)
                add("nearby_text", context, 1, origin=text_origin(title or context or ""))
                for term in source.get("terms", []):
                    add("post_term", term, 1, origin=text_origin(title or f"taxonomy {page}"))
        replace_evidence(db, group["id"], version, usages, clues.values())
        clue_count += len(clues)
        groups_with_clues += bool(clues)
        usage_count += len({usage[0] for usage in usages})
    return {"groups": len(groups), "clues": clue_count, "usages": usage_count, "reused_groups": reused,
            "groups_with_clues": groups_with_clues}

