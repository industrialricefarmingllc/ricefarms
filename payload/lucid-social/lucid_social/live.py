"""Shared on-disk state for the Discord gateway.

The gateway daemon owns the websocket; short-lived feed processes read the same
cache. A fresh marker means the connection is alive, so the adapter must not
issue REST history requests for channels the gateway already covers.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .config import Paths
from .store import read_json, write_json

MARKER_TTL = 90


def directory(paths: Paths, slug: str) -> Path:
    return paths.cache / "discord" / (slug or "default")


def events_path(paths: Paths) -> Path:
    return paths.cache / "discord" / "events.json"


def marker_path(paths: Paths, slug: str) -> Path:
    return directory(paths, slug) / "gateway.json"


def channel_path(paths: Paths, slug: str, channel_id: str) -> Path:
    return directory(paths, slug) / "channels" / f"{channel_id}.json"


def is_live(paths: Paths, slug: str) -> bool:
    value = read_json(marker_path(paths, slug), {}) or {}
    try:
        pid = int(value.get("pid") or 0)
        updated = float(value.get("updated_at") or 0)
    except (TypeError, ValueError):
        return False
    if not pid or time.time() - updated > MARKER_TTL:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_messages(paths: Paths, slug: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    root = directory(paths, slug) / "channels"
    for path in root.glob("*.json") if root.exists() else []:
        value = read_json(path, {}) or {}
        values = value.get("messages") if isinstance(value, dict) else None
        if isinstance(values, list):
            out[path.stem] = values
    return out


def channel_record(paths: Paths, slug: str, channel_id: str) -> dict[str, Any]:
    value = read_json(channel_path(paths, slug, channel_id), {}) or {}
    return value if isinstance(value, dict) else {}


def channel_messages(paths: Paths, slug: str, channel_id: str) -> list[dict[str, Any]] | None:
    if not is_live(paths, slug):
        return None
    values = channel_record(paths, slug, channel_id).get("messages")
    return values if isinstance(values, list) else None


def session_started(paths: Paths, slug: str) -> float:
    """Unix time the current gateway websocket session began."""
    value = read_json(marker_path(paths, slug), {}) or {}
    try:
        return float(value.get("started_at") or 0)
    except (TypeError, ValueError):
        return 0.0


def _merge(existing: list[dict[str, Any]], incoming: list[dict[str, Any]], limit: int = 100) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for value in existing + incoming:
        if isinstance(value, dict) and value.get("id"):
            by_id[str(value["id"])] = value
    values = list(by_id.values())
    values.sort(key=lambda value: str(value.get("timestamp") or ""))
    return values[-limit:]


def seed(paths: Paths, slug: str, channel_id: str, messages: list[dict[str, Any]]) -> None:
    """Merge the initial REST history into the live cache once."""
    if not is_live(paths, slug):
        return
    upsert(paths, slug, channel_id, messages)


def upsert(paths: Paths, slug: str, channel_id: str, messages: list[dict[str, Any]]) -> None:
    import fcntl

    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = channel_path(paths, slug, channel_id)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        existing = current.get("messages") if isinstance(current, dict) else []
        payload = dict(current) if isinstance(current, dict) else {}
        payload["channel_id"] = channel_id
        payload["messages"] = _merge(existing or [], messages)
        write_json(path, payload)


def delete(paths: Paths, slug: str, channel_id: str, message_id: str) -> None:
    import fcntl

    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = channel_path(paths, slug, channel_id)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        existing = current.get("messages") if isinstance(current, dict) else []
        values = [value for value in (existing or []) if str(value.get("id")) != str(message_id)]
        payload = dict(current) if isinstance(current, dict) else {}
        payload["channel_id"] = channel_id
        payload["messages"] = values
        write_json(path, payload)


def roots_path(paths: Paths, slug: str) -> Path:
    return directory(paths, slug) / "roots.json"


def roots(paths: Paths, slug: str) -> set[str]:
    value = read_json(roots_path(paths, slug), {}) or {}
    return {str(item) for item in (value.get("ids") or []) if item}


def mark_root(paths: Paths, slug: str, message_id: str) -> None:
    values = [str(value) for value in (read_json(roots_path(paths, slug), {}) or {}).get("ids") or [] if value]
    message_id = str(message_id or "")
    if message_id and message_id not in values:
        values.append(message_id)
    write_json(roots_path(paths, slug), {"ids": values[-100:]})


def presence_path(paths: Paths, slug: str) -> Path:
    return directory(paths, slug) / "presence.json"


def presence(paths: Paths, slug: str) -> dict[str, Any]:
    value = read_json(presence_path(paths, slug), {}) or {}
    return value if isinstance(value, dict) else {}


def members_path(paths: Paths, slug: str) -> Path:
    return directory(paths, slug) / "members.json"


def members(paths: Paths, slug: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Guild id -> user id -> user object, from GUILD_CREATE and messages."""
    value = read_json(members_path(paths, slug), {}) or {}
    guilds = value.get("guilds") if isinstance(value, dict) else None
    if not isinstance(guilds, dict):
        return {}
    return {
        str(guild): users for guild, users in guilds.items()
        if isinstance(users, dict)
    }


