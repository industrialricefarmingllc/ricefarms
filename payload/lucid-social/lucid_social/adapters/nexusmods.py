"""Nexus Mods.

The v1 API is keyed and rate-limited.  The public API has no notifications
endpoint, so the card mirrors the useful part of the site's bell: updates to
the mods on your tracked list.  Each tracked mod is read individually (with a
small per-mod cache) and sorted by its last update.  Commenting and endorsing
require a web session and are not offered by the API, so the adapter is
read-only.
"""

from __future__ import annotations

import time
from typing import Any

from .. import http, images, model
from ..config import Config
from ..store import read_json, write_json
from ..util import strip_html
from .base import Adapter, AdapterError

API = "https://api.nexusmods.com/v1"
MOD = "https://www.nexusmods.com/{game}/mods/{mod_id}"

# The tracked list is cheap; mod details are fetched once and then kept for a
# while so a one-minute feed refresh does not hammer the API.
TRACKED_TTL = 300
MOD_TTL = 1800
MAX_TRACKED = 200

MOD_FIELDS = (
    "name",
    "summary",
    "description",
    "author",
    "author_url",
    "picture_url",
    "updated_time",
    "uploaded_time",
    "version",
    "endorsement_count",
    "mod_downloads",
    "downloads",
    "category_id",
    "file_name",
    "file_size",
    "file_id",
)


