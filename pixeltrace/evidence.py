"""Compatibility import for the evidence package."""

import sys

from .agents.evidence import worker as _implementation

sys.modules[__name__] = _implementation
