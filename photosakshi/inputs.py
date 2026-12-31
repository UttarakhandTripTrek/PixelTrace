"""Compatibility import for the inventory package."""

import sys

from .agents.inventory import inputs as _implementation

sys.modules[__name__] = _implementation
