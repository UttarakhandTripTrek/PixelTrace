from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
import yaml

from .defaults import load_defaults


class MatchingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resize_agreement: float = Field(ge=0, le=1)
    resize_max_error: float = Field(ge=0, le=255)
    crop_agreement: float = Field(ge=0, le=1)
    crop_max_error: float = Field(ge=0, le=255)
    local_max_error: float = Field(ge=0, le=255)
    similarity_review: float = Field(default=0.88, ge=0, le=1)


class OllamaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = Field(gt=0, le=600)
    context_tokens: int = Field(ge=1024, le=131072)
    max_output_tokens: int = Field(ge=64, le=32768)
    keep_alive_seconds: int = Field(ge=0, le=3600)


class IntakeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: int = Field(ge=2, le=1000)
    download_max_mb: int = Field(ge=1, le=256)
    upload_max_mb: int = Field(gt=0)
    download_timeout_seconds: float = Field(gt=0, le=300)


class ContentSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    seo_model: str = Field(min_length=1)
    seo_prompt_format: Literal["chat", "qwen-chatml"]
    max_output_tokens: int = Field(ge=128, le=4096)
    description_prompt: str = Field(min_length=1)
    conditions_prompt: str = Field(min_length=1)
    seo_prompt: str = Field(min_length=1)


class GeocodingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    url: str = Field(pattern=r"^https?://")


class WatchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media: Path
    db: Path
    checkpoint: Path
    port: int = Field(ge=0, le=65535)
    settle_seconds: float = Field(gt=0, le=30)
    force_polling: Optional[bool]
    retry_seconds: float = Field(gt=0, le=300)
    retry_limit: int = Field(ge=0, le=10)
    mode: Literal["filename", "rules", "agent"]
    model: str = Field(min_length=1)
    vision_model: str = Field(min_length=1)
    require_models: bool
    exclude_reference_trip: list[str]
    matching: MatchingSettings
    ollama: OllamaSettings
    intake: IntakeSettings
    content: ContentSettings
    geocoding: GeocodingSettings
    sources_csv: Optional[Path] = None
    site_data: Optional[Path] = None
    wp_export: Optional[Path] = None
    wp_prefix: Optional[str] = None
    places: Optional[Path] = None
    dino_model: Optional[Path] = None
    reference_csv: Optional[Path] = None
    reference_media: Optional[Path] = None
    checks: Optional[Path] = None
    limit: Optional[int] = Field(default=None, gt=0)


INPUT_PATHS = ("sources_csv", "site_data", "wp_export", "places", "dino_model", "reference_csv", "reference_media")


def read_config(path):
    path = path.resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("watch configuration must be a YAML mapping")
    defaults = load_defaults()
    merged = {**defaults, **raw}
    for section in ("matching", "ollama", "intake", "content", "geocoding"):
        override = raw.get(section, {})
        if not isinstance(override, dict):
            raise ValueError(f"{section} must be a YAML mapping")
        merged[section] = {**defaults[section], **override}
    settings = WatchSettings.model_validate(merged)
    for name in ("media", "db", "checkpoint", "checks", *INPUT_PATHS):
        value = getattr(settings, name)
        if value is not None:
            setattr(settings, name, (path.parent / value).resolve())
    return settings
