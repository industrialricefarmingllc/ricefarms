"""Adapter contract.

An adapter is a small, self-contained translator:

    source payload  ->  canonical lucid.social model

It may fetch through the shared HTTP helper but should not write user state.
The service owns caching, filtering, merging and the comment relay.
"""

from __future__ import annotations

from typing import Any

from ..config import Config


class AdapterError(RuntimeError):
    pass


class NotSupported(AdapterError):
    pass


class Adapter:
    id = ""
    title = ""
    glyph = "public"
    auth = "none"
    homepage = ""
    docs = ""
    description = ""
    # What the picker may ask the user for. Each entry is model.auth_field(...).
    auth_fields: list[dict[str, Any]] = []
    # true when the source can carry several identities in one account list
    supports_accounts: bool = False
    # Browser OAuth metadata, when the source has a real user-context flow.
    oauth: dict[str, Any] = {}

    def auth_accounts(self, config: Config) -> list[dict[str, Any]]:
        """Identities the widget may show/edit, without revealing tokens."""
        return []

    def configured(self, config: Config) -> tuple[bool, str]:
        """Return (usable, human explanation).  Never raises."""
        return True, ""

    def streams(self, config: Config) -> list[dict[str, Any]]:
        """Every major stream this source offers, whether selected or not."""
        return []

    def emojis(self, config: Config) -> dict[str, Any]:
        """Custom emoji the source can provide for the picker.

        Sources that have no server-side emoji inventory return the empty
        envelope. Discord is the only one today.
        """
        return {"emojis": [], "errors": [], "stats": {}}

    def gifs(self, config: Config) -> dict[str, Any]:
        """Favourite GIFs the source can provide for the picker.

        Discord stores these in its account settings rather than a server-side
        inventory, so it is the only source today. Sources without favourites
        return the empty envelope.
        """
        return {"gifs": [], "errors": [], "stats": {}}

    def fetch(
        self,
        stream: dict[str, Any],
        config: Config,
        limit: int = 40,
        before: str = "",
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        raise NotImplementedError(f"{self.id} cannot fetch")

    def thread(
        self,
        item: dict[str, Any],
        config: Config,
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        """Return the comment chain, oldest first.  Empty means no comments."""
        return []

    def context(
        self,
        item: dict[str, Any],
        config: Config,
        before: str = "",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        """Messages before the thread root, oldest first. Empty by default."""
        return []

    def post_comment(
        self,
        item: dict[str, Any],
        body: str,
        config: Config,
        reply_to: str = "",
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        raise NotSupported(f"{self.id} cannot post comments")

    def delete(self, item: dict[str, Any], config: Config) -> bool:
        raise NotSupported(f"{self.id} cannot delete messages")

    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        raise NotSupported(f"{self.id} cannot like")

    def set_reaction(self, item: dict[str, Any], emoji: str, on: bool, config: Config) -> list[dict[str, Any]]:
        """Add or remove the account's reaction. Returns the new list."""
        raise NotSupported(f"{self.id} cannot react")

    def open_item(self, item: dict[str, Any], config: Config) -> bool:
        """Open the source's local/client view when it has one."""
        return False

    def capabilities(self, config: Config) -> dict[str, bool]:
        return {
            "like": False,
            "comment": False,
            "share": True,
            "media": True,
            "grouping": False,
            "react": False,
        }

    # Convenience for adapters: a stable namespaced stream id.
    def sid(self, name: str) -> str:
        return f"{self.id}/{name}"

    def stream(
        self,
        name: str,
        title: str,
        *,
        subtitle: str = "",
        kind: str = "feed",
        glyph: str = "",
        avatar_url: str = "",
        configured: bool = True,
        default_selected: bool = True,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from .. import model

        return model.stream(
            self.sid(name),
            self.id,
            title,
            source_title=self.title,
            subtitle=subtitle,
            kind=kind,
            glyph=glyph or self.glyph,
            avatar_url=avatar_url,
            configured=configured,
            default_selected=default_selected,
            extra=extra,
        )
