"""Filesystem cache and local state.

Cache is disposable (safe to delete any time).  State is the user's: optimistic
likes, comments waiting for a relay, and the event log other Lucid components
can watch.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import Paths


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, value: Any, *, indent: int | None = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                value,
                handle,
                ensure_ascii=False,
                sort_keys=True,
                indent=indent,
                separators=(",", ":") if indent is None else None,
            )
            handle.write("\n")
        os.replace(temp, path)
    except Exception:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:20]


@contextmanager
def _locked(path: Path):
    """Cross-process lock for read-modify-write JSON files.

    Comment sends are deliberately concurrent, so two service processes can
    finish at the same time. Without a lock, one overlay or sent-item write
    would replace the other one's entry.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    with lock.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class Store:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.paths.ensure()

    # ---------------------------------------------------------------- streams
    def streams(self) -> dict[str, Any]:
        return read_json(self.paths.cache / "streams.json", {}) or {}

    def put_streams(self, value: dict[str, Any]) -> None:
        write_json(self.paths.cache / "streams.json", value)

    # ------------------------------------------------------------------ items
    @property
    def recent_path(self) -> Path:
        return self.paths.cache / "recent-items.json"

    def put_recent(self, items: list[dict[str, Any]]) -> None:
        merged: dict[str, dict[str, Any]] = {}
        for item in (read_json(self.recent_path, {}) or {}).get("items") or []:
            if isinstance(item, dict) and item.get("id"):
                merged[str(item["id"])] = item
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                merged[str(item["id"])] = item
        values = sorted(merged.values(), key=lambda i: str(i.get("created_at") or ""), reverse=True)[:200]
        write_json(self.recent_path, {"items": values})

    @property
    def sent_path(self) -> Path:
        return self.paths.cache / "sent-items.json"

    def put_sent_item(self, item: dict[str, Any]) -> None:
        if not isinstance(item, dict) or not item.get("id"):
            return
        with _locked(self.sent_path):
            merged: dict[str, dict[str, Any]] = {}
            for value in (read_json(self.sent_path, {}) or {}).get("items") or []:
                if isinstance(value, dict) and value.get("id"):
                    merged[str(value["id"])] = value
            merged[str(item["id"])] = item
            values = sorted(merged.values(), key=lambda value: str(value.get("created_at") or ""), reverse=True)[:100]
            write_json(self.sent_path, {"items": values})

    def remove_sent_item(self, item_id: str) -> None:
        with _locked(self.sent_path):
            values = [
                value
                for value in (read_json(self.sent_path, {}) or {}).get("items") or []
                if isinstance(value, dict) and value.get("id") != item_id
            ]
            write_json(self.sent_path, {"items": values})

    @property
    def engaged_path(self) -> Path:
        return self.paths.state / "engaged-items.json"

    def put_engaged_item(self, item: dict[str, Any]) -> None:
        """Keep a snapshot of a post the reader replied to.

        X (and other rolling timelines) eventually drop an older post from the
        stream cache. Without a local copy the feed loses a conversation the
        reader just participated in, even though its thread overlay still
        exists.
        """
        if not isinstance(item, dict) or not item.get("id"):
            return
        with _locked(self.engaged_path):
            merged: dict[str, dict[str, Any]] = {}
            for value in (read_json(self.engaged_path, {}) or {}).get("items") or []:
                if isinstance(value, dict) and value.get("id"):
                    merged[str(value["id"])] = value
            merged[str(item["id"])] = item
            values = sorted(
                merged.values(),
                key=lambda value: str(
                    ((value.get("extra") or {}).get("latest") or {}).get("created_at")
                    or value.get("created_at")
                    or ""
                ),
                reverse=True,
            )[:100]
            write_json(self.engaged_path, {"items": values})

    def engaged_items(self) -> list[dict[str, Any]]:
        value = read_json(self.engaged_path, {}) or {}
        return [item for item in value.get("items") or [] if isinstance(item, dict)]

    def remove_thread_overlay(self, comment_id: str) -> None:
        with _locked(self.overlays_path):
            value = read_json(self.overlays_path, {}) or {}
            changed = False
            for item_id, comments in list(value.items()):
                kept = [comment for comment in comments or [] if comment.get("id") != comment_id]
                if len(kept) != len(comments or []):
                    changed = True
                    value[item_id] = kept
            if changed:
                write_json(self.overlays_path, value)

    def drop_thread(self, item_id: str) -> None:
        try:
            (self.paths.cache / "threads" / f"{_key(item_id)}.json").unlink()
        except OSError:
            pass

    def _item_path(self, stream_id: str) -> Path:
        return self.paths.cache / "items" / f"{_key(stream_id)}.json"

    def item_cache(self, stream_id: str) -> dict[str, Any] | None:
        value = read_json(self._item_path(stream_id))
        return value if isinstance(value, dict) else None

    def put_item_cache(self, stream_id: str, items: list[dict[str, Any]]) -> None:
        write_json(
            self._item_path(stream_id),
            {"stream_id": stream_id, "fetched_at": int(time.time()), "items": items},
        )

    # ------------------------------------------------------------------ search
    @property
    def search_path(self) -> Path:
        return self.paths.cache / "search.sqlite3"

    def _search_connection(self) -> sqlite3.Connection:
        self.search_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.search_path, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                source TEXT,
                created_at TEXT,
                hay TEXT,
                streams TEXT,
                data TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS items_created ON items(created_at)")
        return conn

    def index_items(self, items: list[dict[str, Any]], keep_days: int = 7) -> None:
        """Keep a seven-day searchable copy of posts the card has seen."""
        rows: list[tuple[str, str, str, str, str, str]] = []
        for item in items or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            author = item.get("author") or {}
            extra = item.get("extra") or {}
            created = str(item.get("created_at") or "")
            preview = " ".join(
                str(comment.get("body") or "")
                for comment in item.get("comments_preview") or []
                if isinstance(comment, dict)
            )
            hay = " ".join(
                str(value or "")
                for value in (
                    item.get("title"),
                    item.get("body"),
                    preview,
                    extra.get("search_text"),
                    author.get("display_name"),
                    author.get("handle"),
                    extra.get("channel"),
                    item.get("source"),
                )
            ).lower()
            streams = "|" + "|".join(str(value) for value in item.get("stream_ids") or []) + "|"
            rows.append(
                (
                    str(item["id"]),
                    str(item.get("source") or ""),
                    created,
                    hay,
                    streams,
                    json.dumps(item, ensure_ascii=False, separators=(",", ":")),
                )
            )
        if not rows:
            return
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - max(1, keep_days) * 86400))
        with self._search_connection() as conn:
            conn.executemany(
                """
                INSERT INTO items (id, source, created_at, hay, streams, data)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    source = excluded.source,
                    created_at = excluded.created_at,
                    hay = CASE WHEN length(excluded.hay) > length(items.hay)
                               THEN excluded.hay ELSE items.hay END,
                    streams = CASE WHEN length(excluded.streams) > length(items.streams)
                                   THEN excluded.streams ELSE items.streams END,
                    data = excluded.data
                """,
                rows,
            )
            conn.execute("DELETE FROM items WHERE created_at <> '' AND created_at < ?", (cutoff,))

    def search_count(self) -> int:
        try:
            with self._search_connection() as conn:
                row = conn.execute("SELECT COUNT(*) FROM items").fetchone()
                return int(row[0] if row else 0)
        except Exception:
            return 0

    def search_items(
        self,
        query: str,
        stream_ids: list[str] | None = None,
        limit: int = 60,
        before: str = "",
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        words = [word for word in str(query or "").lower().split() if word]
        if not words:
            return []
        clauses = ["hay LIKE ?" for _ in words]
        params: list[Any] = [f"%{word}%" for word in words]
        if stream_ids:
            clauses.append("(" + " OR ".join("streams LIKE ?" for _ in stream_ids) + ")")
            params.extend(f"%|{stream_id}|%" for stream_id in stream_ids)
        if str(before or "").strip():
            # The same time+id tie-break the feed cursor uses, so two posts
            # sharing a second cannot hide the rest of the page.
            clauses.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([str(before), str(before), str(before_id or "")])
        params.append(max(1, min(500, int(limit or 60))))
        sql = "SELECT data FROM items WHERE " + " AND ".join(clauses) + " ORDER BY created_at DESC LIMIT ?"
        try:
            with self._search_connection() as conn:
                rows = conn.execute(sql, params).fetchall()
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                value = json.loads(row[0])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(value, dict):
                out.append(value)
        return out

    def recent_items(
        self,
        stream_ids: list[str],
        limit: int = 60,
        before: str = "",
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        if not stream_ids:
            return []
        clauses = " OR ".join("streams LIKE ?" for _ in stream_ids)
        params: list[Any] = [f"%|{stream_id}|%" for stream_id in stream_ids]
        clause = "(" + clauses + ")"
        if str(before or "").strip():
            clause += " AND (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend([str(before), str(before), str(before_id or "")])
        params.append(max(1, min(500, int(limit or 60))))
        sql = "SELECT data FROM items WHERE " + clause + " ORDER BY created_at DESC LIMIT ?"
        try:
            with self._search_connection() as conn:
                rows = conn.execute(sql, params).fetchall()
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                value = json.loads(row[0])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(value, dict):
                out.append(value)
        return out

    def index_comments(self, item_id: str, comments: list[dict[str, Any]]) -> None:
        """Append a fetched thread's text to its root's searchable row."""
        text = " ".join(
            str(comment.get("body") or "")
            for comment in comments or []
            if isinstance(comment, dict)
        ).strip().lower()
        if not text:
            return
        try:
            with self._search_connection() as conn:
                row = conn.execute("SELECT hay FROM items WHERE id = ?", (item_id,)).fetchone()
                if row:
                    hay = (str(row[0] or "") + " " + text)[-40000:]
                    conn.execute("UPDATE items SET hay = ? WHERE id = ?", (hay, item_id))
        except Exception:
            pass

    def index_cached_items(self, keep_days: int = 7) -> None:
        items: list[dict[str, Any]] = []
        for cache in self.all_item_caches():
            items.extend(item for item in cache.get("items") or [] if isinstance(item, dict))
        items.extend((read_json(self.sent_path, {}) or {}).get("items") or [])
        self.index_items(items, keep_days=keep_days)
        for path in sorted((self.paths.cache / "threads").glob("*.json")):
            value = read_json(path, {})
            if isinstance(value, dict) and value.get("item_id"):
                self.index_comments(str(value["item_id"]), list(value.get("comments") or []))

    def set_item_cache_items(self, stream_id: str, items: list[dict[str, Any]]) -> None:
        """Replace just the item list, keeping pagination/cache metadata."""
        cache = self.item_cache(stream_id) or {}
        cache["stream_id"] = stream_id
        cache["items"] = items
        write_json(self._item_path(stream_id), cache)

    def merge_item_cache(
        self,
        stream_id: str,
        items: list[dict[str, Any]],
        limit: int = 0,
        keep: int = 200,
        exhausted: bool | None = None,
    ) -> None:
        """Merge a fetch into the stream's rolling history.

        A live refresh may ask for only the newest few items; the older ones
        already in the cache must survive so the feed can keep scrolling back.
        """
        current = self.item_cache(stream_id) or {}
        merged: dict[str, dict[str, Any]] = {}
        for item in current.get("items") or []:
            if isinstance(item, dict) and item.get("id"):
                merged[str(item["id"])] = item

        def native_ids(item: dict[str, Any]) -> set[str]:
            ref = item.get("ref") or {}
            ids = {str(value) for value in ref.get("message_ids") or [] if value}
            if ref.get("message_id"):
                ids.add(str(ref["message_id"]))
            return ids

        incoming_ids: set[str] = set()
        incoming_keys: set[str] = set()
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            incoming_keys.add(str(item["id"]))
            incoming_ids |= native_ids(item)
        if incoming_ids:
            # A fresh grouping supersedes any cached root that shares one of
            # its messages. Without this the old and new group boundaries both
            # survive and the feed shows the conversation twice.
            for key in list(merged):
                if key in incoming_keys:
                    continue
                if native_ids(merged[key]) & incoming_ids:
                    merged.pop(key, None)

        for item in items:
            if isinstance(item, dict) and item.get("id"):
                merged[str(item["id"])] = item
        def freshness(item: dict) -> str:
            latest = ((item.get("extra") or {}).get("latest") or {}).get("created_at")
            return str(latest or item.get("created_at") or "")

        # Keep recently-active Discord conversations in the rolling cache even
        # when their first message is old; the feed order uses the same clock.
        values = sorted(merged.values(), key=freshness, reverse=True)[: max(1, keep)]
        asked = max(int(current.get("limit") or 0), int(limit or 0))
        # An incremental Discord fetch returns nothing when the conversation
        # has no new messages. That is not the end of history: keep the state
        # the cache already had instead of marking the stream exhausted.
        if exhausted is None:
            exhausted = bool(limit and len(items) < limit) if items else bool(current.get("exhausted"))
        write_json(
            self._item_path(stream_id),
            {
                "stream_id": stream_id,
                "fetched_at": int(time.time()),
                "limit": asked,
                "exhausted": exhausted,
                "items": values,
            },
        )

    def all_item_caches(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for path in sorted((self.paths.cache / "items").glob("*.json")):
            value = read_json(path)
            if isinstance(value, dict):
                out.append(value)
        return out

    def patch_item(self, item_id: str, patch: dict[str, Any]) -> None:
        """Update an item in every cache that may still hold it."""
        if not item_id or not patch:
            return
        paths = [self.sent_path, self.recent_path]
        paths.extend(sorted((self.paths.cache / "items").glob("*.json")))
        for path in paths:
            value = read_json(path)
            if not isinstance(value, dict):
                continue
            items = value.get("items") or []
            changed = False
            for item in items:
                if isinstance(item, dict) and item.get("id") == item_id:
                    item.update(patch)
                    changed = True
            if changed:
                write_json(path, value)
        try:
            with self._search_connection() as conn:
                row = conn.execute("SELECT data FROM items WHERE id = ?", (str(item_id),)).fetchone()
                if row:
                    data = json.loads(row[0])
                    if isinstance(data, dict):
                        data.update(patch)
                        conn.execute(
                            "UPDATE items SET data = ? WHERE id = ?",
                            (json.dumps(data, ensure_ascii=False, separators=(",", ":")), str(item_id)),
                        )
        except Exception:
            pass

    @property
    def own_comments_path(self) -> Path:
        return self.paths.state / "own-comments.json"

    def put_own_comment(self, comment: dict[str, Any]) -> None:
        if not isinstance(comment, dict) or not comment.get("id") or not comment.get("post_id"):
            return
        value = dict(comment)
        value.setdefault("source", str(value.get("id") or "").split("/", 1)[0])
        with _locked(self.own_comments_path):
            current = read_json(self.own_comments_path, {}) or {}
            merged: dict[str, dict[str, Any]] = {}
            for item in current.get("items") or []:
                if isinstance(item, dict) and item.get("id"):
                    merged[str(item["id"])] = item
            merged[str(value["id"])] = value
            values = sorted(
                merged.values(),
                key=lambda item: str(item.get("created_at") or ""),
                reverse=True,
            )[:200]
            write_json(self.own_comments_path, {"items": values})

    def own_comments(self) -> list[dict[str, Any]]:
        value = read_json(self.own_comments_path, {}) or {}
        return [item for item in value.get("items") or [] if isinstance(item, dict)]

    def search_item(self, item_id: str) -> dict[str, Any] | None:
        try:
            with self._search_connection() as conn:
                row = conn.execute("SELECT data FROM items WHERE id = ?", (str(item_id),)).fetchone()
        except Exception:
            return None
        if not row:
            return None
        try:
            value = json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def find_item(self, item_id: str) -> dict[str, Any] | None:
        # Prefer the copy the feed actually served. A just-sent local echo in
        # sent-items is intentionally ungrouped (it only knows its own
        # message), so preferring it made a grouped post lose its follow-up
        # messages to the comment list when the thread opened.
        for item in (read_json(self.recent_path, {}) or {}).get("items") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                return item
        for item in (read_json(self.sent_path, {}) or {}).get("items") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                return item
        for cache in self.all_item_caches():
            for item in cache.get("items") or []:
                if item.get("id") == item_id:
                    return item
        return self.search_item(item_id)

    def find_comment(self, comment_id: str) -> dict[str, Any] | None:
        """Comments are liked by their own id, not their root item's."""
        for path in sorted((self.paths.cache / "threads").glob("*.json")):
            value = read_json(path)
            if not isinstance(value, dict):
                continue
            for comment in value.get("comments") or []:
                if comment.get("id") == comment_id:
                    return comment
        for comments in (read_json(self.overlays_path, {}) or {}).values():
            for comment in comments or []:
                if comment.get("id") == comment_id:
                    return comment
        for path in sorted((self.paths.state / "outbox").glob("*.json")):
            value = read_json(path)
            if isinstance(value, dict) and isinstance(value.get("comment"), dict) and value["comment"].get("id") == comment_id:
                return value["comment"]
        return None

    # ----------------------------------------------------------------- threads
    def thread_cache(self, item_id: str) -> dict[str, Any] | None:
        value = read_json(self.paths.cache / "threads" / f"{_key(item_id)}.json")
        return value if isinstance(value, dict) else None

    def put_thread(self, item_id: str, comments: list[dict[str, Any]], limit: int = 0, version: int = 0) -> None:
        write_json(
            self.paths.cache / "threads" / f"{_key(item_id)}.json",
            {
                "item_id": item_id,
                "version": int(version or 0),
                "fetched_at": int(time.time()),
                "limit": int(limit or 0),
                "comments": comments,
            },
        )

    # ------------------------------------------------------------------- media
    def _media_path(self, url: str) -> Path:
        return self.paths.cache / "media" / f"{_key(url)}.json"

    def media(self, url: str, max_age: int = 10800) -> dict[str, Any] | None:
        value = read_json(self._media_path(url))
        if not isinstance(value, dict):
            return None
        if time.time() - float(value.get("fetched_at") or 0) > max_age:
            return None
        return value

    def put_media(self, url: str, playable: str, verified: bool = True) -> None:
        write_json(
            self._media_path(url),
            {
                "url": url,
                "playable": playable,
                "fetched_at": int(time.time()),
                "verified_at": int(time.time()) if verified else 0,
            },
        )

    # ------------------------------------------------------------------- state
    @property
    def likes_path(self) -> Path:
        return self.paths.state / "local-likes.json"

    def local_likes(self) -> dict[str, bool]:
        return read_json(self.likes_path, {}) or {}

    def set_local_like(self, item_id: str, value: bool) -> None:
        likes = self.local_likes()
        likes[item_id] = bool(value)
        write_json(self.likes_path, likes)

    @property
    def notifications_path(self) -> Path:
        return self.paths.state / "notified-items.json"

    def notification_state(self) -> dict[str, Any]:
        value = read_json(self.notifications_path, {}) or {}
        if not isinstance(value, dict):
            return {"initialized": False, "ids": {}, "latest": ""}
        ids = value.get("ids")
        if not isinstance(ids, dict):
            ids = {}
        replies = value.get("replies")
        if not isinstance(replies, dict):
            replies = {}
        try:
            checked = float(value.get("reply_checked_at") or 0)
        except (TypeError, ValueError):
            checked = 0.0
        return {
            "initialized": bool(value.get("initialized")),
            "ids": dict(ids),
            "latest": str(value.get("latest") or ""),
            "replies": dict(replies),
            "replies_initialized": bool(value.get("replies_initialized")),
            "reply_checked_at": checked,
        }

    def save_notification_state(self, value: dict[str, Any]) -> None:
        write_json(self.notifications_path, value)

    @property
    def overlays_path(self) -> Path:
        return self.paths.state / "thread-overlays.json"

    def thread_overlay(self, item_id: str) -> list[dict[str, Any]]:
        value = read_json(self.overlays_path, {}) or {}
        return list(value.get(item_id) or [])

    def add_thread_overlay(self, item_id: str, comment: dict[str, Any]) -> None:
        with _locked(self.overlays_path):
            value = read_json(self.overlays_path, {}) or {}
            comments = [c for c in value.get(item_id) or [] if c.get("id") != comment.get("id")]
            comments.append(comment)
            value[item_id] = comments[-20:]
            write_json(self.overlays_path, value)

    def outbox(self, payload: dict[str, Any]) -> Path:
        stamp = f"{int(time.time() * 1000)}-{_key(payload.get('item_id', '') + payload.get('body', ''))}.json"
        path = self.paths.state / "outbox" / stamp
        write_json(path, payload)
        return path

    def event(self, kind: str, payload: dict[str, Any]) -> None:
        record = {"at": int(time.time()), "kind": kind, **payload}
        path = self.paths.state / "logs" / "events.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
