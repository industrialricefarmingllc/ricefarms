"""Adapter registry.

Adding a source means adding one module and one line here.  The widget and the
schema never change.  See docs/ADAPTERS.md.
"""

from __future__ import annotations

from .base import Adapter, AdapterError, NotSupported
from .bluesky import BlueskyAdapter
from .discord import DiscordAdapter
from .hackernews import HackerNewsAdapter
from .nexusmods import NexusModsAdapter
from .twitter import TwitterAdapter
from .youtube import YouTubeAdapter

# Order is the order the source picker draws.
ADAPTER_CLASSES: tuple[type[Adapter], ...] = (
    HackerNewsAdapter,
    TwitterAdapter,
    BlueskyAdapter,
    YouTubeAdapter,
    NexusModsAdapter,
    DiscordAdapter,
)

_ADAPTERS: dict[str, Adapter] = {}


def all_adapters() -> list[Adapter]:
    if not _ADAPTERS:
        for cls in ADAPTER_CLASSES:
            instance = cls()
            _ADAPTERS[instance.id] = instance
    return list(_ADAPTERS.values())


def get(source_id: str) -> Adapter | None:
    return {a.id: a for a in all_adapters()}.get(source_id)


__all__ = ["Adapter", "AdapterError", "NotSupported", "all_adapters", "get"]
