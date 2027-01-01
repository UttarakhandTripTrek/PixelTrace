"""Source photo loading and reusable visual features."""

from dataclasses import dataclass
from io import BytesIO
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from ...storage.grouping import cached_features, store_features
from ..inventory.image import signature

FEATURE_VERSION = f"orb-720-v1:{cv2.__version__}"


@dataclass
class Features:
    dhash: int
    points: np.ndarray
    descriptors: np.ndarray
    embedding: np.ndarray = None


def photo_path(root, row):
    relative = Path(row["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"{row['path']} is outside the media folder.")
    # A linked folder resolves outside the root. The scanned fingerprint pins the exact file.
    path = (root / relative).resolve(strict=True)
    if signature(path.stat()) != row["fingerprint"]:
        raise ValueError(f"{row['path']} changed since scan. Run scan again.")
    return path


def load_photo(root, row):
    with Image.open(photo_path(root, row)) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def image_bytes(image):
    buffer = BytesIO()
    # Pixels are copied into a fresh image to discard EXIF, ICC profiles and text.
    pixels = Image.frombytes("RGB", image.size, image.convert("RGB").tobytes())
    pixels.save(buffer, format="JPEG", quality=91)
    return buffer.getvalue()


def small_rgb(image):
    image.thumbnail((720, 720), Image.Resampling.LANCZOS)
    return np.asarray(image)


def small_gray(image):
    return cv2.cvtColor(small_rgb(image), cv2.COLOR_RGB2GRAY)


class Dino:
    """An optional, local DINOv2 image encoder, made by scripts/prepare_dino.py."""

    def __init__(self, path):
        import torch
        import torch.export
        self.torch = torch
        self.path = Path(path).resolve(strict=True)
        self.model = torch.export.load(str(self.path)).module()
        import hashlib
        with self.path.open("rb") as handle:
            digest = hashlib.sha256()
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        self.version = f"dinov2-256-center224-v1:{digest.hexdigest()}"

    def encode(self, image):
        torch = self.torch
        width, height = image.size
        scale = 256 / min(width, height)
        size = (int(width * scale), int(height * scale))
        resized = image.resize(size, Image.Resampling.BICUBIC)
        left, top = (size[0] - 224) // 2, (size[1] - 224) // 2
        resized = resized.crop((left, top, left + 224, top + 224))
        pixels = (np.asarray(resized, dtype=np.float32) / 255.0).transpose(2, 0, 1)
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)[:, None, None]
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)[:, None, None]
        with torch.inference_mode():
            vector = self.model(torch.from_numpy((pixels - mean) / std)[None])
        if vector.ndim != 2 or vector.shape[0] != 1:
            raise ValueError("DINOv2 encoder must return one [1, dimensions] tensor")
        vector = vector.detach().cpu().numpy()[0].astype(np.float32)
        norm = np.linalg.norm(vector)
        if not np.all(np.isfinite(vector)) or not norm:
            raise ValueError("DINOv2 encoder returned an invalid embedding")
        return vector / norm


def open_dino(path):
    """The encoder, or the reason it cannot run. Photos are still compared without it."""
    if not path:
        return None, None
    try:
        return Dino(path), None
    except Exception as exc:  # PyTorch reports a file or version that it cannot use in many ways.
        return None, f"DINOv2 did not start: {exc}"[:300]


class EmbeddingIndex:
    def __init__(self):
        self.planes = None
        self.buckets = defaultdict(list)

    def codes(self, vector):
        if self.planes is None:
            rng = np.random.default_rng(17)
            self.planes = rng.standard_normal((60, len(vector)), dtype=np.float32)
        masks = (self.planes @ vector > 0).reshape(6, 10)
        return masks @ (2 ** np.arange(10))

    def add(self, path, vector):
        for table, code in enumerate(self.codes(vector)):
            self.buckets[table, int(code)].append(path)

    def candidates(self, vector, features):
        paths = set()
        for table, code in enumerate(self.codes(vector)):
            for near in (code, *(code ^ (1 << bit) for bit in range(10))):
                paths.update(self.buckets[table, int(near)][-32:])
        return sorted(paths, key=lambda path: (-float(vector @ features[path].embedding), path))[:12]


def feature_version(dino):
    return FEATURE_VERSION if dino is None else f"{FEATURE_VERSION}:{dino.version}"


def read_features(db, sha256, dino=None):
    cached = cached_features(db, sha256, feature_version(dino))
    if cached is None:
        return None
    return Features(
        int(cached["dhash"], 16),
        np.frombuffer(cached["points"], np.float32).reshape(-1, 2),
        np.frombuffer(cached["descriptors"], np.uint8).reshape(-1, 32),
        np.frombuffer(cached["embedding"], np.float32) if cached["embedding"] else None,
    )


def extract_features(root, row, dino=None):
    with load_photo(root, row) as image:
        embedding = dino.encode(image) if dino else None
        gray = small_gray(image)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    dhash = int.from_bytes(np.packbits(small[:, 1:] > small[:, :-1]).tobytes(), "big")
    points, descriptors = cv2.ORB_create(nfeatures=650).detectAndCompute(gray, None)
    locations = np.asarray([point.pt for point in points], dtype=np.float32).reshape(-1, 2)
    if descriptors is None:
        descriptors = np.empty((0, 32), dtype=np.uint8)
    return Features(dhash, locations, descriptors, embedding)


def load_features(db, root, row, dino=None):
    if (cached := read_features(db, row["sha256"], dino)) is not None:
        return cached
    features = extract_features(root, row, dino)
    embedding = features.embedding
    store_features(db, row["sha256"], feature_version(dino), f"{features.dhash:016x}",
                   features.points.tobytes(), features.descriptors.tobytes(),
                   embedding.tobytes() if embedding is not None else None)
    return features


def hamming(a, b):
    return bin(a ^ b).count("1")
