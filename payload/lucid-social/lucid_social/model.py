"""The canonical Lucid social data model.

Everything a source adapter produces goes through this module.  The widget and
the service both speak this shape, and nothing else.  See docs/DATA-FORMAT.md
and schema/*.schema.json; those files are normative, this code is the working
implementation of the same contract.

The rule that keeps the project simple:

    A source is responsible for *fetching and parsing*.  Once it has parsed a
    source-specific payload it must immediately turn it into these objects.
    No source-specific field is allowed to leak into the widget.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from typing import Any, Iterable

SCHEMA = "lucid.social/feed"
STREAMS_SCHEMA = "lucid.social/streams"
EMOJIS_SCHEMA = "lucid.social/emojis"
GIFS_SCHEMA = "lucid.social/gifs"
SCHEMA_VERSION = 2

SOURCE_CAPABILITIES = ("like", "comment", "share", "media", "grouping", "react")
MEDIA_KINDS = ("image", "video", "audio", "file", "link", "embed")
BODY_FORMATS = ("plain", "markdown", "html")


# ---------------------------------------------------------------- time helpers

def utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def iso(value: _dt.datetime | str | int | float | None = None) -> str:
    """ISO-8601 in UTC, second precision, always with a Z suffix."""
    if value is None:
        value = utcnow()
    if isinstance(value, str):
        if re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$", value):
            return value
        return iso(parse_time(value))
    if isinstance(value, (int, float)):
        # Accept unix seconds or milliseconds.  Feeds are inconsistent here.
        if value > 10_000_000_000:
            value = value / 1000.0
        value = _dt.datetime.fromtimestamp(value, _dt.timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=_dt.timezone.utc)
    return value.astimezone(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_time(value: Any) -> _dt.datetime:
    if isinstance(value, _dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=_dt.timezone.utc)
    text = str(value or "").strip()
    if not text:
        return utcnow()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        # RFC-822 / RSS dates.
        try:
            from email.utils import parsedate_to_datetime

            parsed = parsedate_to_datetime(text)
        except Exception:
            return utcnow()
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=_dt.timezone.utc)


def sort_key(value: Any) -> float:
    return parse_time(value).timestamp()


# ------------------------------------------------------------------- builders

def author(
    id: str,
    handle: str = "",
    display_name: str = "",
    avatar_url: str = "",
    profile_url: str = "",
) -> dict[str, Any]:
    return {
        "id": str(id or ""),
        "handle": str(handle or ""),
        "display_name": str(display_name or handle or id or ""),
        "avatar_url": str(avatar_url or ""),
        "profile_url": str(profile_url or ""),
    }


def stats(
    likes: int | None = None,
    comments: int | None = None,
    reposts: int | None = None,
    score: int | None = None,
) -> dict[str, int | None]:
    return {
        "likes": _count(likes),
        "comments": _count(comments),
        "reposts": _count(reposts),
        "score": _count(score),
    }


def capabilities(
    like: bool = False,
    comment: bool = False,
    share: bool = True,
    media: bool = True,
    grouping: bool = False,
    react: bool = False,
) -> dict[str, bool]:
    return {
        "like": bool(like),
        "comment": bool(comment),
        "share": bool(share),
        "media": bool(media),
        "grouping": bool(grouping),
        "react": bool(react),
    }


def media(
    kind: str,
    url: str,
    *,
    thumbnail_url: str = "",
    alt: str = "",
    width: int | None = None,
    height: int | None = None,
    duration_ms: int | None = None,
    mime: str = "",
    size_bytes: int | None = None,
    filename: str = "",
    title: str = "",
    external_url: str = "",
) -> dict[str, Any]:
    kind = kind if kind in MEDIA_KINDS else "link"
    return {
        "id": _stable_id(url or filename or title),
        "kind": kind,
        "url": str(url or ""),
        "thumbnail_url": str(thumbnail_url or ""),
        "alt": str(alt or ""),
        "width": _positive(width),
        "height": _positive(height),
        "duration_ms": _positive(duration_ms),
        "mime": str(mime or ""),
        "size_bytes": _positive(size_bytes),
        "filename": str(filename or ""),
        "title": str(title or ""),
        "external_url": str(external_url or ""),
    }


def reaction(
    emoji: str = "",
    count: int = 0,
    *,
    me: bool = False,
    id: str = "",
    name: str = "",
    image: str = "",
    animated: bool = False,
) -> dict[str, Any]:
    return {
        "emoji": str(emoji or ""),
        "name": str(name or emoji or ""),
        "id": str(id or ""),
        "image": str(image or ""),
        "animated": bool(animated),
        "count": max(0, int(count or 0)),
        "me": bool(me),
    }


def comment(
    id: str,
    post_id: str,
    author_obj: dict[str, Any],
    body: str,
    created_at: Any,
    *,
    parent_id: str = "",
    depth: int = 0,
    url: str = "",
    media_list: Iterable[dict[str, Any]] | None = None,
    stats_obj: dict[str, Any] | None = None,
    liked: bool | None = None,
    capabilities_obj: dict[str, Any] | None = None,
    grouped: bool = False,
    pending: bool = False,
    ref: dict[str, Any] | None = None,
    reactions: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(id or _stable_id(post_id + body + str(created_at))),
        "post_id": str(post_id or ""),
        "parent_id": str(parent_id or ""),
        "depth": max(0, int(depth or 0)),
        "author": author_obj,
        "body": str(body or ""),
        "body_format": "plain",
        "created_at": iso(created_at),
        "url": str(url or ""),
        "media": list(media_list or []),
        "stats": stats_obj or stats(),
        "liked": liked,
        "capabilities": capabilities_obj or capabilities(like=False, comment=False, share=True),
        "grouped": bool(grouped),
        "pending": bool(pending),
        "ref": ref or {},
        "reactions": list(reactions or []),
    }


def item(
    id: str,
    source: str,
    author_obj: dict[str, Any],
    body: str,
    created_at: Any,
    *,
    title: str = "",
    url: str = "",
    media_list: Iterable[dict[str, Any]] | None = None,
    stats_obj: dict[str, Any] | None = None,
    liked: bool | None = None,
    capabilities_obj: dict[str, Any] | None = None,
    comments_preview: Iterable[dict[str, Any]] | None = None,
    kind: str = "post",
    stream_ids: Iterable[str] | None = None,
    body_format: str = "plain",
    ref: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
    reactions: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(id),
        "source": str(source),
        "stream_ids": list(stream_ids or []),
        "kind": kind if kind in ("post", "thread") else "post",
        "author": author_obj,
        "title": str(title or ""),
        "body": str(body or ""),
        "body_format": body_format if body_format in BODY_FORMATS else "plain",
        "created_at": iso(created_at),
        "url": str(url or ""),
        "media": list(media_list or []),
        "stats": stats_obj or stats(),
        "liked": liked,
        "capabilities": capabilities_obj or capabilities(),
        "comments_preview": list(comments_preview or []),
        "comment_count": (stats_obj or {}).get("comments"),
        "reactions": list(reactions or []),
        "ref": ref or {},
        "extra": extra or {},
    }


def stream(
    id: str,
    source: str,
    title: str,
    *,
    source_title: str = "",
    subtitle: str = "",
    kind: str = "feed",
    glyph: str = "public",
    avatar_url: str = "",
    configured: bool = True,
    default_selected: bool = True,
    capabilities_obj: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(id),
        "source": str(source),
        "source_title": str(source_title or source),
        "title": str(title),
        "subtitle": str(subtitle or ""),
        "kind": str(kind),
        "glyph": str(glyph or "public"),
        "avatar_url": str(avatar_url or ""),
        "configured": bool(configured),
        "default_selected": bool(default_selected),
        "capabilities": capabilities_obj or capabilities(),
        "extra": extra or {},
    }


def auth_field(
    key: str,
    label: str,
    *,
    secret: bool = True,
    required: bool = False,
    placeholder: str = "",
    help: str = "",
) -> dict[str, Any]:
    return {
        "key": str(key),
        "label": str(label),
        "secret": bool(secret),
        "required": bool(required),
        "placeholder": str(placeholder or ""),
        "help": str(help or ""),
    }


def source(
    id: str,
    title: str,
    *,
    description: str = "",
    glyph: str = "public",
    configured: bool = False,
    auth: str = "none",
    message: str = "",
    homepage: str = "",
    docs: str = "",
    streams: Iterable[dict[str, Any]] | None = None,
    auth_fields: Iterable[dict[str, Any]] | None = None,
    auth_accounts: Iterable[dict[str, Any]] | None = None,
    supports_accounts: bool = False,
    oauth: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(id),
        "title": str(title),
        "description": str(description or ""),
        "glyph": str(glyph or "public"),
        "configured": bool(configured),
        "auth": str(auth),
        "message": str(message or ""),
        "homepage": str(homepage or ""),
        "docs": str(docs or ""),
        "streams": list(streams or []),
        "auth_fields": [normalize_auth_field(f) for f in (auth_fields or [])],
        "auth_accounts": [normalize_auth_account(a) for a in (auth_accounts or [])],
        "supports_accounts": bool(supports_accounts),
        "oauth": dict(oauth or {}),
    }


def normalize_auth_account(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value or {})
    return {
        "id": str(out.get("id") or ""),
        "label": str(out.get("label") or out.get("id") or ""),
        "token_key": str(out.get("token_key") or "user_token"),
        "configured": bool(out.get("configured", True)),
        "removable": bool(out.get("removable", False)),
        "detail": str(out.get("detail") or ""),
    }


def normalize_auth_field(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value or {})
    return auth_field(
        out.get("key", ""),
        out.get("label", ""),
        secret=out.get("secret", True),
        required=out.get("required", False),
        placeholder=out.get("placeholder", ""),
        help=out.get("help", ""),
    )


def source_error(source: str, message: str, *, stream_id: str = "", fatal: bool = False) -> dict[str, Any]:
    return {
        "source": str(source),
        "stream_id": str(stream_id),
        "message": str(message),
        "fatal": bool(fatal),
    }


def feed(
    items: Iterable[dict[str, Any]],
    streams: Iterable[dict[str, Any]],
    errors: Iterable[dict[str, Any]] = (),
    *,
    widget_id: str = "",
    stats_obj: dict[str, Any] | None = None,
) -> dict[str, Any]:
    values = list(items)
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso(),
        "widget_id": str(widget_id or ""),
        "items": values,
        "streams": list(streams),
        "errors": list(errors),
        "stats": stats_obj or {"items": len(values), "streams": len(list(streams))},
    }


# --------------------------------------------------------------- normalisation

def normalize_item(value: dict[str, Any]) -> dict[str, Any]:
    """Fill in every key of an item.  Adapters call this on their own output."""
    out = dict(value or {})
    out["id"] = str(out.get("id") or "")
    out["source"] = str(out.get("source") or "")
    out["stream_ids"] = [str(x) for x in (out.get("stream_ids") or [])]
    out["kind"] = out.get("kind") if out.get("kind") in ("post", "thread") else "post"
    out["author"] = _normalize_author(out.get("author"))
    out["title"] = str(out.get("title") or "")
    out["body"] = str(out.get("body") or "")
    out["body_format"] = out.get("body_format") if out.get("body_format") in BODY_FORMATS else "plain"
    out["created_at"] = iso(out.get("created_at"))
    out["url"] = str(out.get("url") or "")
    out["media"] = [_normalize_media(m) for m in (out.get("media") or [])]
    out["stats"] = _normalize_stats(out.get("stats"))
    out["liked"] = out.get("liked") if isinstance(out.get("liked"), bool) else None
    out["capabilities"] = _normalize_caps(out.get("capabilities"))
    out["comments_preview"] = [normalize_comment_value(c) for c in (out.get("comments_preview") or [])]
    out["reactions"] = [_normalize_reaction(r) for r in (out.get("reactions") or [])]
    if out.get("comment_count") is None:
        out["comment_count"] = out["stats"].get("comments")
    out["ref"] = dict(out.get("ref") or {})
    out["extra"] = dict(out.get("extra") or {})
    if not out["id"]:
        out["id"] = f"{out['source']}/{_stable_id(json.dumps([out['author']['id'], out['body'], out['created_at']], sort_keys=True))}"
    return out


def normalize_comment_value(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value or {})
    out["id"] = str(out.get("id") or "")
    # Comments historically had no source field. Callers (notably the QML
    # optimistic-author lookup) then fell back to the requested source for
    # every row, so a Discord preview could be mistaken for the signed-in X
    # author. The id prefix is the authoritative source.
    out["source"] = str(out.get("source") or (out["id"].split("/", 1)[0] if "/" in out["id"] else ""))
    out["post_id"] = str(out.get("post_id") or "")
    out["parent_id"] = str(out.get("parent_id") or "")
    out["depth"] = max(0, int(out.get("depth") or 0))
    out["author"] = _normalize_author(out.get("author"))
    out["body"] = str(out.get("body") or "")
    out["body_format"] = "plain"
    out["created_at"] = iso(out.get("created_at"))
    out["url"] = str(out.get("url") or "")
    out["media"] = [_normalize_media(m) for m in (out.get("media") or [])]
    out["stats"] = _normalize_stats(out.get("stats"))
    out["liked"] = out.get("liked") if isinstance(out.get("liked"), bool) else None
    out["capabilities"] = _normalize_caps(out.get("capabilities"))
    out["grouped"] = bool(out.get("grouped"))
    out["pending"] = bool(out.get("pending"))
    out["ref"] = dict(out.get("ref") or {})
    out["reactions"] = [_normalize_reaction(r) for r in (out.get("reactions") or [])]
    return out


def normalize_stream(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value or {})
    out["id"] = str(out.get("id") or "")
    out["source"] = str(out.get("source") or "")
    out["source_title"] = str(out.get("source_title") or out["source"])
    out["title"] = str(out.get("title") or out["id"])
    out["subtitle"] = str(out.get("subtitle") or "")
    out["kind"] = str(out.get("kind") or "feed")
    out["glyph"] = str(out.get("glyph") or "public")
    out["avatar_url"] = str(out.get("avatar_url") or "")
    out["configured"] = bool(out.get("configured", True))
    out["default_selected"] = bool(out.get("default_selected", True))
    out["capabilities"] = _normalize_caps(out.get("capabilities"))
    out["extra"] = dict(out.get("extra") or {})
    return out


def normalize_source(value: dict[str, Any]) -> dict[str, Any]:
    out = dict(value or {})
    out["id"] = str(out.get("id") or "")
    out["title"] = str(out.get("title") or out["id"])
    out["description"] = str(out.get("description") or "")
    out["glyph"] = str(out.get("glyph") or "public")
    out["configured"] = bool(out.get("configured"))
    out["auth"] = str(out.get("auth") or "none")
    out["message"] = str(out.get("message") or "")
    out["homepage"] = str(out.get("homepage") or "")
    out["docs"] = str(out.get("docs") or "")
    out["streams"] = [normalize_stream(s) for s in (out.get("streams") or [])]
    out["auth_fields"] = [normalize_auth_field(f) for f in (out.get("auth_fields") or [])]
    out["auth_accounts"] = [normalize_auth_account(a) for a in (out.get("auth_accounts") or [])]
    out["supports_accounts"] = bool(out.get("supports_accounts"))
    return out


_TWITTER_STATUS = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:twitter\.com|x\.com)/([^\s<>\"']+)",
    re.IGNORECASE,
)


def twitter_status_links(text: Any) -> list[tuple[str, str]]:
    """Return (url, status_id) for tweet/status links in text."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in _TWITTER_STATUS.finditer(str(text or "")):
        path = match.group(1)
        trimmed = path.rstrip("),.;!?")
        status = re.search(r"/status/(\d+)", trimmed)
        if status is None:
            continue
        status_id = status.group(1)
        if status_id in seen:
            continue
        seen.add(status_id)
        out.append(("https://vxtwitter.com/" + trimmed, status_id))
    return out


