"""Pixel and geometric checks for a candidate pair."""

import cv2
import numpy as np

from .jpeg import reproduced_jpeg
from .vision import hamming


def image_agreement(left, right):
    difference = cv2.absdiff(left, right)
    return float(difference.mean()), float(np.mean(difference <= 22))


def review_visual_match(match, left, right):
    if not match or match[0] == "unsure" or match[1] in ("reproduced_jpeg", "reproduced_jpeg_crop"):
        return match
    same_size = (left["width"], left["height"]) == (right["width"], right["height"])
    if same_size or "PNG" in (left["format"], right["format"]):
        method = "crop_needs_review" if match[0] == "crop" else "different_pixels_need_review"
        return "unsure", method, match[2]
    return match


def local_agreement(left, right, max_error):
    # Overlapping windows catch small edits that a whole-image average can hide.
    left, right = (cv2.GaussianBlur(image, (5, 5), 1.2) for image in (left, right))
    difference = cv2.absdiff(left, right)
    if difference.ndim == 3:
        difference = difference.max(axis=2)
    window = min(16, *difference.shape)
    local_error = cv2.boxFilter(difference, cv2.CV_32F, (window, window))
    return float(local_error.max()) <= max_error


def is_size_variant(variant, original, *, site_size=False):
    """Check a file named as a generated size against the best-placed crop of its original.

    Sizes that the site generated for many photos already have strong evidence, so they only
    need to show the same picture. Other files must match closely.
    """
    height, width = variant.shape[:2]
    full_height, full_width = original.shape[:2]
    scale = min(full_width / width, full_height / height)
    crop_width, crop_height = width * scale, height * scale
    shrink = 48 / min(crop_width, crop_height)
    whole_size = max(48, round(full_width * shrink)), max(48, round(full_height * shrink))
    size = min(whole_size[0], round(crop_width * shrink)), min(whole_size[1], round(crop_height * shrink))
    first = cv2.resize(variant, size, interpolation=cv2.INTER_AREA)
    whole = cv2.resize(original, whole_size, interpolation=cv2.INTER_AREA)
    fit = cv2.matchTemplate(whole.astype(np.float32), first.astype(np.float32), cv2.TM_SQDIFF)
    _, _, (left, top), _ = cv2.minMaxLoc(fit)
    second = whole[top:top + size[1], left:left + size[0]]
    error, agreed = image_agreement(first, second)
    difference = cv2.absdiff(first, second).max(axis=2)
    local_error = float(cv2.boxFilter(difference, cv2.CV_32F, (6, 6)).max())
    if site_size:
        return error <= 16 and agreed >= .75 and local_error <= 60
    return error <= 8 and agreed >= .95 and local_error <= 25


def adds_no_detail(enlarged, scale):
    """Check that a file larger than its original only stretches the pixels of that original."""
    height, width = enlarged.shape[:2]
    small = cv2.resize(enlarged, (max(1, round(width * scale)), max(1, round(height * scale))),
                       interpolation=cv2.INTER_AREA)
    difference = cv2.absdiff(enlarged, cv2.resize(small, (width, height), interpolation=cv2.INTER_CUBIC))
    return float(np.percentile(difference, 99)) <= 16


def grayscale(image):
    return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image.ndim == 3 else image


def verify(pixels_for, candidate, original, feature, parent_feature, matching, *, path_for=None):
    if hamming(feature.dhash, parent_feature.dhash) <= 8:
        source, target = pixels_for(candidate), pixels_for(original)
        height, width = source.shape[:2]
        target_height, target_width = target.shape[:2]
        if abs((width / height) / (target_width / target_height) - 1) < 0.025:
            first = cv2.resize(grayscale(source), (160, 160), interpolation=cv2.INTER_AREA)
            second = cv2.resize(grayscale(target), (160, 160), interpolation=cv2.INTER_AREA)
            error, agreed = image_agreement(first, second)
            if (error <= matching["resize_max_error"] and agreed >= matching["resize_agreement"]
                    and np.std(first) >= 7):
                if path_for and source.shape == target.shape:
                    first_path, second_path = path_for(candidate), path_for(original)
                    if reproduced_jpeg(first_path, second_path) or reproduced_jpeg(second_path, first_path):
                        return "duplicate", "reproduced_jpeg", 1.0
                size = (min(width, target_width), min(height, target_height))
                resized = [cv2.resize(image, size, interpolation=cv2.INTER_AREA) for image in (source, target)]
                if not local_agreement(*resized, matching["local_max_error"]):
                    return "unsure", "different_pixels_need_review", agreed
                return "scaled", "perceptual_hash_and_pixels", agreed
    if min(len(feature.descriptors), len(parent_feature.descriptors)) < 16:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(feature.descriptors, parent_feature.descriptors, k=2)
    good = [first for first, second in pairs if first.distance < 0.72 * second.distance]
    if len(good) < 12:
        return None
    source_pts = np.float32([feature.points[m.queryIdx] for m in good])
    target_pts = np.float32([parent_feature.points[m.trainIdx] for m in good])
    matrix, mask = cv2.estimateAffinePartial2D(source_pts, target_pts, method=cv2.RANSAC,
                                              ransacReprojThreshold=2.0)
    if matrix is None:
        return None
    inliers = mask.ravel().astype(bool)
    count = int(inliers.sum())
    fraction = count / len(good)
    if count < 12 or fraction < 0.55:
        return None
    source, target = pixels_for(candidate), pixels_for(original)
    height, width = source.shape[:2]
    target_height, target_width = target.shape[:2]
    span = np.ptp(source_pts[inliers], axis=0)
    if span[0] < width * 0.27 or span[1] < height * 0.27:
        return "unsure", "limited_feature_overlap", fraction
    corners = np.float32([[[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]]])
    projected = cv2.transform(corners, matrix)[0]
    x, y = projected.min(axis=0)
    right, bottom = projected.max(axis=0)
    coverage = (right - x) * (bottom - y) / (target_width * target_height)
    if x < -5 or y < -5 or right > target_width + 5 or bottom > target_height + 5:
        return "unsure", "projection_outside_original", fraction
    aligned = cv2.warpAffine(target, matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                             borderMode=cv2.BORDER_REFLECT_101)
    margin = max(2, min(width, height) // 20)
    if min(width, height) <= margin * 2:
        return None
    error, agreed = image_agreement(grayscale(source[margin:-margin, margin:-margin]),
                                    grayscale(aligned[margin:-margin, margin:-margin]))
    if count < 18 or fraction < 0.68:
        return "unsure", "alignment_needs_review", agreed
    relation = "crop" if coverage < 0.94 else "scaled"
    # Preserve the whole-photo check and separately check local changes, including
    # near the edge. Reflected borders handle the subpixel alignment tolerance.
    if error <= matching["crop_max_error"] and agreed >= matching["crop_agreement"]:
        if local_agreement(source[2:-2, 2:-2], aligned[2:-2, 2:-2], matching["local_max_error"]):
            return relation, "local_features_and_aligned_pixels", agreed
    if path_for and relation == "crop":
        if reproduced_jpeg(path_for(candidate), path_for(original), (x / target_width, y / target_height)):
            return "crop", "reproduced_jpeg_crop", 1.0
    return "unsure", "alignment_needs_review", agreed
