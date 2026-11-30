"""Discord, read with personal user tokens.

A busy channel is not a list of posts: it is a conversation.  This adapter
therefore applies the canonical grouping rule the widget expects — consecutive
messages from one author inside a short window become comments on the first
message of the burst, and real Discord replies attach to the message they
answer.  That grouping is data, not presentation; the widget only renders it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from .. import http, live, model
from ..config import Config
from ..store import read_json, write_json
from .base import Adapter, AdapterError

API = "https://discord.com/api/v10"
TEXT_CHANNELS = (0, 5, 15)  # text, announcement, forum
# FakeNitro's default when a custom emoji is sent outside its server. The
# picker copies that link so a paste behaves exactly like Vencord/Equicord.
EMOJI_COPY_SIZE = 48
# The launcher only ever paints these at ~40 dp. Ask for a little more than
# that so HiDPI and the face transform never upsample the source.
EMOJI_IMAGE_SIZE = 64
GUILD_PAGE_SIZE = 200
# Guild member listing is closed to user tokens (403 code 50001), so server
# people come from the gateway cache: GUILD_CREATE members and the authors of
# messages the account has actually seen. One read serves every guild in a
# contacts request.
_LIVE_PEOPLE_CACHE: dict[tuple[str, str], tuple[float, dict[str, dict[str, dict[str, Any]]]]] = {}
_LIVE_PEOPLE_TTL = 20.0
_EMOJI_CDN = re.compile(
    r"^https?://(?:cdn\.discordapp\.com|media\.discordapp\.net)/emojis/\d+\.(?:png|webp|gif)(?:[?#]|$)",
    re.IGNORECASE,
)


def _is_emoji_cdn(url: Any) -> bool:
    """True for the CDN links Vencord/Equicord send for fake emoji."""
    return bool(_EMOJI_CDN.match(str(url or "")))


_EMOJI_LINK = re.compile(
    r"https?://(?:cdn\.discordapp\.com|media\.discordapp\.net)/emojis/\d+\.(?:png|gif|webp)(?:\?[^\s]*)?",
    re.IGNORECASE,
)


def _fix_twitter_links(text: str) -> str:
    """Point tweet links at vxtwitter so Discord renders a real embed."""
    return model.vx_links(text)


def _split_emoji_links(text: str) -> tuple[str, list[str]]:
    """Separate standalone CDN emoji links from the message text.

    Discord only turns a custom emoji link into the emoji when it is sent on
    its own; inline in a sentence it stays a visible URL. Keep the original
    text for the widget (so the feed can render the emoji inline) but send the
    links as their own messages.
    """
    links: list[str] = []

    def take(match: re.Match[str]) -> str:
        links.append(match.group(0))
        return ""

    cleaned = _EMOJI_LINK.sub(take, str(text or ""))
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, links


_EMOJI_ID = re.compile(r"/emojis/(\d+)\.", re.IGNORECASE)


def _emoji_ids(text: str) -> set[str]:
    return {match.group(1) for match in _EMOJI_ID.finditer(str(text or ""))}


def _author_key(value: dict[str, Any]) -> str:
    author = (value or {}).get("author") or {}
    return str(author.get("id") or author.get("handle") or author.get("display_name") or "")


def _message_id_set(value: dict[str, Any]) -> set[str]:
    ref = (value or {}).get("ref") or {}
    ids = {str(item) for item in ref.get("message_ids") or [] if item}
    if ref.get("message_id"):
        ids.add(str(ref["message_id"]))
    return ids


def _first_message_id(value: dict[str, Any]) -> str:
    ref = (value or {}).get("ref") or {}
    ids = ref.get("message_ids") or []
    first = str(ids[0]) if ids else str(ref.get("message_id") or "")
    return first.rsplit("/", 1)[-1]


def _drop_covered_rows(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the outermost row when previews contain nested groups.

    An incremental fetch can add a group whose messages already appear as one
    or more older preview rows. The nested copies would render the same last
    message twice, so a row whose whole message set is inside another row's
    set is dropped.
    """
    items = [value for value in values if isinstance(value, dict)]
    out: list[dict[str, Any]] = []
    for index, value in enumerate(items):
        own = _message_id_set(value)
        covered = False
        if own:
            for other_index, other in enumerate(items):
                if other_index == index:
                    continue
                if own < _message_id_set(other):
                    covered = True
                    break
        if not covered:
            out.append(value)
    return out


