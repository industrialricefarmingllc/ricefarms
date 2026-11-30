"""Thin /proc helpers used by the adapters."""
from __future__ import annotations

from .util import (
    descendant_tty_set,
    pid_exists,
    process_has_marker,
    read_cmdline,
    read_comm,
    read_environ,
    read_tty,
    walk_ancestors,
    walk_descendants,
)

__all__ = [
    "descendant_tty_set",
    "pid_exists",
    "process_has_marker",
    "read_cmdline",
    "read_comm",
    "read_environ",
    "read_tty",
    "walk_ancestors",
    "walk_descendants",
]
