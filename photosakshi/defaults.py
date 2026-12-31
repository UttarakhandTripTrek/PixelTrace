"""Compatibility import for the configuration package."""

import sys

from .configuration import defaults as _implementation

sys.modules[__name__] = _implementation
