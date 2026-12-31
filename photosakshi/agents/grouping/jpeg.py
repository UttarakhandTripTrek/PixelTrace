"""Prove simple JPEG transformations by reproducing their decoded pixels."""

from io import BytesIO

import cv2
import numpy as np
from PIL import Image, JpegImagePlugin


def reproduced_jpeg(candidate_path, original_path, origin=None):
    with Image.open(candidate_path) as candidate, Image.open(original_path) as original:
        if (candidate.format != "JPEG" or original.format != "JPEG"
                or candidate.mode != original.mode or candidate.mode not in ("RGB", "L")
                or candidate.getexif().get(274, 1) != 1 or original.getexif().get(274, 1) != 1):
            return False
        if origin is None and candidate.size != original.size:
            return False
        if origin is not None:
            if candidate.size == original.size:
                return False
            original = _crop_at_origin(original, candidate, origin)
            if original is None:
                return False
        with BytesIO() as encoded:
            original.save(encoded, format="JPEG", qtables=candidate.quantization,
                          subsampling=JpegImagePlugin.get_sampling(candidate))
            encoded.seek(0)
            with Image.open(encoded) as reproduced:
                return reproduced.tobytes() == candidate.tobytes()


def _crop_at_origin(original, candidate, origin):
    # The feature estimate is at thumbnail scale. Refine its location against
    # native pixels before trying to reproduce the JPEG from a whole-pixel crop.
    x, y = (round(fraction * size) for fraction, size in zip(origin, original.size))
    width, height = candidate.size
    radius = 3
    left, top = max(0, x - radius), max(0, y - radius)
    right = min(original.width, x + width + radius)
    bottom = min(original.height, y + height + radius)
    if right - left < width or bottom - top < height:
        return None
    patch_width, patch_height = min(512, width), min(512, height)
    inset_x, inset_y = (width - patch_width) // 2, (height - patch_height) // 2
    search_width, search_height = right - left - width + patch_width, bottom - top - height + patch_height
    search_x, search_y = left + inset_x, top + inset_y
    search = np.asarray(original.crop((search_x, search_y, search_x + search_width,
                                       search_y + search_height)).convert("L"))
    template = np.asarray(candidate.crop((inset_x, inset_y, inset_x + patch_width,
                                          inset_y + patch_height)).convert("L"))
    _, _, (dx, dy), _ = cv2.minMaxLoc(cv2.matchTemplate(search, template, cv2.TM_SQDIFF))
    x, y = left + dx, top + dy
    return original.crop((x, y, x + width, y + height))
