"""Compatibility import for the reporting package."""

import sys

from .reporting import evaluation as _implementation

sys.modules[__name__] = _implementation
