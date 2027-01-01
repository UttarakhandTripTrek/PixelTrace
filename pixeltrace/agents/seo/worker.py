"""Generate and validate structured SEO drafts using a local text model."""

import json
from queue import Empty
import re
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from ...identity import dump, key
from ...storage.catalog import require_grouped
from ...storage.content import conditions, description, save_seo, seo_draft
from ...storage.evidence import place_map
from ...storage.grouping_review import ready_files as released_photos
from .. import QUEUE
from ..description.worker import model_revision
from ..evidence.places import normalize
from ..labelling.ollama import Ollama
from .context import photo_context


class SeoContextError(ValueError):
    pass


class SeoMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Optional[str] = Field(None, min_length=1, max_length=100)
    landmark: Optional[str] = Field(..., min_length=1, max_length=160)
    filename: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*\.jpg$", max_length=160)
    alt_text: str = Field(min_length=1, max_length=124)
    caption: str = Field(min_length=1, max_length=600)
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]] = Field(max_length=8)

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, values):
        return list(dict.fromkeys(tag for value in values if (tag := normalize(value))))

    @field_validator("landmark", mode="before")
    @classmethod
    def parse_null_landmark(cls, value):
        return None if isinstance(value, str) and value.strip().casefold() == "null" else value

    @field_validator("title", "alt_text")
    @classmethod
    def remove_generic_prefix(cls, value):
        if value and re.match(r"^(?:an? |the )?(?:image|picture|photo|photograph) (?:of|shows)\b", value, re.I):
            raise ValueError("Start with the pictured subject.")
        return value

    @field_validator("caption")
    @classmethod
    def caption_sentences(cls, value):
        if len(re.split(r"(?<=[.!?])\s+", value)) > 2:
            raise ValueError("Write a caption in at most two sentences.")
        return value


def draft_schema():
    """The model must always write a title. Drafts from earlier versions have none."""
    schema = SeoMetadata.model_json_schema()
    schema["properties"]["title"] = {"type": "string", "minLength": 1, "maxLength": 100}
    schema["required"] = ["title", *schema["required"]]
    return schema


def qwen_chatml(client, model, messages, schema):
    turns = []
    for message in messages:
        content = message["content"]
        if message["role"] == "user":
            content = content.replace("<", r"\u003c")
        turns.append(f"<|im_start|>{message['role']}\n{content}<|im_end|>\n")
    # The thinking checkpoint needs a completed thinking block for schema-constrained output.
    prompt = "".join(turns) + "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    return client.request("generate", {
        "model": model, "raw": True, "prompt": prompt, "format": schema,
        "stream": False, "options": client.options(), "keep_alive": client.settings["keep_alive_seconds"],
    })["response"]


def generate(client, model, prompt, source, prompt_format="chat", *, trek_names=()):
    schema = draft_schema()
    approved = source.get("approved_places", {})
    source_trek = source.get("source_url_trek_clue")
    reference_trek = approved.get("trek") or source_trek
    other_treks = {normalize(name) for name in trek_names if name != reference_trek} if reference_trek else set()
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": dump(source)}]
    for attempt in range(2):
        answer = (qwen_chatml(client, model, messages, schema) if prompt_format == "qwen-chatml"
                  else client.chat(model, messages, format_schema=schema)["content"])
        try:
            metadata = SeoMetadata.model_validate_json(answer).model_dump()
        except ValidationError as error:
            if attempt:
                raise
            problems = [f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()]
            messages.append({"role": "user", "content": "Regenerate valid JSON. Fix: " + "; ".join(problems)})
            continue
        landmark = metadata["landmark"]
        if source_trek and landmark and normalize(landmark) == normalize(source_trek) and not approved.get("subject"):
            # A route name from a URL cannot by itself identify a pictured landmark.
            metadata["landmark"] = None
        words = [metadata[key] for key in ("title", "landmark", "filename", "alt_text", "caption") if metadata[key]]
        draft = f" {normalize(' '.join([*words, *metadata['tags']]))} "
        if not any(f" {name} " in draft for name in other_treks):
            return metadata
        if attempt:
            raise SeoContextError("SEO draft names a different place from the source evidence.")
        messages.append({"role": "user", "content":
                         f"The source context names {reference_trek}. Regenerate the JSON. "
                         "Use that route name if supported, or omit the route. Leave the landmark null if uncertain."})


def ready_files(files, handoff, progress):
    if handoff is None:
        yield from files
        return
    pending = {}
    for file in files:
        pending.setdefault(file["sha256"], []).append(file)
    done = 0
    while pending:
        try:
            sha = handoff.get_nowait()
        except Empty:
            if progress:
                progress(item=None, done=done, total=len(files), waiting_for_input=True)
            sha = handoff.get()
        if isinstance(sha, Exception):
            raise sha
        if sha is None:
            break
        batch = pending.pop(sha, ())
        yield from batch
        done += len(batch)

    # A completed or restored vision stage may have no further notifications.
    for batch in pending.values():
        yield from batch


def refine(db, db_path, vision_model, settings, ollama, progress=None, *, handoff=None, stop=None):
    require_grouped(db)
    files = released_photos(db)
    report = {"generated": 0, "reused": 0, "files": len(files), "errors": []}
    if not files:
        return report
    model = settings["seo_model"]
    if model == vision_model:
        raise ValueError("Choose a separate local text model for content.seo_model.")
    client = Ollama({**ollama, "max_output_tokens": settings["max_output_tokens"]})
    version = key(model_revision(client, model), settings["seo_prompt"], settings["seo_prompt_format"], client.settings,
                  draft_schema())
    places = place_map(db)
    trek_names = [place["name"] for place in places.values() if place["type"] == "trek"]
    for index, file in enumerate(ready_files(files, handoff, progress), 1):
        if stop and stop():
            report["paused"] = True
            break
        path = file["path"]
        if progress:
            progress(item=path, done=index, total=len(files), waiting_for_input=False,
                     queue=[item["path"] for item in files[index:index + QUEUE]])
        scene = description(db, file["sha256"])
        if not scene:
            report["errors"].append({"path": path, "error": "Missing a visual description."})
            continue
        source = {"visual_description": scene["description"], **photo_context(db, file, places)}
        reading = conditions(db, file["sha256"])
        if reading:
            source["visual_estimates"] = json.loads(reading["estimates_json"])
        revision = key(version, file["sha256"], scene["revision"], source)
        source_route = "source_url_trek_clue" in source
        if source_route:
            revision = key(revision, "source-route-check-v1")
        saved = seo_draft(db, path)
        if saved and saved["revision"] == revision:
            report["reused"] += 1
            continue
        try:
            metadata = generate(client, model, settings["seo_prompt"], source, settings["seo_prompt_format"],
                                trek_names=trek_names if source_route else ())
        except ValidationError:
            report["errors"].append({"path": path, "error": f"{model} could not return a valid SEO draft."})
            continue
        except SeoContextError as error:
            report["errors"].append({"path": path, "error": str(error)})
            continue
        save_seo(db_path, file, revision, scene, model, metadata)
        report["generated"] += 1
    return report
