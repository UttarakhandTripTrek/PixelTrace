"""Compatibility imports for the grouping package."""

from .agents.grouping.matching import image_agreement, verify
from .agents.grouping.vision import (
    FEATURE_VERSION, Dino, EmbeddingIndex, Features, hamming, image_bytes, load_features,
    load_photo, photo_path, small_gray,
)
from .agents.grouping.worker import COMPARISON_VERSION, RESIZED_NAME, grouped, wp_relationships

__all__ = [
    "COMPARISON_VERSION", "FEATURE_VERSION", "RESIZED_NAME", "Dino", "EmbeddingIndex", "Features",
    "grouped", "hamming", "image_agreement", "image_bytes", "load_features", "load_photo", "photo_path",
    "small_gray", "verify", "wp_relationships",
]