class NexusModsAdapter(Adapter):
    id = "nexusmods"
    title = "Nexus Mods"
    glyph = "notifications"
    auth = "API key"
    homepage = "https://www.nexusmods.com"
    description = "Updates to the mods you track on Nexus Mods."
    docs = "docs/SOURCES.md#nexus-mods"
    auth_fields = [
        {"key": "api_key", "label": "API key", "secret": True, "required": True, "placeholder": "Nexus API key", "help": "Nexus account → API access."},
    ]

    def _key(self, config: Config) -> str:
        return str(config.source(self.id).get("api_key") or "").strip()

    def configured(self, config: Config) -> tuple[bool, str]:
        if not self._key(config):
            return False, "set api_key (Nexus account → API access)"
        return True, ""

    def capabilities(self, config: Config) -> dict[str, bool]:
        return model.capabilities(like=bool(self._key(config)), comment=False, share=True, media=True)

    def streams(self, config: Config) -> list[dict[str, Any]]:
        return [
            self.stream(
                "notifications",
                "Notifications",
                subtitle="Updates to the mods you track",
                kind="feed",
                glyph="notifications",
            )
        ]

    # ------------------------------------------------------------------- caches
    def _cache_path(self, config: Config, *parts: str):
        paths = getattr(config, "paths", None)
        if paths is None:
            return None
        return paths.cache.joinpath("nexus", *parts)

    def _tracked(self, config: Config) -> list[dict[str, Any]]:
        path = self._cache_path(config, "tracked.json")
        cached = read_json(path, {}) if path is not None else {}
        values = (cached or {}).get("mods") or []
        age = time.time() - float((cached or {}).get("fetched_at") or 0)
        if values and age < TRACKED_TTL:
            return values
        try:
            raw = http.get_json(
                f"{API}/user/tracked_mods.json",
                headers={"apikey": self._key(config)},
            ) or []
        except Exception:
            return values
        mods: list[dict[str, Any]] = []
        for value in raw if isinstance(raw, list) else []:
            try:
                mod_id = int((value or {}).get("mod_id") or 0)
            except (TypeError, ValueError):
                continue
            game = str((value or {}).get("domain_name") or "").strip()
            if mod_id and game:
                mods.append({"game": game, "mod_id": mod_id})
        if path is not None:
            write_json(path, {"fetched_at": int(time.time()), "mods": mods})
        return mods

    def _mod(self, config: Config, game: str, mod_id: int) -> dict[str, Any] | None:
        path = self._cache_path(config, "mods", f"{game}_{mod_id}.json")
        cached = read_json(path, {}) if path is not None else {}
        value = (cached or {}).get("mod") if isinstance(cached, dict) else None
        age = time.time() - float((cached or {}).get("fetched_at") or 0) if isinstance(cached, dict) else 0
        if isinstance(value, dict) and value and age < MOD_TTL:
            return value
        try:
            raw = http.get_json(
                f"{API}/games/{http.quote(game)}/mods/{mod_id}.json",
                headers={"apikey": self._key(config)},
            )
        except Exception:
            return value if isinstance(value, dict) and value else None
        if not isinstance(raw, dict) or not raw:
            return value if isinstance(value, dict) and value else None
        trimmed = {key: raw.get(key) for key in MOD_FIELDS if key in raw}
        if path is not None:
            write_json(path, {"fetched_at": int(time.time()), "mod": trimmed})
        return trimmed

    # -------------------------------------------------------------------- fetch
    def fetch(self, stream: dict[str, Any], config: Config, limit: int = 40, before: str = "", before_id: str = "") -> list[dict[str, Any]]:
        name = stream["id"].split("/", 1)[-1]
        if name != "notifications" or not self._key(config):
            return []
        out: list[dict[str, Any]] = []
        for entry in self._tracked(config)[:MAX_TRACKED]:
            game = str(entry.get("game") or "")
            mod_id = entry.get("mod_id")
            if not game or not mod_id:
                continue
            value = self._mod(config, game, int(mod_id))
            if not value:
                continue
            item = self._to_item(value, stream, game, config, mod_id=int(mod_id))
            if item is not None:
                out.append(item)
        out.sort(key=lambda item: model.sort_key(item["created_at"]), reverse=True)
        return out[:limit]

    def _to_item(self, value: dict[str, Any], stream: dict[str, Any], game: str, config: Config, mod_id: Any = None) -> dict[str, Any] | None:
        mod_id = mod_id or value.get("mod_id") or value.get("id")
        if not mod_id:
            return None
        raw_picture = str(value.get("picture_url") or "")
        # Nexus's CDN serves WebP even for .jpg/.gif names, which this Qt
        # build cannot decode. Convert once and serve the cached local file.
        picture = (
            images.decodable(
                config,
                raw_picture,
                animated=raw_picture.split("?", 1)[0].lower().endswith(".gif"),
            )
            if raw_picture
            else ""
        )
        author_name = value.get("author") or value.get("uploaded_by") or "unknown"
        summary = strip_html(value.get("summary") or value.get("description") or "")
        title = value.get("name") or f"Mod {mod_id}"
        mod_url = MOD.format(game=game, mod_id=mod_id)
        luminance = images.mean_luminance(config, picture) if picture else None
        # A Nexus card always exposes the mod page, exactly like an HN story
        # carries its article URL. The card turns a link media entry into the
        # "open link" affordance.
        media_list = [
            model.media("link", mod_url, external_url=mod_url, title=title, alt=title)
        ]
        if picture:
            media_list.append(model.media("image", picture, alt=title, title=title))
        file_name = value.get("file_name") or ""
        if file_name:
            size = value.get("file_size")
            media_list.append(
                model.media(
                    "file",
                    mod_url,
                    filename=file_name,
                    size_bytes=int(size) if size and str(size).isdigit() else None,
                    title=file_name,
                    external_url=mod_url,
                )
            )
        stats_obj = model.stats(
            likes=value.get("endorsement_count") or value.get("endorsements"),
            comments=None,
            score=value.get("downloads") or value.get("mod_downloads"),
        )
        return model.item(
            f"{self.id}/{game}/{mod_id}",
            self.id,
            model.author(author_name, author_name, author_name, "", value.get("author_url") or ""),
            summary,
            value.get("updated_time") or value.get("uploaded_time") or model.iso(),
            title=title,
            url=mod_url,
            media_list=media_list,
            stats_obj=stats_obj,
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"game": game, "mod_id": mod_id, "file_id": value.get("file_id") or ""},
            extra={
                "version": value.get("version") or "",
                "game": _game_name(game),
                "cover_luminance": round(luminance, 4) if luminance is not None else None,
            },
        )


    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        key = self._key(config)
        if not key:
            raise AdapterError("set api_key to endorse mods")
        ref = item.get("ref") or {}
        game = str(ref.get("game") or "")
        mod_id = str(ref.get("mod_id") or item.get("id", "").rsplit("/", 1)[-1])
        if not game or not mod_id:
            raise AdapterError("this item has no Nexus mod id")
        action = "endorse" if on else "abstain"
        query = ""
        version = str((item.get("extra") or {}).get("version") or "")
        if version:
            query = "?" + http.qs({"version": version})
        try:
            http.request(
                f"{API}/games/{http.quote(game)}/mods/{http.quote(mod_id)}/{action}.json{query}",
                method="POST",
                headers={"apikey": key, "Accept": "application/json"},
            )
        except Exception as exc:
            raise AdapterError(f"Nexus Mods rejected the endorsement: {exc}") from exc
        return bool(on)


def _game_name(value: str) -> str:
    aliases = {
        "skyrimspecialedition": "Skyrim SE",
        "skyrim": "Skyrim",
        "fallout4": "Fallout 4",
        "falloutnv": "Fallout: New Vegas",
        "starfield": "Starfield",
        "cyberpunk2077": "Cyberpunk 2077",
        "baldursgate3": "Baldur's Gate 3",
        "stardewvalley": "Stardew Valley",
        "minecraft": "Minecraft",
    }
    return aliases.get(value, value.replace("_", " ").title())
