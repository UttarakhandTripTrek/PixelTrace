"""Estimate conditions for incoming photos without changing the archive."""

import json
import sqlite3

from ..agents.description.conditions import inspect_photo
from ..agents.labelling.ollama import Ollama
from ..storage.content import conditions
from .sources import Photo


def estimate_conditions(photos, results, db, settings, progress):
    client = Ollama({**settings.ollama.model_dump(), "max_output_tokens": settings.content.max_output_tokens})
    for done, (photo, result) in enumerate(zip(photos, results)):
        if progress:
            progress("conditions", done, len(photos), result["source"])
        if not isinstance(photo, Photo):
            continue
        try:
            saved = conditions(db, photo.row["sha256"]) if db else None
        except sqlite3.OperationalError:
            saved = None
        try:
            result["conditions"] = (json.loads(saved["estimates_json"]) if saved else inspect_photo(
                client, settings.vision_model, photo.root, photo.row, settings.content.conditions_prompt,
            ))
        except (OSError, ValueError, KeyError) as exc:
            result["conditions_error"] = str(exc)
    if progress:
        progress("conditions", len(photos), len(photos))