def _drop_duplicate_emoji_comments(
    root: dict[str, Any],
    comments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Drop a split-out emoji message the root already carries.

    Sending a custom emoji as its own message is what makes Discord render it,
    but the local echo of a post keeps the emoji in the post body. Grouping
    then produces a comment that is only the same emoji links. Keep the comment
    when the root does not already show those emoji, so nothing is lost.
    """
    root_ids = _emoji_ids(str(root.get("body") or ""))
    if not root_ids:
        return comments
    out: list[dict[str, Any]] = []
    root_stamp = str(root.get("created_at") or "")
    for comment in comments:
        body = str(comment.get("body") or "")
        cleaned, links = _split_emoji_links(body)
        ids = _emoji_ids(body)
        if not links or cleaned.strip() or not ids or not ids <= root_ids:
            out.append(comment)
            continue
        # Only the account's own immediately-following split messages are
        # duplicates. A later reply, or another person posting the same emoji,
        # is a real comment.
        mine = bool((comment.get("ref") or {}).get("mine"))
        same_author = _author_key(comment) == _author_key(root)
        if not mine and not same_author:
            out.append(comment)
            continue
        comment_stamp = str(comment.get("created_at") or "")
        if root_stamp and comment_stamp:
            delta = abs((model.parse_time(comment_stamp) - model.parse_time(root_stamp)).total_seconds())
            if delta > 120:
                out.append(comment)
                continue
        continue
    return out


def _normalize_reaction_for_output(value: dict[str, Any]) -> dict[str, Any]:
    return model.reaction(
        str(value.get("emoji") or ""),
        int(value.get("count") or 0),
        me=value.get("me") is True,
        id=str(value.get("id") or ""),
        name=str(value.get("name") or ""),
        image=str(value.get("image") or ""),
        animated=value.get("animated") is True,
    )


def _merge_reactions(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [dict(value) for value in existing or [] if isinstance(value, dict)]
    index = {}
    for position, value in enumerate(out):
        key = str(value.get("id") or "") or str(value.get("emoji") or value.get("name") or "")
        index[key] = position
    for value in incoming or []:
        if not isinstance(value, dict):
            continue
        key = str(value.get("id") or "") or str(value.get("emoji") or value.get("name") or "")
        if key in index:
            current = out[index[key]]
            current["count"] = int(current.get("count") or 0) + int(value.get("count") or 0)
            current["me"] = bool(current.get("me")) or bool(value.get("me"))
        else:
            index[key] = len(out)
            out.append(dict(value))
    return out


def _latest_from(root: dict[str, Any], comments: list[dict[str, Any]]) -> dict[str, Any]:
    """Newest message summary for notifications and incremental extension."""
    if comments:
        value = comments[-1]
        return {
            "id": value.get("id") or "",
            "message_id": str((value.get("ref") or {}).get("message_id") or ""),
            "body": value.get("body") or "",
            "body_segments": list(value.get("body_segments") or []),
            "author": value.get("author") or {},
            "created_at": value.get("created_at") or "",
            "mine": bool((value.get("ref") or {}).get("mine")),
        }
    segments = list(root.get("body_segments") or [])
    return {
        "id": root.get("id") or "",
        "message_id": str((root.get("ref") or {}).get("message_id") or ""),
        "body": segments[-1] if segments else (root.get("body") or ""),
        "body_segments": segments[-1:] if segments else [],
        "author": root.get("author") or {},
        "created_at": root.get("created_at") or "",
        "mine": bool((root.get("ref") or {}).get("mine")),
    }


def _live_guild_people(
    config: Config, slug: str
) -> dict[str, dict[str, dict[str, Any]]]:
    """Guild id -> user id -> user from the gateway's local cache."""
    key = (str(getattr(config.paths, "cache", "")), str(slug or ""))
    now = time.time()
    hit = _LIVE_PEOPLE_CACHE.get(key)
    if hit is not None and now - hit[0] < _LIVE_PEOPLE_TTL:
        return hit[1]
    guilds = {
        guild: dict(users)
        for guild, users in live.members(config.paths, slug).items()
    }
    for messages in live.read_messages(config.paths, slug).values():
        for message in messages:
            guild = str(message.get("guild_id") or "")
            author = message.get("author") or {}
            uid = str(author.get("id") or "") if isinstance(author, dict) else ""
            if guild and uid:
                guilds.setdefault(guild, {})[uid] = author
    _LIVE_PEOPLE_CACHE[key] = (now, guilds)
    return guilds


# ------------------------------------------------------------ favorites proto
def _proto_varint(raw: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(raw):
        byte = raw[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7
        if shift > 63:
            break
    raise ValueError("truncated protobuf varint")


def _proto_fields(raw: bytes):
    """Yield (field number, wire type, value) for a protobuf message."""
    offset = 0
    while offset < len(raw):
        tag, offset = _proto_varint(raw, offset)
        field = tag >> 3
        wire = tag & 0x7
        if field == 0:
            raise ValueError("invalid protobuf field")
        if wire == 0:
            value, offset = _proto_varint(raw, offset)
        elif wire == 1:
            value = raw[offset : offset + 8]
            offset += 8
        elif wire == 2:
            length, offset = _proto_varint(raw, offset)
            value = raw[offset : offset + length]
            offset += length
        elif wire == 5:
            value = raw[offset : offset + 4]
            offset += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        if offset > len(raw):
            raise ValueError("truncated protobuf message")
        yield field, wire, value


def _favorite_gif_message(raw: bytes) -> dict[str, Any]:
    """Decode one FavoriteGIF message."""
    value: dict[str, Any] = {"format": 0, "src": "", "width": 0, "height": 0, "order": 0}
    numeric = {1: "format", 3: "width", 4: "height", 5: "order"}
    for field, wire, payload in _proto_fields(raw):
        if wire == 0 and field in numeric:
            value[numeric[field]] = int(payload)
        elif wire == 2 and field == 2:
            value["src"] = payload.decode("utf-8", "replace")
    return value


def _favorite_gifs(raw: bytes) -> list[dict[str, Any]]:
    """Decode FrecencyUserSettings.favorite_gifs.gifs from settings-proto/2.

    The favorite map is repeated ``{key: URL, value: FavoriteGIF}`` entries
    under field 1 of favorite_gifs (field 2 of the top-level message).
    """
    out: list[dict[str, Any]] = []
    for field, wire, payload in _proto_fields(raw):
        if field != 2 or wire != 2:
            continue
        for entry_field, entry_wire, entry_raw in _proto_fields(payload):
            if entry_field != 1 or entry_wire != 2:
                continue
            key = ""
            gif = {"format": 0, "src": "", "width": 0, "height": 0, "order": 0}
            for map_field, map_wire, map_value in _proto_fields(entry_raw):
                if map_field == 1 and map_wire == 2:
                    key = map_value.decode("utf-8", "replace")
                elif map_field == 2 and map_wire == 2:
                    gif = _favorite_gif_message(map_value)
            if key or gif.get("src"):
                out.append({"key": key, **gif})
    return out


def _absolute_url(value: Any) -> str:
    """Discord's favorite settings store URLs without their scheme."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        return "https:" + text
    if "://" not in text:
        return "https://" + text
    return text


def _gif_provider(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if "tenor" in host:
        return "Tenor"
    if "klipy" in host:
        return "Klipy"
    if "giphy" in host:
        return "Giphy"
    if "discord" in host:
        return "Discord"
    return host or "GIF"


def _gif_title(url: str) -> str:
    parts = urlsplit(url)
    pieces = [piece for piece in parts.path.split("/") if piece]
    slug = unquote(pieces[-1]) if pieces else ""
    slug = re.sub(r"(?i)\.(?:gif|mp4|webm|mov|png|jpe?g|webp|avif)$", "", slug)
    slug = re.sub(r"(?i)-(?:gif-)?\d{5,}$", "", slug)
    slug = re.sub(r"[-_+]+", " ", slug).strip()
    return slug[:80] or _gif_provider(url)


class DiscordAdapter(Adapter):
    id = "discord"
    title = "Discord"
    glyph = "chat"
    auth = "personal user token"
    homepage = "https://discord.com"
    description = "Servers, channels and DMs, with bursts of messages grouped into one thread."
    docs = "docs/SOURCES.md#discord"
    supports_accounts = True
    auth_fields = [
        {
            "key": "user_token",
            "label": "Personal user token",
            "secret": True,
            "required": False,
            "placeholder": "Your account token",
            "help": "Default identity. Discord does not officially allow third-party clients; use accounts for more.",
        },
    ]

    def __init__(self) -> None:
        self._self_ids: dict[str, str] = {}
        self._presence_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def _self_id(self, account: dict[str, Any] | None, config: Config) -> str:
        if account is None:
            return ""
        slug = str(account.get("_slug") or "default")
        if slug in self._self_ids:
            return self._self_ids[slug]
        try:
            me = self._get("/users/@me", config, account=account) or {}
            value = str(me.get("id") or "")
        except Exception:
            value = ""
        self._self_ids[slug] = value
        return value

    def _token_of(self, source: dict[str, Any]) -> str:
        return str(source.get("user_token") or "").strip()

    def _accounts(self, config: Config | None) -> list[dict[str, Any]]:
        """Every configured personal Discord identity.

        Sources, in order of precedence:

        * `[[sources.discord.accounts]]` — hand-written config.
        * `[sources.discord.widget_accounts.<slug>]` — written by the source
          sheet; it overrides a matching config account and adds new ones.
        * legacy top-level `user_token` — one default account when neither of
          the above exists.

        All accounts are personal user tokens. The bot path was removed.
        """
        source = config.source(self.id) if config is not None else {}
        defaults = {k: v for k, v in source.items() if k not in ("accounts", "widget_accounts")}
        config_accounts = source.get("accounts") or []
        if isinstance(config_accounts, dict):
            config_accounts = [dict(value, name=key) for key, value in config_accounts.items() if isinstance(value, dict)]
        widget_accounts = source.get("widget_accounts") or {}

        out: list[dict[str, Any]] = []
        by_slug: dict[str, dict[str, Any]] = {}

        def add(entry: dict[str, Any], index: int, from_widget: bool) -> None:
            merged = dict(defaults)
            merged.update(entry)
            token = self._token_of(merged)
            if not token:
                return
            name = str(entry.get("name") or f"Account {index + 1}").strip() or f"Account {index + 1}"
            slug = str(entry.get("id") or entry.get("slug") or "").strip() or _slug(name) or f"account-{index + 1}"
            existing = by_slug.get(slug)
            if existing is not None:
                existing.update(merged)
                existing.update({"_name": name, "_slug": slug, "_token": token, "_from_widget": from_widget})
                return
            merged.update({"_name": name, "_slug": slug, "_token": token, "_from_widget": from_widget})
            by_slug[slug] = merged
            out.append(merged)

        if isinstance(config_accounts, list):
            for index, entry in enumerate(config_accounts):
                if isinstance(entry, dict):
                    add(entry, index, False)
        if isinstance(widget_accounts, dict):
            for index, (slug, entry) in enumerate(widget_accounts.items()):
                if not isinstance(entry, dict):
                    continue
                add(dict(entry, id=slug), index, True)

        if not out:
            token = self._token_of(defaults)
            if token:
                merged = dict(defaults)
                merged.update({"_name": "Default", "_slug": "default", "_token": token, "_from_widget": False})
                out.append(merged)
        return out

    def _account(self, config: Config | None, slug: str = "") -> dict[str, Any] | None:
        accounts = self._accounts(config)
        if not accounts:
            return None
        if slug:
            for account in accounts:
                if account.get("_slug") == slug:
                    return account
            return None
        return accounts[0]

    def _credentials(self, config: Config | None) -> tuple[str, str]:
        account = self._account(config)
        if account is None:
            return "", ""
        return str(account.get("_token") or ""), "user"

    def _token(self, config: Config | None) -> str:
        return self._credentials(config)[0]

    def _is_user(self, config: Config | None) -> bool:
        return self._credentials(config)[1] == "user"

    def _headers_for(self, account: dict[str, Any]) -> dict[str, str]:
        token = str(account.get("_token") or "")
        if not token:
            raise AdapterError("Discord account has no token")
        # Personal user tokens are sent bare, exactly as the web client does.
        return {"Authorization": token}

    def _headers(self, config: Config) -> dict[str, str]:
        account = self._account(config)
        if account is None:
            raise AdapterError("Discord user_token is not set")
        return self._headers_for(account)

    def _get(self, path: str, config: Config, params: dict[str, Any] | None = None, *, account: dict[str, Any] | None = None, timeout: float = 15.0, retries: int = 1) -> Any:
        url = f"{API}{path}"
        if params:
            url += "?" + http.qs(params)
        target = account or self._account(config)
        if target is None:
            raise AdapterError("Discord account is not configured")
        return http.get_json(url, headers=self._headers_for(target), timeout=timeout, retries=retries)

    def _guild_cache_path(self, config: Config, slug: str) -> Path | None:
        paths = getattr(config, "paths", None)
        if paths is None:
            return None
        return paths.cache / "discord" / (slug or "default") / "guilds.json"

    def _guilds(self, account: dict[str, Any], config: Config) -> list[dict[str, Any]]:
        """Guild id/name pairs with a small persistent cache.

        `/users/@me/guilds` already carries names, so server streams need no
        per-guild request during listing. Channels are fetched only when a
        server is actually selected.
        """
        slug = str(account.get("_slug") or "default")
        configured = [str(g).strip() for g in (account.get("guilds") or []) if str(g).strip() and str(g).strip() != "*"]
        wants_auto = bool(account.get("auto_guilds")) or "*" in [str(g) for g in (account.get("guilds") or [])]
        cache_path = self._guild_cache_path(config, slug)
        cached = read_json(cache_path, {}) if cache_path is not None else {}
        values = cached.get("guilds") if isinstance(cached, dict) else []
        values = [g for g in (values or []) if isinstance(g, dict) and g.get("id")]
        fresh = time.time() - float(cached.get("fetched_at") or 0) < 3600
        if wants_auto and (not fresh or not values
                           or any("icon" not in value for value in values)):
            try:
                fetched = self._get("/users/@me/guilds", config, account=account, timeout=8.0, retries=0) or []
                values = [{"id": str(g.get("id")), "name": str(g.get("name") or g.get("id")),
                           "icon": str(g.get("icon") or "")} for g in fetched if g.get("id")]
                if cache_path is not None:
                    write_json(cache_path, {"fetched_at": int(time.time()), "guilds": values})
            except Exception:
                if not values:
                    values = []
        names = {str(g.get("id")): str(g.get("name") or g.get("id")) for g in values}
        icons = {str(g.get("id")): str(g.get("icon") or "") for g in values}
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for gid in configured:
            if gid in seen:
                continue
            seen.add(gid)
            out.append({"id": gid, "name": names.get(gid, gid), "icon": icons.get(gid, "")})
        if wants_auto:
            limit = max(1, min(100, int(account.get("max_guilds") or 50)))
            for guild in values[:limit]:
                gid = str(guild.get("id"))
                if gid in seen:
                    continue
                seen.add(gid)
                out.append({"id": gid, "name": str(guild.get("name") or gid),
                            "icon": str(guild.get("icon") or "")})
        return out

    # ------------------------------------------------------------------ emoji
    def _all_guilds(self, account: dict[str, Any], config: Config) -> list[dict[str, Any]]:
        """Every guild this account is in, not only the configured streams.

        `/users/@me/guilds` pages at 200; the feed's `max_guilds` cap exists so
        a card does not fetch the whole world, but an emoji inventory really is
        every server, so this walks all pages.
        """
        out: list[dict[str, Any]] = []
        after = ""
        for _ in range(20):
            params: dict[str, Any] = {"limit": GUILD_PAGE_SIZE}
            if after:
                params["after"] = after
            page = self._get("/users/@me/guilds", config, params, account=account, timeout=15.0, retries=1) or []
            if not isinstance(page, list) or not page:
                break
            for guild in page:
                if isinstance(guild, dict) and guild.get("id"):
                    out.append(guild)
            if len(page) < GUILD_PAGE_SIZE:
                break
            after = str(page[-1].get("id") or "")
            if not after:
                break
        return out

    @staticmethod
    def _emoji_links(emoji_id: str, name: str, animated: bool) -> tuple[str, str]:
        """Return (display_url, fake_nitro_copy_url).

        FakeNitro asks Discord's CDN for WebP at its configured emoji size and
        adds `name` and `lossless`; animated emoji switch the extension to GIF.
        The picker shows PNG/GIF because this Qt build has no WebP image plugin.
        """
        base = f"https://cdn.discordapp.com/emojis/{emoji_id}"
        copy_ext = "gif" if animated else "webp"
        copy_query = urlencode({"size": EMOJI_COPY_SIZE, "name": name, "lossless": "true"})
        display_ext = "gif" if animated else "png"
        return (
            f"{base}.{display_ext}?size={EMOJI_IMAGE_SIZE}",
            f"{base}.{copy_ext}?{copy_query}",
        )

    def emojis(self, config: Config) -> dict[str, Any]:
        """Every custom emoji visible to every configured account.

        Server inventories are fetched per guild, not per stream: private
        channels do not gate a guild's emoji list. A guild seen by two accounts
        is fetched once, with the second account kept as a retry owner in case
        one token cannot read it. Duplicate emoji ids (the same emoji shared
        across servers) collapse to the first server that supplied it.
        """
        accounts = self._accounts(config)
        if not accounts:
            return {
                "emojis": [],
                "errors": [],
                "stats": {"accounts": 0, "guilds": 0, "emojis": 0},
            }

        errors: list[dict[str, Any]] = []
        owners: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        for account in accounts:
            label = str(account.get("_name") or "Account")
            try:
                guilds = self._all_guilds(account, config)
            except Exception as exc:
                errors.append(
                    {
                        "source": self.id,
                        "account": label,
                        "guild_id": "",
                        "guild": "",
                        "message": f"could not list servers: {_emoji_error(exc)}",
                    }
                )
                continue
            for guild in guilds:
                gid = str(guild.get("id") or "")
                if gid:
                    owners.setdefault(gid, []).append((guild, account))

        found: dict[str, dict[str, Any]] = {}
        for gid, candidates in owners.items():
            values: Any = None
            last_error: Exception | None = None
            for guild, account in candidates:
                try:
                    values = self._get(f"/guilds/{gid}/emojis", config, account=account, timeout=15.0, retries=1) or []
                    break
                except Exception as exc:
                    last_error = exc
            if values is None:
                guild = candidates[0][0] if candidates else {}
                errors.append(
                    {
                        "source": self.id,
                        "account": str((candidates[0][1] if candidates else {}).get("_name") or ""),
                        "guild_id": gid,
                        "guild": str(guild.get("name") or gid),
                        "message": _emoji_error(last_error) if last_error is not None else "no account could read this server",
                    }
                )
                continue
            if not isinstance(values, list):
                continue
            guild_name = str(candidates[0][0].get("name") or gid) if candidates else gid
            for value in values:
                if not isinstance(value, dict):
                    continue
                emoji_id = str(value.get("id") or "")
                name = str(value.get("name") or "")
                if not emoji_id or not name or emoji_id in found:
                    continue
                animated = bool(value.get("animated"))
                image, copy = self._emoji_links(emoji_id, name, animated)
                found[emoji_id] = {
                    "id": emoji_id,
                    "name": name,
                    "guild_id": gid,
                    "guild": guild_name,
                    "animated": animated,
                    "image": image,
                    "copy": copy,
                }

        entries = sorted(found.values(), key=lambda item: (item["guild"].lower(), item["name"].lower(), item["id"]))
        return {
            "emojis": entries,
            "errors": errors,
            "stats": {"accounts": len(accounts), "guilds": len(owners), "emojis": len(entries)},
        }

    def gifs(self, config: Config) -> dict[str, Any]:
        """Every favourite GIF stored on every configured account.

        Discord keeps the GIF-picker stars in the frecency settings protobuf
        (``/users/@me/settings-proto/2``), not in a public list. One request per
        account is enough; the payload is a map of the URL that gets sent in
        chat to its media metadata. Duplicate URLs collapse to the first
        account that had them.
        """
        accounts = self._accounts(config)
        if not accounts:
            return {
                "gifs": [],
                "errors": [],
                "stats": {"accounts": 0, "gifs": 0},
            }

        errors: list[dict[str, Any]] = []
        found: dict[str, dict[str, Any]] = {}
        for account in accounts:
            label = str(account.get("_name") or "Account")
            try:
                payload = self._get("/users/@me/settings-proto/2", config, account=account, timeout=15.0, retries=1) or {}
            except Exception as exc:
                errors.append(
                    {
                        "source": self.id,
                        "account": label,
                        "message": f"could not read favourites: {_emoji_error(exc)}",
                    }
                )
                continue
            encoded = str(payload.get("settings") or "") if isinstance(payload, dict) else ""
            if not encoded:
                errors.append({"source": self.id, "account": label, "message": "favourites settings were empty"})
                continue
            try:
                raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4))
                favorites = _favorite_gifs(raw)
            except Exception as exc:
                errors.append({"source": self.id, "account": label, "message": f"could not decode favourites: {_emoji_error(exc)}"})
                continue

            for favorite in favorites:
                url = _absolute_url(favorite.get("key") or favorite.get("src"))
                if not url or url in found:
                    continue
                src = _absolute_url(favorite.get("src"))
                is_video = int(favorite.get("format") or 0) == 2
                found[url] = {
                    "id": hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:16],
                    "url": url,
                    "src": src,
                    "format": "video" if is_video else "image",
                    "width": int(favorite.get("width") or 0),
                    "height": int(favorite.get("height") or 0),
                    "order": int(favorite.get("order") or 0),
                    "provider": _gif_provider(url),
                    "title": _gif_title(url),
                }

        entries = sorted(
            found.values(),
            key=lambda item: (item["order"], item["provider"].lower(), item["title"].lower(), item["id"]),
        )
        return {
            "gifs": entries,
            "errors": errors,
            "stats": {"accounts": len(accounts), "gifs": len(entries)},
        }

    def auth_accounts(self, config: Config) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for account in self._accounts(config):
            out.append(
                {
                    "id": str(account.get("_slug") or ""),
                    "label": str(account.get("_name") or "Account"),
                    "token_key": "user_token",
                    "configured": bool(account.get("_token")),
                    "removable": bool(account.get("_from_widget")),
                    "detail": "Personal account",
                }
            )
        return out

    def configured(self, config: Config) -> tuple[bool, str]:
        accounts = self._accounts(config)
        if not accounts:
            return False, "add a personal user_token in the source sheet, or accounts in config.toml"
        usable = 0
        for account in accounts:
            has_scope = bool(account.get("guilds") or account.get("channels") or account.get("auto_guilds") or account.get("include_dms", True))
            if has_scope:
                usable += 1
        if usable == 0:
            return False, "add guilds/channels, auto_guilds, or include_dms to an account"
        label = f"{usable} personal Discord account" + ("s" if usable != 1 else "")
        return True, label + " — Discord does not officially allow third-party clients"

    def _dir_has_user(self, data_dir: Path, user_id: str) -> bool:
        root = data_dir / "Local Storage" / "leveldb"
        if not root.is_dir():
            return False
        needle = user_id.encode("utf-8")
        for path in root.glob("*"):
            if not path.is_file() or path.suffix not in (".ldb", ".log"):
                continue
            try:
                with path.open("rb") as handle:
                    while True:
                        chunk = handle.read(2 * 1024 * 1024)
                        if not chunk:
                            break
                        if needle in chunk:
                            return True
            except OSError:
                continue
        return False

    def _detect_local_env(self, account: dict[str, Any], config: Config) -> str | None:
        """Find the local Electron data dir logged into this account.

        Discord stores the logged-in users' ids in Local Storage/leveldb. Match
        the account's own id there rather than guessing from directory names.
        Returns "" for the primary data dir (launch without the env var), a
        base dir for an alternate instance, or None when nothing matches.
        """
        user_id = self._self_id(account, config)
        if not user_id:
            return None
        home = Path.home()
        bases = [home / ".config" / "discord"]
        bases.extend(sorted((home / ".config").glob("discord-*")))
        best: tuple[float, Path] | None = None
        for base in bases:
            candidates = [base / "discord", base] if base.name == "discord-alt1" or base.name.startswith("discord-") else [base, base / "discord"]
            for data_dir in candidates:
                if not (data_dir / "Local Storage" / "leveldb").is_dir():
                    continue
                if not self._dir_has_user(data_dir, user_id):
                    continue
                try:
                    stamp = (data_dir / "Local Storage" / "leveldb").stat().st_mtime
                except OSError:
                    stamp = 0
                if best is None or stamp > best[0]:
                    best = (stamp, data_dir)
        if best is None:
            return None
        data_dir = best[1]
        if data_dir == home / ".config" / "discord":
            return ""
        if data_dir.name == "discord" and data_dir.parent.name.startswith("discord-"):
            return str(data_dir.parent)
        return str(data_dir)

    def open_item(self, item: dict[str, Any], config: Config) -> bool:
        """Open the local Discord client for this account at the message.

        Electron uses one process per `DISCORD_USER_DATA_DIR`; starting the
        binary with that env and the `discord://` URL forwards into the running
        instance for that account, or launches it if needed.
        """
        source = config.source(self.id)
        account = self._account(config, str((item.get("ref") or {}).get("account") or ""))
        url = str(item.get("url") or "")
        if account is None or not url.startswith("https://discord.com/channels/"):
            return False
        data_dir = str(account.get("local_data_dir") or source.get("local_data_dir") or "")
        binary = str(
            account.get("local_binary")
            or source.get("local_binary")
            or shutil.which("discord")
            or "/usr/bin/discord"
        )
        if not Path(binary).exists():
            raise AdapterError("local Discord binary was not found (set sources.discord.local_binary)")
        local_url = url.replace("https://discord.com/channels/", "discord://-/channels/", 1)
        env = dict(os.environ)
        if data_dir:
            env["DISCORD_USER_DATA_DIR"] = os.path.expanduser(data_dir)
        else:
            detected = self._detect_local_env(account, config)
            if detected is None:
                # Best effort without config: let the primary instance handle it
                # rather than creating a new nested data dir/login.
                env.pop("DISCORD_USER_DATA_DIR", None)
            elif detected == "":
                env.pop("DISCORD_USER_DATA_DIR", None)
            else:
                env["DISCORD_USER_DATA_DIR"] = detected
        # Do not pass --multi-instance here: that flag is for starting a second
        # profile, and on an already-running profile it can bypass Electron's
        # single-instance lock and open a fresh logged-out window. A normal
        # launch forwards the URL to the running process for this data dir.
        subprocess.Popen(
            [binary, local_url],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True

    def capabilities(self, config: Config) -> dict[str, bool]:
        authed = bool(self._accounts(config))
        # Discord exposes reactions separately from the card's like action.
        return model.capabilities(like=False, comment=authed, share=True, media=True, grouping=True, react=authed)

    # ---------------------------------------------------------------- streams
    def contacts(self, config: Config, *, account: str = "", guild_id: str = "") -> dict[str, Any]:
        """Friends, or the people visible in one Discord server."""
        targets = [self._account(config, account)] if account else self._accounts(config)
        people: list[dict[str, Any]] = []
        seen: set[str] = set()
        guild_id = str(guild_id or "")

        def add(user: dict[str, Any], slug: str) -> None:
            uid = str((user or {}).get("id") or "")
            if not uid:
                return
            key = uid + ":" + guild_id
            if key in seen:
                return
            seen.add(key)
            person = self._author(user)
            person["guild_id"] = guild_id
            person["account"] = slug
            person["friend"] = guild_id == ""
            person["server"] = guild_id != ""
            people.append(person)

        for target in targets:
            if target is None:
                continue
            slug = str(target.get("_slug") or "default")
            if guild_id:
                try:
                    members = self._get(
                        f"/guilds/{guild_id}/members", config,
                        {"limit": 1000}, account=target
                    ) or []
                    for member in members:
                        add((member or {}).get("user") or {}, slug)
                except Exception:
                    # User tokens cannot enumerate guild members; the gateway
                    # cache still knows everyone who spoke or was listed in
                    # GUILD_CREATE.
                    pass
                for user in (_live_guild_people(config, slug).get(guild_id) or {}).values():
                    add(user, slug)
                continue
            try:
                for relationship in self._get(
                    "/users/@me/relationships", config, account=target
                ) or []:
                    # 1 = friend. Ignore incoming/outgoing requests and blocks.
                    if int(relationship.get("type") or 0) == 1:
                        add(relationship.get("user") or {}, slug)
            except Exception:
                pass
        if guild_id:
            people.sort(key=lambda person: str(
                person.get("display_name") or person.get("handle") or ""
            ).lower())
            people = people[:150]
        return {
            "schema": "lucid.social/contacts",
            "schema_version": model.SCHEMA_VERSION,
            "source": "discord",
            "people": people,
        }

    def streams(self, config: Config) -> list[dict[str, Any]]:
        accounts = self._accounts(config)
        if not accounts:
            return []
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        multiple = len(accounts) > 1
        for account in accounts:
            slug = str(account.get("_slug") or "default")
            label = str(account.get("_name") or "Default")
            # Keep the legacy ids for a single default account so existing
            # per-widget stream choices survive the multi-account migration.
            prefix = "" if (not multiple and slug == "default") else slug + "/"
            max_channels = int(account.get("max_channels_per_guild") or 5)
            auto_guilds = bool(account.get("auto_guilds")) or "*" in [str(g) for g in (account.get("guilds") or [])]
            # Auto-discovered servers are one server stream each; their channel
            # list is resolved lazily only when the stream is selected/fetched.
            include_channels = bool(account.get("include_channel_streams", not auto_guilds))
            for guild in self._guilds(account, config):
                guild_id = guild["id"]
                guild_name = guild["name"]
                out.append(
                    self.stream(
                        f"{prefix}server_{guild_id}",
                        guild_name,
                        subtitle=(label + " · " if multiple else "") + "Every active text channel",
                        kind="server",
                        glyph="group",
                        default_selected=False,
                        extra={"account": slug, "guild_id": guild_id,
                               "icon": str(guild.get("icon") or ""), "live": True},
                    )
                )
                if include_channels:
                    try:
                        channels = self._get(f"/guilds/{guild_id}/channels", config, account=account) or []
                    except Exception:
                        channels = []
                    text = [ch for ch in channels if int(ch.get("type", -1)) in TEXT_CHANNELS and ch.get("id")]
                    text.sort(key=lambda ch: int(ch.get("position") or 0))
                    for channel in text[:max_channels]:
                        cid = str(channel["id"])
                        key = (slug, cid)
                        if key in seen:
                            continue
                        seen.add(key)
                        out.append(
                            self.stream(
                                f"{prefix}channel_{cid}",
                                f"#{channel.get('name') or cid}",
                                subtitle=(label + " · " if multiple else "") + guild_name,
                                kind="channel",
                                glyph="chat",
                                default_selected=False,
                                extra={"account": slug, "guild_id": guild_id, "channel_id": cid, "live": True},
                            )
                        )
            for channel_id in account.get("channels") or []:
                cid = str(channel_id).strip()
                key = (slug, cid)
                if not cid or key in seen:
                    continue
                seen.add(key)
                try:
                    channel = self._get(f"/channels/{cid}", config, account=account) or {}
                except Exception:
                    channel = {}
                out.append(
                    self.stream(
                        f"{prefix}channel_{cid}",
                        f"#{channel.get('name') or cid}",
                        subtitle=(label + " · " if multiple else "") + "Channel",
                        kind="channel",
                        glyph="chat",
                        default_selected=False,
                        extra={"account": slug, "channel_id": cid, "guild_id": channel.get("guild_id") or "", "live": True},
                    )
                )

            # A personal token's closest equivalent to "people I follow" is the
            # DM list. Group DMs get their own streams too.
            if account.get("include_dms", True):
                try:
                    dms = self._get("/users/@me/channels", config, account=account) or []
                except Exception:
                    dms = []
                limit = max(1, min(100, int(account.get("max_dms") or 20)))
                for channel in dms[:limit]:
                    cid = str(channel.get("id") or "").strip()
                    key = (slug, cid)
                    if not cid or key in seen:
                        continue
                    seen.add(key)
                    kind = int(channel.get("type") or 1)
                    recipients = [r for r in (channel.get("recipients") or []) if isinstance(r, dict)]
                    names = [str(r.get("global_name") or r.get("username") or r.get("id") or "") for r in recipients]
                    names = [name for name in names if name]
                    if kind == 3:
                        title = str(channel.get("name") or ", ".join(names) or "Group DM")
                        subtitle = "Group DM"
                        glyph = "group"
                    else:
                        title = names[0] if names else "Direct message"
                        subtitle = "Direct message"
                        glyph = "person"
                    avatar = ""
                    dm_user_id = ""
                    if kind == 1 and recipients:
                        dm_user_id = str(recipients[0].get("id") or "")
                        avatar_hash = recipients[0].get("avatar") or ""
                        if dm_user_id and avatar_hash:
                            avatar = f"https://cdn.discordapp.com/avatars/{dm_user_id}/{avatar_hash}.png?size=96"
                    out.append(
                        self.stream(
                            f"{prefix}dm_{cid}",
                            title,
                            subtitle=(label + " · " if multiple else "") + subtitle,
                            kind="dm",
                            glyph=glyph,
                            avatar_url=avatar,
                            default_selected=False,
                            extra={
                                "account": slug,
                                "channel_id": cid,
                                "dm": True,
                                "live": True,
                                # The DM recipient id lets the widget open the
                                # profile from the header's user name.
                                "user_id": dm_user_id,
                            },
                        )
                    )
        return out

    # ------------------------------------------------------------------ fetch
    def fetch(
        self,
        stream: dict[str, Any],
        config: Config,
        limit: int = 40,
        previous: dict[str, dict[str, Any]] | None = None,
        before: str = "",
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        extra = stream.get("extra") or {}
        account = self._account(config, str(extra.get("account") or ""))
        if account is None:
            return []
        window = int(account.get("group_window_seconds") or config.setting("feed.group_window_seconds", 7200) or 7200)
        channel_ids: list[str] = list(extra.get("channels") or [])
        if not channel_ids and extra.get("guild_id"):
            guild_id = str(extra["guild_id"])
            max_channels = int(account.get("max_channels_per_guild") or 5)
            # The gateway already knows which of the server's channels are
            # alive. Use the ones it has seen traffic in, newest first, rather
            # than blindly taking the first channels by position (which are
            # often private channels this account cannot read).
            active: list[tuple[str, str]] = []
            slug = str(account.get("_slug") or "default")
            if live.is_live(config.paths, slug):
                for cid, values in live.read_messages(config.paths, slug).items():
                    if not values:
                        continue
                    last = values[-1] or {}
                    if str(last.get("guild_id") or "") != guild_id:
                        continue
                    active.append((str(last.get("timestamp") or ""), cid))
            active.sort(reverse=True)
            if active:
                channel_ids = [cid for _, cid in active[:max_channels]]
            else:
                try:
                    channels = self._get(f"/guilds/{guild_id}/channels", config, account=account) or []
                except Exception:
                    channels = []
                text = [ch for ch in channels if int(ch.get("type", -1)) in TEXT_CHANNELS and ch.get("id")]
                text.sort(key=lambda ch: int(ch.get("position") or 0))
                # Probe a few extra channels so a private channel near the top
                # does not hide every readable one behind it.
                channel_ids = [str(ch["id"]) for ch in text[: max(max_channels, 10)]]
        if not channel_ids:
            cid = extra.get("channel_id") or ""
            if cid:
                channel_ids = [cid]
        self_id = self._self_id(account, config)
        slug = str(account.get("_slug") or "default")
        paths = getattr(config, "paths", None)
        root_ids = live.roots(paths, slug) if paths is not None and live.is_live(paths, slug) else set()
        known_roots = {str(value) for value in (extra.get("known_roots") or []) if value}
        root_ids = set(root_ids) | known_roots
        roots: list[dict[str, Any]] = []
        paging = bool(before or before_id)
        for cid in channel_ids:
            try:
                if paging:
                    # A search cursor page groups only the window before the
                    # cursor. Incremental continuation would re-emit the newer
                    # conversations the reader has already scrolled past.
                    messages = self._older_messages(cid, config, limit, before, before_id, account)
                    built = self._group(messages, cid, stream, window, config, account, self_id, root_ids)
                else:
                    # Group the whole live window, not just the visible page. A
                    # short window would start the conversation at a different
                    # message on every refresh and accumulate a new root each time.
                    messages = self._messages(cid, config, 100, account=account)
                    # Always group the current window afresh. Incremental
                    # extension kept old and new group boundaries alive, which
                    # is what produced overlapping roots, duplicated media and
                    # half-built groups. The cache merge drops any old root
                    # that shares a message with these.
                    built = self._group(messages, cid, stream, window, config, account, self_id, root_ids)
            except Exception:
                continue
            for root, comments in built:
                root["_comments"] = comments
                roots.append(root)
        # Fetch the page in feed order: a conversation that just received a
        # comment must not be cut off by the limit just because its first
        # message is old.
        def activity(root: dict[str, Any]) -> float:
            latest = (root.get("extra") or {}).get("latest") or _latest_from(
                root, root.get("_comments") or []
            )
            return model.sort_key(latest.get("created_at") or root.get("created_at"))

        roots.sort(key=activity, reverse=True)
        out = []
        for root in roots[:limit]:
            comments = [
                self._clean(c)
                for c in root.pop("_comments", [])
                if str(c.get("id") or "") != str(root.get("id") or "")
            ]
            comments = _drop_duplicate_emoji_comments(root, comments)
            extended = bool(root.pop("_extended", False))
            # Grouping keeps internal cursor fields on the root while it walks
            # the burst. Never let those reach the cache or JSON payload.
            root = self._clean(root)
            if extended:
                # An extended root already carries the accumulated counts and
                # the newest message in `extra.latest`.
                if not (root.get("extra") or {}).get("latest"):
                    root["extra"] = dict(root.get("extra") or {})
                    root["extra"]["latest"] = _latest_from(root, comments)
            else:
                message_count = model.message_count(comments)
                root["comment_count"] = message_count
                root["stats"]["comments"] = message_count
                # The feed card previews the newest messages, not the start of
                # the conversation. Keep them in chronological order.
                preview_limit = int(config.setting("feed.comment_preview", 3) or 3)
                root["comments_preview"] = comments[-preview_limit:] if comments else []
                extra = dict(root.get("extra") or {})
                extra["comment_count_mode"] = "messages"
                extra["feed_build"] = 3
                root["extra"] = extra
                # Notifications and other summary surfaces want the newest
                # message in the conversation, not only the root that started it.
                extra = dict(root.get("extra") or {})
                extra["latest"] = _latest_from(root, comments)
                root["extra"] = extra
            out.append(root)
        return out

    def _messages(self, channel_id: str, config: Config, limit: int, *, account: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        slug = str((account or {}).get("_slug") or "default")
        live_on = account is not None and live.is_live(config.paths, slug)
        if live_on:
            cached = live.channel_messages(config.paths, slug, channel_id)
            if cached:
                newest = _epoch(cached[-1])
                started = live.session_started(config.paths, slug)
                checked = _safe_float(live.channel_record(config.paths, slug, channel_id).get("gap_filled"))
                # The websocket owns this channel. REST is only for the hole
                # between the newest message we already recorded and the start
                # of the current gateway session, and only once per session.
                if started > 0 and newest > 0 and newest < started - 1 and checked < started:
                    if self._fill_gap(channel_id, config, account, newest):
                        live.mark_gap(config.paths, slug, channel_id, started)
                    cached = live.channel_messages(config.paths, slug, channel_id) or cached
                if any(_message_needs_resign(message) for message in cached):
                    if self._resign_channel(channel_id, config, account, slug):
                        cached = live.channel_messages(config.paths, slug, channel_id) or cached
                return cached[-limit:] if len(cached) > limit else cached
        # No recorded history for this channel yet (fresh start): seed the
        # newest page once, then let the gateway take over.
        data = self._get(
            f"/channels/{channel_id}/messages",
            config,
            {"limit": 100},
            account=account,
        )
        messages = list(reversed(data or []))  # Discord sends newest first
        if live_on:
            live.seed(config.paths, slug, channel_id, messages)
            live.mark_gap(config.paths, slug, channel_id, live.session_started(config.paths, slug))
        return messages[-limit:] if len(messages) > limit else messages

    def _older_messages(
        self,
        channel_id: str,
        config: Config,
        limit: int,
        before: str,
        before_id: str,
        account: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Messages just before the search cursor, oldest first.

        The gateway cache only keeps the newest hundred messages per channel,
        so a deep page has to come from REST. Page backwards from the cursor
        until there is enough to build a few conversations.
        """
        slug = str((account or {}).get("_slug") or "default")
        paths = getattr(config, "paths", None)
        cached: list[dict[str, Any]] = []
        if account is not None and paths is not None and live.is_live(paths, slug):
            cached = live.channel_messages(paths, slug, channel_id) or []
        # Do not start from the cached slice: its attachment signatures are
        # the old ones. REST returns the same window with fresh URLs.
        fallback = [message for message in cached if _message_is_older(message, before, before_id)]
        window: list[dict[str, Any]] = []
        wants = max(100, min(300, int(limit or 40) * 2))
        cursor = _message_id(before_id)
        pages = 0
        while account is not None and len(window) < wants and pages < 3:
            if not cursor:
                # Discord pages by message id. Without one, the cached window
                # is all there is; do not refetch the newest page.
                break
            try:
                data = self._get(
                    f"/channels/{channel_id}/messages",
                    config,
                    {"limit": 100, "before": cursor},
                    account=account,
                )
            except Exception:
                break
            pages += 1
            batch = [value for value in (data or []) if isinstance(value, dict) and value.get("id")]
            if not batch:
                break
            batch.sort(key=lambda value: str(value.get("timestamp") or ""))
            window = batch + window
            cursor = str(batch[0]["id"])
            if len(data) < 100:
                break
        if not window:
            window = fallback
        window.sort(key=lambda value: str(value.get("timestamp") or ""))
        return window[-wants:]

    def _resign_channel(
        self,
        channel_id: str,
        config: Config,
        account: dict[str, Any] | None,
        slug: str,
    ) -> bool:
        """Refresh a channel's attachment URLs through one REST page.

        Discord signs CDN links for about a day. Re-reading the channel makes
        the payload carry fresh signatures; once an hour is enough and keeps
        the gateway-only path intact for most refreshes.
        """
        paths = getattr(config, "paths", None)
        if paths is None or account is None:
            return False
        now = time.time()
        record = live.channel_record(paths, slug, channel_id)
        if now - float(record.get("resigned_at") or 0) < 3600:
            return False
        try:
            data = self._get(
                f"/channels/{channel_id}/messages",
                config,
                {"limit": 100},
                account=account,
            )
        except Exception:
            return False
        messages = [value for value in (data or []) if isinstance(value, dict) and value.get("id")]
        if messages:
            messages.sort(key=lambda value: str(value.get("timestamp") or ""))
            live.upsert(paths, slug, channel_id, messages)
        live.mark_resigned(paths, slug, channel_id, now)
        return True

    def _fill_gap(
        self,
        channel_id: str,
        config: Config,
        account: dict[str, Any] | None,
        newest_ts: float,
    ) -> bool:
        """Page backwards from the newest message until the cache is reached.

        Returns False when a request failed, so the next feed refresh retries
        instead of treating the session's gap as filled.
        """
        fetched: list[dict[str, Any]] = []
        before = ""
        for _ in range(10):
            params: dict[str, Any] = {"limit": 100}
            if before:
                params["before"] = before
            try:
                data = self._get(
                    f"/channels/{channel_id}/messages",
                    config,
                    params,
                    account=account,
                ) or []
            except Exception:
                return False
            batch = [value for value in data if isinstance(value, dict) and value.get("id")]
            if not batch:
                break
            batch.sort(key=lambda value: str(value.get("timestamp") or ""))
            fetched.extend(batch)
            oldest = _epoch(batch[0])
            if oldest and oldest <= newest_ts:
                break
            before = str(batch[0]["id"])
            if len(data) < 100:
                break
        fresh = [value for value in fetched if _epoch(value) > newest_ts]
        if fresh and account is not None:
            live.upsert(config.paths, str(account.get("_slug") or "default"), channel_id, fresh)
        return True

    def _group(
        self,
        messages: list[dict[str, Any]],
        channel_id: str,
        stream: dict[str, Any],
        window: int,
        config: Config,
        account: dict[str, Any] | None = None,
        self_id: str = "",
        roots: set[str] | None = None,
    ) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
        groups: list[dict[str, Any]] = []
        by_root: dict[str, dict[str, Any]] = {}
        current: dict[str, Any] | None = None
        last_group: dict[str, Any] | None = None

        def order_key(message: dict[str, Any]) -> tuple[float, str]:
            try:
                when = model.parse_time(message.get("timestamp")).timestamp()
            except Exception:
                when = 0.0
            return (when, str(message.get("id") or ""))

        # Group in true chronological order. A rolling cache can mix messages
        # merged from different endpoints; appending one that arrived out of
        # order would leave it at the bottom of its group.
        messages = sorted(messages, key=order_key)

        def mark_mine(value: dict[str, Any] | None, author_id: str) -> None:
            if value is not None and isinstance(value.get("ref"), dict):
                value["ref"]["mine"] = bool(self_id and author_id and author_id == self_id)

        def append_to(group: dict[str, Any], msg: dict[str, Any]) -> None:
            """Discord-style author grouping: merge a consecutive message into
            the existing root post or comment instead of making a new one."""
            text = self._content(msg).strip()
            quote = self._reply_quote(msg, group)
            media = self._media(msg)
            segments_added: list[str] = []
            media_added: list[list[dict[str, Any]]] = []
            reactions_added: list[list[dict[str, Any]]] = []
            if quote:
                segments_added.append(quote)
                media_added.append([])
                reactions_added.append([])
            if text:
                segments_added.append(text)
                media_added.append(list(media))
                reactions_added.append(self._reactions(msg))
            elif media:
                # A media-only message still needs a slot so its attachment
                # stays between the surrounding text blocks.
                segments_added.append("")
                media_added.append(list(media))
                reactions_added.append(self._reactions(msg))
            if segments_added:
                if text:
                    group["body"] = (str(group.get("body") or "") + ("\n" if group.get("body") else "") + text)
                segments = group.get("body_segments")
                if not isinstance(segments, list):
                    segments = []
                group["body_segments"] = segments + segments_added
                ref = group.get("ref")
                if isinstance(ref, dict):
                    message_id = str(msg.get("id") or "")
                    message_time = str(msg.get("timestamp") or "")
                    for key, added, empty in (
                        ("segment_media", media_added, []),
                        ("segment_reactions", reactions_added, []),
                        ("segment_ids", [message_id for _ in segments_added], ""),
                        ("segment_times", [message_time for _ in segments_added], ""),
                    ):
                        aligned = ref.get(key)
                        if not isinstance(aligned, list):
                            # Older segments have no id/time of their own; use
                            # a scalar placeholder, never a nested list.
                            aligned = [empty for _ in segments]
                        while len(aligned) < len(segments):
                            aligned.append(empty)
                        aligned.extend(added)
                        ref[key] = aligned
            if media:
                group["media"] = list(group.get("media") or []) + media
            reactions = self._reactions(msg)
            if reactions:
                group["reactions"] = _merge_reactions(group.get("reactions") or [], reactions)
            group["grouped"] = True
            group["_group_count"] = int(group.get("_group_count") or 1) + 1
            ref = group.get("ref")
            if isinstance(ref, dict):
                ids = ref.get("message_ids")
                if not isinstance(ids, list):
                    ids = [str(ref["message_id"])] if ref.get("message_id") else []
                message_id = str(msg.get("id") or "")
                if message_id and message_id not in ids:
                    ids.append(message_id)
                ref["message_ids"] = ids

        for msg in messages:
            if not msg.get("id") or msg.get("type") not in (0, 19, 20, 21):
                continue
            author = msg.get("author") or {}
            author_id = str(author.get("id") or "")
            when = model.parse_time(msg.get("timestamp"))
            if str(msg["id"]) in (roots or set()):
                value = self._root(msg, channel_id, stream, config, account)
                if value is None:
                    continue
                text = self._content(msg)
                root_media = value.get("media") or []
                value["body_segments"] = [text] if text else ([""] if root_media else [])
                if value["body_segments"]:
                    ref = value.get("ref")
                    if isinstance(ref, dict):
                        ref["segment_media"] = [list(root_media)]
                        ref["segment_ids"] = [str(msg.get("id") or "")]
                        ref["segment_times"] = [str(msg.get("timestamp") or "")]
                        ref["segment_reactions"] = [self._reactions(msg)]
                value["_author_id"] = author_id
                value["_last"] = when
                value["_started"] = when
                value["_comments"] = []
                value["_group_count"] = 1
                mark_mine(value, author_id)
                groups.append(value)
                by_root[str(msg["id"])] = value
                current = value
                last_group = value
                continue
            reference = (msg.get("message_reference") or {}).get("message_id")
            parent = by_root.get(str(reference)) if reference else None

            # A reply always starts/joins the message it answers as its own
            # comment; don't silently glue it into a previous author block.
            if parent is not None:
                value = self._comment(msg, parent, stream, False, config, account)
                if value:
                    mark_mine(value, author_id)
                    value["_author_id"] = author_id
                    value["_last"] = when
                    value["_started"] = when
                    value["_group_count"] = 1
                    parent["_comments"].append(value)
                    last_group = value
                if parent is current:
                    parent["_last"] = when
                continue

            if current is not None:
                gap = (when - current["_last"]).total_seconds()
            else:
                gap = window + 1

            if current is not None and gap <= window:
                # Same author with no interruption -> same post/comment block,
                # but only while the whole block still fits the time window.
                started = None
                if last_group is not None:
                    started = last_group.get("_started") or last_group.get("_last")
                if last_group is not None and last_group.get("_author_id") == author_id \
                        and (started is None or (when - started).total_seconds() <= window):
                    # Media is stored per segment now, so a burst can keep its
                    # author grouping even when some messages carry images or
                    # embeds. The thread view still places each attachment
                    # between its own text blocks.
                    append_to(last_group, msg)
                    last_group["_last"] = when
                    current["_last"] = when
                    continue

                # Different author -> a new comment in the same conversation.
                value = self._comment(msg, current, stream, False, config, account)
                if value:
                    # _comment already built the aligned segments: a synthetic
                    # quote, the text, and a media-only slot when needed.
                    mark_mine(value, author_id)
                    value["_author_id"] = author_id
                    value["_last"] = when
                    value["_started"] = when
                    value["_group_count"] = 1
                    current["_comments"].append(value)
                    last_group = value
                current["_last"] = when
                continue

            value = self._root(msg, channel_id, stream, config, account)
            if value is None:
                continue
            text = self._content(msg)
            root_media = value.get("media") or []
            value["body_segments"] = [text] if text else ([""] if root_media else [])
            if value["body_segments"]:
                ref = value.get("ref")
                if isinstance(ref, dict):
                    ref["segment_media"] = [list(root_media)]
                    ref["segment_ids"] = [str(msg.get("id") or "")]
                    ref["segment_times"] = [str(msg.get("timestamp") or "")]
                    ref["segment_reactions"] = [self._reactions(msg)]
            mark_mine(value, author_id)
            value["_author_id"] = author_id
            value["_last"] = when
            value["_started"] = when
            value["_comments"] = []
            value["_group_count"] = 1
            groups.append(value)
            by_root[str(msg["id"])] = value
            current = value
            last_group = value

        return [(value, value.get("_comments") or []) for value in groups]

    def _continue_groups(
        self,
        previous: dict[str, Any],
        messages: list[dict[str, Any]],
        channel_id: str,
        stream: dict[str, Any],
        window: int,
        config: Config,
        account: dict[str, Any] | None,
        self_id: str,
        roots: set[str],
    ) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
        """Extend the existing conversation instead of re-rooting the slice.

        The gateway keeps a rolling window of messages. Grouping that window
        from scratch makes its oldest message the root, so every refresh
        creates another overlapping post. Continue from the newest cached root
        and only group messages it has not seen yet.
        """
        start_text = str(previous.get("created_at") or "")
        latest = (previous.get("extra") or {}).get("latest") or {}
        latest_text = str(latest.get("created_at") or "")
        if not start_text or not latest_text:
            return self._group(messages, channel_id, stream, window, config, account, self_id, roots)
        start = model.parse_time(start_text)
        seen_until = model.parse_time(latest_text)
        seen_message_id = str(latest.get("message_id") or "")
        if not seen_message_id:
            # Older caches only had the full item id. Its suffix is the
            # Discord message id, which is a monotonic snowflake.
            seen_message_id = str(latest.get("id") or "").rsplit("/", 1)[-1]
        try:
            seen_snowflake = int(seen_message_id)
        except (TypeError, ValueError):
            seen_snowflake = 0
        fresh = []
        for message in messages:
            message_id = str(message.get("id") or "")
            if seen_snowflake and message_id.isdigit():
                # Discord timestamps are stored at second precision while the
                # live messages keep milliseconds. A timestamp-only cursor
                # re-counts the last second on every refresh; the snowflake is
                # exact.
                if int(message_id) > seen_snowflake:
                    fresh.append(message)
                continue
            when_text = str(message.get("timestamp") or "")
            if not when_text:
                continue
            if model.parse_time(when_text) > seen_until:
                fresh.append(message)
        if not fresh:
            return []
        first_when = model.parse_time(fresh[0].get("timestamp"))
        # An explicit root (a message sent from the widget) always starts a
        # new post, and a gap or a full grouping window ends the block.
        if str(fresh[0].get("id") or "") in roots \
                or (first_when - seen_until).total_seconds() > window \
                or (first_when - start).total_seconds() > window:
            return self._group(fresh, channel_id, stream, window, config, account, self_id, roots)
        built = self._group(fresh, channel_id, stream, window, config, account, self_id, roots)
        if not built:
            return []
        first_root, first_comments = built[0]
        out = [self._extend_root(previous, first_root, first_comments, config)]
        for root, comments in built[1:]:
            root["_comments"] = comments
            out.append((root, comments))
        return out

    def _extend_root(
        self,
        previous: dict[str, Any],
        group: dict[str, Any],
        comments: list[dict[str, Any]],
        config: Config,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Return the cached root with the new messages folded into its counts."""
        value = dict(previous)
        # The first message of the new slice joins the existing conversation;
        # the rest were already counted as comments by the group. A slice can
        # still begin at the previous root when its timestamp was already
        # cached; never count that root as a comment of itself.
        same_root = str(group.get("id") or "") == str(previous.get("id") or "")
        root_id = str(value.get("id") or "")
        seeds = ([] if same_root else [self._clean(group)]) + [self._clean(comment) for comment in comments]
        seeds = [seed for seed in seeds if str(seed.get("id") or "") != root_id]
        seeds = _drop_duplicate_emoji_comments(value, seeds)
        count = int(previous.get("comment_count") or 0) + model.message_count(seeds)
        stats = dict(value.get("stats") or {})
        stats["comments"] = count
        value["stats"] = stats
        value["comment_count"] = count
        preview_limit = int(config.setting("feed.comment_preview", 3) or 3)
        preview = [
            item for item in (value.get("comments_preview") or [])
            if str(item.get("id") or "") != root_id
        ]
        preview = _drop_duplicate_emoji_comments(value, preview)
        by_id = {}
        for item in _drop_covered_rows(preview + seeds):
            if isinstance(item, dict) and item.get("id"):
                by_id[str(item["id"])] = item
        # Keep the tail: an extended conversation should preview its newest
        # messages, not the first fragment it was cached with. Rows that share
        # a second are ordered by their first snowflake.
        ordered_preview = sorted(
            by_id.values(),
            key=lambda row: (model.sort_key(row.get("created_at")), _first_message_id(row)),
        )
        value["comments_preview"] = ordered_preview[-preview_limit:]
        extra = dict(value.get("extra") or {})
        latest = (group.get("extra") or {}).get("latest") or _latest_from(group, comments)
        if latest:
            extra["latest"] = latest
        added = "\n".join([str(group.get("body") or "")] + [str(comment.get("body") or "") for comment in comments]).strip()
        if added:
            extra["search_text"] = (str(extra.get("search_text") or "") + "\n" + added).strip()[-20000:]
        value["extra"] = extra
        value["_extended"] = True
        return value, []

    @staticmethod
    def _clean(value: dict[str, Any]) -> dict[str, Any]:
        return {key: item for key, item in value.items() if not key.startswith("_")}

    def _root(self, msg: dict[str, Any], channel_id: str, stream: dict[str, Any], config: Config, account: dict[str, Any] | None = None) -> dict[str, Any] | None:
        author = self._author(msg.get("author") or {})
        media_list = self._media(msg)
        body = self._content(msg)
        if not body and media_list:
            body = ""
        stats_obj = model.stats(likes=None, comments=0)
        stream_extra = stream.get("extra") or {}
        presence = self.presence_for(channel_id, str((account or {}).get("_slug") or stream_extra.get("account") or ""), config) if stream_extra.get("dm") else ""
        return model.item(
            f"{self.id}/{channel_id}/{msg.get('id')}",
            self.id,
            author,
            body,
            msg.get("timestamp"),
            url=f"https://discord.com/channels/{stream_extra.get('guild_id') or '@me'}/{channel_id}/{msg.get('id')}",
            media_list=media_list,
            stats_obj=stats_obj,
            liked=None,
            capabilities_obj=self.capabilities(config),
            reactions=self._reactions(msg),
            stream_ids=[stream["id"]],
            ref={
                "channel_id": channel_id,
                "message_id": msg.get("id"),
                "message_ids": [str(msg.get("id"))],
                "guild_id": (stream.get("extra") or {}).get("guild_id") or "",
                "account": (account or {}).get("_slug") or (stream.get("extra") or {}).get("account") or "",
            },
            extra={
                "channel": stream_extra.get("channel_name", ""),
                "presence": presence,
            },
        )

    def _reply_quote(self, msg: dict[str, Any], root: dict[str, Any]) -> str:
        """A synthetic quote for a reply to a different message.

        Discord includes the referenced message on the reply. Keep it in the
        display segments, never in the sent body: the reply itself did not
        contain that text.
        """
        reference = (msg.get("message_reference") or {}).get("message_id")
        if not reference:
            return ""
        root_ids = (root.get("ref") or {}).get("message_ids") or [
            str((root.get("ref") or {}).get("message_id") or "")
        ]
        if str(reference) in {str(value) for value in root_ids if value}:
            return ""
        referenced = msg.get("referenced_message") or {}
        author = referenced.get("author") or {}
        name = str(
            author.get("global_name")
            or author.get("username")
            or author.get("id")
            or "message"
        )
        text = str(referenced.get("content") or "").strip()
        if text == "":
            attachments = referenced.get("attachments") or []
            if attachments:
                text = "Attachment" if len(attachments) == 1 else f"{len(attachments)} attachments"
        if text == "":
            text = "Replying to an earlier message"
        text = " ".join(text.split())
        if len(text) > 220:
            text = text[:217].rstrip() + "…"
        quote = f"> **{name}** · {text}"
        media = self._media(referenced)
        for entry in media:
            image = str(entry.get("thumbnail_url") or "")
            if image == "" and str(entry.get("kind") or "") == "image":
                image = str(entry.get("url") or "")
            if image.startswith(("http://", "https://")):
                quote += f"\n> ![media]({image})"
                break
        return quote

    def _comment(self, msg: dict[str, Any], root: dict[str, Any], stream: dict[str, Any], grouped: bool, config: Config, account: dict[str, Any] | None = None) -> dict[str, Any] | None:
        if not msg.get("id"):
            return None
        channel_id = (root.get("ref") or {}).get("channel_id") or ""
        text = self._content(msg)
        quote = self._reply_quote(msg, root)
        value = model.comment(
            f"{self.id}/{channel_id}/{msg.get('id')}",
            root["id"],
            self._author(msg.get("author") or {}),
            text,
            msg.get("timestamp"),
            parent_id=root["id"],
            depth=0,
            url=f"https://discord.com/channels/{(stream.get('extra') or {}).get('guild_id') or '@me'}/{channel_id}/{msg.get('id')}",
            media_list=self._media(msg),
            stats_obj=model.stats(likes=None, comments=0),
            liked=None,
            capabilities_obj=self.capabilities(config),
            grouped=grouped,
            reactions=self._reactions(msg),
            ref={
                "channel_id": channel_id,
                "message_id": msg.get("id"),
                "message_ids": [str(msg.get("id"))],
                "account": (account or {}).get("_slug") or (stream.get("extra") or {}).get("account") or "",
            },
        )
        media = self._media(msg)
        reactions = self._reactions(msg)
        segments: list[str] = []
        segment_media: list[list[dict[str, Any]]] = []
        segment_reactions: list[list[dict[str, Any]]] = []
        if quote:
            segments.append(quote)
            segment_media.append([])
            segment_reactions.append([])
        if text:
            segments.append(text)
            segment_media.append(list(media))
            segment_reactions.append(reactions)
        elif media:
            segments.append("")
            segment_media.append(list(media))
            segment_reactions.append(reactions)
        value["body_segments"] = segments
        if segments:
            # Every comment starts as its own message, so its first segment
            # must carry that message id. The widget expands these arrays into
            # per-message rows; an empty id would silently drop the row.
            ref = value["ref"]
            ref["segment_ids"] = [str(msg.get("id")) for _ in segments]
            ref["segment_times"] = [str(msg.get("timestamp") or "") for _ in segments]
            ref["segment_media"] = segment_media
            ref["segment_reactions"] = segment_reactions
        return value

    def _profile_search(self, user_id: str, config: Config, account: dict[str, Any], *, guild_id: str = "", channel_id: str = "", max_id: str = "", limit: int = 25) -> tuple[list[dict[str, Any]], int | None]:
        if channel_id:
            path = f"/channels/{channel_id}/messages/search"
        elif guild_id:
            path = f"/guilds/{guild_id}/messages/search"
        else:
            return ([], None)
        params: dict[str, Any] = {"author_id": str(user_id), "limit": max(1, min(25, int(limit)))}
        if max_id:
            params["max_id"] = str(max_id)
        try:
            data = self._get(path, config, params, account=account)
        except Exception:
            return ([], None)
        total = None
        raw: Any = []
        if isinstance(data, dict):
            raw = data.get("messages") or []
            try:
                total = int(data.get("total_results"))
            except (TypeError, ValueError):
                total = None
        elif isinstance(data, list):
            raw = data
        out: list[dict[str, Any]] = []
        for entry in raw:
            values = entry if isinstance(entry, list) else [entry]
            group = [value for value in values if isinstance(value, dict) and value.get("id")]
            for value in group:
                author = value.get("author") or {}
                if str(author.get("id") or "") != str(user_id):
                    continue
                # Guild search returns the matched message together with its
                # surrounding context. Keep the other authors' messages so a
                # profile card can show a real comment preview.
                value["_profile_context"] = [
                    other for other in group
                    if other is not value
                    and str((other.get("author") or {}).get("id") or "") != str(user_id)
                ][:4]
                out.append(value)
        out.sort(key=lambda value: int(value.get("id") or 0), reverse=True)
        return (out, total)

    def profile_messages(
        self,
        user_id: str,
        config: Config,
        *,
        account: str = "",
        guild_id: str = "",
        channel_id: str = "",
        limit: int = 40,
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        target = self._account(config, account)
        if target is None:
            return []
        wanted = max(1, int(limit))
        cursor = str(before_id or "").rsplit("/", 1)[-1]
        seen: set[str] = set()
        messages: list[dict[str, Any]] = []
        for _ in range(6):
            batch, _total = self._profile_search(
                user_id,
                config,
                target,
                guild_id=guild_id,
                channel_id=channel_id,
                max_id=cursor,
                limit=min(25, max(1, wanted - len(messages))),
            )
            fresh = [value for value in batch if str(value.get("id") or "") not in seen]
            if not fresh:
                break
            for value in fresh:
                seen.add(str(value.get("id") or ""))
                messages.append(value)
            oldest = min(str(value.get("id") or "0") for value in fresh)
            if oldest == cursor:
                break
            cursor = oldest
            if len(messages) >= wanted:
                break
        # A profile shows the account's own main posts, not every message it
        # sent. Replies are excluded, then consecutive messages in a channel
        # collapse to the first message of the burst, matching the root that
        # the main feed would show.
        window = int(config.setting("feed.group_window_seconds", 7200) or 7200)
        by_channel: dict[str, list[dict[str, Any]]] = {}
        for message in messages:
            if (message.get("message_reference") or {}).get("message_id"):
                continue
            cid = str(message.get("channel_id") or channel_id or "")
            if cid:
                by_channel.setdefault(cid, []).append(message)
        main_messages: list[dict[str, Any]] = []
        for cid, values in by_channel.items():
            values.sort(key=lambda value: (str(value.get("timestamp") or ""), str(value.get("id") or "")))
            previous = None
            for value in values:
                if previous is not None:
                    try:
                        gap = (model.parse_time(value.get("timestamp")) - model.parse_time(previous.get("timestamp"))).total_seconds()
                    except Exception:
                        gap = window + 1
                    if gap <= window:
                        previous = value
                        continue
                main_messages.append(value)
                previous = value
        main_messages.sort(key=lambda value: int(value.get("id") or 0), reverse=True)
        messages = main_messages
        items: list[dict[str, Any]] = []
        for message in messages[:wanted]:
            cid = str(message.get("channel_id") or channel_id or "")
            if not cid:
                continue
            stream = {
                "id": f"{self.id}/{target.get('_slug') or 'default'}/profile_{user_id}",
                "extra": {"account": target.get("_slug") or "", "channel_id": cid, "guild_id": guild_id},
            }
            value = self._root(message, cid, stream, config, target)
            if value is not None:
                previews: list[dict[str, Any]] = []
                for other in message.get("_profile_context") or []:
                    comment = self._comment(other, value, stream, False, config, target)
                    if comment is not None:
                        previews.append(self._clean(comment))
                if previews:
                    value["comments_preview"] = previews[-3:]
                    value["comment_count"] = max(int(value.get("comment_count") or 0), len(previews))
                    stats_obj = dict(value.get("stats") or {})
                    stats_obj["comments"] = max(int(stats_obj.get("comments") or 0), len(previews))
                    value["stats"] = stats_obj
                items.append(value)
        return items

    def guild_profile(self, guild_id: str, config: Config, *, account: str = "") -> dict[str, Any]:
        """Name, icon, banner and counts for a Discord server profile."""
        target = self._account(config, account)
        if target is None or not guild_id:
            return {}
        try:
            data = self._get(
                f"/guilds/{guild_id}", config,
                {"with_counts": "true"}, account=target,
            ) or {}
        except Exception:
            return {}
        icon = str(data.get("icon") or "")
        banner = str(data.get("banner") or "")
        counts: dict[str, Any] = {}
        if data.get("approximate_member_count") is not None:
            counts["members"] = int(data.get("approximate_member_count") or 0)
        if data.get("approximate_presence_count") is not None:
            counts["online"] = int(data.get("approximate_presence_count") or 0)
        return {
            "id": "server",
            "handle": "",
            "display_name": str(data.get("name") or guild_id),
            "bio": str(data.get("description") or ""),
            "avatar_url": (
                f"https://cdn.discordapp.com/icons/{guild_id}/{icon}.png?size=512"
                if icon else ""
            ),
            "banner_url": (
                f"https://cdn.discordapp.com/banners/{guild_id}/{banner}.png?size=1024"
                if banner else ""
            ),
            "accent_color": "",
            "counts": counts,
            "account": str(target.get("_slug") or ""),
            "guild_id": str(guild_id),
            "server": True,
            "url": "",
        }

    def profile(
        self,
        user_id: str,
        config: Config,
        *,
        account: str = "",
        guild_id: str = "",
        channel_id: str = "",
        refresh: bool = False,
    ) -> dict[str, Any]:
        target = self._account(config, account)
        if target is None or not user_id:
            return {}
        params: dict[str, Any] = {"with_mutual_guilds": "true"}
        if guild_id:
            params["guild_id"] = str(guild_id)
        if not guild_id and not channel_id:
            # A friend with no mutual server can still have a DM history. That
            # channel is the only place their messages are readable.
            try:
                for channel in self._get(
                    "/users/@me/channels", config, account=target
                ) or []:
                    if int(channel.get("type") or 0) != 1:
                        continue
                    recipients = channel.get("recipients") or []
                    if any(str(r.get("id") or "") == user_id for r in recipients):
                        channel_id = str(channel.get("id") or "")
                        break
            except Exception:
                pass
        try:
            data = self._get(f"/users/{user_id}/profile", config, params, account=target) or {}
        except Exception:
            return {}
        user = data.get("user") or {}
        user_profile = data.get("user_profile") or {}
        banner = str(user_profile.get("banner") or "")
        banner_url = f"https://cdn.discordapp.com/banners/{user_id}/{banner}.png?size=600" if banner else ""
        accent = user_profile.get("accent_color")
        accent_color = ""
        if isinstance(accent, int):
            accent_color = f"#{accent & 0xFFFFFF:06x}"
        mutual = data.get("mutual_guilds") or []
        first_guild = ""
        if isinstance(mutual, list) and mutual:
            first = mutual[0]
            first_guild = str(first.get("id") if isinstance(first, dict) else first)
        effective_guild = str(guild_id or first_guild)
        counts: dict[str, Any] = {}
        try:
            _messages, total = self._profile_search(user_id, config, target,
                guild_id=effective_guild, channel_id=channel_id, limit=1)
            if total is not None:
                counts["posts"] = total
        except Exception:
            pass
        return {
            "id": str(user_id),
            "handle": str(user.get("username") or ""),
            "display_name": str(user.get("global_name") or user.get("username") or user_id),
            "bio": str(user_profile.get("bio") or ""),
            "banner_url": banner_url,
            "avatar_url": (
                f"https://cdn.discordapp.com/avatars/{user_id}/{user.get('avatar')}.png?size=512"
                if user.get("avatar") else ""
            ),
            "accent_color": accent_color,
            "pronouns": str(user_profile.get("pronouns") or ""),
            "counts": counts,
            "mutual_guilds": len(mutual),
            "account": str(target.get("_slug") or ""),
            "guild_id": effective_guild,
            "channel_id": str(channel_id or ""),
            "url": f"https://discord.com/users/{user_id}",
        }

    def _author(self, author: dict[str, Any]) -> dict[str, Any]:
        uid = str(author.get("id") or "")
        name = author.get("global_name") or author.get("username") or uid
        avatar = author.get("avatar") or ""
        avatar_url = f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=512" if uid and avatar else ""
        return model.author(uid, author.get("username") or name, name, avatar_url, "")

    def _reactions(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for value in msg.get("reactions") or []:
            if not isinstance(value, dict):
                continue
            emoji = value.get("emoji") or {}
            emoji_id = str(emoji.get("id") or "")
            name = str(emoji.get("name") or "")
            if not emoji_id and not name:
                continue
            animated = bool(emoji.get("animated"))
            image = self._emoji_links(emoji_id, name, animated)[0] if emoji_id else ""
            out.append(
                model.reaction(
                    "" if emoji_id else name,
                    int(value.get("count") or 0),
                    me=value.get("me") is True,
                    id=emoji_id,
                    name=name,
                    image=image,
                    animated=animated,
                )
            )
        return out

    def _reaction_reactors(
        self,
        channel_id: str,
        message_id: str,
        reaction: dict[str, Any],
        config: Config,
        account: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Names and avatars of the first few reactors for one chip."""
        rid = str(reaction.get("id") or "")
        name = str(reaction.get("name") or "")
        emoji = f"{name}:{rid}" if rid and name else (rid or str(reaction.get("emoji") or name or ""))
        if not emoji or not message_id:
            return []
        try:
            data = self._get(
                f"/channels/{channel_id}/messages/{message_id}/reactions/{quote(emoji)}",
                config,
                {"limit": 4},
                account=account,
            )
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for user in data or []:
            if not isinstance(user, dict):
                continue
            uid = str(user.get("id") or "")
            avatar = str(user.get("avatar") or "")
            out.append(
                {
                    "id": uid,
                    "name": str(user.get("global_name") or user.get("username") or ""),
                    "avatar": (
                        f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=32"
                        if uid and avatar else ""
                    ),
                }
            )
        return out

    def _enrich_reaction_users(
        self,
        comments: list[dict[str, Any]],
        channel_id: str,
        config: Config,
        account: dict[str, Any] | None,
        budget: int = 16,
    ) -> None:
        """Attach reactor names/avatars for the open thread only.

        The message payload carries counts, not people. One request per chip is
        enough for the handful rendered in a thread; the feed skips this.
        """
        jobs: list[tuple[dict[str, Any], int | None, dict[str, Any]]] = []
        for comment in comments:
            ref = comment.get("ref") if isinstance(comment.get("ref"), dict) else {}
            if not isinstance(ref, dict):
                continue
            seg_ids = ref.get("segment_ids")
            seg_reactions = ref.get("segment_reactions")
            if isinstance(seg_ids, list) and isinstance(seg_reactions, list):
                for index, reactions in enumerate(seg_reactions):
                    mid = str((seg_ids[index] if index < len(seg_ids) else "") or "")
                    for reaction in reactions or []:
                        if int(reaction.get("count") or 0) <= 0:
                            continue
                        key = str(reaction.get("id") or reaction.get("emoji") or reaction.get("name") or "")
                        if index is not None:
                            aligned_users = ref.get("segment_reaction_users")
                            existing = aligned_users[index] if isinstance(aligned_users, list) and index < len(aligned_users) and isinstance(aligned_users[index], dict) else {}
                        else:
                            existing = ref.get("reaction_users") if isinstance(ref.get("reaction_users"), dict) else {}
                        if key and existing.get(key):
                            continue
                        jobs.append((comment, index, reaction))
            else:
                mid = str(ref.get("message_id") or "")
                existing = ref.get("reaction_users") if isinstance(ref.get("reaction_users"), dict) else {}
                for reaction in comment.get("reactions") or []:
                    if int(reaction.get("count") or 0) <= 0:
                        continue
                    key = str(reaction.get("id") or reaction.get("emoji") or reaction.get("name") or "")
                    if key and existing.get(key):
                        continue
                    jobs.append((comment, None, reaction))
        if not jobs:
            return
        jobs = jobs[:budget]

        def fetch(job):
            comment, index, reaction = job
            ref = comment.get("ref") or {}
            mid = (
                str((ref.get("segment_ids") or [])[index])
                if index is not None else str(ref.get("message_id") or "")
            )
            return self._reaction_reactors(channel_id, mid, reaction, config, account)

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(fetch, jobs))

        for (comment, index, reaction), users in zip(jobs, results):
            if not users:
                continue
            ref = comment.get("ref")
            if not isinstance(ref, dict):
                continue
            key = str(reaction.get("id") or reaction.get("emoji") or reaction.get("name") or "")
            if index is None:
                mapping = ref.get("reaction_users")
                if not isinstance(mapping, dict):
                    mapping = {}
                mapping[key] = users
                ref["reaction_users"] = mapping
            else:
                aligned = ref.get("segment_reaction_users")
                if not isinstance(aligned, list):
                    aligned = [{} for _ in (ref.get("segment_ids") or [])]
                while len(aligned) <= index:
                    aligned.append({})
                bucket = aligned[index]
                if not isinstance(bucket, dict):
                    bucket = {}
                bucket[key] = users
                aligned[index] = bucket
                ref["segment_reaction_users"] = aligned

    def _content(self, msg: dict[str, Any]) -> str:
        text = str(msg.get("content") or "")
        if "<@" not in text:
            return text
        names: dict[str, str] = {}
        for user in msg.get("mentions") or []:
            if not isinstance(user, dict):
                continue
            uid = str(user.get("id") or "")
            if uid:
                names[uid] = str(user.get("global_name") or user.get("username") or uid)
        if not names:
            return text

        def replace(match: re.Match[str]) -> str:
            uid = match.group(1)
            name = names.get(uid)
            return f"@{name}" if name else match.group(0)

        return re.sub(r"<@!?(\d+)>", replace, text)

    def _media(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for attachment in msg.get("attachments") or []:
            content_type = str(attachment.get("content_type") or "")
            name = str(attachment.get("filename") or "")
            if content_type.startswith("image/") or _ext(name) in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif"):
                kind = "image"
            elif content_type.startswith("video/") or _ext(name) in (".mp4", ".webm", ".mov", ".mkv"):
                kind = "video"
            elif content_type.startswith("audio/") or _ext(name) in (".mp3", ".ogg", ".oga", ".opus", ".wav", ".flac", ".m4a", ".aac", ".aiff", ".aif"):
                kind = "audio"
            else:
                kind = "file"
            url = attachment.get("url") or attachment.get("proxy_url") or ""
            try:
                duration_ms = int(round(float(attachment.get("duration_secs") or 0) * 1000)) or None
            except (TypeError, ValueError):
                duration_ms = None
            out.append(
                model.media(
                    kind,
                    _image_url(url) if kind == "image" else url,
                    thumbnail_url=_image_url(attachment.get("proxy_url") or "") if kind == "image" else "",
                    width=attachment.get("width"),
                    height=attachment.get("height"),
                    duration_ms=duration_ms,
                    mime=content_type,
                    size_bytes=attachment.get("size"),
                    filename=name,
                    title=name,
                    external_url=url,
                )
            )
        for embed in msg.get("embeds") or []:
            image = embed.get("image") or {}
            video = embed.get("video") or {}
            thumb = embed.get("thumbnail") or {}
            # A FakeNitro emoji link also produces a rich embed of the same
            # CDN image. Vencord/Equicord hide it once the emoji is rendered
            # inline, so the widget should not show a second, larger copy.
            if _is_emoji_cdn(embed.get("url")) or _is_emoji_cdn(image.get("url")) or _is_emoji_cdn(thumb.get("url")):
                continue
            if video.get("url") or video.get("proxy_url"):
                # Discord's video proxy is a direct playable mp4; the embed URL
                # is the watch page. Keep both so the card can play inline and
                # still open the original when needed.
                page_url = embed.get("url") or video.get("url") or ""
                out.append(
                    model.media(
                        "video",
                        video.get("proxy_url") or video.get("url"),
                        thumbnail_url=_image_url(thumb.get("url") or image.get("url") or ""),
                        width=video.get("width"),
                        height=video.get("height"),
                        mime=video.get("content_type") or "video/mp4",
                        title=embed.get("title") or "",
                        external_url=page_url,
                    )
                )
            elif image.get("url"):
                out.append(
                    model.media(
                        "image",
                        _image_url(image.get("url") or ""),
                        thumbnail_url=_image_url(thumb.get("url") or image.get("url") or ""),
                        width=image.get("width"),
                        height=image.get("height"),
                        alt=embed.get("description") or "",
                        title=embed.get("title") or "",
                    )
                )
            elif embed.get("url"):
                out.append(
                    model.media(
                        "link",
                        embed.get("url"),
                        thumbnail_url=_image_url(thumb.get("url") or ""),
                        title=embed.get("title") or "",
                        alt=embed.get("description") or "",
                        external_url=embed.get("url"),
                    )
                )
        return out

    def set_reaction(self, item: dict[str, Any], emoji: str, on: bool, config: Config) -> list[dict[str, Any]]:
        ref = item.get("ref") or {}
        channel_id = str(ref.get("channel_id") or "")
        message_id = str(ref.get("message_id") or "")
        if not channel_id or not message_id:
            raise AdapterError("this message cannot be reacted to")
        account = self._account(config, str(ref.get("account") or ""))
        if account is None:
            raise AdapterError("Discord account is not configured")
        value = str(emoji or "").strip()
        if not value:
            raise AdapterError("reaction emoji is empty")
        encoded = quote(value, safe="")
        url = f"{API}/channels/{channel_id}/messages/{message_id}/reactions/{encoded}/@me"
        http.request(
            url,
            method="PUT" if on else "DELETE",
            headers=self._headers_for(account),
            timeout=15.0,
            retries=1,
        )
        custom_id = ""
        custom_name = ""
        if ":" in value:
            name, _, ident = value.rpartition(":")
            if ident.isdigit():
                custom_id = ident
                custom_name = name
        image = self._emoji_links(custom_id, custom_name, False)[0] if custom_id else ""
        key = custom_id or value
        reactions = [dict(reaction) for reaction in (item.get("reactions") or []) if isinstance(reaction, dict)]
        found = None
        for reaction in reactions:
            rkey = str(reaction.get("id") or "") or str(reaction.get("emoji") or reaction.get("name") or "")
            if rkey == key:
                found = reaction
                break
        if on:
            if found is None:
                reactions.append(
                    model.reaction(
                        "" if custom_id else value,
                        1,
                        me=True,
                        id=custom_id,
                        name=custom_name or ("" if custom_id else value),
                        image=image,
                    )
                )
            else:
                if not found.get("me"):
                    found["count"] = int(found.get("count") or 0) + 1
                found["me"] = True
        elif found is not None:
            found["count"] = max(0, int(found.get("count") or 0) - (1 if found.get("me") else 0))
            found["me"] = False
            if int(found.get("count") or 0) <= 0:
                reactions = [reaction for reaction in reactions if reaction is not found]
        return [_normalize_reaction_for_output(reaction) for reaction in reactions]

    def presence_for(self, channel_id: str, account_slug: str, config: Config) -> str:
        """Online status for a DM recipient, or "" when the source lacks it."""
        paths = getattr(config, "paths", None)
        if paths is None:
            return ""
        slug = str(account_slug or "default")
        now = time.time()
        cached = self._presence_cache.get(slug)
        if cached is not None and now - cached[0] < 2.0:
            state = cached[1]
        else:
            if not live.is_live(paths, slug):
                return ""
            state = live.presence(paths, slug)
            self._presence_cache[slug] = (now, state)
        user_id = str((state.get("dms") or {}).get(str(channel_id or ""), ""))
        if not user_id:
            return ""
        status = str((state.get("users") or {}).get(user_id, ""))
        return status if status in ("online", "idle", "dnd", "offline") else ""

    def _around_messages(
        self,
        channel_id: str,
        message_id: str,
        config: Config,
        account: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Fetch the window around a root instead of only the channel tail.

        A busy channel can move more than 100 messages past a root between the
        feed read and opening its thread. ``around`` keeps the root in the
        window so its replies are available on the first load.
        """
        try:
            data = self._get(
                f"/channels/{channel_id}/messages",
                config,
                {"around": str(message_id), "limit": 100},
                account=account,
            ) or []
        except Exception:
            return []
        messages = [value for value in data if isinstance(value, dict) and value.get("id")]
        messages.sort(key=lambda value: str(value.get("timestamp") or ""))
        return messages

    def _forward_to_latest(
        self,
        channel_id: str,
        messages: list[dict[str, Any]],
        target: str,
        config: Config,
        account: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Page forward until the conversation's newest activity is included.

        ``around`` only guarantees the root and about fifty messages after it.
        A busy conversation can have more, and its newest grouped block is
        exactly what the feed preview was showing.
        """
        if not target or not messages:
            return messages
        for _ in range(10):
            newest = str(messages[-1].get("timestamp") or "")
            if newest >= target:
                break
            try:
                batch = self._get(
                    f"/channels/{channel_id}/messages",
                    config,
                    {"after": str(messages[-1].get("id") or ""), "limit": 100},
                    account=account,
                ) or []
            except Exception:
                break
            if not batch:
                break
            by_id = {str(value.get("id")): value for value in messages if value.get("id")}
            for value in batch:
                if value.get("id"):
                    by_id[str(value["id"])] = value
            messages = sorted(by_id.values(), key=lambda value: str(value.get("timestamp") or ""))
            if len(batch) < 100:
                break
        return messages

    # ----------------------------------------------------------------- thread
    def thread(self, item: dict[str, Any], config: Config, limit: int = 60) -> list[dict[str, Any]]:
        ref = item.get("ref") or {}
        channel_id = ref.get("channel_id")
        message_id = ref.get("message_id")
        if not channel_id or not message_id:
            return []
        account = self._account(config, str(ref.get("account") or ""))
        if account is None:
            return []
        # The gateway already has the newest messages in its channel cache.
        # Prefer it over an around-REST page: the REST page stops at the feed
        # item's old "latest" target, which is exactly how live replies went
        # missing from an open thread.
        paths = getattr(config, "paths", None)
        slug = str(account.get("_slug") or "default")
        live_messages = (
            live.channel_messages(paths, slug, str(channel_id))
            if paths is not None and live.is_live(paths, slug) else None
        )
        messages: list[dict[str, Any]] = []
        if live_messages:
            messages = sorted(
                (value for value in live_messages
                 if isinstance(value, dict) and value.get("id")),
                key=lambda value: str(value.get("timestamp") or ""),
            )
        root_present = any(
            str(value.get("id") or "") == str(message_id) for value in messages
        )
        if not root_present:
            around = self._around_messages(
                channel_id, str(message_id), config, account
            )
            if around:
                by_id = {
                    str(value.get("id")): value for value in messages
                    if value.get("id")
                }
                for value in around:
                    if isinstance(value, dict) and value.get("id"):
                        by_id[str(value["id"])] = value
                messages = sorted(
                    by_id.values(),
                    key=lambda value: str(value.get("timestamp") or ""),
                )
        if not any(str(value.get("id") or "") == str(message_id) for value in messages):
            # A failed/unsupported ``around`` still gets the old tail fallback.
            messages = self._messages(channel_id, config, 100, account=account)
        stream = {
            "id": (item.get("stream_ids") or [f"{self.id}/{account.get('_slug', 'default')}/channel_{channel_id}"])[0],
            "extra": {"account": account.get("_slug") or "", "channel_id": channel_id, "guild_id": ref.get("guild_id", "")},
        }
        window = int(account.get("group_window_seconds") or 7200)
        self_id = self._self_id(account, config)
        slug = str(account.get("_slug") or "default")
        paths = getattr(config, "paths", None)
        root_ids = (live.roots(paths, slug) if paths is not None and live.is_live(paths, slug) else set()) | {str(message_id)}
        target = str(((item.get("extra") or {}).get("latest") or {}).get("created_at") or "")
        # A DM has no separate thread channel: every message after the opened
        # root is part of the same conversation. The feed's two-hour burst
        # grouping is a feed concern; applying it here hid every reply after a
        # new burst started (which is exactly what the live cache had).
        if not str(ref.get("guild_id") or ""):
            root_index = next(
                (index for index, value in enumerate(messages)
                 if str(value.get("id") or "") == str(message_id)),
                -1,
            )
            if root_index >= 0:
                chain: list[dict[str, Any]] = []
                for msg in messages[root_index + 1:]:
                    if msg.get("type") not in (0, 19, 20, 21):
                        continue
                    value = self._comment(msg, item, stream, False, config, account)
                    if value is None:
                        continue
                    author_id = str((msg.get("author") or {}).get("id") or "")
                    if isinstance(value.get("ref"), dict):
                        value["ref"]["mine"] = bool(self_id and author_id == self_id)
                    chain.append(value)
                if chain:
                    self._enrich_reaction_users(chain, channel_id, config, account)
                    return [self._clean(value) for value in chain]
        messages = self._forward_to_latest(channel_id, messages, target, config, account)
        groups = self._group(messages, channel_id, stream, window, config, account, self_id, root_ids)
        for root, comments in groups:
            if (root.get("ref") or {}).get("message_id") == message_id:
                # Return the whole grouped chain so the service can report an
                # exact total and choose the newest slice for display. A root
                # must never appear as its own comment.
                comments = _drop_duplicate_emoji_comments(root, comments)
                visible = [self._clean(c) for c in comments if str(c.get("id") or "") != str(root.get("id") or "")]
                self._enrich_reaction_users(visible, channel_id, config, account)
                return visible

        # The live cache is a rolling window; an older root may have fallen out.
        # Ask Discord for messages around it, then page forward until the
        # block's latest activity. A coalesced conversation can span more than
        # the 100-message "around" page, and its newest messages must be here.
        try:
            around = self._get(
                f"/channels/{channel_id}/messages",
                config,
                {"around": message_id, "limit": 100},
                account=account,
            ) or []
            messages = sorted(
                (value for value in reversed(around) if value.get("id")),
                key=lambda value: str(value.get("timestamp") or ""),
            )
            target = str(((item.get("extra") or {}).get("latest") or {}).get("created_at") or "")
            messages = self._forward_to_latest(channel_id, messages, target, config, account)
            groups = self._group(messages, channel_id, stream, window, config, account, self_id, root_ids)
            for root, comments in groups:
                if (root.get("ref") or {}).get("message_id") == message_id:
                    comments = _drop_duplicate_emoji_comments(root, comments)
                    visible = [
                        self._clean(c)
                        for c in comments
                        if str(c.get("id") or "") != str(root.get("id") or "")
                    ]
                    self._enrich_reaction_users(visible, channel_id, config, account)
                    return visible
        except Exception:
            pass
        return []

    def context(
        self,
        item: dict[str, Any],
        config: Config,
        before: str = "",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        ref = item.get("ref") or {}
        channel_id = str(ref.get("channel_id") or "")
        message_id = str(ref.get("message_id") or "")
        if not channel_id or not message_id:
            return []
        account = self._account(config, str(ref.get("account") or ""))
        if account is None:
            return []
        cursor = str(before or message_id)
        try:
            data = self._get(
                f"/channels/{channel_id}/messages",
                config,
                {"before": cursor, "limit": min(100, max(1, limit))},
                account=account,
            ) or []
        except Exception:
            return []
        messages = list(reversed(data))  # oldest first
        guild = str(ref.get("guild_id") or "")
        self_id = self._self_id(account, config)
        out: list[dict[str, Any]] = []
        for msg in messages:
            if not msg.get("id") or msg.get("type") not in (0, 19, 20, 21):
                continue
            cid = str(msg["id"])
            text = self._content(msg)
            quote = self._reply_quote(msg, item)
            author_id = str((msg.get("author") or {}).get("id") or "")
            value = model.comment(
                f"{self.id}/{channel_id}/{cid}",
                item["id"],
                self._author(msg.get("author") or {}),
                text,
                msg.get("timestamp") or model.utcnow(),
                parent_id="",
                depth=0,
                url=f"https://discord.com/channels/{guild or '@me'}/{channel_id}/{cid}",
                media_list=self._media(msg),
                stats_obj=model.stats(likes=None, comments=None),
                capabilities_obj=self.capabilities(config),
                reactions=self._reactions(msg),
                ref={
                    "channel_id": channel_id,
                    "message_id": cid,
                    "guild_id": guild,
                    "account": account.get("_slug") or "",
                    "mine": bool(self_id and author_id == self_id),
                },
            )
            value["body_segments"] = [segment for segment in (quote, text) if segment]
            out.append(value)
        return out

    def delete(self, item: dict[str, Any], config: Config) -> bool:
        ref = item.get("ref") or {}
        channel_id = str(ref.get("channel_id") or "")
        if not channel_id:
            raise AdapterError("this message has no channel")
        account = self._account(config, str(ref.get("account") or ""))
        if account is None:
            raise AdapterError("Discord account is not configured")
        ids = [str(value) for value in (ref.get("message_ids") or []) if value]
        if not ids and ref.get("message_id"):
            ids = [str(ref["message_id"])]
        if not ids:
            raise AdapterError("this message has no id")
        slug = str(account.get("_slug") or "default")
        paths = getattr(config, "paths", None)
        for message_id in ids:
            http.delete(
                f"{API}/channels/{channel_id}/messages/{message_id}",
                headers=self._headers_for(account),
            )
            if paths is not None and live.is_live(paths, slug):
                live.delete(paths, slug, channel_id, message_id)
        return True

    # ------------------------------------------------------------------ write
    def _send(
        self,
        channel_id: str,
        account: dict[str, Any],
        config: Config,
        payload: dict[str, Any],
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        paths = [Path(str(value)).expanduser() for value in (images or []) if str(value).strip()]
        if not paths:
            return http.post_json(
                f"{API}/channels/{channel_id}/messages",
                payload,
                headers=self._headers_for(account),
            )
        files: list[tuple[str, str, bytes, str]] = []
        for index, path in enumerate(paths[:10]):
            if not path.is_file():
                raise AdapterError(f"attachment not found: {path.name}")
            data = path.read_bytes()
            if len(data) > 25 * 1024 * 1024:
                raise AdapterError(f"attachment is too large: {path.name}")
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            files.append((f"files[{index}]", path.name, data, mime))
        return http.post_multipart(
            f"{API}/channels/{channel_id}/messages",
            {"payload_json": json.dumps(payload)},
            files,
            headers=self._headers_for(account),
        )

    def open_dm(self, user_id: str, config: Config, *, account: str = "") -> dict[str, Any]:
        """Find or create the direct-message channel with one user."""
        target = self._account(config, account)
        if target is None:
            raise AdapterError("Discord account is not configured")
        uid = str(user_id or "")
        if not uid:
            raise AdapterError("no Discord user")
        try:
            for channel in self._get(
                "/users/@me/channels", config, account=target
            ) or []:
                if int(channel.get("type") or 0) != 1:
                    continue
                recipients = channel.get("recipients") or []
                if any(str(recipient.get("id") or "") == uid for recipient in recipients):
                    return self._dm_value(channel, target)
        except Exception:
            pass
        value = http.post_json(
            f"{API}/users/@me/channels",
            {"recipient_id": uid},
            headers=self._headers_for(target),
        )
        return self._dm_value(value, target)

    def _dm_value(self, channel: dict[str, Any], account: dict[str, Any]) -> dict[str, Any]:
        recipients = channel.get("recipients") or []
        user = recipients[0] if recipients else {}
        author = self._author(user)
        return {
            "channel_id": str(channel.get("id") or ""),
            "account": str(account.get("_slug") or ""),
            "user_id": str(user.get("id") or ""),
            "title": str(author.get("display_name") or author.get("handle") or ""),
            "avatar_url": str(author.get("avatar_url") or ""),
            "guild_id": "",
            "dm": True,
        }

    def send_message(
        self,
        channel_id: str,
        account_slug: str,
        body: str,
        config: Config,
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        account = self._account(config, account_slug)
        if account is None:
            raise AdapterError("Discord account is not configured")
        body = _fix_twitter_links(body)
        cleaned, emoji_links = _split_emoji_links(body)
        payload = {"content": cleaned, "allowed_mentions": {"parse": [], "replied_user": False}}
        value = None
        sent_ids: list[str] = []
        if cleaned or images:
            value = self._send(channel_id, account, config, payload, images)
            if value and value.get("id"):
                sent_ids.append(str(value["id"]))
        for link in emoji_links:
            extra = self._send(
                channel_id,
                account,
                config,
                {"content": link, "allowed_mentions": {"parse": [], "replied_user": False}},
            )
            if extra and extra.get("id"):
                sent_ids.append(str(extra["id"]))
            if value is None:
                value = extra
        if value is None:
            raise AdapterError("message is empty")
        slug = str(account.get("_slug") or "default")
        paths = getattr(config, "paths", None)
        if paths is not None:
            live.mark_root(paths, slug, str(value.get("id") or ""))
            if live.is_live(paths, slug):
                live.upsert(paths, slug, channel_id, [value])
        return model.comment(
            f"{self.id}/{channel_id}/{value.get('id')}",
            f"{self.id}/{channel_id}/{value.get('id')}",
            self._author(value.get("author") or {}),
            # Keep the original body so the widget can render emoji links
            # inline; Discord received the split messages above.
            body,
            value.get("timestamp") or model.utcnow(),
            media_list=self._media(value),
            capabilities_obj=self.capabilities(config),
            ref={
                "channel_id": channel_id,
                "message_id": value.get("id"),
                "message_ids": sent_ids or [str(value.get("id"))],
                "guild_id": value.get("guild_id") or "",
                "account": account.get("_slug") or "",
                "mine": True,
            },
        )

    def targets(self, stream: dict[str, Any], config: Config) -> list[dict[str, Any]]:
        extra = stream.get("extra") or {}
        account = self._account(config, str(extra.get("account") or ""))
        if account is None:
            return []
        slug = str(account.get("_slug") or "default")
        channel_id = str(extra.get("channel_id") or "")
        if channel_id:
            return [
                {
                    "id": f"{self.id}/{slug}/{channel_id}",
                    "title": str(stream.get("title") or channel_id),
                    "subtitle": "Direct message" if extra.get("dm") else (stream.get("subtitle") or "Channel"),
                    "account": slug,
                    "channel_id": channel_id,
                    "guild_id": str(extra.get("guild_id") or ""),
                    "user_id": str(extra.get("user_id") or ""),
                    "avatar_url": str(stream.get("avatar_url") or ""),
                    "presence": self.presence_for(channel_id, slug, config) if extra.get("dm") else "",
                }
            ]
        guild_id = str(extra.get("guild_id") or "")
        if not guild_id:
            return []
        channels = self._text_channels(guild_id, config, account)
        out = []
        for channel in channels:
            cid = str(channel.get("id") or "")
            if not cid:
                continue
            out.append(
                {
                    "id": f"{self.id}/{slug}/{cid}",
                    "title": "#" + str(channel.get("name") or cid),
                    "subtitle": str(stream.get("title") or guild_id),
                    "account": slug,
                    "channel_id": cid,
                    "guild_id": guild_id,
                }
            )
        return out

    def _text_channels(self, guild_id: str, config: Config, account: dict[str, Any]) -> list[dict[str, Any]]:
        slug = str(account.get("_slug") or "default")
        paths = getattr(config, "paths", None)
        path = paths.cache / "discord" / slug / f"guild_channels_{guild_id}.json" if paths is not None else None
        cached = read_json(path, {}) if path is not None else {}
        values = (cached or {}).get("channels") or []
        age = time.time() - float((cached or {}).get("fetched_at") or 0)
        if values and age < 300:
            return values
        try:
            raw = self._get(f"/guilds/{guild_id}/channels", config, account=account) or []
        except Exception:
            return values
        values = [ch for ch in raw if int(ch.get("type", -1)) in TEXT_CHANNELS and ch.get("id")]
        values.sort(key=lambda ch: int(ch.get("position") or 0))
        permissions = self._guild_permissions(guild_id, config, account)
        if permissions is not None:
            values = [ch for ch in values if _can_post(ch, guild_id, *permissions)]
        if path is not None and values:
            write_json(path, {"fetched_at": int(time.time()), "channels": values})
        return values

    def _guild_permissions(
        self,
        guild_id: str,
        config: Config,
        account: dict[str, Any],
    ) -> tuple[int, str, set[str]] | None:
        """Base permissions, member id and member role ids, or None if unknown."""
        slug = str(account.get("_slug") or "default")
        member_id = self._self_id(account, config)
        paths = getattr(config, "paths", None)
        if paths is None or not member_id:
            return None
        root = paths.cache / "discord" / slug
        roles_path = root / f"guild_roles_{guild_id}.json"
        member_path = root / f"guild_member_{guild_id}_{member_id}.json"
        roles_cached = read_json(roles_path, {}) or {}
        member_cached = read_json(member_path, {}) or {}
        roles = roles_cached.get("roles") or []
        member = member_cached.get("member") or {}
        if not roles or time.time() - float(roles_cached.get("fetched_at") or 0) >= 300:
            try:
                roles = self._get(f"/guilds/{guild_id}/roles", config, account=account) or []
                write_json(roles_path, {"fetched_at": int(time.time()), "roles": roles})
            except Exception:
                return None
        if not member or time.time() - float(member_cached.get("fetched_at") or 0) >= 300:
            try:
                member = self._get(f"/guilds/{guild_id}/members/{member_id}", config, account=account) or {}
                write_json(member_path, {"fetched_at": int(time.time()), "member": member})
            except Exception:
                return None
        base = 0
        for role in roles:
            if str(role.get("id")) == guild_id:
                base |= int(role.get("permissions") or 0)
        role_ids = {str(value) for value in (member.get("roles") or [])}
        for role in roles:
            if str(role.get("id")) in role_ids:
                base |= int(role.get("permissions") or 0)
        return base, member_id, role_ids

    def post_comment(
        self,
        item: dict[str, Any],
        body: str,
        config: Config,
        reply_to: str = "",
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        ref = item.get("ref") or {}
        channel_id = ref.get("channel_id")
        if not channel_id:
            raise AdapterError("this message has no channel")
        # Only an explicit reply becomes a native Discord reply. Opening a
        # conversation and typing sends a normal channel message; the widget
        # sets reply_to when the comment icon or a comment's Reply is used.
        payload: dict[str, Any] = {"content": body, "allowed_mentions": {"parse": [], "replied_user": False}}
        if reply_to:
            message_id = str(reply_to).rsplit("/", 1)[-1]
            if message_id.isdigit():
                payload["message_reference"] = {
                    "message_id": message_id,
                    "channel_id": str(channel_id),
                    "fail_if_not_exists": False,
                }
        account = self._account(config, str(ref.get("account") or ""))
        if account is None:
            raise AdapterError("Discord account is not configured")
        body = _fix_twitter_links(body)
        cleaned, emoji_links = _split_emoji_links(body)
        payload["content"] = cleaned
        value = None
        sent_ids: list[str] = []
        if cleaned or images:
            value = self._send(channel_id, account, config, payload, images)
            if value and value.get("id"):
                sent_ids.append(str(value["id"]))
        for link in emoji_links:
            extra = self._send(
                channel_id,
                account,
                config,
                {"content": link, "allowed_mentions": {"parse": [], "replied_user": False}},
            )
            if extra and extra.get("id"):
                sent_ids.append(str(extra["id"]))
            if value is None:
                value = extra
        if value is None:
            raise AdapterError("comment is empty")
        return model.comment(
            f"{self.id}/{channel_id}/{value.get('id')}",
            item["id"],
            self._author(value.get("author") or {}),
            body,
            value.get("timestamp") or model.utcnow(),
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            media_list=self._media(value),
            capabilities_obj=self.capabilities(config),
            ref={
                "channel_id": channel_id,
                "message_id": value.get("id"),
                "message_ids": sent_ids or [str(value.get("id"))],
                "account": account.get("_slug") or "",
                "mine": True,
            },
        )


def _image_url(url: str) -> str:
    """Discord's CDN serves WebP by default; Qt here only decodes PNG/JPEG/SVG.
    `format=jpeg` is a CDN-side transcode. Leave GIFs alone."""
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.netloc not in ("cdn.discordapp.com", "media.discordapp.net"):
        return url
    if parts.path.lower().endswith(".gif"):
        return url
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["format"] = "jpeg"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _slug(value: str) -> str:
    keep = "".join(ch if ch.isalnum() else "-" for ch in str(value).lower())
    return "-".join(part for part in keep.split("-") if part)[:40]


def _ext(name: str) -> str:
    name = name.lower()
    index = name.rfind(".")
    return name[index:] if index >= 0 else ""


_SIGNED_EX = re.compile(r"[?&]ex=([0-9a-fA-F]+)")


def _url_needs_resign(value: Any, now: float | None = None) -> bool:
    """True when a Discord CDN URL is expired or about to expire.

    Attachment and proxy URLs carry an ``ex`` expiry; cached history keeps
    dead links after it passes, so the image loads as a broken thumbnail.
    """
    match = _SIGNED_EX.search(str(value or ""))
    if not match:
        return False
    try:
        return int(match.group(1), 16) < (now or time.time()) + 3600
    except (TypeError, ValueError):
        return False


def _message_needs_resign(message: dict[str, Any], now: float | None = None) -> bool:
    for attachment in (message or {}).get("attachments") or []:
        if isinstance(attachment, dict) and (
            _url_needs_resign(attachment.get("url"), now)
            or _url_needs_resign(attachment.get("proxy_url"), now)
        ):
            return True
    for embed in (message or {}).get("embeds") or []:
        if not isinstance(embed, dict):
            continue
        if _url_needs_resign(embed.get("url"), now):
            return True
        for key in ("thumbnail", "image", "video"):
            node = embed.get(key)
            if isinstance(node, dict) and (
                _url_needs_resign(node.get("url"), now)
                or _url_needs_resign(node.get("proxy_url"), now)
            ):
                return True
    return False


def _message_id(value: str) -> str:
    """The snowflake inside an item id (``discord/<channel>/<message>``)."""
    parts = str(value or "").split("/")
    if len(parts) >= 3 and parts[0] == "discord":
        return parts[-1]
    return str(value or "")


def _message_is_older(message: dict[str, Any], before: str, before_id: str) -> bool:
    """Use the same newest-activity clock as the feed cursor.

    Discord keeps milliseconds on live messages while cached item timestamps
    are second precision, so compare parsed times and fall back to the
    monotonic snowflake when the timestamps tie.
    """
    if not before:
        return True
    stamp = str((message or {}).get("timestamp") or "")
    if not stamp:
        return False
    try:
        when = model.parse_time(stamp)
        cutoff = model.parse_time(before)
    except Exception:
        return False
    if when < cutoff:
        return True
    if when > cutoff:
        return False
    cursor = _message_id(before_id)
    current = str(message.get("id") or "")
    if cursor and current.isdigit() and cursor.isdigit():
        return int(current) < int(cursor)
    return current < cursor


def _epoch(message: dict[str, Any]) -> float:
    stamp = str((message or {}).get("timestamp") or "")
    if not stamp:
        return 0.0
    try:
        return model.parse_time(stamp).timestamp()
    except Exception:
        return 0.0


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _emoji_error(error: Exception | None) -> str:
    if error is None:
        return ""
    text = " ".join(str(error).split())
    return text[:240]


def _can_post(channel: dict[str, Any], guild_id: str, base: int, member_id: str, role_ids: set[str]) -> bool:
    administrator = bool(base & 8)
    permissions = base
    overwrites = [value for value in (channel.get("permission_overwrites") or []) if isinstance(value, dict)]
    ordered = []
    for value in overwrites:
        target = str(value.get("id") or "")
        kind = int(value.get("type") or 0)
        if target == guild_id and kind == 0:
            ordered.append(value)
    for value in overwrites:
        target = str(value.get("id") or "")
        kind = int(value.get("type") or 0)
        if kind == 0 and target in role_ids:
            ordered.append(value)
    for value in overwrites:
        if int(value.get("type") or 0) == 1 and str(value.get("id") or "") == member_id:
            ordered.append(value)
    for value in ordered:
        permissions &= ~int(value.get("deny") or 0)
        permissions |= int(value.get("allow") or 0)
    if administrator:
        return True
    return bool(permissions & 1024) and bool(permissions & 2048)
