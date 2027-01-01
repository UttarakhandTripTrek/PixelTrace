"""Compatibility import for the workflow package."""

import sys

from .workflow import arrivals as _implementation

sys.modules[__name__] = _implementation