def merge_members(
    paths: Paths,
    slug: str,
    guild_id: str,
    users: list[dict[str, Any]],
    limit: int = 4000,
) -> None:
    import fcntl

    guild_id = str(guild_id or "")
    if not guild_id:
        return
    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = members_path(paths, slug)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        guilds = current.get("guilds") if isinstance(current, dict) else None
        payload = dict(current) if isinstance(current, dict) else {}
        guilds = dict(guilds) if isinstance(guilds, dict) else {}
        known = dict(guilds.get(guild_id) or {})
        for user in users or []:
            if not isinstance(user, dict):
                continue
            uid = str(user.get("id") or "")
            if uid:
                known[uid] = user
        guilds[guild_id] = dict(list(known.items())[-limit:])
        payload["guilds"] = guilds
        write_json(path, payload)


def _presence_update(paths: Paths, slug: str, change: Any) -> None:
    import fcntl

    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = presence_path(paths, slug)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        payload = dict(current) if isinstance(current, dict) else {}
        payload.setdefault("users", {})
        payload.setdefault("dms", {})
        change(payload)
        write_json(path, payload)


def set_presence(paths: Paths, slug: str, user_id: str, status: str) -> None:
    user_id = str(user_id or "")
    status = str(status or "").lower()
    if not user_id or status not in ("online", "idle", "dnd", "offline"):
        return

    def change(payload: dict[str, Any]) -> None:
        payload["users"][user_id] = status

    _presence_update(paths, slug, change)


def reset_presence(paths: Paths, slug: str) -> None:
    """Replace the presence snapshot at READY.

    READY lists every non-offline friend/DM presence. Old entries left over
    from the previous session would otherwise keep showing as online forever.
    """
    def change(payload: dict[str, Any]) -> None:
        payload["users"] = {}
        payload["ready_at"] = time.time()

    _presence_update(paths, slug, change)


def set_dm_recipients(paths: Paths, slug: str, mapping: dict[str, str]) -> None:
    values = {str(key): str(value) for key, value in (mapping or {}).items() if key and value}
    if not values:
        return

    def change(payload: dict[str, Any]) -> None:
        payload["dms"].update(values)

    _presence_update(paths, slug, change)


def mark_gap(paths: Paths, slug: str, channel_id: str, started_at: float) -> None:
    """Remember that this gateway session's gap was already checked."""
    import fcntl

    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = channel_path(paths, slug, channel_id)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        payload = dict(current) if isinstance(current, dict) else {}
        payload["channel_id"] = channel_id
        payload.setdefault("messages", [])
        payload["gap_filled"] = float(started_at)
        write_json(path, payload)