def vx_links(text: Any) -> str:
    """Rewrite twitter/x status links to vxtwitter for viewing or sending."""
    value = str(text or "")

    def replace(match: re.Match[str]) -> str:
        path = match.group(1)
        trimmed = path.rstrip("),.;!?")
        suffix = path[len(trimmed):]
        if "/status/" not in trimmed:
            return match.group(0)
        return "https://vxtwitter.com/" + trimmed + suffix

    return _TWITTER_STATUS.sub(replace, value)


def message_count(values: Iterable[dict[str, Any]]) -> int:
    """Count individual source messages represented by comment groups."""
    seen: set[str] = set()
    total = 0
    for value in values or []:
        if not isinstance(value, dict):
            continue
        ref = value.get("ref") or {}
        ids = [str(item) for item in (ref.get("message_ids") or []) if item]
        if not ids:
            message_id = ref.get("message_id") or value.get("id")
            if message_id:
                ids = [str(message_id)]
        if not ids:
            total += 1
            continue
        for message_id in ids:
            if message_id not in seen:
                seen.add(message_id)
                total += 1
    return total


def merge_items(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Union items by id, keeping the freshest copy and every stream that saw it."""
    merged: dict[str, dict[str, Any]] = {}
    for raw in items:
        current = normalize_item(raw)
        if not current["id"]:
            continue
        if current["id"] in merged:
            prior = merged[current["id"]]
            current["stream_ids"] = sorted(set(prior["stream_ids"]) | set(current["stream_ids"]))
            # A later fetch is the better copy, but never downgrade a locally
            # known like to None just because another stream did not carry it.
            if prior.get("liked") and current.get("liked") is None:
                current["liked"] = prior["liked"]
            merged[current["id"]] = current
        else:
            merged[current["id"]] = current
    return sorted(merged.values(), key=lambda x: sort_key(x.get("created_at")), reverse=True)


def validate_item(value: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not value.get("id"):
        errors.append("item.id is required")
    if not value.get("source"):
        errors.append("item.source is required")
    if value.get("created_at") and not re.match(r"^\d{4}-\d\d-\d\dT", str(value["created_at"])):
        errors.append(f"item.created_at is not ISO-8601: {value.get('created_at')!r}")
    if value.get("body_format") not in BODY_FORMATS:
        errors.append(f"item.body_format must be one of {BODY_FORMATS}")
    if value.get("liked") is not None and not isinstance(value.get("liked"), bool):
        errors.append("item.liked must be bool or null")
    for field in ("id", "kind", "url"):
        if field == "kind" and value.get("kind") not in ("post", "thread"):
            errors.append("item.kind must be post or thread")
    for m in value.get("media") or []:
        if m.get("kind") not in MEDIA_KINDS:
            errors.append(f"media.kind must be one of {MEDIA_KINDS}")
        if not m.get("url"):
            errors.append("media.url is required")
    if value.get("comment_count") is not None and not isinstance(value.get("comment_count"), int):
        errors.append("item.comment_count must be int or null")
    return errors


def validate_feed(envelope: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if envelope.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")
    if envelope.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    if not isinstance(envelope.get("items"), list):
        errors.append("items must be a list")
    else:
        for index, value in enumerate(envelope["items"]):
            errors.extend(f"items[{index}]: {e}" for e in validate_item(value))
    if not isinstance(envelope.get("streams"), list):
        errors.append("streams must be a list")
    return errors


# --------------------------------------------------------------- small helpers

def _stable_id(text: str) -> str:
    return hashlib.sha1(str(text).encode("utf-8", "replace")).hexdigest()[:16]


def _count(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _positive(value: Any) -> int | None:
    number = _count(value)
    return number if number and number > 0 else None


def _normalize_author(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        out = author(
            value.get("id", ""),
            value.get("handle", ""),
            value.get("display_name", ""),
            value.get("avatar_url", ""),
            value.get("profile_url", ""),
        )
    else:
        out = author(str(value or ""))
    if not out["id"]:
        out["id"] = out["handle"] or out["display_name"] or "unknown"
    if not out["display_name"]:
        out["display_name"] = out["handle"] or out["id"]
    return out


def _normalize_reaction(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return reaction(str(value or ""), 1)
    return reaction(
        str(value.get("emoji") or ""),
        value.get("count") or 0,
        me=value.get("me") is True,
        id=str(value.get("id") or ""),
        name=str(value.get("name") or ""),
        image=str(value.get("image") or ""),
        animated=value.get("animated") is True,
    )


def _normalize_media(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return media("link", str(value or ""))
    return media(
        str(value.get("kind") or "link"),
        str(value.get("url") or ""),
        thumbnail_url=value.get("thumbnail_url", ""),
        alt=value.get("alt", ""),
        width=value.get("width"),
        height=value.get("height"),
        duration_ms=value.get("duration_ms"),
        mime=value.get("mime", ""),
        size_bytes=value.get("size_bytes"),
        filename=value.get("filename", ""),
        title=value.get("title", ""),
        external_url=value.get("external_url", ""),
    )


def _normalize_stats(value: Any) -> dict[str, int | None]:
    if not isinstance(value, dict):
        return stats()
    return stats(
        value.get("likes"),
        value.get("comments"),
        value.get("reposts"),
        value.get("score"),
    )


def _normalize_caps(value: Any) -> dict[str, bool]:
    if not isinstance(value, dict):
        return capabilities()
    return capabilities(
        value.get("like", False),
        value.get("comment", False),
        value.get("share", True),
        value.get("media", True),
        value.get("grouping", False),
        value.get("react", False),
    )
