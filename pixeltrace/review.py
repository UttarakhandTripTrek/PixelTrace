"""Compatibility imports for the local review UI."""

from .web.review import apply_review, decide, get_group, group_row, load_checks, queue, version_for
from .web.server import serve

__all__ = ["apply_review", "decide", "get_group", "group_row", "load_checks", "queue", "serve", "version_for"]
