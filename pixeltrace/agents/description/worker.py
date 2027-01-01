"""Describe each distinct image with the configured local vision model."""

from ...identity import key
from ...storage.catalog import media_root, require_grouped
from ...storage.content import conditions, description, save_conditions, save_description
from ...storage.grouping_review import ready_files
from .. import QUEUE
from ..labelling.ollama import Ollama
from .conditions import Conditions, SceneOutputError, inspect_photo


class ModelUnavailable(ValueError):
    """The local AI cannot answer now. Everything that needs no AI can continue."""


def model_revision(client, model):
    try:
        revision = client.models().get(model)
    except OSError as exc:
        raise ModelUnavailable("Ollama is not running, so the local AI can't write drafts.") from exc
    if not revision or model.endswith(("-cloud", ":cloud")):
        raise ModelUnavailable(f"Install the local Ollama model {model} to continue.")
    return revision


def describe(db, db_path, vision_model, settings, ollama, progress=None, *, handoff=None, stop=None):
    require_grouped(db)
    files = ready_files(db)
    report = {"generated": 0, "reused": 0, "conditions_generated": 0, "files": len(files), "errors": []}
    if not files:
        return report
    root = media_root(db)
    client = Ollama({**ollama, "max_output_tokens": settings["max_output_tokens"]})
    model = model_revision(client, vision_model)
    revision = key(model, settings["description_prompt"], client.settings, "description-v1")
    conditions_revision = key(model, settings["conditions_prompt"], Conditions.model_json_schema(), client.settings)
    if handoff is not None:
        cached = db.execute(
            "SELECT DISTINCT d.sha256 FROM photo_descriptions d JOIN files f USING(sha256) "
            "JOIN workflow_ready_groups g ON g.original_file=f.path JOIN photo_conditions c USING(sha256) "
            "WHERE d.revision=? AND c.revision=?", (revision, conditions_revision),
        )
        for (sha,) in cached:
            handoff.put(sha)
    for index, file in enumerate(files, 1):
        if stop and stop():
            report["paused"] = True
            break
        if progress:
            progress(item=file["path"], done=index, total=len(files),
                     queue=[item["path"] for item in files[index:index + QUEUE]])
        sha = file["sha256"]
        saved = description(db, sha)
        reading = conditions(db, sha)
        needs_description = not saved or saved["revision"] != revision
        if not needs_description and reading and reading["revision"] == conditions_revision:
            report["reused"] += 1
            continue
        try:
            estimates = inspect_photo(client, vision_model, root, file, settings["conditions_prompt"],
                                      settings["description_prompt"] if needs_description else None)
        except SceneOutputError as exc:
            report["errors"].append({"path": file["path"], "error": str(exc)})
            continue
        if needs_description:
            save_description(db_path, sha, revision, vision_model, estimates.pop("description"))
            report["generated"] += 1
        else:
            report["reused"] += 1
        save_conditions(db_path, sha, conditions_revision, estimates)
        if handoff is not None:
            handoff.put(sha)
        report["conditions_generated"] += 1
    return report
