"""Compatibility import for the labelling package."""

import sys

from .agents.labelling import references as _implementation

sys.modules[__name__] = _implementation
