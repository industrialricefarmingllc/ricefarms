"""Configuration and filesystem locations.

Config is TOML at (in order):
  $LUCID_SOCIAL_CONFIG
  $XDG_CONFIG_HOME/lucid-social/config.toml  (default ~/.config/...)
  <repo>/config/config.toml

Secrets are read from the environment with ${VAR} or ${VAR:-fallback}, so the
config file itself can be committed or shared.  Nothing secret is ever written
back into the repo or into the feed cache.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP = "lucid-social"


def _xdg(name: str, fallback: str) -> Path:
    return Path(os.environ.get(name) or os.path.expanduser(fallback))


@dataclass
class Paths:
    home: Path = field(default_factory=lambda: Path.home())
    config: Path = field(default_factory=lambda: _xdg("XDG_CONFIG_HOME", "~/.config") / APP / "config.toml")
    cache: Path = field(default_factory=lambda: _xdg("XDG_CACHE_HOME", "~/.cache") / APP)
    state: Path = field(default_factory=lambda: _xdg("XDG_STATE_HOME", "~/.local/state") / APP)
    repo: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)

    @property
    def credentials(self) -> Path:
        return self.config.parent / "credentials.toml"

    def ensure(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        for path in (self.cache / "items", self.cache / "threads", self.state / "outbox", self.state / "logs"):
            path.mkdir(parents=True, exist_ok=True)

    @property
    def candidates(self) -> list[Path]:
        out: list[Path] = []
        if os.environ.get("LUCID_SOCIAL_CONFIG"):
            out.append(Path(os.environ["LUCID_SOCIAL_CONFIG"]).expanduser())
        out.append(self.config)
        out.append(self.repo / "config" / "config.toml")
        return out


_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def expand_env(value: Any) -> Any:
    if not isinstance(value, str):
        return value

    def sub(match: re.Match[str]) -> str:
        return os.environ.get(match.group(1), match.group(2) or "")

    return _ENV_RE.sub(sub, value)


def expand_tree(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: expand_tree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_tree(v) for v in value]
    return expand_env(value)


DEFAULTS: dict[str, Any] = {
    "schema": 1,
    "feed": {
        "limit": 20,
        "comment_preview": 3,
        "max_comments": 60,
        "refresh_seconds": 60,
        "group_window_seconds": 7200,
    },
    "cache": {"ttl_seconds": 45, "streams_ttl_seconds": 3600, "emoji_ttl_seconds": 21600, "gif_ttl_seconds": 21600},
    "comments": {"relay_command": [], "allow_local_outbox": True},
    # OAuth client registrations are app-level values, not per-user secrets.
    # The widget's browser sign-in stores the resulting user tokens separately.
    "oauth": {
        "x": {"client_id": "", "client_secret": "", "redirect_uri": "", "scopes": []},
        "youtube": {"client_id": "", "client_secret": "", "redirect_uri": "", "scopes": []},
    },
    "sources": {
        "hackernews": {"enabled": True, "streams": ["front_page", "new", "best"], "users": [], "min_new_score": 7},
        # Bluesky is opt-in: the public discover feed is useful, but pulling
        # bsky.app and What's Hot into every new card is surprising.
        "bluesky": {"enabled": False, "handles": [], "feeds": [], "searches": [], "home": False},
        "youtube": {"enabled": True, "channels": [], "playlists": [], "searches": []},
        "nexusmods": {"enabled": True},
        "discord": {
            "enabled": True,
            "guilds": [],
            "channels": [],
            "group_window_seconds": 7200,
            "user_token": "",
            "include_dms": True,
            "auto_guilds": True,
            "include_channel_streams": False,
            "max_guilds": 50,
            "max_dms": 20,
            "local_data_dir": "",
            "local_binary": "",
            "accounts": [],
        },
        "twitter": {
            "enabled": True,
            "users": [],
            "lists": [],
            "queries": [],
            "home": False,
            "browser_cdp": "",
            "browser_activate": True,
            "browser_actions": False,
            "browser_refresh_seconds": 180,
        },
    },
}


@dataclass
class Config:
    data: dict[str, Any]
    paths: Paths
    loaded_from: Path | None = None
    credentials_from: Path | None = None

    def source(self, source_id: str) -> dict[str, Any]:
        return dict((self.data.get("sources") or {}).get(source_id) or {})

    def source_enabled(self, source_id: str) -> bool:
        return bool(self.source(source_id).get("enabled", True))

    def setting(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def fingerprint(self) -> str:
        """Changes whenever the effective config changes, including its path."""
        payload = {
            "path": str(self.loaded_from or ""),
            "data": self.data,
        }
        return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]

    @property
    def feed_limit(self) -> int:
        return max(1, min(200, int(self.setting("feed.limit", 40) or 40)))

    @property
    def ttl(self) -> int:
        return max(30, int(self.setting("cache.ttl_seconds", 300) or 300))

    @property
    def streams_ttl(self) -> int:
        return max(60, int(self.setting("cache.streams_ttl_seconds", 3600) or 3600))


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load(paths: Paths | None = None) -> Config:
    paths = paths or Paths()
    found: Path | None = None
    raw: dict[str, Any] = {}
    for candidate in paths.candidates:
        if candidate.is_file():
            with candidate.open("rb") as handle:
                raw = tomllib.load(handle)
            found = candidate
            break
    credentials_found: Path | None = None
    if paths.credentials.is_file():
        from .credentials import read as read_credentials

        try:
            raw = deep_merge(raw, read_credentials(paths))
            credentials_found = paths.credentials
        except Exception:
            pass
    data = deep_merge(DEFAULTS, expand_tree(raw))
    data.setdefault("sources", {})
    for source_id, source_data in DEFAULTS["sources"].items():
        data["sources"].setdefault(source_id, dict(source_data))
    paths.ensure()
    return Config(data=data, paths=paths, loaded_from=found, credentials_from=credentials_found)