def signal(paths: Paths, slug: str, channel_id: str = "", message_id: str = "") -> None:
    """Wake the widget after a gateway event without a file watch per channel.

    The file keeps a short list, not only the latest event: the widget filters
    by the streams this card shows, and a burst on an unrelated channel would
    otherwise overwrite the one event that should have woken it.
    """
    import fcntl

    path = events_path(paths)
    event = {
        "slug": slug,
        "channel_id": channel_id,
        "message_id": message_id,
        "at": time.time(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    with lock.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        previous = read_json(path, {}) or {}
        events = previous.get("events") if isinstance(previous, dict) else None
        if not isinstance(events, list):
            events = []
            if isinstance(previous, dict) and previous.get("at"):
                events.append(previous)
        events.append(event)
        events = events[-100:]
        payload = dict(event)
        payload["events"] = events
        write_json(path, payload)


def mark_resigned(paths: Paths, slug: str, channel_id: str, when: float | None = None) -> None:
    """Remember when this channel's attachment URLs were last refreshed."""
    import fcntl

    root = directory(paths, slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".lock"
    path = channel_path(paths, slug, channel_id)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = read_json(path, {}) or {}
        payload = dict(current) if isinstance(current, dict) else {}
        payload["channel_id"] = channel_id
        payload["resigned_at"] = float(when or time.time())
        write_json(path, payload)


def typing_path(paths: Paths) -> Path:
    return paths.cache / "discord" / "typing.json"


def set_typing(
    paths: Paths,
    slug: str,
    channel_id: str,
    user_id: str,
    name: str = "",
    seconds: float = 9.0,
) -> None:
    """Record one TYPING_START for the open reader.

    Discord sends no stop event, so an entry simply expires. The file is
    shared by every account's gateway, hence the lock.
    """
    import fcntl

    root = paths.cache / "discord"
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".typing.lock"
    now = time.time()
    channel_id = str(channel_id or "")
    user_id = str(user_id or "")
    if not channel_id or not user_id:
        return
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        payload = read_json(typing_path(paths), {}) or {}
        accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
        channels = accounts.get(str(slug)) if isinstance(accounts.get(str(slug)), dict) else {}
        entries = [
            entry
            for entry in (channels.get(channel_id) or [])
            if isinstance(entry, dict)
            and float(entry.get("until") or 0) > now
            and str(entry.get("user_id") or "") != user_id
        ]
        entries.append(
            {
                "user_id": user_id,
                "name": str(name or ""),
                "until": now + max(1.0, float(seconds or 9.0)),
            }
        )
        channels[channel_id] = entries
        for cid in list(channels):
            fresh = [entry for entry in channels[cid] if float(entry.get("until") or 0) > now]
            if fresh:
                channels[cid] = fresh
            else:
                channels.pop(cid, None)
        accounts[str(slug)] = channels
        for key in list(accounts):
            if not accounts[key]:
                accounts.pop(key, None)
        write_json(typing_path(paths), {"at": now, "accounts": accounts})


def ensure_typing(paths: Paths) -> None:
    """Create the typing file so watchers see updates when the first event lands."""
    path = typing_path(paths)
    if path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"at": time.time(), "accounts": {}})
    except OSError:
        pass


def typing(paths: Paths) -> dict[str, Any]:
    """Every unexpired typing entry, keyed by account and channel."""
    payload = read_json(typing_path(paths), {}) or {}
    accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
    now = time.time()
    out: dict[str, Any] = {}
    for slug, channels in accounts.items():
        if not isinstance(channels, dict):
            continue
        kept: dict[str, Any] = {}
        for channel_id, entries in channels.items():
            fresh = [
                entry
                for entry in (entries or [])
                if isinstance(entry, dict) and float(entry.get("until") or 0) > now
            ]
            if fresh:
                kept[str(channel_id)] = fresh
        if kept:
            out[str(slug)] = kept
    return out


def write_marker(
    paths: Paths,
    slug: str,
    *,
    self_id: str = "",
    pid: int | None = None,
    started_at: float | None = None,
) -> None:
    path = marker_path(paths, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = read_json(path, {}) or {}
    try:
        start = float(previous.get("started_at") or 0) if started_at is None else float(started_at)
    except (TypeError, ValueError):
        start = 0.0
    write_json(
        path,
        {
            "slug": slug,
            "pid": int(pid if pid is not None else os.getpid()),
            "self_id": self_id or previous.get("self_id", ""),
            "started_at": start,
            "updated_at": time.time(),
        },
    )
