"""Canonical JSON and stable identifiers shared across stages."""

import hashlib
import json


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def key(*parts):
    return hashlib.sha256(dump(parts).encode()).hexdigest()
