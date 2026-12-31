"""Compatibility import for the inventory package."""

import sys

from .agents.inventory import wordpress_sql as _implementation

sys.modules[__name__] = _implementation
