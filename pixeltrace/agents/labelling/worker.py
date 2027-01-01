"""Select rules or the local labelling agent for each photo group."""

import time
from urllib.error import URLError

from ...configuration.defaults import load_defaults
from ...identity import key
from ...storage.catalog import effective_decision, require_grouped
from ...storage.content import description as saved_description
from ...storage.grouping_review import ready_groups
from ...storage.evidence import aliases_by_length, get_clues, place_map
from ...storage.labelling import cached_output, record_model_run, reference_revisions
from .. import QUEUE
from ..evidence.places import find_places
from ..evidence.rules import FIELDS, RULES_VERSION, infer_rules, save_suggestion
from ..grouping.vision import open_dino
from .loop import run_agent
from .ollama import Ollama
from .prompts import PROMPT_VERSION
from .references import read_references
from .tools import original_row, scene, similar_verified

# Photos that the agent could not place are tried again after this many new reviewed photos.
NEW_REFERENCES = 25


def label(db, mode="rules", limit=None, model="gpt-oss:20b",
          vision_model="qwen3-vl:4b-instruct", dino_path=None, client=None, *,
          reference_csv=None, reference_media=None, excluded_trips=(), require_models=False,
          progress=None, ollama=None, stop=None):
    require_grouped(db)
    groups = list(ready_groups(db, limit))
    places = place_map(db)
    aliases = [(alias, [place]) for alias, place in aliases_by_length(db)]
    report = {"mode": mode, "suggested": 0, "unknown": 0, "conflicts": 0,
              "agent_calls": 0, "agent_cache_hits": 0, "agent_status": "disabled",
              "waiting": 0}
    if not groups:
        return report
    if not any(group["evidence_version"] for group in groups):
        raise ValueError("collect evidence for all selected groups before labelling")
    versions = {}
    dino = None
    verified_set = None
    if reference_csv:
        verified_set = read_references(reference_csv, reference_media, places, excluded_trips)
        report["reference_photos"] = len(verified_set.photos)
        report["reference_revision"] = verified_set.revision
    elif reference_media or excluded_trips:
        raise ValueError("reference media and excluded trips require --reference-csv")
    if mode == "agent":
        client = client or Ollama(ollama)
        report["agent_status"] = "available"
        try:
            if any(name.endswith(("-cloud", ":cloud")) for name in (model, vision_model)):
                raise ValueError("choose locally installed model tags")
            versions = client.models()
            missing = sorted({model, vision_model} - versions.keys())
            if missing:
                raise ValueError(f"missing local model tags: {', '.join(missing)}")
            dino, _ = open_dino(dino_path)
        except (URLError, OSError, ValueError) as exc:
            if require_models:
                raise ValueError(f"agent models unavailable: {exc}") from exc
            report["agent_status"] = "unavailable"
            report["agent_detail"] = str(exc)
    agent_ready = report["agent_status"] == "available"
    runtime_version = PROMPT_VERSION
    if ollama and ollama != load_defaults()["ollama"]:
        runtime_version = key(PROMPT_VERSION, ollama)
    for index, group in enumerate(groups, start=1):
        if progress:
            progress(item=group["original_file"], done=index, total=len(groups), tool=None,
                     queue=[item["original_file"] for item in groups[index:index + QUEUE]])
        if not group["evidence_version"]:
            # A reviewer can release a group while this stage runs. The next run labels it.
            report["waiting"] += 1
            continue
        clues = get_clues(db, group)
        if mode == "filename":
            output = infer_rules(clues, places, filename_only=True)
        else:
            output = infer_rules(clues, places)
        report["conflicts"] += output["reason"] == "conflict"
        model_version, prompt = "none", RULES_VERSION
        if agent_ready:
            model_version = f"{model}@{versions[model]};{vision_model}@{versions[vision_model]}"
            prompt = runtime_version
        # Without text that names a listed place, the agent could only answer "unknown". A photo that
        # is not described yet is still worth a look. One that a reviewer decided is not.
        scene_text = saved_description(db, original_row(db, group)["sha256"])
        useful = not effective_decision(db, group)[1] and (
            scene_text is None or any(clue["place_id"] and clue["strength"] for clue in clues)
            or bool(find_places(scene_text["description"], aliases)))
        if report["agent_status"] == "available" and useful and output["reason"] != "rules_agree":
            references = verified_set.revision if verified_set else len(reference_revisions(db)) // NEW_REFERENCES
            input_hash = key(group["evidence_version"], output, references,
                             dino.version if dino else "perceptual")
            run_id = key(group["id"], model_version, prompt, input_hash)
            existing = cached_output(db, run_id)
            if existing is not None:
                output = existing
                report["agent_cache_hits"] += 1
            elif stop and stop():
                # A reviewer's choice goes first. The next run continues with this photo.
                report["paused"] = True
            else:
                start = time.monotonic()
                report["agent_calls"] += 1
                try:
                    output, trace, visual = run_agent(
                        db, group, client, model, vision_model, places, clues, output, dino, run_id,
                        verified_set, on_tool=(lambda name: progress(item=group["original_file"], done=index,
                                                                    total=len(groups), tool=name))
                        if progress else None)
                except (URLError, ValueError, TimeoutError, KeyError, TypeError) as exc:
                    if require_models:
                        raise ValueError(f"agent model run failed: {exc}") from exc
                    output = {**output, "reason": "agent_failed"}
                    trace = [{"error": str(exc)}]
                    report["agent_status"] = "degraded"
                    report["agent_detail"] = str(exc)
                else:
                    duration = int((time.monotonic() - start) * 1000)
                    record_model_run(db, run_id, group["id"], model_version, prompt, input_hash,
                                     trace, output, duration, visual)
        save_suggestion(db, group, output, mode, model_version, prompt)
        report["suggested" if any(output[field] for field in FIELDS) else "unknown"] += 1
    return report
