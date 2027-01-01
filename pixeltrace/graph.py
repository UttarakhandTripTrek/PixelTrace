"""Compatibility import for the workflow package."""

import sys

from .workflow import graph as _implementation

sys.modules[__name__] = _implementation
