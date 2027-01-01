"""Compatibility import for the storage package."""

import sys

from .storage import catalog as _implementation

sys.modules[__name__] = _implementation
