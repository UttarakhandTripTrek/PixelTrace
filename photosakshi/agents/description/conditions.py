"""Structured, image-only estimates of visible conditions."""

from base64 import b64encode
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..grouping.vision import image_bytes, load_photo


class SceneOutputError(ValueError):
    """The model did not return a complete, valid visual estimate."""


class Confidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    light: int = Field(ge=0, le=100)
    time_of_day: int = Field(ge=0, le=100)
    season: int = Field(ge=0, le=100)


class Conditions(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    clues: str = Field(min_length=1, max_length=250)
    light: Literal["daylight", "twilight", "night", "unknown"]
    time_of_day: Literal["dawn_or_dusk", "morning", "midday", "afternoon", "night", "unknown"]
    season: Literal["spring", "summer", "autumn", "winter", "unknown"]
    confidence: Confidence


class PhotoDescription(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    description: str = Field(min_length=1, max_length=420)


class SceneReading(Conditions, PhotoDescription):
    pass


def read_scene(client, model, pixels, prompt, schema):
    answer = client.chat(model, [{"role": "user", "content": prompt, "images": [pixels]}],
                         format_schema=schema.model_json_schema())
    return schema.model_validate_json(answer.get("content", "")).model_dump()


def inspect_photo(client, model, root, file, prompt, description_prompt=None):
    with load_photo(root, file) as image:
        image.thumbnail((768, 768))
        pixels = b64encode(image_bytes(image)).decode("ascii")
    confidence = ("Include integer confidence from 0 to 100 for each estimate in the confidence object. "
                  "Use 0 for unknown and reserve high scores for direct visual clues.")
    estimate_prompt = f"{prompt}\n{confidence}"
    describe_prompt = (f"{description_prompt}\nUse two short sentences and at most 350 characters."
                       if description_prompt else None)
    try:
        if describe_prompt:
            try:
                result = read_scene(client, model, pixels, f"{estimate_prompt}\n{describe_prompt}", SceneReading)
            except ValidationError:
                result = read_scene(client, model, pixels, estimate_prompt, Conditions)
                result.update(read_scene(client, model, pixels, describe_prompt, PhotoDescription))
        else:
            try:
                result = read_scene(client, model, pixels, estimate_prompt, Conditions)
            except ValidationError:
                result = read_scene(client, model, pixels,
                                    f"{estimate_prompt}\nUse no more than 120 characters for clues.", Conditions)
    except ValidationError as exc:
        raise SceneOutputError("Qwen could not return a complete visual estimate after retrying.") from exc
    for field in ("light", "time_of_day", "season"):
        if result[field] == "unknown":
            result["confidence"][field] = 0
    return result
