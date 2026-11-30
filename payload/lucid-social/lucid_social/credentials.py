"""Widget-entered credentials, kept out of config.toml.

The Social widget can ask for an API key or token in place, without editing the
user's hand-written config. Those values land in credentials.toml next to the
config, merged over it, mode 0600. They are never written into the feed cache,
the state directory, or an event log.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Any

from .config import Paths

HEADER = (
    "# Written by the Lucid Social widget. This file is private (0600).\n"
    "# It overrides matching keys in config.toml. Delete a key to fall back.\n"
)


def read(paths: Paths) -> dict[str, Any]:
    path = paths.credentials
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _emit(lines: list[str], path: str, table: dict[str, Any]) -> None:
    scalars = {key: value for key, value in table.items() if not isinstance(value, dict)}
    children = {key: value for key, value in table.items() if isinstance(value, dict)}
    if scalars:
        lines.append(f"[{path}]\n")
        for key in sorted(scalars):
            value = scalars[key]
            if value is None or value == "":
                continue
            # JSON string escaping is valid TOML basic-string escaping.
            lines.append(f"{key} = {json.dumps(str(value), ensure_ascii=False)}\n")
        lines.append("\n")
    for key in sorted(children):
        _emit(lines, f"{path}.{key}", children[key])


def write(paths: Paths, data: dict[str, Any]) -> Path:
    path = paths.credentials
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [HEADER]
    sources = data.get("sources") if isinstance(data.get("sources"), dict) else data
    _emit(lines, "sources", sources)
    temp = path.with_suffix(".tmp")
    temp.write_text("".join(lines), encoding="utf-8")
    os.chmod(temp, 0o600)
    os.replace(temp, path)
    return path


def save(paths: Paths, source_id: str, key: str, value: str) -> Path:
    data = read(paths)
    sources = data.setdefault("sources", {})
    source = sources.setdefault(source_id, {})
    if value == "":
        source.pop(key, None)
    else:
        source[key] = str(value)
    if not source:
        sources.pop(source_id, None)
    if not sources:
        data.pop("sources", None)
    return write(paths, data)


def clear(paths: Paths, source_id: str, key: str) -> Path:
    return save(paths, source_id, key, "")


def save_account(paths: Paths, source_id: str, account_id: str, values: dict[str, Any]) -> Path:
    data = read(paths)
    sources = data.setdefault("sources", {})
    source = sources.setdefault(source_id, {})
    accounts = source.setdefault("widget_accounts", {})
    entry = accounts.setdefault(account_id, {})
    for key, value in values.items():
        if value == "":
            entry.pop(key, None)
        else:
            entry[key] = str(value)
    if not entry:
        accounts.pop(account_id, None)
    if not accounts:
        source.pop("widget_accounts", None)
    return write(paths, data)


def remove_account(paths: Paths, source_id: str, account_id: str) -> Path:
    data = read(paths)
    source = (data.get("sources") or {}).get(source_id) or {}
    accounts = source.get("widget_accounts") or {}
    accounts.pop(account_id, None)
    if not accounts:
        source.pop("widget_accounts", None)
    return write(paths, data)
