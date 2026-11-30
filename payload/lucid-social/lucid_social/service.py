"""The service layer: one place that knows cache, selection and the relay."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape as html_unescape
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from . import adapters, http, images, live, model, oauth
from .adapters import discord as discord_adapter
from .adapters import x_browser
from .config import Config, Paths, load
from .store import Store, read_json, write_json

# Bumped when the shape or provenance of a cached thread chain changes. An old
# chain is refetched instead of being served forever.
THREAD_CACHE_VERSION = 3


def _comment_group_ids(comment: dict[str, Any]) -> set[str]:
    """Every Discord message id a comment row represents."""
    ref = comment.get("ref") or {}
    ids = {str(value) for value in ref.get("message_ids") or [] if value}
    if ref.get("message_id"):
        ids.add(str(ref["message_id"]))
    tail = str(comment.get("id") or "").split("/")[-1]
    if tail.isdigit():
        ids.add(tail)
    return ids


def _poster_url(url: str) -> str:
    """Prefer a format the widget can decode for a video poster.

    Klipy serves the same thumbnail as GIF/JPEG by changing the extension;
    WebP thumbnails are invisible in this Qt build. Discord's external media
    proxy sometimes wraps those URLs, so unwrap that form too.
    """
    value = str(url or "")
    if not value:
        return ""
    parts = urlsplit(value)
    host = (parts.hostname or "").lower()

    def klipy_gif(parsed: Any) -> str:
        if (parsed.hostname or "").lower().endswith("klipy.com") and parsed.path.lower().endswith(".webp"):
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path[:-5] + ".gif", parsed.query, ""))
        return ""

    direct = klipy_gif(parts)
    if direct:
        return direct
    if host.endswith("discordapp.net") and parts.path.startswith("/external/"):
        match = re.match(r"^/external/[^/]+/(https?)/(.*)$", parts.path)
        if match:
            upstream = unquote(match.group(1) + "://" + match.group(2))
            proxied = klipy_gif(urlsplit(upstream))
            if proxied:
                return proxied
    return value


_PAGE_IMAGE_KEYS = ("og:image:secure_url", "og:image:url", "og:image", "twitter:image:src", "twitter:image")


def _page_image(page_url: str, text: str) -> str:
    """Extract the best Open Graph / Twitter-card image from a page."""
    image = ""
    for tag in re.finditer(r"<meta\b[^>]*>", str(text or ""), re.IGNORECASE):
        attrs: dict[str, str] = {}
        for match in re.finditer(r"""([A-Za-z_:][-A-Za-z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", tag.group(0)):
            attrs[match.group(1).lower()] = match.group(2) or match.group(3) or match.group(4) or ""
        key = str(attrs.get("property") or attrs.get("name") or "").lower()
        content = str(attrs.get("content") or "").strip()
        if key in _PAGE_IMAGE_KEYS and content:
            image = html_unescape(content)
            break
    if not image or image.startswith(("data:", "javascript:")):
        return ""
    if image.startswith("//"):
        image = "https:" + image
    return urljoin(page_url, image)


_YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "music.youtube.com", "youtube-nocookie.com")
_AUDIO_HOSTS = ("soundcloud.com", "bandcamp.com", "spotify.com", "mixcloud.com")
_VIDEO_HOSTS = ("vimeo.com", "twitch.tv", "streamable.com", "tiktok.com", "dailymotion.com", "bilibili.com")
_AUDIO_EXT = re.compile(r"\.(mp3|m4a|aac|ogg|oga|opus|flac|wav|wma)(?:[?#]|$)", re.IGNORECASE)


def _host_is(host: str, values: Iterable[str]) -> bool:
    host = (host or "").lower()
    return any(host == value or host.endswith("." + value) for value in values)


def _youtube_id(url: str) -> str:
    parts = urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    if not _host_is(host, _YOUTUBE_HOSTS):
        return ""
    if host.endswith("youtu.be"):
        return parts.path.strip("/").split("/")[0]
    pieces = [piece for piece in parts.path.split("/") if piece]
    if pieces and pieces[0] in ("shorts", "embed", "live", "v"):
        return pieces[1] if len(pieces) > 1 else ""
    query = dict(part.split("=", 1) for part in parts.query.split("&") if "=" in part)
    return str(query.get("v") or "")


def _youtube_watch(url: str) -> str:
    video = _youtube_id(url)
    return f"https://www.youtube.com/watch?v={video}" if video else ""


def _oembed_endpoint(url: str) -> str:
    parts = urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    if _host_is(host, _YOUTUBE_HOSTS):
        return "https://www.youtube.com/oembed?format=json&url="
    if _host_is(host, ("spotify.com",)):
        return "https://open.spotify.com/oembed?url="
    if _host_is(host, ("soundcloud.com",)):
        return "https://soundcloud.com/oembed?format=json&url="
    if _host_is(host, ("vimeo.com",)):
        return "https://vimeo.com/api/oembed.json?url="
    if _host_is(host, ("tiktok.com",)):
        return "https://www.tiktok.com/oembed?url="
    return ""


def _x_image_rendition(value: str, name: str) -> str:
    value = str(value or "")
    if "pbs.twimg.com/" not in value:
        return value
    # X answers WebP/AVIF happily; request a JPEG rendition. Old caches can
    # still carry format=webp from before this rewrite.
    value = value.replace("format=webp", "format=jpg").replace("format=avif", "format=jpg")
    if "name=" in value:
        return re.sub(r"([?&]name=)[^&]*", lambda match: match.group(1) + name, value)
    if "format=" in value:
        return value + "&name=" + name
    return value + "?name=" + name


def _fix_x_images(media: Any) -> None:
    """Repair cached image URLs and keep a small thumb plus the original."""
    for entry in media or []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "")
        thumb = str(entry.get("thumbnail_url") or "")
        if "pbs.twimg.com/" in url or "pbs.twimg.com/" in thumb:
            source = url or thumb
            entry["url"] = _x_image_rendition(source, "large")
            entry["thumbnail_url"] = _x_image_rendition(thumb or source, "360x360")
            continue
        for key in ("url", "thumbnail_url"):
            value = str(entry.get(key) or "")
            if value:
                entry[key] = images.resizer_format(value)


def _fix_video_posters(media: Any) -> None:
    for entry in media or []:
        if isinstance(entry, dict) and entry.get("kind") == "video":
            poster = _poster_url(str(entry.get("thumbnail_url") or ""))
            if poster:
                entry["thumbnail_url"] = poster


# A CDN often lists the same picture twice: the original plus a resized copy
# (`photo.jpg` / `photo-1200x802.jpg`) or two renditions of one X media id.
_SIZE_RENDITION = re.compile(r"-\d{2,5}x\d{2,5}(?=\.[A-Za-z0-9]{2,5}$)")
# Query keys that only pick a size or encoding of the same file. Anything else
# stays in the key so `proxy?id=1` and `proxy?id=2` remain different pictures.
_RENDITION_QUERY = {
    "w", "h", "width", "height", "quality", "q", "fit", "crop", "resize",
    "dpr", "format", "fm", "name", "auto", "compress", "size",
}


def _picture_key(url: str) -> str:
    """Identity of the picture behind an image URL, ignoring its rendition."""
    parts = urlsplit(str(url or ""))
    host = (parts.hostname or "").lower()
    path = unquote(parts.path)
    if host == "pbs.twimg.com" or host.endswith(".twimg.com"):
        match = re.search(r"/media/([A-Za-z0-9_-]+)", path)
        if match:
            return "x:" + match.group(1).lower()
    path = _SIZE_RENDITION.sub("", path).lower()
    if host in ("cdn.discordapp.com", "media.discordapp.net"):
        # Discord's query is a signed expiry/size hint; the path names the file.
        return "discord" + path
    kept = sorted(
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _RENDITION_QUERY
    )
    query = urlencode(kept)
    return host + path + (("?" + query) if query else "")


def _media_rank(entry: dict[str, Any]) -> tuple[int, int]:
    def number(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    area = number(entry.get("width")) * number(entry.get("height"))
    detail = int(bool(entry.get("title"))) + int(bool(entry.get("alt")))
    return (area, detail)


def _dedupe_picture_media(media: Any) -> list[Any]:
    """Drop the same picture when a source lists several renditions.

    Discord link embeds can arrive as the full image and a resized thumbnail,
    and an HN link can add an X card for a media URL already taken from the
    page's og:image. The card paints the first image as its background cover,
    so a second copy of that picture would show up again in the inline row.
    """
    out: list[Any] = []
    by_key: dict[str, int] = {}
    for entry in media or []:
        if not isinstance(entry, dict) or str(entry.get("kind") or "") != "image":
            out.append(entry)
            continue
        url = str(entry.get("url") or entry.get("thumbnail_url") or "")
        key = _picture_key(url) if url else ""
        if key == "":
            out.append(entry)
            continue
        index = by_key.get(key)
        if index is None:
            by_key[key] = len(out)
            out.append(entry)
            continue
        if _media_rank(entry) > _media_rank(out[index]):
            out[index] = entry
    return out


class SocialService:
    def __init__(self, config: Config | None = None):
        self.config = config or load(Paths())
        self.store = Store(self.config.paths)
        self.paths = self.config.paths
        self.notifications = True

    # ------------------------------------------------------------------ sources
    def streams(self, refresh: bool = False) -> dict[str, Any]:
        cached = self.store.streams()
        age = time.time() - float(cached.get("generated_at_unix") or 0)
        same_config = cached.get("config_fingerprint") == self.config.fingerprint
        same_version = cached.get("schema_version") == model.SCHEMA_VERSION
        if cached and same_config and same_version and not refresh and age < self.config.streams_ttl:
            return cached
        previous = {s.get("id"): s for s in cached.get("sources") or []}
        sources: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for adapter in adapters.all_adapters():
            source_config = self.config.source(adapter.id)
            if not source_config.get("enabled", True):
                continue
            try:
                configured, message = adapter.configured(self.config)
            except Exception as exc:
                configured, message = False, _safe_error(exc)
            try:
                streams = adapter.streams(self.config)
                capabilities_obj = adapter.capabilities(self.config)
                for stream in streams:
                    stream["configured"] = bool(stream.get("configured", True)) and configured
                    stream["capabilities"] = capabilities_obj
                entry = model.source(
                    adapter.id,
                    adapter.title,
                    description=adapter.description,
                    glyph=adapter.glyph,
                    configured=configured,
                    auth=adapter.auth,
                    message=message,
                    homepage=adapter.homepage,
                    docs=adapter.docs,
                    streams=streams,
                    auth_fields=adapter.auth_fields,
                    auth_accounts=adapter.auth_accounts(self.config),
                    supports_accounts=adapter.supports_accounts,
                    oauth=getattr(adapter, "oauth", {}),
                )
            except Exception as exc:
                errors.append(model.source_error(adapter.id, _safe_error(exc), fatal=True))
                prior = previous.get(adapter.id)
                if prior:
                    sources.append(prior)
                continue
            sources.append(entry)
        envelope = {
            "schema": model.STREAMS_SCHEMA,
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "generated_at_unix": int(time.time()),
            "config_fingerprint": self.config.fingerprint,
            "sources": sources,
            "errors": errors,
        }
        self.store.put_streams(envelope)
        return envelope

    # ------------------------------------------------------------------- emoji
    def emojis(self, refresh: bool = False) -> dict[str, Any]:
        """Every custom emoji the enabled sources can see.

        The cache is its own file because the launcher reads it directly; it is
        deliberately not part of the feed cache. A stale copy is returned when
        every account fails, so the picker keeps working offline.
        """
        path = self.paths.cache / "emojis.json"
        cached = read_json(path, {}) or {}
        ttl = max(60, int(self.config.setting("cache.emoji_ttl_seconds", 21600) or 21600))
        age = time.time() - float(cached.get("generated_at_unix") or 0)
        same_config = cached.get("config_fingerprint") == self.config.fingerprint
        same_version = cached.get("schema_version") == model.SCHEMA_VERSION
        if cached and same_config and same_version and not refresh and age < ttl:
            return cached

        entries: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        stats = {"accounts": 0, "guilds": 0, "emojis": 0}
        seen: set[tuple[str, str]] = set()
        for adapter in adapters.all_adapters():
            if not self.config.source_enabled(adapter.id):
                continue
            try:
                value = adapter.emojis(self.config)
            except Exception as exc:
                errors.append(model.source_error(adapter.id, _safe_error(exc)))
                continue
            for key in stats:
                stats[key] += int((value.get("stats") or {}).get(key) or 0)
            for error in value.get("errors") or []:
                if isinstance(error, dict):
                    errors.append(dict(error, source=str(error.get("source") or adapter.id)))
            for entry in value.get("emojis") or []:
                if not isinstance(entry, dict) or not entry.get("id"):
                    continue
                key = (adapter.id, str(entry["id"]))
                if key in seen:
                    continue
                seen.add(key)
                entries.append(dict(entry, source=adapter.id))

        entries.sort(key=lambda item: (str(item.get("guild") or "").lower(), str(item.get("name") or "").lower(), str(item.get("id") or "")))
        if errors and not entries and cached.get("emojis"):
            stale = dict(cached)
            stale["errors"] = errors
            stale["stale"] = True
            return stale

        envelope = {
            "schema": model.EMOJIS_SCHEMA,
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "generated_at_unix": int(time.time()),
            "config_fingerprint": self.config.fingerprint,
            "emojis": entries,
            "errors": errors,
            "stats": stats,
        }
        write_json(path, envelope, indent=None)
        return envelope

    # --------------------------------------------------------------- favourites
    def gifs(self, refresh: bool = False) -> dict[str, Any]:
        """Every favourite GIF stored by the configured Discord accounts.

        The launcher reads this cache directly, like the emoji inventory.
        Tenor and Klipy favorites store a video URL for their previews, so the
        display image is resolved from the favorite page and cached separately.
        """
        path = self.paths.cache / "gifs.json"
        cached = read_json(path, {}) or {}
        ttl = max(60, int(self.config.setting("cache.gif_ttl_seconds", 21600) or 21600))
        age = time.time() - float(cached.get("generated_at_unix") or 0)
        same_config = cached.get("config_fingerprint") == self.config.fingerprint
        same_version = cached.get("schema_version") == model.SCHEMA_VERSION
        intact = True
        for entry in cached.get("gifs") or []:
            image = str((entry or {}).get("image") or "")
            if image.startswith("file://") and not Path(unquote(urlsplit(image).path)).is_file():
                intact = False
                break
        if cached and same_config and same_version and intact and not refresh and age < ttl:
            return cached

        entries: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        stats = {"accounts": 0, "gifs": 0}
        seen: set[str] = set()
        for adapter in adapters.all_adapters():
            if not self.config.source_enabled(adapter.id):
                continue
            try:
                value = adapter.gifs(self.config)
            except Exception as exc:
                errors.append(model.source_error(adapter.id, _safe_error(exc)))
                continue
            for key in stats:
                stats[key] += int((value.get("stats") or {}).get(key) or 0)
            for error in value.get("errors") or []:
                if isinstance(error, dict):
                    errors.append(dict(error, source=str(error.get("source") or adapter.id)))
            for entry in value.get("gifs") or []:
                if not isinstance(entry, dict) or not entry.get("url"):
                    continue
                key = str(entry.get("id") or entry["url"])
                if key in seen:
                    continue
                seen.add(key)
                entries.append(dict(entry, source=adapter.id))

        entries.sort(key=lambda item: (int(item.get("order") or 0), str(item.get("provider") or "").lower(), str(item.get("title") or "").lower(), str(item.get("id") or "")))
        if errors and not entries and cached.get("gifs"):
            stale = dict(cached)
            stale["errors"] = errors
            stale["stale"] = True
            return stale

        self._resolve_gif_previews(entries)
        self._cache_gifs(entries)
        stats["gifs"] = len(entries)
        envelope = {
            "schema": model.GIFS_SCHEMA,
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "generated_at_unix": int(time.time()),
            "config_fingerprint": self.config.fingerprint,
            "gifs": entries,
            "errors": errors,
            "stats": stats,
        }
        write_json(path, envelope, indent=None)
        return envelope

    @staticmethod
    def _unwrap_gif_proxy(url: str) -> str:
        """Unwrap Discord's images-ext proxy around a third-party image."""
        parts = urlsplit(str(url or ""))
        host = (parts.hostname or "").lower()
        if not (host.endswith("discordapp.net") and parts.path.startswith("/external/")):
            return ""
        match = re.search(r"/(https?)/(.*)$", parts.path)
        if not match:
            return ""
        upstream = unquote(match.group(1) + "://" + match.group(2))
        if parts.query:
            upstream += "?" + parts.query
        return upstream

    @classmethod
    def _gif_image_candidate(cls, entry: dict[str, Any]) -> str:
        """A favorite's own URL when it is already an image Qt can paint."""
        for value in (entry.get("src"), entry.get("url")):
            url = str(value or "")
            if not url:
                continue
            candidates = [url]
            upstream = cls._unwrap_gif_proxy(url)
            if upstream:
                candidates.insert(0, upstream)
            for candidate in candidates:
                parts = urlsplit(candidate)
                host = (parts.hostname or "").lower()
                if host.endswith("discordapp.net") and parts.path.startswith("/external/"):
                    continue
                path = parts.path.lower()
                if re.search(r"\.(?:gif|png|jpe?g)(?:$)", path):
                    if host.endswith(("discordapp.com", "discordapp.net")):
                        # Discord's client asks its CDN for WebP; this Qt build
                        # has no WebP plugin, so drop that transcode.
                        query = [(key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True) if key.lower() not in ("format", "animated")]
                        candidate = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
                    return candidate
                if path.endswith(".webp"):
                    # The caller converts this to a local GIF (Qt has no WebP
                    # plugin); keep the URL itself rather than guessing a suffix.
                    return candidate
        return ""

    def _gif_preview(self, page_url: str, cache: dict[str, Any]) -> str:
        """Resolve a favorite page's Open Graph image, with a long cache."""
        url = str(page_url or "")
        if not url.startswith(("http://", "https://")):
            return ""
        now = time.time()
        hit = cache.get(url)
        if isinstance(hit, dict):
            image = str(hit.get("image") or "")
            age = now - float(hit.get("fetched_at") or 0)
            if image and age < 30 * 86400:
                return image
            if not image and age < 6 * 3600:
                return ""
        image = ""
        try:
            text = http.get_text(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
                    "Accept": "text/html,application/xhtml+xml",
                },
                timeout=6.0,
                retries=0,
            )
            image = _page_image(url, text[:1_500_000])
        except Exception:
            image = ""
        cache[url] = {"fetched_at": int(now), "image": image}
        return image

    def _resolve_gif_previews(self, entries: list[dict[str, Any]]) -> None:
        cache_path = self.paths.cache / "gif-previews.json"
        cache = read_json(cache_path, {}) or {}
        if not isinstance(cache, dict):
            cache = {}

        missing: list[str] = []
        for entry in entries:
            image = self._gif_image_candidate(entry)
            if not image:
                page = str(entry.get("url") or "")
                hit = cache.get(page)
                if isinstance(hit, dict) and str(hit.get("image") or "") and time.time() - float(hit.get("fetched_at") or 0) < 30 * 86400:
                    image = str(hit.get("image"))
                elif page and page not in missing:
                    missing.append(page)
            entry["_candidate"] = image

        # Klipy (and some other sources) store WebP previews. Qt here has no
        # WebP plugin, so transcode them once into the local image cache.
        webp = [entry for entry in entries if str(entry.get("_candidate") or "").split("?", 1)[0].lower().endswith(".webp")]
        if webp:
            def convert(entry: dict[str, Any]) -> tuple[dict[str, Any], str]:
                source = str(entry.get("_candidate") or "")
                return entry, images.decodable(self.config, source, animated=True, max_width=240)

            with ThreadPoolExecutor(max_workers=4) as pool:
                for entry, converted in pool.map(convert, webp):
                    path = urlsplit(str(converted or "")).path.lower()
                    if converted and path.endswith((".gif", ".png", ".jpg", ".jpeg")):
                        entry["_candidate"] = str(converted)
                    else:
                        entry["_candidate"] = ""
                        page = str(entry.get("url") or "")
                        if page and page not in missing:
                            missing.append(page)

        if missing:
            def resolve(page: str) -> tuple[str, str]:
                return page, self._gif_preview(page, cache)

            with ThreadPoolExecutor(max_workers=6) as pool:
                for page, image in pool.map(resolve, missing):
                    if image:
                        cache[page] = {"fetched_at": int(time.time()), "image": image}

        for entry in entries:
            image = str(entry.pop("_candidate", "") or "")
            if not image:
                page = str(entry.get("url") or "")
                hit = cache.get(page)
                image = str((hit or {}).get("image") or "") if isinstance(hit, dict) else ""
            entry["image"] = image
            entry["animated"] = urlsplit(image).path.lower().endswith(".gif")
            entry["unavailable"] = not bool(image)

        write_json(cache_path, cache, indent=None)

    @property
    def gif_cache_dir(self) -> Path:
        return self.paths.cache / "gifs"

    @staticmethod
    def _image_ext(raw: bytes) -> str:
        if raw[:6] in (b"GIF87a", b"GIF89a"):
            return "gif"
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            return "png"
        if raw[:2] == b"\xff\xd8":
            return "jpg"
        return ""

    def _cache_gif(self, entry: dict[str, Any]) -> str:
        """Copy one preview to the disk cache and return its local URL.

        The picker should not depend on a provider still serving the GIF, and
        an expired signed Discord link must be saved while it is fresh.
        """
        image = str(entry.get("image") or "")
        if not image.startswith(("http://", "https://")):
            return image
        folder = self.gif_cache_dir
        ident = str(entry.get("id") or hashlib.sha1(image.encode("utf-8")).hexdigest()[:16])
        for ext in ("gif", "png", "jpg"):
            existing = folder / f"{ident}.{ext}"
            if existing.is_file() and existing.stat().st_size > 0:
                entry["image"] = existing.as_uri()
                return entry["image"]
        try:
            raw = http.get_bytes(image, timeout=60.0, retries=0)
        except Exception:
            return image
        ext = self._image_ext(raw)
        if ext == "":
            # A WebP or another format Qt cannot paint. Reuse the conversion
            # cache so this still ends up as a local GIF.
            converted = images.decodable(self.config, image, animated=True)
            if str(converted).startswith("file://"):
                entry["image"] = str(converted)
                return entry["image"]
            return image
        target = folder / f"{ident}.{ext}"
        temp = folder / f"{target.name}.{os.getpid()}.part"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            temp.write_bytes(raw)
            os.replace(temp, target)
        except OSError:
            try:
                temp.unlink()
            except OSError:
                pass
            return image
        entry["image"] = target.as_uri()
        return entry["image"]

    def _cache_gifs(self, entries: list[dict[str, Any]]) -> None:
        remote = [entry for entry in entries if str(entry.get("image") or "").startswith(("http://", "https://"))]
        if remote:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(self._cache_gif, remote))

        folder = self.gif_cache_dir
        if not folder.is_dir():
            return
        keep: set[str] = set()
        for entry in entries:
            image = str(entry.get("image") or "")
            if image.startswith("file://"):
                keep.add(Path(unquote(urlsplit(image).path)).name)
        for path in folder.iterdir():
            if not path.is_file():
                continue
            if path.name in keep or path.name.endswith(".part"):
                continue
            try:
                path.unlink()
            except OSError:
                pass

    # -------------------------------------------------------------------- feed
    def feed(
        self,
        *,
        refresh: bool = False,
        force: bool = False,
        only_streams: Iterable[str] = (),
        include_streams: Iterable[str] = (),
        exclude_sources: Iterable[str] = (),
        exclude_streams: Iterable[str] = (),
        widget_id: str = "",
        limit: int | None = None,
        before: str = "",
        before_id: str = "",
    ) -> dict[str, Any]:
        # Keep a gateway alive per personal Discord account. It is detached and
        # the adapter reads its local cache, so this does not mean a websocket
        # per widget refresh.
        try:
            from .discord_gateway import ensure_all

            ensure_all(self.config)
        except Exception:
            pass
        sources = self.streams()
        only = {str(x) for x in only_streams if x}
        include = {str(x) for x in include_streams if x}
        no_sources = {str(x) for x in exclude_sources if x}
        no_streams = {str(x) for x in exclude_streams if x}
        selected: list[dict[str, Any]] = []
        for source in sources.get("sources") or []:
            if source.get("id") in no_sources:
                continue
            for stream in source.get("streams") or []:
                if only and stream.get("id") not in only:
                    continue
                if stream.get("id") in no_streams:
                    continue
                # Discord streams (servers, channels, DMs) are opt-in. They are
                # only fetched when the card explicitly selected them.
                if stream.get("default_selected") is False and not only and stream.get("id") not in include:
                    continue
                selected.append(stream)
        max_items = max(1, min(500, int(limit or self.config.feed_limit)))
        # Only ask each provider for its share of the merged page. A card with
        # one stream still gets the full page; ten selected streams each fetch
        # a small slice instead of ten whole pages.
        per_stream = min(max_items, max(5, math.ceil(max_items / max(1, len(selected)))))
        prefetch = max(per_stream, int(self.config.setting("feed.prefetch_per_stream", 6) or 6))
        max_prefetch = max(prefetch, int(self.config.setting("feed.max_prefetch", 40) or 40))
        before = str(before or "").strip()
        before_id = str(before_id or "").strip()
        fresh: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        failed: set[str] = set()
        now = time.time()

        def older(item: dict[str, Any]) -> bool:
            if not before:
                return True
            # Feed order follows a Discord thread's newest activity, not the
            # timestamp of its first message. The cursor must use the same
            # clock, otherwise a bumped old thread disappears from the page.
            created = self._item_latest(item)
            if created < before:
                return True
            if created > before or not before_id:
                return False
            return str(item.get("id") or "") < before_id

        # Own posts are written straight to the sent-item store, bypassing the
        # stream caches. Put them back into the page so a post sent from the
        # widget is visible (and stays visible) in the main feed.
        fresh = [item for item in self._sent_feed_items(selected) if older(item)]

        def sort_items(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
            # A Discord conversation is bumped by its newest message, so a
            # thread that just got a comment rises above newer idle roots.
            values.sort(
                key=lambda item: (self._item_latest(item), str(item.get("id") or "")),
                reverse=True,
            )
            return values

        def cached(stream: dict[str, Any]) -> dict[str, Any]:
            return self.store.item_cache(stream["id"]) or {}

        def fetch_more(stream: dict[str, Any], wanted: int) -> int:
            adapter = adapters.get(stream.get("source") or "")
            if adapter is None:
                return 0
            try:
                source = str(stream.get("source") or "")
                window = int(self.config.setting("feed.group_window_seconds", 7200) or 7200)
                if source == "discord":
                    # A cursor page must come from REST, not the rolling live
                    # window: it is what makes older messages and their fresh
                    # attachment signatures reachable while scrolling. The
                    # window is regrouped from scratch either way.
                    fetch_stream = dict(stream)
                    fetch_extra = dict(stream.get("extra") or {})
                    known_roots: list[str] = []
                    for cached_item in (self.store.item_cache(str(stream.get("id") or "")) or {}).get("items") or []:
                        ref = cached_item.get("ref") or {}
                        root_id = str(ref.get("message_id") or "")
                        if root_id and root_id not in known_roots:
                            known_roots.append(root_id)
                        if len(known_roots) >= 80:
                            break
                    fetch_extra["known_roots"] = known_roots
                    fetch_stream["extra"] = fetch_extra
                    values = [
                        model.normalize_item(v)
                        for v in adapter.fetch(
                            fetch_stream,
                            self.config,
                            wanted,
                            before=before,
                            before_id=before_id,
                        )
                    ]
                else:
                    values = [model.normalize_item(v) for v in adapter.fetch(stream, self.config, wanted)]
                for value in values:
                    if stream["id"] not in value["stream_ids"]:
                        value["stream_ids"].append(stream["id"])
                self.store.merge_item_cache(
                    stream["id"],
                    values,
                    wanted,
                    keep=max_prefetch,
                    # Discord returns grouped roots, not one item per message;
                    # a short result does not mean the channel has no history.
                    exhausted=False if source == "discord" else None,
                )
                if source == "discord":
                    self._coalesce_discord_stream(str(stream["id"]), window)
                if values:
                    self.store.index_items(values)
                return len(values)
            except Exception as exc:
                key = str(stream.get("id") or "")
                if key not in failed:
                    failed.add(key)
                    errors.append(
                        model.source_error(
                            stream.get("source") or "",
                            _safe_error(exc),
                            stream_id=key,
                        )
                    )
                return 0

        for stream in selected:
            if stream.get("configured") is False:
                continue
            source = str(stream.get("source") or "")
            if source == "discord":
                # Legacy caches can still hold a group and its own tail as
                # separate roots. Drop the covered copies before serving so a
                # scroll does not expose the old duplication.
                before_prune = (cached(stream).get("items") or [])
                pruned = discord_adapter._drop_covered_rows(before_prune)
                if len(pruned) != len(before_prune):
                    self.store.set_item_cache_items(stream["id"], pruned)
            cache = cached(stream)
            items = list(cache.get("items") or [])
            age = now - float(cache.get("fetched_at") or 0)
            extra = stream.get("extra") or {}
            # A live stream reads only the local gateway cache, so refreshing it
            # costs nothing and lets a gateway event reach the widget at once.
            live_ttl = 0
            if extra.get("live") and live.is_live(self.config.paths, str(extra.get("account") or "default")):
                ttl = live_ttl
            else:
                ttl = self.config.ttl
            cached_limit = int(cache.get("limit") or 0)
            exhausted = cache.get("exhausted") is True
            needs = cache == {} or force or (refresh and age > ttl)
            # Initial/stale fetches fill a deeper history than the visible page.
            # Live refreshes fetch only the page, and merge_item_cache keeps the
            # older items that make scrolling back possible.
            target = prefetch if (cache == {} or force or (refresh and age > ttl and ttl > 0)) else per_stream
            if before:
                older_items = [item for item in items if older(item)]
                older_count = len(older_items)
                stale = source == "discord" and any(
                    discord_adapter._url_needs_resign(
                        str(media.get("thumbnail_url") or media.get("url") or "")
                    )
                    for item in older_items
                    for media in (item.get("media") or [])
                )
                if (older_count < max_items and not exhausted) or stale:
                    deeper = min(max_prefetch, max(prefetch, cached_limit + per_stream * 2))
                    if deeper > cached_limit:
                        target = deeper
                    if stale:
                        # The cache may already be at its depth cap. A cursor
                        # fetch through REST still re-signs the older page.
                        target = max(target, prefetch, per_stream)
                    needs = True
            if needs and target > 0:
                fetch_more(stream, target)
            cache = cached(stream)
            for item in cache.get("items") or []:
                if older(item):
                    fresh.append(item)

        # Engaged items go last so their locally bumped extra.latest/comment
        # count wins over a stream cache copy that may be older.
        fresh.extend(item for item in self._engaged_feed_items(selected) if older(item))

        # Reaction chips can show reactor avatars too. Fill a small budget of
        # missing people for the first Discord cards and persist them in the
        # item cache; later feed reads are free.
        try:
            discord_source = adapters.get("discord")
            budget = 24
            if discord_source is not None:
                for item in fresh:
                    if budget <= 0:
                        break
                    if str(item.get("source") or "") != "discord":
                        continue
                    ref = item.get("ref") or {}
                    channel = str(ref.get("channel_id") or "")
                    account = discord_source._account(self.config, str(ref.get("account") or ""))
                    if not channel or account is None:
                        continue
                    targets = [item] + [p for p in (item.get("comments_preview") or []) if isinstance(p, dict)]
                    has_reaction = any(int(r.get("count") or 0) > 0 for t in targets for r in (t.get("reactions") or []))
                    if not has_reaction:
                        has_reaction = any(
                            int(r.get("count") or 0) > 0
                            for t in targets
                            for group in ((t.get("ref") or {}).get("segment_reactions") or [])
                            for r in (group or [])
                        )
                    if not has_reaction:
                        continue
                    before = str(item)
                    discord_source._enrich_reaction_users(targets, channel, self.config, account, budget=min(6, budget))
                    if str(item) != before:
                        try:
                            self.store.patch_item(str(item.get("id") or ""), {"ref": item.get("ref") or {}, "comments_preview": item.get("comments_preview") or []})
                        except Exception:
                            pass
                    budget -= 6
        except Exception:
            pass

        # A feed card should show a couple of comments from other people even
        # when the item did not arrive with a preview. Use the thread cache
        # first, then fetch a tiny thread for at most two cards per refresh.
        try:
            candidates: list[dict[str, Any]] = []
            for item in fresh:
                source_id = str(item.get("source") or "")
                if source_id not in ("twitter", "bluesky", "youtube"):
                    continue
                if item.get("comments_preview"):
                    continue
                extra = item.get("extra") or {}
                try:
                    if time.time() - float(extra.get("preview_at") or 0) < 300:
                        continue
                except (TypeError, ValueError):
                    pass
                candidates.append(item)
                if len(candidates) >= 2:
                    break

            def attach_preview(item: dict[str, Any]) -> None:
                source_id = str(item.get("source") or "")
                adapter_obj = adapters.get(source_id)
                if adapter_obj is None:
                    return
                comments: list[dict[str, Any]] = []
                cached_thread = self.store.thread_cache(str(item.get("id") or ""))
                if cached_thread and cached_thread.get("comments"):
                    comments = list(cached_thread.get("comments") or [])
                else:
                    try:
                        comments = adapter_obj.thread(item, self.config, 4)
                    except Exception:
                        comments = []
                author = item.get("author") or {}
                author_id = str(author.get("id") or author.get("handle") or "").lower()
                others = [
                    comment for comment in comments
                    if str(((comment.get("author") or {}).get("id") or (comment.get("author") or {}).get("handle") or "")).lower() != author_id
                ]
                preview = (others or comments)[-2:]
                preview = [self._decorate_comment(comment) for comment in preview]
                extra = dict(item.get("extra") or {})
                extra["preview_at"] = int(time.time())
                item["extra"] = extra
                if preview:
                    item["comments_preview"] = preview
                    stats_obj = dict(item.get("stats") or {})
                    stats_obj["comments"] = max(int(stats_obj.get("comments") or 0), len(preview))
                    item["stats"] = stats_obj
                    item["comment_count"] = max(int(item.get("comment_count") or 0), len(preview))
                try:
                    self.store.patch_item(
                        str(item.get("id") or ""),
                        {
                            "comments_preview": item.get("comments_preview") or [],
                            "comment_count": item.get("comment_count") or 0,
                            "stats": item.get("stats") or {},
                            "extra": extra,
                        },
                    )
                except Exception:
                    pass

            if candidates:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(attach_preview, candidates))
        except Exception:
            pass

        merged = sort_items(model.merge_items(fresh))
        # A short cursor page means the caches were not deep enough. Grow every
        # source that can still yield more and retry a couple of times.
        rounds = 0
        while before and len(merged) < max_items and rounds < 2:
            grew = False
            for stream in selected:
                if stream.get("configured") is False:
                    continue
                cache = cached(stream)
                if cache.get("exhausted") is True:
                    continue
                cached_limit = int(cache.get("limit") or 0)
                if cached_limit >= max_prefetch:
                    continue
                target = min(max_prefetch, max(prefetch, cached_limit + per_stream * 2))
                if target <= cached_limit:
                    continue
                before_len = len(cache.get("items") or [])
                got = fetch_more(stream, target)
                after_len = len(cached(stream).get("items") or [])
                if after_len > before_len or got >= target:
                    grew = True
            if not grew:
                break
            fresh = [item for item in self._sent_feed_items(selected) if older(item)]
            for stream in selected:
                if stream.get("configured") is False:
                    continue
                for item in cached(stream).get("items") or []:
                    if older(item):
                        fresh.append(item)
            fresh.extend(item for item in self._engaged_feed_items(selected) if older(item))
            merged = sort_items(model.merge_items(fresh))
            rounds += 1

        merged = [self._decorate(item) for item in merged]
        merged = self._drop_covered_discord_roots(merged)
        merged = self._drop_promoted_comments(merged)[:max_items]
        twitter_budget = {"left": 4}
        poster_budget = {"left": 3}
        for item in merged:
            self._enrich_twitter(item, twitter_budget)
            self._enrich_video_posters(item, poster_budget)
            for preview in item.get("comments_preview") or []:
                if isinstance(preview, dict):
                    self._rewrite_twitter_text(preview)
                    self._enrich_video_posters(preview, poster_budget)
        # The final page has the merged stream ids (sent roots and coalesced
        # posts included), so index that copy for channel-scoped search.
        self.store.index_items(merged)
        self.store.put_recent(merged)
        # Only a real widget asks for notifications; ad-hoc CLI reads do not.
        if widget_id and not before:
            self._notify_new(selected)
        return model.feed(
            merged,
            [s for s in selected if s.get("configured") is not False],
            errors,
            widget_id=widget_id,
            stats_obj={
                "items": len(merged),
                "streams": len(selected),
                "cached": sum(1 for s in selected if self.store.item_cache(s["id"])),
            },
        )

    @staticmethod
    def _comment_message_ids(value: dict[str, Any]) -> list[str]:
        ref = value.get("ref") or {}
        ids = [str(item) for item in (ref.get("message_ids") or []) if item]
        if not ids:
            message_id = ref.get("message_id")
            if not message_id:
                comment_id = str(value.get("id") or "")
                message_id = comment_id.rsplit("/", 1)[-1] if "/" in comment_id else ""
            if message_id:
                ids = [str(message_id)]
        return ids

    @staticmethod
    def _comment_segments(value: dict[str, Any]) -> list[str]:
        segments = value.get("body_segments")
        if isinstance(segments, list) and segments:
            # An empty segment is a real slot: a media-only message sits
            # between two text blocks, and dropping its slot would misalign
            # the id/time/media arrays used to expand the group.
            return [str(item or "") for item in segments]
        body = str(value.get("body") or "")
        return [body] if body.strip() != "" else []

    def _group_discord_comments(self, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Pre-group legacy cached comments before a thread is returned.

        New thread payloads are already grouped by the adapter, but older
        caches contain one row per message. Grouping here means the first
        render is grouped instead of regrouping after a refresh.
        """
        if len(values) < 2:
            return list(values)
        window = int(self.config.setting("feed.group_window_seconds", 7200) or 7200)
        ordered = sorted(
            values,
            key=lambda value: (
                model.sort_key(value.get("created_at")),
                discord_adapter._first_message_id(value),
            ),
        )
        out: list[dict[str, Any]] = []
        for raw in ordered:
            value = dict(raw)
            if not out:
                out.append(value)
                continue
            last = out[-1]
            # A new ungrouped comment may join an already grouped row; two
            # existing groups are never merged here.
            if value.get("grouped") is True:
                out.append(value)
                continue
            if last.get("pending") is True or value.get("pending") is True:
                out.append(value)
                continue
            last_ref = last.get("ref") or {}
            if str(last.get("parent_id") or "") != str(value.get("parent_id") or ""):
                out.append(value)
                continue
            last_author = last.get("author") or {}
            value_author = value.get("author") or {}
            last_key = str(last_author.get("id") or last_author.get("handle") or last_author.get("display_name") or "")
            value_key = str(value_author.get("id") or value_author.get("handle") or value_author.get("display_name") or "")
            if last_key == "" or last_key != value_key:
                out.append(value)
                continue
            started = model.sort_key(last.get("created_at"))
            when = model.sort_key(value.get("created_at"))
            if started <= 0 or when <= 0 or when - started > window:
                out.append(value)
                continue

            last_segments = self._comment_segments(last)
            value_segments = self._comment_segments(value)
            if len(last_segments) + len(value_segments) > 0:
                last["body_segments"] = last_segments + value_segments
                last_ref = last.get("ref") if isinstance(last.get("ref"), dict) else {}
                value_ref = value.get("ref") if isinstance(value.get("ref"), dict) else {}
                for key, empty in (
                    ("segment_media", []),
                    ("segment_reactions", []),
                    ("segment_ids", ""),
                    ("segment_times", ""),
                ):
                    left_values = last_ref.get(key)
                    right_values = value_ref.get(key)
                    if not isinstance(left_values, list) and not isinstance(right_values, list):
                        continue
                    left = list(left_values) if isinstance(left_values, list) else [empty for _ in last_segments]
                    left = left[:len(last_segments)]
                    while len(left) < len(last_segments):
                        left.append(empty)
                    right = list(right_values) if isinstance(right_values, list) else [empty for _ in value_segments]
                    right = right[:len(value_segments)]
                    while len(right) < len(value_segments):
                        right.append(empty)
                    last_ref[key] = left + right
                last["ref"] = last_ref
            last_body = str(last.get("body") or "")
            value_body = str(value.get("body") or "")
            if value_body:
                last["body"] = (last_body + ("\n" if last_body else "") + value_body)
            last["media"] = list(last.get("media") or []) + list(value.get("media") or [])
            ref = dict(last_ref)
            ids = []
            for message_id in self._comment_message_ids(last) + self._comment_message_ids(value):
                if message_id and message_id not in ids:
                    ids.append(message_id)
            if ids:
                ref["message_ids"] = ids
                ref["message_id"] = ref.get("message_id") or ids[0]
            last["ref"] = ref
            merged_reactions = {}
            for reaction in list(last.get("reactions") or []) + list(value.get("reactions") or []):
                key = str(reaction.get("id") or reaction.get("emoji") or reaction.get("name") or "")
                if key == "":
                    continue
                current = merged_reactions.get(key)
                if current is None:
                    merged_reactions[key] = dict(reaction)
                else:
                    current["count"] = int(current.get("count") or 0) + int(reaction.get("count") or 0)
                    current["me"] = bool(current.get("me") or reaction.get("me"))
            if merged_reactions:
                last["reactions"] = list(merged_reactions.values())
            last["grouped"] = True
        return out

    def _vx_cache_path(self, status_id: str) -> Path:
        return self.paths.cache / "embeds" / f"vx-{status_id}.json"

    def _vx_data(self, status_id: str, budget: dict[str, int]) -> dict[str, Any] | None:
        path = self._vx_cache_path(status_id)
        cached = read_json(path)
        now = time.time()
        if isinstance(cached, dict):
            age = now - float(cached.get("fetched_at") or 0)
            if cached.get("ok") is True and age < 6 * 3600:
                data = cached.get("data")
                return data if isinstance(data, dict) else None
            if cached.get("ok") is not True and age < 900:
                return None
        if budget.get("left", 0) <= 0:
            return None
        budget["left"] = int(budget.get("left") or 0) - 1
        data: dict[str, Any] | None = None
        try:
            value = http.get_json(
                f"https://api.vxtwitter.com/Twitter/status/{status_id}",
                timeout=4.0,
                retries=0,
            )
            if isinstance(value, dict):
                data = value
        except Exception:
            data = None
        write_json(
            path,
            {"fetched_at": int(now), "ok": data is not None, "data": data},
            indent=None,
        )
        return data

    @staticmethod
    def _twitter_media(data: dict[str, Any], page_url: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for entry in data.get("media_extended") or []:
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("type") or "image").lower()
            if kind in ("video", "gif", "animated_gif"):
                kind = "video"
                mime = "video/mp4"
            elif kind in ("image", "photo"):
                kind = "image"
                mime = ""
            else:
                continue
            url = str(entry.get("url") or entry.get("thumbnail_url") or "")
            if url == "":
                continue
            thumb = str(entry.get("thumbnail_url") or (url if kind == "image" else ""))
            size = entry.get("size") or {}
            out.append(
                model.media(
                    kind,
                    url,
                    thumbnail_url=thumb,
                    width=size.get("width"),
                    height=size.get("height"),
                    mime=mime,
                    alt=str(entry.get("altText") or ""),
                    title=str(data.get("user_name") or "X"),
                    external_url=page_url,
                )
            )
        if not out:
            for url in data.get("mediaURLs") or []:
                if url:
                    out.append(
                        model.media(
                            "image",
                            str(url),
                            thumbnail_url=str(url),
                            title=str(data.get("user_name") or "X"),
                            external_url=page_url,
                        )
                    )
        return out

    def _rewrite_twitter_text(self, value: dict[str, Any]) -> list[tuple[str, str]]:
        links: list[tuple[str, str]] = []
        for key in ("title", "body", "url"):
            text = str(value.get(key) or "")
            if text:
                links.extend(model.twitter_status_links(text))
                value[key] = model.vx_links(text)
        segments = value.get("body_segments")
        if isinstance(segments, list):
            value["body_segments"] = [model.vx_links(segment) for segment in segments]
            for segment in segments:
                links.extend(model.twitter_status_links(segment))
        for container in ("extra", "ref"):
            block = value.get(container)
            if isinstance(block, dict):
                text = str(block.get("external_url") or "")
                if text:
                    links.extend(model.twitter_status_links(text))
                    block["external_url"] = model.vx_links(text)
        for entry in value.get("media") or []:
            if not isinstance(entry, dict):
                continue
            for key in ("url", "external_url"):
                text = str(entry.get(key) or "")
                if text:
                    links.extend(model.twitter_status_links(text))
                    entry[key] = model.vx_links(text)
        unique: dict[str, tuple[str, str]] = {}
        for page_url, status_id in links:
            unique.setdefault(status_id, (page_url, status_id))
        return list(unique.values())

    def _enrich_twitter(self, value: dict[str, Any], budget: dict[str, int]) -> None:
        extra = value.get("extra") or {}
        ref = value.get("ref") or {}
        if extra.get("browser") is True or ref.get("browser") is True:
            return
        links = self._rewrite_twitter_text(value)
        if not links:
            return
        media = list(value.get("media") or [])

        def media_key(url: str) -> str:
            return str(url or "").split("?", 1)[0]

        known: set[str] = set()
        for entry in media:
            if not isinstance(entry, dict):
                continue
            for key in ("url", "external_url"):
                if entry.get(key):
                    known.add(media_key(str(entry[key])))
        for page_url, status_id in links:
            data = self._vx_data(status_id, budget)
            if not data:
                continue
            for candidate in self._twitter_media(data, page_url):
                url = media_key(str(candidate.get("url") or ""))
                if url == "" or url in known:
                    continue
                known.add(url)
                media.append(candidate)
        value["media"] = _dedupe_picture_media(media)

    @staticmethod
    def _drop_covered_discord_roots(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A coalesced Discord group already paints its later messages.

        Posting a message right after one of your own makes the adapter fold
        it into the previous root as another body segment. The locally stored
        copy of that message must not stay in the feed as a second card.
        """
        holders: dict[str, set[str]] = {}
        groups: dict[str, set[str]] = {}
        for item in items:
            if item.get("source") != "discord":
                continue
            item_id = str(item.get("id") or "")
            if not item_id:
                continue
            ids = discord_adapter._message_id_set(item)
            for comment in item.get("comments_preview") or []:
                if isinstance(comment, dict):
                    ids |= _comment_group_ids(comment)
            if not ids:
                continue
            groups[item_id] = ids
            for message_id in ids:
                holders.setdefault(message_id, set()).add(item_id)
        if not groups:
            return items
        kept: list[dict[str, Any]] = []
        for item in items:
            ids = groups.get(str(item.get("id") or ""))
            if ids and all(
                any(owner != item.get("id") for owner in holders.get(message_id, ()))
                for message_id in ids
            ):
                continue
            kept.append(item)
        return kept

    @staticmethod
    def _drop_promoted_comments(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A comment must not also be served as its own root post.

        Regrouping can move a previously cached standalone reply under its
        parent; the old root copy stays in the item cache until it ages out.
        """
        nested: set[str] = set()
        for item in items:
            for comment in item.get("comments_preview") or []:
                if isinstance(comment, dict) and comment.get("id"):
                    nested.add(str(comment["id"]))
        if not nested:
            return items
        return [
            item for item in items
            if str(item.get("id") or "") not in nested
            or (item.get("extra") or {}).get("own") is True
        ]

    def _item_latest(self, item: dict[str, Any]) -> str:
        return str(
            ((item.get("extra") or {}).get("latest") or {}).get("created_at")
            or item.get("created_at")
            or ""
        )

    def _discord_fetch_context(
        self,
        stream_id: str,
        window: int,
    ) -> tuple[dict[str, dict[str, Any]], set[str]]:
        """Newest root per channel, plus channels that need a full regroup.

        A channel with several roots whose newest activity is recent is a
        legacy sliding-window cache: the same conversation was re-rooted on
        every refresh. Those channels are regrouped from the whole live window
        once; the rest continue incrementally.
        """
        cache = self.store.item_cache(stream_id) or {}
        by_channel: dict[str, list[dict[str, Any]]] = {}
        for item in cache.get("items") or []:
            if not isinstance(item, dict) or item.get("source") != "discord":
                continue
            ref = item.get("ref") or {}
            channel = str(ref.get("channel_id") or "")
            if channel:
                by_channel.setdefault(channel, []).append(item)
        previous: dict[str, dict[str, Any]] = {}
        rebuild: set[str] = set()
        now = time.time()
        for channel, values in by_channel.items():
            values.sort(key=lambda value: str(value.get("created_at") or ""))
            latest_item = max(values, key=self._item_latest)
            previous[channel] = latest_item
            latest_text = self._item_latest(latest_item)
            age = now - model.parse_time(latest_text).timestamp() if latest_text else window + 1
            # Only a cache with overlapping slices needs a full regroup. Roots
            # for genuinely separate blocks do not overlap and stay untouched.
            covered = ""
            overlaps = False
            for item in values:
                start = str(item.get("created_at") or "")
                if covered and start and start <= covered:
                    overlaps = True
                    break
                end = self._item_latest(item)
                if end > covered:
                    covered = end
            if overlaps and age <= window:
                rebuild.add(channel)
        for channel in rebuild:
            previous.pop(channel, None)
        return previous, rebuild

    def _coalesce_discord_stream(self, stream_id: str, window: int) -> bool:
        """Merge overlapping sliding-window roots into one canonical post."""
        cache = self.store.item_cache(stream_id) or {}
        items = list(cache.get("items") or [])
        if len(items) < 2:
            return False
        by_channel: dict[str, list[dict[str, Any]]] = {}
        other: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ref = item.get("ref") or {}
            channel = str(ref.get("channel_id") or "") if item.get("source") == "discord" else ""
            if channel:
                by_channel.setdefault(channel, []).append(item)
            else:
                other.append(item)

        out = list(other)
        changed = False

        def coalesce(chain: list[dict[str, Any]]) -> dict[str, Any]:
            anchor = chain[0]
            best = max(
                chain,
                key=lambda value: len((value.get("ref") or {}).get("message_ids") or [])
                + int(value.get("comment_count") or 0),
            )
            latest_item = max(chain, key=self._item_latest)
            value = dict(anchor)
            # Preserve every message represented by the chain. Dropping an
            # id here made a message that only appeared in the older slice
            # unreachable once the root row was coalesced away.
            ids: list[str] = []
            for candidate in chain:
                for mid in (candidate.get("ref") or {}).get("message_ids") or []:
                    mid = str(mid or "")
                    if mid and mid not in ids:
                        ids.append(mid)
            if ids:
                value["ref"] = dict(value.get("ref") or {}, message_ids=ids)
            # Comment counts in the cache are individual messages, not author
            # groups. The fullest slice is the best estimate for the coalesced
            # conversation.
            count = max(0, int(best.get("comment_count") or 0))
            stats = dict(value.get("stats") or {})
            stats["comments"] = count
            value["stats"] = stats
            value["comment_count"] = count
            preview_limit = int(self.config.setting("feed.comment_preview", 3) or 3)
            # The active slice carries the newest previews. Fall back to the
            # anchor/best slice only for older caches that have none.
            preview = list(latest_item.get("comments_preview") or [])
            if not preview:
                preview = list(value.get("comments_preview") or [])
            if not preview:
                preview = list(best.get("comments_preview") or [])
            value["comments_preview"] = preview[-preview_limit:]
            best_media = list(best.get("media") or [])
            if best_media:
                value["media"] = best_media
            extra = dict(value.get("extra") or {})
            latest = (latest_item.get("extra") or {}).get("latest")
            if latest:
                extra["latest"] = latest
            extra["coalesced"] = True
            if (best.get("extra") or {}).get("comment_count_mode") == "messages":
                extra["comment_count_mode"] = "messages"
            if (best.get("extra") or {}).get("feed_build") == 3:
                extra["feed_build"] = 3
            value["extra"] = extra
            return value

        for values in by_channel.values():
            values.sort(key=lambda value: str(value.get("created_at") or ""))
            chains: list[list[dict[str, Any]]] = []
            for item in values:
                own = discord_adapter._message_id_set(item)
                chain = None
                # Two groups are the same conversation only when they share a
                # message. Time overlap alone is not enough: two separate
                # conversations can run at the same time, and merging them
                # would drop every message unique to one of them.
                for candidate in reversed(chains):
                    covered: set[str] = set()
                    for value in candidate:
                        covered |= discord_adapter._message_id_set(value)
                    if own and covered and own & covered:
                        chain = candidate
                        break
                if chain is None:
                    chains.append([item])
                else:
                    chain.append(item)
            for chain in chains:
                if len(chain) == 1:
                    out.append(chain[0])
                else:
                    changed = True
                    out.append(coalesce(chain))

        if not changed:
            return False
        keep = int(self.config.setting("feed.max_prefetch", 40) or 40)
        out.sort(key=self._item_latest, reverse=True)
        self.store.set_item_cache_items(stream_id, out[: max(1, keep)])
        return True

    def search(
        self,
        query: str,
        *,
        limit: int | None = None,
        before: str = "",
        before_id: str = "",
        mode: str = "",
        include_streams: Iterable[str] = (),
        exclude_sources: Iterable[str] = (),
        exclude_streams: Iterable[str] = (),
        profile_filter: str = "",
    ) -> dict[str, Any]:
        """Search channels first, then the seven-day local post index.

        A cursor page keeps walking the matched channel or user through the
        source itself, so scrolling a result list behaves like scrolling the
        feed. ``mode`` is echoed back by the widget so a list cannot switch
        between a channel's history and a keyword result set halfway down.
        """
        text = str(query or "").strip()
        max_items = max(1, min(500, int(limit or 200)))
        before = str(before or "").strip()
        before_id = str(before_id or "").strip()
        if not text:
            return {
                "schema": "lucid.social/search",
                "schema_version": model.SCHEMA_VERSION,
                "generated_at": model.iso(),
                "query": "",
                "channels": [],
                "items": [],
                "errors": [],
                "mode": "",
                "has_more": False,
                "next_before": "",
                "next_before_id": "",
            }
        sources = self.streams()
        include = {str(value) for value in include_streams or ()}
        no_sources = {str(value) for value in exclude_sources or ()}
        no_streams = {str(value) for value in exclude_streams or ()}
        selected: list[dict[str, Any]] = []
        every: list[dict[str, Any]] = []
        for source in sources.get("sources") or []:
            if source.get("id") in no_sources:
                continue
            for stream in source.get("streams") or []:
                stream_id = str(stream.get("id") or "")
                if not stream_id or stream_id in no_streams:
                    continue
                every.append(stream)
                if stream.get("default_selected") is False and stream_id not in include:
                    continue
                selected.append(stream)

        words = [word for word in text.lower().split() if word]

        def matches_stream(stream: dict[str, Any]) -> bool:
            hay = " ".join(
                str(value or "")
                for value in (
                    stream.get("title"),
                    stream.get("subtitle"),
                    stream.get("source_title"),
                    stream.get("id"),
                )
            ).lower()
            return all(word in hay for word in words)

        def older_value(item: dict[str, Any]) -> bool:
            if not before:
                return True
            created = self._item_latest(item)
            if created < before:
                return True
            if created > before or not before_id:
                return False
            return str(item.get("id") or "") < before_id

        # A Twitter handle is a user stream even when it is not one of the
        # saved streams. Fetch it live for the search instead of only looking
        # in the local seven-day index.
        live_items: list[dict[str, Any]] = []
        live_stream: dict[str, Any] | None = None
        twitter_user = re.match(r"^(?:from:)?@([A-Za-z0-9_]{1,15})$", text, re.IGNORECASE)
        hn_user = None if twitter_user else re.match(r"^u/([A-Za-z0-9_-]{1,40})$", text, re.IGNORECASE)
        bsky_user = None if twitter_user or hn_user else re.match(
            r"^(?:bsky|bluesky)/(?:@)?([A-Za-z0-9._-]{1,80})$", text, re.IGNORECASE
        )
        yt_user = None if twitter_user or hn_user or bsky_user else re.match(
            r"^(?:yt|youtube)/([A-Za-z0-9_-]{2,64})$", text, re.IGNORECASE
        )
        discord_user = None if twitter_user or hn_user or bsky_user or yt_user else re.match(
            r"^(dchannel|dguild)/([^/]+)/(\d+)/(\d+)$", text, re.IGNORECASE
        )
        discord_server = None if twitter_user or hn_user or bsky_user or yt_user or discord_user else re.match(
            r"^dserver/([^/]+)/(\d+)$", text, re.IGNORECASE
        )

        server_stream: dict[str, Any] | None = None
        if discord_server is not None:
            server_account = str(discord_server.group(1))
            server_guild = str(discord_server.group(2))
            for stream in every:
                extra = stream.get("extra") or {}
                if (str(stream.get("source") or "") == "discord"
                        and str(extra.get("guild_id") or "") == server_guild
                        and str(extra.get("account") or "") == server_account):
                    server_stream = stream
                    break
            if server_stream is None:
                server_stream = {
                    "id": (
                        f"discord/{server_account}/server_{server_guild}"
                        if server_account != "default"
                        else f"discord/server_{server_guild}"
                    ),
                    "source": "discord",
                    "title": server_guild,
                    "subtitle": "Discord server",
                    "kind": "server",
                    "configured": True,
                    "default_selected": False,
                    "extra": {
                        "account": server_account,
                        "guild_id": server_guild,
                        "live": True,
                    },
                }
                every.append(server_stream)

        profile_filter = str(profile_filter or "").strip().lower()
        if twitter_user:
            adapter = adapters.get("twitter")
            if adapter is not None:
                try:
                    configured, _ = adapter.configured(self.config)
                except Exception:
                    configured = False
                if configured:
                    handle = twitter_user.group(1)
                    live_stream = {
                        "id": f"twitter/user_{handle}",
                        "source": "twitter",
                        "title": f"@{handle}",
                        "subtitle": "X user",
                        "kind": "user",
                        "configured": True,
                        "default_selected": True,
                        "extra": {"filter": profile_filter},
                    }
                    wanted = max(max_items + 1, 40)
                    try:
                        fetched = adapter.fetch(
                            live_stream,
                            self.config,
                            wanted,
                            before=before,
                            before_id=before_id,
                        )
                    except TypeError:
                        fetched = adapter.fetch(live_stream, self.config, wanted)
                    except Exception:
                        fetched = []
                    live_items = [model.normalize_item(item) for item in fetched]
                    live_items = [item for item in live_items if older_value(item)][: max_items + 1]
                    if live_items:
                        try:
                            self.store.index_items(live_items)
                        except Exception:
                            pass

        def title_key(value: Any) -> str:
            return str(value or "").strip().lstrip("#").strip().lower()

        if hn_user:
            adapter = adapters.get("hackernews")
            if adapter is not None:
                try:
                    configured, _ = adapter.configured(self.config)
                except Exception:
                    configured = False
                if configured:
                    user = hn_user.group(1)
                    live_stream = {
                        "id": f"hackernews/user_{user}",
                        "source": "hackernews",
                        "title": f"u/{user}",
                        "subtitle": "Submitted by this account",
                        "kind": "user",
                        "configured": True,
                        "default_selected": True,
                        "extra": {"filter": profile_filter},
                    }
                    wanted = max(max_items + 1, 40)
                    try:
                        fetched = adapter.fetch(
                            live_stream,
                            self.config,
                            wanted,
                            before=before,
                            before_id=before_id,
                        )
                    except TypeError:
                        fetched = adapter.fetch(live_stream, self.config, wanted)
                    except Exception:
                        fetched = []
                    live_items = [model.normalize_item(item) for item in fetched]
                    live_items = [item for item in live_items if older_value(item)][: max_items + 1]
                    if live_items:
                        try:
                            self.store.index_items(live_items)
                        except Exception:
                            pass

        if bsky_user:
            adapter = adapters.get("bluesky")
            if adapter is not None:
                try:
                    configured, _ = adapter.configured(self.config)
                except Exception:
                    configured = False
                if configured:
                    handle = bsky_user.group(1).lstrip("@")
                    live_stream = {
                        "id": f"bluesky/user_{handle}",
                        "source": "bluesky",
                        "title": f"@{handle}",
                        "subtitle": "Bluesky author feed",
                        "kind": "user",
                        "configured": True,
                        "default_selected": True,
                        "extra": {"filter": profile_filter},
                    }
                    wanted = max(max_items + 1, 40)
                    try:
                        fetched = adapter.fetch(
                            live_stream,
                            self.config,
                            wanted,
                            before=before,
                            before_id=before_id,
                        )
                    except TypeError:
                        fetched = adapter.fetch(live_stream, self.config, wanted)
                    except Exception:
                        fetched = []
                    live_items = [model.normalize_item(item) for item in fetched]
                    live_items = [item for item in live_items if older_value(item)][: max_items + 1]
                    if live_items:
                        try:
                            self.store.index_items(live_items)
                        except Exception:
                            pass

        if yt_user:
            adapter = adapters.get("youtube")
            if adapter is not None:
                # Channel RSS is public; a profile should work even when the
                # source has no saved channels or API key.
                configured = True
                if configured:
                    channel = yt_user.group(1)
                    live_stream = {
                        "id": f"youtube/channel_{channel}",
                        "source": "youtube",
                        "title": channel,
                        "subtitle": "YouTube channel",
                        "kind": "channel",
                        "configured": True,
                        "default_selected": True,
                        "extra": {"channel_id": channel},
                    }
                    wanted = max(max_items + 1, 40)
                    try:
                        fetched = adapter.fetch(
                            live_stream,
                            self.config,
                            wanted,
                            before=before,
                            before_id=before_id,
                        )
                    except TypeError:
                        fetched = adapter.fetch(live_stream, self.config, wanted)
                    except Exception:
                        fetched = []
                    live_items = [model.normalize_item(item) for item in fetched]
                    live_items = [item for item in live_items if older_value(item)][: max_items + 1]
                    if live_items:
                        try:
                            self.store.index_items(live_items)
                        except Exception:
                            pass

        if discord_user:
            adapter = adapters.get("discord")
            if adapter is not None:
                kind, account_slug, user_id, scope_id = (
                    discord_user.group(1).lower(),
                    discord_user.group(2),
                    discord_user.group(3),
                    discord_user.group(4),
                )
                live_stream = {
                    "id": f"discord/{account_slug}/profile_{user_id}",
                    "source": "discord",
                    "title": f"<@{user_id}>",
                    "subtitle": "Messages by this account",
                    "kind": "user",
                    "configured": True,
                    "default_selected": True,
                    "extra": {"account": account_slug},
                }
                wanted = max(max_items + 1, 40)
                try:
                    fetched = adapter.profile_messages(
                        user_id,
                        self.config,
                        account=account_slug,
                        guild_id=scope_id if kind == "dguild" else "",
                        channel_id=scope_id if kind == "dchannel" else "",
                        limit=wanted,
                        before_id=before_id,
                    )
                except Exception:
                    fetched = []
                live_items = [model.normalize_item(item) for item in fetched]
                live_items = [item for item in live_items if older_value(item)][: max_items + 1]
                if live_items:
                    try:
                        self.store.index_items(live_items)
                    except Exception:
                        pass

        if live_stream is not None and live_items:
            # A live search item can be a cached feed root; borrow its comment
            # preview so profile/search cards look like the main feed.
            for item in live_items:
                if item.get("comments_preview"):
                    continue
                cached_item = self.store.find_item(str(item.get("id") or ""))
                preview = (cached_item or {}).get("comments_preview") if isinstance(cached_item, dict) else None
                if preview:
                    item["comments_preview"] = preview[-3:]
                    if not item.get("comment_count"):
                        item["comment_count"] = len(preview)
                    stats_obj = dict(item.get("stats") or {})
                    if not stats_obj.get("comments"):
                        stats_obj["comments"] = len(preview)
                        item["stats"] = stats_obj

        if live_stream is not None and str(live_stream.get("source") or "") == "discord":
            adapter = adapters.get("discord")
            missing = [item for item in live_items if not item.get("comments_preview") and item.get("id")][:2]
            if adapter is not None and missing:
                def preview_one(item: dict[str, Any]) -> None:
                    try:
                        comments = adapter.thread(item, self.config, 4)
                    except Exception:
                        return
                    preview = [self._decorate_comment(c) for c in comments[-3:]]
                    if not preview:
                        return
                    item["comments_preview"] = preview
                    latest = preview[-1]
                    extra = dict(item.get("extra") or {})
                    extra["latest"] = {
                        "id": str(latest.get("id") or ""),
                        "author": latest.get("author") or {},
                        "body": str(latest.get("body") or "")[:240],
                        "created_at": str(latest.get("created_at") or ""),
                    }
                    item["extra"] = extra
                    stats_obj = dict(item.get("stats") or {})
                    stats_obj["comments"] = max(int(stats_obj.get("comments") or 0), len(preview))
                    item["stats"] = stats_obj
                    item["comment_count"] = max(int(item.get("comment_count") or 0), len(preview))

                with ThreadPoolExecutor(max_workers=2) as pool:
                    list(pool.map(preview_one, missing))

        matched = [stream for stream in selected if matches_stream(stream)]
        matched.sort(
            key=lambda stream: (
                0 if str(stream.get("title") or "").lower().startswith(text.lower()) else 1,
                str(stream.get("title") or "").lower(),
            )
        )
        # Naming a channel should open it even when the card has not selected
        # it yet. A broader word match still only looks at the selected streams,
        # so a common word does not pull in every channel with it in the title.
        exact = [stream for stream in every if title_key(stream.get("title")) == title_key(text)]
        if server_stream is not None:
            view = [server_stream]
            scope = [str(server_stream.get("id") or "")]
        else:
            view = exact or matched
            scope = [str(stream.get("id") or "") for stream in (matched or selected)]
        scope = [stream_id for stream_id in scope if stream_id]
        channels = [
            {
                "id": str(stream.get("id") or ""),
                "stream_id": str(stream.get("id") or ""),
                "source": str(stream.get("source") or ""),
                "title": str(stream.get("title") or ""),
                "subtitle": str(stream.get("subtitle") or ""),
            }
            for stream in view
        ]

        def fetch_older(stream: dict[str, Any], wanted: int) -> list[dict[str, Any]]:
            """Ask one stream for the page before the cursor.

            Sources that cannot page return their newest page; the cursor
            filter drops it, so an unsupported channel simply stops instead of
            repeating itself.
            """
            adapter = adapters.get(str(stream.get("source") or ""))
            if adapter is None or stream.get("configured") is False:
                return []
            try:
                fetched = adapter.fetch(
                    stream,
                    self.config,
                    max(1, wanted),
                    before=before,
                    before_id=before_id,
                )
            except TypeError:
                fetched = adapter.fetch(stream, self.config, max(1, wanted))
            except Exception:
                return []
            values = [model.normalize_item(item) for item in fetched]
            values = [item for item in values if older_value(item)]
            if not values:
                return []
            for value in values:
                if stream["id"] not in value["stream_ids"]:
                    value["stream_ids"].append(stream["id"])
            try:
                current = self.store.item_cache(stream["id"]) or {}
                self.store.merge_item_cache(
                    stream["id"],
                    values,
                    max(1, wanted),
                    keep=max(max_items, int(self.config.setting("feed.max_prefetch", 40) or 40)),
                    # Keep whatever the regular feed knew about the end of the
                    # history; a short cursor page is not proof of it.
                    exhausted=bool(current.get("exhausted")),
                )
                self.store.index_items(values)
            except Exception:
                pass
            return values

        # First search: build the local index from every existing item cache on
        # first use, then query the seven-day copy.
        if self.store.search_count() == 0:
            self.store.index_cached_items()
        keyword_items = self.store.search_items(text, scope, max_items + 1, before=before, before_id=before_id)

        channel_scope = [str(stream.get("id") or "") for stream in view]
        channel_scope = [stream_id for stream_id in channel_scope if stream_id]
        if not channel_scope and live_stream is not None:
            channel_scope = [live_stream["id"]]
        chosen = str(mode or "").strip().lower()
        if chosen not in ("channel", "posts"):
            # An exact title is the reader naming the channel, even when some
            # post happens to contain the same word. A partial match still
            # starts as a keyword search and turns into the channel view only
            # when the word appears in no post.
            chosen = "channel" if (twitter_user is not None or hn_user is not None or bsky_user is not None or yt_user is not None or discord_user is not None or discord_server is not None or exact or (matched and not keyword_items)) else "posts"

        page: list[dict[str, Any]] = list(live_items) + list(keyword_items)
        channel_fetch = len(live_items) if before else 0
        if chosen == "channel":
            # A channel's older posts need not contain its name, so page the
            # stream itself rather than the text index. The seven-day search
            # index also refuses older rows, while the item cache keeps them.
            if view and not before:
                for stream in view:
                    stream_id = str(stream.get("id") or "")
                    cache = self.store.item_cache(stream_id) or {}
                    if cache.get("items"):
                        continue
                    try:
                        self.feed(only_streams=[stream_id], limit=max(20, min(80, max_items)))
                    except Exception:
                        pass
            if before and not live_stream:
                for stream in view:
                    channel_fetch += len(fetch_older(stream, max_items + 1))
            for stream in view:
                cache = self.store.item_cache(str(stream.get("id") or "")) or {}
                for item in cache.get("items") or []:
                    if isinstance(item, dict) and older_value(item):
                        page.append(item)
        else:
            if not keyword_items and matched and not before:
                # A channel match should lazily pull its latest posts if the
                # index has nothing yet for that conversation.
                for stream in matched:
                    try:
                        self.feed(only_streams=[str(stream.get("id") or "")], limit=max(20, min(80, max_items)))
                    except Exception:
                        pass
                keyword_items = self.store.search_items(text, scope, max_items + 1)
                if not keyword_items:
                    keyword_items = self.store.recent_items(scope, max_items + 1)
            page.extend(keyword_items)

        decorated = [self._decorate(item) for item in model.merge_items(page)]
        if chosen == "channel":
            # A Discord conversation is ranked by its newest activity, exactly
            # like the main feed. Without this, a reply in an old thread stayed
            # buried at its root's original timestamp in search results.
            decorated.sort(key=lambda item: (self._item_latest(item), str(item.get("id") or "")), reverse=True)
        page_items = self._drop_promoted_comments(self._drop_covered_discord_roots(decorated))[:max_items]
        if chosen == "channel":
            if discord_user is not None:
                has_more = len(live_items) >= max_items
            elif before:
                # A short source page may already be the end; anything the
                # source did return means there may be more behind it.
                has_more = len(decorated) > max_items or channel_fetch > 0
            else:
                # Let the first auto-scroll ask the source for older posts. A
                # channel that has none turns this off on the next page.
                has_more = bool(channel_scope)
        else:
            has_more = len(decorated) > max_items

        next_before = ""
        next_before_id = ""
        if page_items:
            oldest = min(
                page_items,
                key=lambda item: (self._item_latest(item), str(item.get("id") or "")),
            )
            next_before = self._item_latest(oldest)
            next_before_id = str(oldest.get("id") or "")

        return {
            "schema": "lucid.social/search",
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "query": text,
            "channels": channels,
            "items": page_items,
            "errors": [],
            "mode": chosen,
            "has_more": bool(has_more),
            "next_before": next_before,
            "next_before_id": next_before_id,
        }

    def _source_color(self, source: str) -> str:
        return {
            "twitter": "#1d9bf0",
            "bluesky": "#1185fe",
            "hackernews": "#ff6600",
            "youtube": "#ff0033",
            "discord": "#5865f2",
            "nexusmods": "#da8e35",
        }.get(str(source or ""), "")

    def _profile_query(self, source: str, handle: str, user_id: str, account: str, guild_id: str, channel_id: str) -> str:
        handle = str(handle or "").strip().lstrip("@")
        if source == "twitter":
            return "@" + handle if handle else ""
        if source == "hackernews":
            return "u/" + handle if handle else ""
        if source == "bluesky":
            return "bsky/" + handle if handle else ""
        if source == "youtube":
            return "yt/" + (str(user_id or handle).strip()) if (user_id or handle) else ""
        if source == "discord" and user_id == "server" and account and guild_id:
            return f"dserver/{account}/{guild_id}"
        if source == "discord" and user_id and account:
            if channel_id:
                return f"dchannel/{account}/{user_id}/{channel_id}"
            if guild_id:
                return f"dguild/{account}/{user_id}/{guild_id}"
        return ""

    def profile(
        self,
        source: str,
        handle: str = "",
        *,
        user_id: str = "",
        account: str = "",
        guild_id: str = "",
        channel_id: str = "",
        display_name: str = "",
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Profile header metadata and the search queries for its tabs.

        The feed below a profile is an ordinary source search, so every tab
        returns the same lazy cursor contract as any other list. Metadata is
        best-effort and never blocks the posts themselves.
        """
        source = str(source or "").strip()
        handle = str(handle or "").strip().lstrip("@")
        user_id = str(user_id or "").strip()
        account = str(account or "").strip()
        guild_id = str(guild_id or "").strip()
        channel_id = str(channel_id or "").strip()
        if source == "discord" and not account:
            account = self._discord_account_for_context(user_id, guild_id, channel_id)
        name = str(display_name or handle or user_id or "")
        profile: dict[str, Any] = {
            "source": source,
            "handle": handle,
            "id": user_id,
            "display_name": name,
            "bio": "",
            "banner_url": "",
            "avatar_url": "",
            "accent_color": self._source_color(source),
            "location": "",
            "website": "",
            "joined": "",
            "counts": {},
            "can_follow": False,
            "following": False,
            "follow_label": "Follow",
            "can_message": source in ("discord", "twitter", "bluesky"),
            "url": "",
            "account": account,
            "guild_id": guild_id,
            "channel_id": channel_id,
            "tabs": [],
        }
        errors: list[dict[str, Any]] = []
        is_server = source == "discord" and user_id == "server" and guild_id != ""
        try:
            if is_server:
                adapter = adapters.get("discord")
                if adapter is not None and hasattr(adapter, "guild_profile"):
                    data = adapter.guild_profile(
                        guild_id, self.config, account=account
                    )
                    profile.update({
                        key: data.get(key)
                        for key in ("display_name", "bio", "banner_url",
                                    "avatar_url", "accent_color", "account",
                                    "guild_id")
                        if data.get(key)
                    })
                    profile["counts"] = data.get("counts") or {}
                    profile["id"] = "server"
                    profile["server"] = True
                    profile["handle"] = ""
                    profile["can_follow"] = False
                    profile["can_message"] = False
            elif source == "twitter" and handle:
                data = x_browser.profile(self.config, handle, refresh=refresh)
                profile.update({k: data.get(k) for k in ("display_name", "bio", "banner_url", "avatar_url", "location", "website", "joined") if data.get(k) is not None})
                profile["handle"] = str(data.get("handle") or handle)
                profile["counts"] = {
                    "posts": data.get("posts"),
                    "followers": data.get("followers"),
                    "following": data.get("following_count"),
                }
                profile["can_follow"] = bool(data.get("can_follow"))
                profile["following"] = bool(data.get("following"))
                profile["follow_label"] = "Following" if profile["following"] else "Follow"
                profile["url"] = str(data.get("url") or f"https://x.com/{handle}")
            elif source == "bluesky" and handle:
                adapter = adapters.get("bluesky")
                data = adapter.profile(handle, self.config) if adapter is not None else {}
                profile["id"] = str(data.get("id") or user_id)
                profile["handle"] = str(data.get("handle") or handle)
                profile["display_name"] = str(data.get("display_name") or profile["handle"])
                profile["bio"] = str(data.get("bio") or "")
                profile["avatar_url"] = str(data.get("avatar_url") or "")
                profile["banner_url"] = str(data.get("banner_url") or "")
                profile["counts"] = data.get("counts") or {}
                profile["can_follow"] = bool(data.get("can_follow"))
                profile["following"] = bool(data.get("following"))
                profile["follow_label"] = "Following" if profile["following"] else "Follow"
                profile["url"] = str(data.get("url") or f"https://bsky.app/profile/{profile['handle']}")
            elif source == "hackernews" and handle:
                data = http.get_json(f"https://hacker-news.firebaseio.com/v0/user/{http.quote(handle)}.json", timeout=10) or {}
                profile["display_name"] = str(data.get("id") or handle)
                profile["bio"] = str(data.get("about") or "")
                profile["joined"] = "Joined " + time.strftime("%B %Y", time.gmtime(float(data.get("created") or 0))) if data.get("created") else ""
                profile["location"] = ""
                profile["url"] = f"https://news.ycombinator.com/user?id={handle}"
                submitted = data.get("submitted") or []
                profile["counts"] = {"posts": len(submitted), "karma": data.get("karma")}
            elif source == "youtube":
                channel = str(user_id or handle)
                url = f"https://www.youtube.com/channel/{channel}"
                profile["url"] = url
                if channel:
                    try:
                        text = http.get_text(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12, retries=0)
                    except Exception:
                        text = ""
                    if text:
                        og_desc = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]*)"', text, re.IGNORECASE)
                        og_image = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]*)"', text, re.IGNORECASE)
                        og_title = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', text, re.IGNORECASE)
                        banner = re.search(r'"banner":\{[^}]*"imageBannerViewModel".*?"sources":\[\{"url":"([^"]+)"', text)
                        if og_title:
                            profile["display_name"] = html_unescape(og_title.group(1))
                        if og_desc:
                            profile["bio"] = html_unescape(og_desc.group(1))
                        if og_image:
                            profile["avatar_url"] = html_unescape(og_image.group(1))
                        if banner:
                            profile["banner_url"] = banner.group(1).replace("\\/", "/")
            elif source == "discord" and user_id:
                adapter = adapters.get("discord")
                if adapter is not None and hasattr(adapter, "profile"):
                    data = adapter.profile(
                        user_id,
                        self.config,
                        account=account,
                        guild_id=guild_id,
                        channel_id=channel_id,
                        refresh=refresh,
                    )
                    profile.update({k: data.get(k) for k in ("display_name", "handle", "bio", "banner_url", "avatar_url", "accent_color", "location", "website", "joined", "account", "guild_id", "channel_id") if data.get(k)})
                    profile["counts"] = data.get("counts") or {}
                    profile["url"] = str(data.get("url") or "")
        except Exception as exc:
            errors.append(model.source_error(source, _safe_error(exc)))

        query = self._profile_query(source, profile.get("handle") or handle,
            str(profile.get("id") or user_id),
            str(profile.get("account") or account),
            str(profile.get("guild_id") or guild_id),
            str(profile.get("channel_id") or channel_id))
        tabs: list[dict[str, Any]] = []
        if source == "twitter" and query:
            tabs = [
                {"id": "posts", "title": "Posts", "filter": "", "query": query},
                {"id": "replies", "title": "Replies", "filter": "replies", "query": query},
                {"id": "media", "title": "Media", "filter": "media", "query": query},
            ]
        elif source == "hackernews" and query:
            tabs = [
                {"id": "stories", "title": "Stories", "filter": "", "query": query},
                {"id": "comments", "title": "Comments", "filter": "comments", "query": query},
            ]
        elif source == "bluesky" and query:
            tabs = [
                {"id": "posts", "title": "Posts", "filter": "", "query": query},
                {"id": "replies", "title": "With replies", "filter": "replies", "query": query},
            ]
        elif is_server and query:
            tabs = [{"id": "posts", "title": "Posts", "filter": "", "query": query}]
        elif source == "discord" and query:
            tabs = [{"id": "messages", "title": "Messages", "filter": "", "query": query}]
        elif source == "youtube" and query:
            tabs = [{"id": "videos", "title": "Videos", "filter": "", "query": query}]
        profile["tabs"] = tabs
        if not profile["display_name"]:
            profile["display_name"] = profile.get("handle") or user_id or ""
        return {
            "schema": "lucid.social/profile",
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "profile": profile,
            "query": query,
            "errors": errors,
        }

    def _sent_feed_items(self, streams: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Local copies of posts sent from the widget that fit a selected stream."""
        sent = (read_json(self.store.sent_path, {}) or {}).get("items") or []
        out: list[dict[str, Any]] = []
        for raw in sent:
            if not isinstance(raw, dict) or raw.get("source") != "discord":
                continue
            ref = raw.get("ref") or {}
            if ref.get("mine") is not True:
                continue
            matches: set[str] = set()
            for stream in streams:
                if stream.get("source") != "discord" or stream.get("configured") is False:
                    continue
                extra = stream.get("extra") or {}
                if str(extra.get("account") or "") != str(ref.get("account") or ""):
                    continue
                channel = str(extra.get("channel_id") or "")
                if channel:
                    # A DM (or a single-channel stream) addresses one channel.
                    if channel != str(ref.get("channel_id") or ""):
                        continue
                elif not extra.get("guild_id") or str(extra.get("guild_id")) != str(ref.get("guild_id") or ""):
                    continue
                stream_id = str(stream.get("id") or "")
                if stream_id:
                    matches.add(stream_id)
            if not matches:
                continue
            value = dict(raw)
            value["stream_ids"] = sorted(set(value.get("stream_ids") or []) | matches)
            out.append(value)
        return out

    def _engaged_feed_items(self, streams: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Posts the reader replied to, kept after the source cache rotates."""
        active = [stream for stream in streams if stream.get("configured") is not False]
        selected = {str(stream.get("id") or "") for stream in active}
        out: list[dict[str, Any]] = []
        for raw in self.store.engaged_items():
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            matches = [str(value) for value in raw.get("stream_ids") or []
                       if value and str(value) in selected]
            if not matches:
                # A conversation opened from search or a profile may not carry
                # a selected stream id. Keep it under the source's first active
                # stream rather than dropping the item the reader just replied
                # to.
                source = str(raw.get("source") or "")
                for stream in active:
                    if str(stream.get("source") or "") == source:
                        matches = [str(stream.get("id") or "")]
                        break
            if not matches:
                continue
            value = dict(raw)
            value["stream_ids"] = sorted({item for item in matches if item})
            out.append(value)
        return out

    # ----------------------------------------------------------------- notify
    def _notify_new(self, streams: list[dict[str, Any]]) -> None:
        """Send a desktop notification for posts new since the last feed.

        The first run seeds the whole cache silently, so starting the shell
        does not replay the backlog. Every item in the selected stream caches
        is considered, not just the page on screen, so a post that arrived but
        was crowded off the page is still announced exactly once.
        """
        if not self.notifications:
            return
        try:
            self._notify_own_comment_replies()
        except Exception:
            pass
        try:
            state = self.store.notification_state()
            now = time.time()
            cached: dict[str, dict[str, Any]] = {}
            for stream in streams:
                cache = self.store.item_cache(str(stream.get("id") or "")) or {}
                for item in cache.get("items") or []:
                    if isinstance(item, dict) and item.get("id"):
                        cached[str(item["id"])] = item

            highest = max((str(item.get("created_at") or "") for item in cached.values()), default="")
            if not state.get("initialized") or not state.get("latest"):
                # First run (or migration from the old state format): mark the
                # whole cache seen and establish a high-water mark. Backfilled
                # history must never turn into a burst of old notifications.
                state.update({
                    "initialized": True,
                    "ids": {item_id: now for item_id in cached},
                    "latest": highest,
                })
                self.store.save_notification_state(state)
                return

            seen = state.get("ids") or {}
            latest = str(state.get("latest") or "")
            fresh = [
                item for item_id, item in cached.items()
                if item_id not in seen
                and (item.get("ref") or {}).get("mine") is not True
                and str(item.get("created_at") or "") >= latest
            ]
            for item in fresh:
                self._send_notification(item)
            for item_id in cached:
                seen[item_id] = now
            if len(seen) > 5000:
                keep = sorted(seen.items(), key=lambda pair: float(pair[1] or 0))[-4000:]
                seen = dict(keep)
            state.update({
                "initialized": True,
                "ids": seen,
                "latest": max(latest, highest),
            })
            self.store.save_notification_state(state)
        except Exception:
            # Notifications are a convenience; they must never break a feed.
            pass

    def _send_notification(self, item: dict[str, Any]) -> None:
        title, body = _notification_text(item)
        self._send_notification_text(title, body, str(item.get("id") or ""))

    def _send_notification_text(self, title: str, body: str, item_id: str) -> None:
        try:
            subprocess.Popen(
                [
                    "notify-send",
                    "-a", "Lucid Social",
                    "-u", "normal",
                    "-h", "string:x-lucid-social-item:" + str(item_id or ""),
                    title,
                    body,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    def _notify_own_comment_replies(self) -> None:
        """Notify when someone replies directly to one of our comments."""
        if not self.notifications:
            return
        state = self.store.notification_state()
        now = time.time()
        try:
            checked = float(state.get("reply_checked_at") or 0)
        except (TypeError, ValueError):
            checked = 0.0
        if now - checked < 30:
            return

        recent: list[dict[str, Any]] = []
        for comment in self.store.own_comments():
            post_id = str(comment.get("post_id") or "")
            comment_id = str(comment.get("id") or "")
            if not post_id or not comment_id:
                continue
            try:
                when = model.parse_time(comment.get("created_at")).timestamp()
            except Exception:
                when = 0
            if when and now - when > 30 * 86400:
                continue
            recent.append(comment)
        recent = recent[:30]

        seen = dict(state.get("replies") or {})
        initialized = state.get("replies_initialized") is True
        found: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for comment in recent:
            source = str(comment.get("source") or str(comment.get("id") or "").split("/", 1)[0])
            adapter = adapters.get(source)
            if adapter is None or not hasattr(adapter, "replies"):
                continue
            try:
                replies = adapter.replies(comment, self.config)
            except Exception:
                continue
            for reply in replies or []:
                reply_id = str(reply.get("id") or "")
                if reply_id and reply_id not in seen:
                    found.append((comment, reply))

        if not initialized:
            for _, reply in found:
                seen[str(reply.get("id") or "")] = now
            state["replies_initialized"] = True
        else:
            for comment, reply in found:
                author = reply.get("author") or {}
                who = str(author.get("display_name") or author.get("handle") or "Someone")
                text = " ".join(str(reply.get("body") or "").split())
                body = (who + (": " + text if text else ""))[:240]
                self._send_notification_text("New reply to your comment", body, str(comment.get("post_id") or ""))
                seen[str(reply.get("id") or "")] = now

        if len(seen) > 5000:
            seen = dict(sorted(seen.items(), key=lambda pair: float(pair[1] or 0))[-4000:])
        state["replies"] = seen
        state["reply_checked_at"] = now
        self.store.save_notification_state(state)

    def _video_poster_cache(self, url: str) -> Path:
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
        return self.paths.cache / "embeds" / f"vposter-{key}.json"

    def _page_poster(self, url: str, budget: dict[str, int]) -> str:
        value = str(url or "")
        if not value:
            return ""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return ""
        if re.search(r"\.(?:mp4|webm|mov|mkv|ogv|m3u8|gif|jpe?g|png|webp|avif)(?:[?#]|$)", parts.path, re.IGNORECASE):
            return ""
        path = self._video_poster_cache(value)
        cached = read_json(path)
        now = time.time()
        if isinstance(cached, dict):
            age = now - float(cached.get("fetched_at") or 0)
            if cached.get("ok") is True and age < 6 * 3600:
                return str(cached.get("image") or "")
            if cached.get("ok") is not True and age < 900:
                return ""
        if budget.get("left", 0) <= 0:
            return ""
        budget["left"] = int(budget.get("left") or 0) - 1
        image = ""
        try:
            text = http.get_text(
                value,
                headers={
                    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
                    "Accept": "text/html,application/xhtml+xml",
                },
                timeout=3.0,
                retries=0,
            )
            image = _page_image(value, text[:1_500_000])
        except Exception:
            image = ""
        write_json(path, {"fetched_at": int(now), "ok": bool(image), "image": image}, indent=None)
        return image

    def _file_poster(self, url: str, budget: dict[str, int]) -> str:
        """Grab a frame from a direct video file when the page has no card."""
        value = str(url or "")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https", "file"):
            return ""
        if parts.scheme != "file" and not re.search(r"\.(?:mp4|webm|mov|mkv|ogv|m4v)(?:[?#]|$)", parts.path, re.IGNORECASE):
            return ""
        key = hashlib.sha1(value.encode("utf-8")).hexdigest()[:20]
        folder = self.paths.cache / "thumbs"
        out = folder / f"{key}.jpg"
        failed = folder / f"{key}.fail"
        if out.exists() and out.stat().st_size > 0:
            return out.resolve().as_uri()
        try:
            if failed.exists() and time.time() - failed.stat().st_mtime < 600:
                return ""
        except OSError:
            pass
        if budget.get("left", 0) <= 0:
            return ""
        budget["left"] = int(budget.get("left") or 0) - 1
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if parts.scheme == "file":
                command = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-ss", "0.2", "-i", value, "-frames:v", "1",
                    "-vf", "scale=640:-2", "-q:v", "4", str(out),
                ]
            else:
                # ffmpeg's own HTTP stack can pick a broken IPv6 route on this
                # host. curl -4 streams the file into the same ffmpeg pipe.
                command = [
                    "sh", "-c",
                    'curl -4 -L --fail --silent --show-error --max-time 4 "$1" '
                    '| ffmpeg -hide_banner -loglevel error -nostdin -y -i pipe:0 '
                    '-frames:v 1 -vf scale=640:-2 -q:v 4 "$2"',
                    "sh", value, str(out),
                ]
            subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                check=False,
            )
        except Exception:
            pass
        try:
            if out.exists() and out.stat().st_size > 0:
                failed.unlink(missing_ok=True)
                return out.resolve().as_uri()
            folder.mkdir(parents=True, exist_ok=True)
            failed.write_text("1", encoding="utf-8")
        except OSError:
            pass
        return ""

    def _enrich_video_posters(self, value: dict[str, Any], budget: dict[str, int]) -> None:
        for entry in value.get("media") or []:
            if not isinstance(entry, dict) or entry.get("kind") != "video":
                continue
            if str(entry.get("thumbnail_url") or "") != "":
                continue
            page = str(entry.get("external_url") or "")
            if not page:
                page = str(entry.get("url") or "")
            image = self._page_poster(page, budget)
            if not image:
                image = self._file_poster(str(entry.get("url") or page), budget)
            if image:
                entry["thumbnail_url"] = image

    def _provider_profile(self, url: str) -> tuple[str, str, str]:
        """Return (kind, canonical playable URL, original page URL)."""
        value = str(url or "").strip()
        if value == "":
            return ("", "", "")
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        video = _youtube_id(value)
        if video:
            return ("video", f"https://www.youtube.com/watch?v={video}", value)
        if _host_is(host, _AUDIO_HOSTS):
            return ("audio", value, value)
        if _host_is(host, _VIDEO_HOSTS):
            return ("video", value, value)
        if _AUDIO_EXT.search(parts.path):
            return ("audio", value, value)
        return ("", "", "")

    def _oembed(self, url: str) -> dict[str, Any]:
        endpoint = _oembed_endpoint(url)
        if endpoint == "":
            return {}
        key = hashlib.sha1(str(url).encode("utf-8")).hexdigest()[:20]
        path = self.paths.cache / "embeds" / f"oembed-{key}.json"
        cached = read_json(path)
        if isinstance(cached, dict) and time.time() - float(cached.get("fetched_at") or 0) < 7 * 86400:
            return cached
        value: dict[str, Any] = {"fetched_at": int(time.time())}
        try:
            data = http.get_json(endpoint + http.quote(str(url)), timeout=8)
            if isinstance(data, dict):
                value.update(
                    title=str(data.get("title") or ""),
                    thumbnail_url=str(data.get("thumbnail_url") or ""),
                    author=str(data.get("author_name") or ""),
                    width=int(data.get("width") or 0),
                    height=int(data.get("height") or 0),
                )
        except Exception:
            pass
        try:
            write_json(path, value, indent=None)
        except OSError:
            pass
        return value

    def _enrich_media_entry(self, entry: dict[str, Any]) -> None:
        if not isinstance(entry, dict):
            return
        kind = str(entry.get("kind") or "")
        if kind not in ("link", "embed", ""):
            return
        external = str(entry.get("external_url") or entry.get("url") or "")
        target = external or str(entry.get("url") or "")
        if target == "":
            return
        media_kind, playable, page = self._provider_profile(target)
        if media_kind == "":
            return
        meta = self._oembed(target)
        video_id = _youtube_id(target)
        if video_id:
            entry["thumbnail_url"] = str(entry.get("thumbnail_url") or meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg")
            entry["width"] = int(entry.get("width") or 1280)
            entry["height"] = int(entry.get("height") or 720)
        elif not entry.get("thumbnail_url") and meta.get("thumbnail_url"):
            entry["thumbnail_url"] = meta["thumbnail_url"]
            if meta.get("width"):
                entry["width"] = int(meta["width"])
            if meta.get("height"):
                entry["height"] = int(meta["height"])
        entry["kind"] = media_kind
        entry["url"] = playable
        entry["external_url"] = page or playable
        if not entry.get("title"):
            entry["title"] = str(meta.get("title") or "")
        if not entry.get("alt") and meta.get("author"):
            entry["alt"] = str(meta.get("author"))
        if media_kind == "audio" and not entry.get("mime"):
            entry["mime"] = "audio/"

    def _enrich_media(self, value: dict[str, Any]) -> None:
        if value.get("media") is not None:
            value["media"] = _dedupe_picture_media(value["media"])
        for entry in value.get("media") or []:
            self._enrich_media_entry(entry)
        for preview in value.get("comments_preview") or []:
            if isinstance(preview, dict):
                if preview.get("media") is not None:
                    preview["media"] = _dedupe_picture_media(preview["media"])
                for entry in preview.get("media") or []:
                    self._enrich_media_entry(entry)

    def _decorate(self, item: dict[str, Any]) -> dict[str, Any]:
        value = dict(item)
        # A root must never be shown as a comment of itself. Older caches can
        # contain one after a slice started at the previous root.
        item_id = str(value.get("id") or "")
        _fix_video_posters(value.get("media") or [])
        _fix_x_images(value.get("media") or [])
        for preview_comment in value.get("comments_preview") or []:
            if isinstance(preview_comment, dict):
                _fix_video_posters(preview_comment.get("media") or [])
                _fix_x_images(preview_comment.get("media") or [])
        self._enrich_media(value)
        preview = [c for c in value.get("comments_preview") or [] if (c or {}).get("id") != item_id]
        if len(preview) != len(value.get("comments_preview") or []):
            removed = len(value.get("comments_preview") or []) - len(preview)
            value["comments_preview"] = preview
            count = max(0, int(value.get("comment_count") or 0) - removed)
            stats_obj = dict(value.get("stats") or {})
            stats_obj["comments"] = count
            value["stats"] = stats_obj
            value["comment_count"] = count
        # Cached feed items can predate a login change; refresh the capabilities
        # so like/reply controls appear without waiting for the item TTL.
        source_id = str(value.get("source") or str(value.get("id") or "").split("/", 1)[0])
        if source_id == "discord" and value.get("comments_preview"):
            grouped_preview = self._group_discord_comments(value.get("comments_preview") or [])
            emoji_filtered = discord_adapter._drop_duplicate_emoji_comments(value, grouped_preview)
            if len(emoji_filtered) != len(grouped_preview):
                kept = {id(comment) for comment in emoji_filtered}
                removed = [comment for comment in grouped_preview if id(comment) not in kept]
                count = max(0, int(value.get("comment_count") or 0) - model.message_count(removed))
                stats_obj = dict(value.get("stats") or {})
                stats_obj["comments"] = count
                value["stats"] = stats_obj
                value["comment_count"] = count
            # A cached preview can hold a group and its own tail as separate
            # rows. The covered rows are already counted by the larger group,
            # so drop them without touching the total.
            value["comments_preview"] = discord_adapter._drop_covered_rows(emoji_filtered)
        adapter = adapters.get(source_id)
        if adapter is not None:
            value["capabilities"] = adapter.capabilities(self.config)
        # HN reports points, not likes. Older cached items predate that being
        # copied into the like count; backfill it so the score stays visible.
        if source_id == "hackernews":
            # HN stories have a discussion link, not a feed comment preview.
            value["comments_preview"] = []
            stats_obj = dict(value.get("stats") or {})
            if stats_obj.get("likes") is None and stats_obj.get("score") is not None:
                stats_obj["likes"] = stats_obj["score"]
                value["stats"] = stats_obj
        # A fetched Discord thread is the authoritative comment count; the
        # feed estimate from coalesced slices can lag behind it.
        if source_id == "discord":
            cached_thread = self.store.thread_cache(str(value.get("id") or ""))
            if cached_thread and cached_thread.get("comments"):
                count = len(cached_thread["comments"])
                stats_obj = dict(value.get("stats") or {})
                if count > int(stats_obj.get("comments") or 0):
                    stats_obj["comments"] = count
                    value["stats"] = stats_obj
                    value["comment_count"] = count
        # Discord DM presence comes from the gateway. Refresh it here so a
        # cached item or a sent root still carries the current status.
        if source_id == "discord" and adapter is not None and hasattr(adapter, "presence_for"):
            ref = value.get("ref") or {}
            channel = str(ref.get("channel_id") or "")
            if channel:
                status = adapter.presence_for(channel, str(ref.get("account") or ""), self.config)
                extra = dict(value.get("extra") or {})
                if status:
                    extra["presence"] = status
                else:
                    extra.pop("presence", None)
                value["extra"] = extra
        likes = self.store.local_likes()
        if value.get("id") in likes:
            value["liked"] = likes[value["id"]]
        pending = [c for c in self.pending_comments(value["id"])]
        if pending:
            stats_obj = dict(value.get("stats") or {})
            base = stats_obj.get("comments") or 0
            stats_obj["comments"] = base + len(pending)
            value["stats"] = stats_obj
            value["comment_count"] = stats_obj["comments"]
            preview = list(value.get("comments_preview") or [])
            preview_limit = int(self.config.setting("feed.comment_preview", 3) or 3)
            if source_id == "discord":
                # Pending sends are the newest messages, so they belong at the
                # tail of the Discord preview.
                value["comments_preview"] = (preview + pending)[-preview_limit:]
            else:
                value["comments_preview"] = (pending + preview)[:preview_limit]
        return value

    # ------------------------------------------------------------------ thread
    def thread(self, item_id: str, *, refresh: bool = False, limit: int | None = None) -> dict[str, Any]:
        item = self.store.find_item(item_id)
        synthetic_item = None
        if item is None:
            # Regrouping can retire the root id while its conversation is still
            # open (or was split across two cached roots). Discord's id carries
            # the channel and message, which is enough to fetch the thread.
            parts = str(item_id or "").split("/")
            account_hint = self._discord_account_for_channel(parts[1] if len(parts) > 1 else "")
            synthetic_item = self._interaction_item(item_id, account_hint)
            item = synthetic_item
        if item is None:
            return {
                "schema": "lucid.social/thread",
                "schema_version": model.SCHEMA_VERSION,
                "generated_at": model.iso(),
                "item_id": item_id,
                "item": None,
                "comments": [],
                "errors": [model.source_error("", "item is not in the cache; refresh the feed first")],
            }
        adapter = adapters.get(item.get("source") or "")
        cached = self.store.thread_cache(item_id)
        # A chain cached by an older extractor would otherwise be reused for as
        # long as its limit covers the request. X used to append the
        # "Discover more" recommendations here, so those rows survived every
        # widget refresh; drop any cache written before the current contract.
        if int((cached or {}).get("version") or 0) != THREAD_CACHE_VERSION:
            cached = {}
        wanted = max(1, min(200, int(limit or self.config.setting("feed.max_comments", 60) or 60)))
        cached_comments = list((cached or {}).get("comments") or [])
        # A regroup can reuse an id while the thread cache still holds the old
        # root's conversation. Do not serve a chain whose rows point at a
        # different post; refetch instead of showing it briefly and losing it.
        if cached_comments and any(
            str(comment.get("post_id") or "") not in ("", item_id)
            for comment in cached_comments
            if isinstance(comment, dict)
        ):
            cached_comments = []
            cached = {}
        cached_limit = int((cached or {}).get("limit") or len(cached_comments))
        cached_total = (
            model.message_count(cached_comments)
            if item.get("source") == "discord"
            else len(cached_comments)
        )
        known_comments = (item.get("stats") or {}).get("comments") or item.get("comment_count") or 0
        # An empty cache is not proof of an empty thread. Older versions could
        # persist a failed/empty fetch; retry when the item claims comments.
        stale_empty = not cached_comments and int(known_comments or 0) > 0
        need_fetch = cached is None or refresh or wanted > cached_limit or stale_empty
        if item.get("source") == "discord" and cached:
            # A cached group whose segment ids and body slots disagree cannot
            # be expanded correctly; older builds dropped media-only slots and
            # left an id with no row. Refetch instead of serving a short thread.
            for cached_comment in cached_comments:
                ref = cached_comment.get("ref") or {}
                ids = ref.get("segment_ids")
                segments = cached_comment.get("body_segments") or []
                if isinstance(ids, list) and len(ids) != len(segments):
                    need_fetch = True
                    break
            age = time.time() - float(cached.get("fetched_at") or 0)
            # An empty Discord thread cache can be the result of opening while
            # the root sat outside the channel's newest-100 window. Retry it
            # once it is a little older instead of trusting it for the full
            # cache lifetime.
            if (not cached_comments and age > 20) or age > 30 or (known_comments and cached_total < int(known_comments or 0)):
                need_fetch = True
        comments: list[dict[str, Any]] = cached_comments if not need_fetch else []
        errors: list[dict[str, Any]] = []
        if need_fetch and adapter is not None:
            try:
                try:
                    fetched_values = adapter.thread(item, self.config, wanted, refresh=refresh)
                except TypeError:
                    fetched_values = adapter.thread(item, self.config, wanted)
                fetched = [model.normalize_comment_value(c) for c in fetched_values]
                # A refresh that suddenly returns nothing (root fell out of a
                # live window, transient API miss) must not erase a good chain.
                if fetched or not cached_comments:
                    comments = fetched
                    self.store.put_thread(item_id, comments, wanted, THREAD_CACHE_VERSION)
                    self.store.index_comments(item_id, comments)
                else:
                    comments = list(cached_comments)
                    errors.append(model.source_error(item.get("source") or "", "kept cached comments; refresh returned none"))
            except Exception as exc:
                errors.append(model.source_error(item.get("source") or "", _safe_error(exc)))
                if cached:
                    comments = list(cached.get("comments") or [])
        if item.get("source") == "discord":
            grouped_comments = self._group_discord_comments(comments)
            if grouped_comments != comments:
                self.store.put_thread(item_id, grouped_comments, max(cached_limit, wanted), THREAD_CACHE_VERSION)
            comments = grouped_comments
            # Reactor names live outside the message payload, so a cached
            # thread may have counts but no avatars. Fill only the missing
            # chips and persist the result; already-enriched chips are free.
            try:
                adapter = adapters.get("discord")
                ref = item.get("ref") or {}
                channel = str(ref.get("channel_id") or "")
                account = adapter._account(self.config, str(ref.get("account") or "")) if adapter is not None else None
                if adapter is not None and channel and account:
                    before_users = str(comments)
                    adapter._enrich_reaction_users(comments, channel, self.config, account)
                    if str(comments) != before_users:
                        self.store.put_thread(item_id, comments, max(cached_limit, wanted), THREAD_CACHE_VERSION)
            except Exception:
                pass
        comments = [self._decorate_comment(c) for c in comments]
        seen = {c.get("id") for c in comments}
        represented: set[str] = set()
        for c in comments:
            ref = c.get("ref") or {}
            for message_id in ref.get("message_ids") or []:
                if message_id:
                    represented.add(str(message_id))
            if ref.get("message_id"):
                represented.add(str(ref["message_id"]))
        for extra in self.store.thread_overlay(item_id) + self.pending_comments(item_id):
            value = self._decorate_comment(extra)
            ref = value.get("ref") or {}
            native = {str(x) for x in (ref.get("message_ids") or []) if x}
            if ref.get("message_id"):
                native.add(str(ref["message_id"]))
            # A grouped Discord comment owns several message ids. Skip the
            # overlay for a message already merged into that block.
            if value.get("id") not in seen and not (native & represented):
                comments.append(value)
                seen.add(value.get("id"))
        comments = [c for c in comments if str(c.get("id") or "") != str(item.get("id") or "")]
        if item.get("source") == "discord":
            # The feed already decided which messages belong to the opened
            # post. A thread refetch can regroup the same messages differently;
            # keep the post's grouping stable by dropping any comment row that
            # is already painted in the post body.
            root_ref = item.get("ref") or {}
            root_group = {str(value) for value in root_ref.get("message_ids") or [] if value}
            root_group.update(str(value) for value in root_ref.get("segment_ids") or [] if value)
            if root_ref.get("message_id"):
                root_group.add(str(root_ref["message_id"]))
            if root_group:
                comments = [c for c in comments if not (_comment_group_ids(c) & root_group)]
        comments.sort(
            key=lambda c: (
                model.sort_key(c.get("created_at")),
                discord_adapter._first_message_id(c) if item.get("source") == "discord" else "",
            )
        )
        twitter_budget = {"left": 4}
        poster_budget = {"left": 1}
        self._enrich_twitter(item, twitter_budget)
        self._enrich_video_posters(item, poster_budget)
        for comment in comments:
            self._enrich_twitter(comment, twitter_budget)
            self._enrich_video_posters(comment, poster_budget)
        if item.get("source") == "discord":
            total = model.message_count(comments)
        else:
            # The thread endpoint may only load the first page. Report the
            # source's known total so the feed and the open thread agree.
            known = (item.get("stats") or {}).get("comments") or item.get("comment_count") or 0
            try:
                known = int(known)
            except (TypeError, ValueError):
                known = 0
            total = max(len(comments), known)
        if item.get("source") == "discord":
            stats_obj = dict(item.get("stats") or {})
            stats_obj["comments"] = total
            item["stats"] = stats_obj
            item["comment_count"] = total
            self.store.patch_item(item_id, {"comment_count": total, "stats": stats_obj})
        # Discord returns the whole grouped chain: the widget opens at the
        # newest row but must keep the original conversation when a live
        # refresh arrives after sending. Other sources keep their page limit.
        visible = comments if item.get("source") == "discord" else comments[:wanted]
        return {
            "schema": "lucid.social/thread",
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "item_id": item_id,
            "item": None if synthetic_item is not None else self._decorate(item),
            "comments": visible,
            "comment_total": total,
            "errors": errors,
        }

    def context(self, item_id: str, before: str = "", limit: int = 40) -> dict[str, Any]:
        item = self.store.find_item(item_id) or self.store.find_comment(item_id)
        if item is None:
            return {
                "schema": "lucid.social/context",
                "schema_version": model.SCHEMA_VERSION,
                "generated_at": model.iso(),
                "item_id": item_id,
                "comments": [],
                "cursor": "",
                "has_more": False,
                "errors": [model.source_error("", "item not in cache")],
            }
        adapter = adapters.get(item.get("source") or "")
        wanted = max(1, min(100, int(limit or 40)))
        comments: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        if adapter is not None:
            try:
                comments = [model.normalize_comment_value(c) for c in adapter.context(item, self.config, before, wanted)]
            except Exception as exc:
                errors.append(model.source_error(item.get("source") or "", _safe_error(exc)))
        fetched_count = len(comments)
        if item.get("source") == "discord":
            comments = self._group_discord_comments(comments)
        for comment in comments:
            if isinstance(comment, dict):
                _fix_video_posters(comment.get("media") or [])
        twitter_budget = {"left": 2}
        poster_budget = {"left": 2}
        for comment in comments:
            if isinstance(comment, dict):
                self._enrich_twitter(comment, twitter_budget)
                self._enrich_video_posters(comment, poster_budget)
        cursor = ""
        if comments:
            cursor = str((comments[0].get("ref") or {}).get("message_id") or comments[0].get("id") or "")
        return {
            "schema": "lucid.social/context",
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "item_id": item_id,
            "comments": comments,
            "cursor": cursor,
            "has_more": fetched_count >= wanted,
            "grouped": item.get("source") == "discord",
            "errors": errors,
        }

    def _decorate_comment(self, value: dict[str, Any]) -> dict[str, Any]:
        out = dict(value)
        if not out.get("source"):
            comment_id = str(out.get("id") or "")
            out["source"] = comment_id.split("/", 1)[0] if "/" in comment_id else ""
        _fix_video_posters(out.get("media") or [])
        _fix_x_images(out.get("media") or [])
        if out.get("media") is not None:
            out["media"] = _dedupe_picture_media(out["media"])
        for entry in out.get("media") or []:
            self._enrich_media_entry(entry)
        # The like capability depends on the current login, not the age of the
        # cached thread. Keep the source's other comment permissions as-is.
        source_id = str(out.get("id") or "").split("/", 1)[0]
        adapter = adapters.get(source_id)
        if adapter is not None:
            caps = dict(out.get("capabilities") or {})
            caps["like"] = bool(adapter.capabilities(self.config).get("like", False))
            out["capabilities"] = caps
        likes = self.store.local_likes()
        if out.get("id") in likes:
            out["liked"] = likes[out["id"]]
        return out

    def _discord_account_for_channel(self, channel_id: str) -> str:
        channel_id = str(channel_id or "")
        if not channel_id:
            return ""
        try:
            for cache in self.store.all_item_caches():
                for item in cache.get("items") or []:
                    ref = item.get("ref") or {}
                    if str(ref.get("channel_id") or "") == channel_id and str(ref.get("account") or ""):
                        return str(ref.get("account"))
        except Exception:
            pass
        return ""

    def _discord_account_for_context(
        self, user_id: str = "", guild_id: str = "", channel_id: str = ""
    ) -> str:
        """Find the account that can see this Discord user/scope.

        A contact list knows the friend's user id and account, but a person
        selected from an older card may only carry the id. Falling back to the
        first configured account then asks the wrong token and the profile
        comes back empty forever.
        """
        user_id = str(user_id or "")
        guild_id = str(guild_id or "")
        channel_id = str(channel_id or "")
        if not (user_id or guild_id or channel_id):
            return ""
        try:
            for source in self.streams().get("sources") or []:
                if str(source.get("id") or "") != "discord":
                    continue
                for stream in source.get("streams") or []:
                    extra = stream.get("extra") or {}
                    account = str(extra.get("account") or "")
                    if not account:
                        continue
                    if channel_id and str(extra.get("channel_id") or "") == channel_id:
                        return account
                    if user_id and str(extra.get("user_id") or "") == user_id:
                        return account
                    if guild_id and str(extra.get("guild_id") or "") == guild_id:
                        return account
        except Exception:
            pass
        try:
            for cache in self.store.all_item_caches():
                for item in cache.get("items") or []:
                    if str(item.get("source") or "") != "discord":
                        continue
                    ref = item.get("ref") or {}
                    account = str(ref.get("account") or "")
                    if not account:
                        continue
                    if channel_id and str(ref.get("channel_id") or "") == channel_id:
                        return account
                    if user_id and str((item.get("author") or {}).get("id") or "") == user_id:
                        return account
                    if guild_id and str(ref.get("guild_id") or "") == guild_id:
                        return account
        except Exception:
            pass
        return ""

    def _interaction_item(self, item_id: str, account: str = "") -> dict[str, Any] | None:
        item = self.store.find_item(item_id) or self.store.find_comment(item_id)
        if item is not None:
            return item
        # Context messages are fetched on demand and are not in the thread
        # cache, but their Discord id still carries channel and message.
        parts = str(item_id or "").split("/")
        if len(parts) < 3 or parts[0] != "discord" or not parts[1] or not parts[2]:
            return None
        channel_id, message_id = parts[1], parts[2]
        return model.normalize_item(
            model.item(
                item_id,
                "discord",
                model.author("", "", "", "", ""),
                "",
                model.utcnow(),
                capabilities_obj=model.capabilities(comment=True, react=True, grouping=True),
                ref={
                    "channel_id": channel_id,
                    "message_id": message_id,
                    "message_ids": [message_id],
                    "account": str(account or ""),
                },
            )
        )

    # -------------------------------------------------------------------- like
    def delete(self, item_id: str, account: str = "") -> dict[str, Any]:
        item = self._interaction_item(item_id, account)
        if item is None:
            return {
                "schema": "lucid.social/delete",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "error": "item not in cache",
            }
        source_id = item.get("source") or str(item_id).split("/", 1)[0]
        adapter = adapters.get(source_id)
        if adapter is None:
            return {
                "schema": "lucid.social/delete",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "error": "unknown source",
            }
        try:
            adapter.delete(item, self.config)
        except Exception as exc:
            return {
                "schema": "lucid.social/delete",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "error": _safe_error(exc),
            }
        self.store.remove_thread_overlay(item_id)
        self.store.remove_sent_item(item_id)
        self.store.drop_thread(str(item.get("post_id") or item_id))
        self.store.event("delete", {"item_id": item_id, "source": source_id})
        return {
            "schema": "lucid.social/delete",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "item_id": item_id,
            "error": "",
        }

    def like(self, item_id: str, on: bool) -> dict[str, Any]:
        item = self.store.find_item(item_id) or self.store.find_comment(item_id)
        if item is None:
            return {"schema": "lucid.social/like", "schema_version": model.SCHEMA_VERSION, "ok": False, "item_id": item_id, "liked": False, "error": "item not in cache"}
        source_id = item.get("source") or str(item_id).split("/", 1)[0]
        adapter = adapters.get(source_id)
        if adapter is None:
            return {"schema": "lucid.social/like", "schema_version": model.SCHEMA_VERSION, "ok": False, "item_id": item_id, "liked": False, "error": "unknown source"}
        try:
            liked = adapter.set_like(item, on, self.config)
        except Exception as exc:
            return {"schema": "lucid.social/like", "schema_version": model.SCHEMA_VERSION, "ok": False, "item_id": item_id, "liked": bool(item.get("liked")), "error": _safe_error(exc)}
        self.store.set_local_like(item_id, bool(liked))
        self.store.event("like", {"item_id": item_id, "liked": bool(liked), "source": item.get("source") or ""})
        return {
            "schema": "lucid.social/like",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "item_id": item_id,
            "liked": bool(liked),
            "item": self._decorate(item),
        }

    # --------------------------------------------------------------- reaction
    def react(self, item_id: str, emoji: str, on: bool, account: str = "") -> dict[str, Any]:
        item = self._interaction_item(item_id, account)
        if item is None:
            return {
                "schema": "lucid.social/reaction",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "emoji": str(emoji or ""),
                "on": bool(on),
                "reactions": [],
                "error": "item not in cache",
            }
        source_id = item.get("source") or str(item_id).split("/", 1)[0]
        adapter = adapters.get(source_id)
        if adapter is None:
            return {
                "schema": "lucid.social/reaction",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "emoji": str(emoji or ""),
                "on": bool(on),
                "reactions": list(item.get("reactions") or []),
                "error": "unknown source",
            }
        try:
            reactions = adapter.set_reaction(item, str(emoji or ""), bool(on), self.config)
        except Exception as exc:
            return {
                "schema": "lucid.social/reaction",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "item_id": item_id,
                "emoji": str(emoji or ""),
                "on": bool(on),
                "reactions": list(item.get("reactions") or []),
                "error": _safe_error(exc),
            }
        self.store.event("reaction", {"item_id": item_id, "emoji": str(emoji or ""), "on": bool(on), "source": source_id})
        return {
            "schema": "lucid.social/reaction",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "item_id": item_id,
            "emoji": str(emoji or ""),
            "on": bool(on),
            "reactions": reactions,
            "error": "",
        }

    # ----------------------------------------------------------------- comment
    def comment(self, item_id: str, body: str, reply_to: str = "", images: list[str] | None = None, channel: str = "", account: str = "", guild_id: str = "") -> dict[str, Any]:
        body = str(body or "").strip()
        images = [str(value) for value in (images or []) if str(value).strip()]
        if not body and not images:
            return _comment_response(False, None, "comment is empty", pending=False)
        item = self.store.find_item(item_id)
        if item is None:
            if not channel:
                return _comment_response(False, None, "item not in cache", pending=False)
            # A new DM thread has no root message yet. The channel/account are
            # enough for Discord to accept the first message.
            item = {
                "id": item_id,
                "source": "discord",
                "ref": {
                    "channel_id": str(channel),
                    "account": str(account),
                    "guild_id": str(guild_id),
                },
                "extra": {},
                "stats": {},
                "comment_count": 0,
            }
        adapter = adapters.get(item.get("source") or "")
        relay = self.config.setting("comments.relay_command", [])
        delivered = False
        pending = False
        value: dict[str, Any] | None = None
        if relay:
            try:
                value = self._relay_comment(item, body, reply_to, relay)
                delivered = True
            except Exception as exc:
                return _comment_response(False, None, f"comment relay failed: {_safe_error(exc)}", pending=False)
        elif adapter is not None:
            try:
                value = adapter.post_comment(item, body, self.config, reply_to, images=images)
                delivered = True
            except Exception as exc:
                can_comment = False
                try:
                    can_comment = (adapter.capabilities(self.config) or {}).get("comment") is True
                except Exception:
                    pass
                if can_comment:
                    return _comment_response(False, None, _safe_error(exc), pending=False)
                value = None
        if value is None:
            if not self.config.setting("comments.allow_local_outbox", True):
                return _comment_response(False, None, "this source cannot post comments and no relay is configured", pending=False)
            value = self._outbox_comment(item, body, reply_to)
            pending = True
        value = model.normalize_comment_value(value)
        self.store.add_thread_overlay(item_id, value)
        if not pending:
            self.store.put_own_comment(value)
        # Bump the root immediately so the feed and any open search reorder
        # it by newest activity without waiting for the next source fetch.
        try:
            extra = dict(item.get("extra") or {})
            extra["latest"] = {
                "id": str(value.get("id") or ""),
                "message_id": str((value.get("ref") or {}).get("message_id") or ""),
                "author": value.get("author") or {},
                "body": str(value.get("body") or "")[:240],
                "created_at": str(value.get("created_at") or model.iso()),
            }
            count = max(0, int(item.get("comment_count") or 0)) + 1
            stats_obj = dict(item.get("stats") or {})
            stats_obj["comments"] = count
            self.store.patch_item(item_id, {"extra": extra, "comment_count": count, "stats": stats_obj})
            # Keep a local snapshot of an item the reader replied to. The
            # source timeline may rotate it out of its cache, which used to
            # remove the whole conversation from the feed right after a reply.
            if item.get("stream_ids"):
                snapshot = dict(item)
                snapshot["extra"] = extra
                snapshot["comment_count"] = count
                snapshot["stats"] = stats_obj
                self.store.put_engaged_item(snapshot)
        except Exception:
            pass
        self.store.event(
            "comment",
            {
                "item_id": item_id,
                "comment_id": value.get("id", ""),
                "pending": pending,
                "source": item.get("source") or "",
            },
        )
        return _comment_response(True, value, "", pending=pending, delivered=delivered)

    def oauth_login(self, source_id: str) -> dict[str, Any]:
        provider = oauth.provider_for_source(str(source_id or ""))
        adapter = adapters.get(str(source_id or ""))
        if not provider or adapter is None:
            return {
                "schema": "lucid.social/auth",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "error": "this source has no browser sign-in",
            }
        try:
            value = oauth.login(provider, self.config)
        except oauth.OAuthError as exc:
            return {
                "schema": "lucid.social/auth",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "source": str(source_id),
                "oauth": True,
                "error": str(exc),
            }
        oauth.store_tokens(self.paths, provider, value)
        self.config = load(self.paths)
        try:
            configured, message = adapter.configured(self.config)
        except Exception as exc:
            configured, message = False, _safe_error(exc)
        return {
            "schema": "lucid.social/auth",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "source": str(source_id),
            "oauth": True,
            "configured": configured,
            "message": message,
            "credentials": str(self.paths.credentials),
            "cleared": False,
        }

    def _attach_local_posters(self, item: dict[str, Any], images: list[str]) -> None:
        """Use the pasted files for thumbnails instead of re-downloading them."""
        if not images:
            return
        media = item.get("media") or []
        videos = [entry for entry in media if isinstance(entry, dict) and entry.get("kind") == "video"]
        if not videos:
            return
        by_name = {Path(str(path)).name: str(path) for path in images if str(path).strip()}
        video_paths = [str(path) for path in images if re.search(r"\.(?:mp4|webm|mov|mkv|ogv|m4v)$", str(path), re.IGNORECASE)]
        used: set[str] = set()
        for entry in videos:
            if str(entry.get("thumbnail_url") or "") != "":
                continue
            name = str(entry.get("filename") or "")
            if name == "":
                name = str(entry.get("url") or "").split("?")[0].rsplit("/", 1)[-1]
            local = by_name.get(name, "")
            if local == "":
                local = next((path for path in video_paths if path not in used), "")
            if local == "":
                continue
            used.add(local)
            poster = self._file_poster(Path(local).expanduser().resolve().as_uri(), {"left": 1})
            if poster:
                entry["thumbnail_url"] = poster

    def dm(self, account: str = "", user_id: str = "") -> dict[str, Any]:
        """Find or create the direct-message channel with one Discord user."""
        adapter = adapters.get("discord")
        base = {
            "schema": "lucid.social/dm",
            "schema_version": model.SCHEMA_VERSION,
        }
        if adapter is None or not hasattr(adapter, "open_dm"):
            base.update({"ok": False, "error": "Discord is not available"})
            return base
        try:
            value = adapter.open_dm(str(user_id), self.config, account=str(account))
        except Exception as exc:
            base.update({"ok": False, "error": _safe_error(exc)})
            return base
        base.update({"ok": True})
        base.update(value)
        return base

    def send_message(
        self,
        channel_id: str,
        account: str,
        body: str,
        images: list[str] | None = None,
        guild_id: str = "",
    ) -> dict[str, Any]:
        body = str(body or "").strip()
        images = [str(value) for value in (images or []) if str(value).strip()]
        if not body and not images:
            return _comment_response(False, None, "message is empty", pending=False)
        adapter = adapters.get("discord")
        if adapter is None or not hasattr(adapter, "send_message"):
            return _comment_response(False, None, "Discord is not available", pending=False)
        try:
            value = adapter.send_message(str(channel_id), str(account), body, self.config, images)
        except Exception as exc:
            return _comment_response(False, None, _safe_error(exc), pending=False)
        ref = value.get("ref") or {}
        message_id = str(ref.get("message_id") or "")
        item = model.normalize_item(
            model.item(
                str(value.get("id") or f"discord/{channel_id}/{message_id}"),
                "discord",
                value.get("author") or model.author("", "", "", "", ""),
                value.get("body") or body,
                value.get("created_at") or model.utcnow(),
                url=f"https://discord.com/channels/{guild_id or '@me'}/{channel_id}/{message_id}",
                media_list=value.get("media") or [],
                stats_obj=model.stats(likes=None, comments=0),
                capabilities_obj=adapter.capabilities(self.config),
                stream_ids=[],
                ref={
                    "channel_id": str(channel_id),
                    "message_id": message_id,
                    "message_ids": [message_id],
                    "guild_id": str(guild_id or ref.get("guild_id") or ""),
                    "account": str(account),
                    "mine": True,
                },
            )
        )
        self._attach_local_posters(item, images)
        self.store.put_sent_item(item)
        response = _comment_response(True, value, "", pending=False, delivered=True)
        response["item"] = item
        return response

    def presence(self, source: str = "", account: str = "") -> dict[str, Any]:
        """Current gateway presence for a source, without touching the network."""
        source = str(source or "").strip()
        users: dict[str, str] = {}
        dms: dict[str, str] = {}
        live_ready = False
        if source == "discord":
            adapter = adapters.get("discord")
            slugs: list[str] = []
            if adapter is not None:
                if account:
                    slugs = [str(account)]
                else:
                    slugs = [
                        str(value.get("_slug") or "default")
                        for value in adapter._accounts(self.config)
                    ]
            active = {"online", "idle", "dnd"}
            for slug in slugs:
                state = live.presence(self.config.paths, slug)
                if float(state.get("ready_at") or 0) > 0:
                    live_ready = True
                for user_id, status in (state.get("users") or {}).items():
                    if not user_id:
                        continue
                    value = str(status or "").lower()
                    # Presence is per account/guild. An offline event from one
                    # account must not overwrite an online one from another.
                    if value in active or str(users.get(str(user_id)) or "") not in active:
                        users[str(user_id)] = value
                for channel_id, user_id in (state.get("dms") or {}).items():
                    if channel_id and user_id:
                        dms[str(channel_id)] = str(user_id)
        return {
            "schema": "lucid.social/presence",
            "schema_version": model.SCHEMA_VERSION,
            "source": source,
            "users": users,
            "dms": dms,
            "live": live_ready,
        }

    def contacts(self, source: str = "", account: str = "", guilds: Any = ()) -> dict[str, Any]:
        """Friends, followed people and selected server members."""
        source = str(source or "").strip()
        people: list[dict[str, Any]] = []
        if source == "discord":
            adapter = adapters.get("discord")
            if adapter is not None and hasattr(adapter, "contacts"):
                seen: set[str] = set()
                requests = [""] + [str(guild) for guild in (guilds or ()) if str(guild)]
                for guild_id in requests:
                    value = adapter.contacts(
                        self.config, account=account, guild_id=guild_id
                    )
                    for person in value.get("people") or []:
                        key = str(person.get("id") or "") + ":" + str(person.get("guild_id") or "")
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        people.append(person)
        elif source == "twitter":
            value = x_browser.contacts(self.config)
            people = value.get("people") or []
        return {
            "schema": "lucid.social/contacts",
            "schema_version": model.SCHEMA_VERSION,
            "source": source,
            "people": people,
        }

    def channels(
        self,
        include_streams: Any = (),
        exclude_streams: Any = (),
    ) -> dict[str, Any]:
        include = {str(value) for value in (include_streams or [])}
        exclude = {str(value) for value in (exclude_streams or [])}
        data = self.streams()
        adapter = adapters.get("discord")
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        errors: list[dict[str, Any]] = []
        for source in data.get("sources") or []:
            if source.get("id") != "discord" or adapter is None:
                continue
            for stream in source.get("streams") or []:
                stream_id = str(stream.get("id") or "")
                if not stream_id or stream_id in exclude or stream.get("configured") is False:
                    continue
                if stream.get("default_selected") is False and stream_id not in include:
                    continue
                try:
                    targets = adapter.targets(stream, self.config)
                except Exception as exc:
                    errors.append(model.source_error("discord", _safe_error(exc), stream_id=stream_id))
                    continue
                for target in targets:
                    key = (str(target.get("account") or ""), str(target.get("channel_id") or ""))
                    if not key[1] or key in seen:
                        continue
                    seen.add(key)
                    out.append(target)
        out.sort(key=lambda value: (str(value.get("subtitle") or ""), str(value.get("title") or "")))
        return {
            "schema": "lucid.social/channels",
            "schema_version": model.SCHEMA_VERSION,
            "generated_at": model.iso(),
            "channels": out,
            "errors": errors,
        }

    def _relay_comment(self, item: dict[str, Any], body: str, reply_to: str, command: Any) -> dict[str, Any]:
        if isinstance(command, str):
            command = shlex.split(command)
        request = {
            "schema": "lucid.social/comment-request",
            "schema_version": model.SCHEMA_VERSION,
            "action": "comment",
            "item": item,
            "body": body,
            "reply_to": reply_to or "",
            "created_at": model.iso(),
        }
        completed = subprocess.run(
            [str(part) for part in command],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.strip() or f"relay exited {completed.returncode}")
        try:
            response = json.loads(completed.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"relay returned invalid JSON: {exc}") from exc
        candidate = response.get("comment") if isinstance(response, dict) and "comment" in response else response
        if not isinstance(candidate, dict):
            raise RuntimeError("relay did not return a Comment object")
        return candidate

    def _outbox_comment(self, item: dict[str, Any], body: str, reply_to: str) -> dict[str, Any]:
        name = str(self.config.setting("comments.author_name", "You") or "You")
        handle = str(self.config.setting("comments.author_handle", "@you@lucid.local") or "")
        value = model.comment(
            f"{item.get('source', 'local')}/local-{int(time.time() * 1000)}",
            item["id"],
            model.author("you", handle, name),
            body,
            model.utcnow(),
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            pending=True,
            capabilities_obj=model.capabilities(like=False, comment=False),
            ref={"local": True},
        )
        path = self.store.outbox(
            {
                "schema": "lucid.social/comment-request",
                "schema_version": model.SCHEMA_VERSION,
                "action": "comment",
                "item_id": item["id"],
                "source": item.get("source") or "",
                "body": body,
                "reply_to": reply_to or "",
                "created_at": model.iso(),
                "comment": value,
            }
        )
        value["ref"]["outbox"] = str(path)
        return value

    def pending_comments(self, item_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for path in sorted((self.paths.state / "outbox").glob("*.json")):
            value = read_json(path)
            if not isinstance(value, dict) or value.get("item_id") != item_id:
                continue
            comment = value.get("comment")
            if isinstance(comment, dict):
                out.append(model.normalize_comment_value(comment))
        out.sort(key=lambda c: model.sort_key(c.get("created_at")))
        return out

    # ------------------------------------------------------------------- open
    def open_item(self, item_id: str) -> dict[str, Any]:
        item = self.store.find_item(item_id)
        if item is None:
            return {"schema": "lucid.social/open", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "item not in cache"}
        adapter = adapters.get(item.get("source") or "")
        if adapter is None:
            return {"schema": "lucid.social/open", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "unknown source"}
        try:
            opened = adapter.open_item(item, self.config)
        except Exception as exc:
            return {"schema": "lucid.social/open", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": _safe_error(exc)}
        return {"schema": "lucid.social/open", "schema_version": model.SCHEMA_VERSION, "ok": bool(opened), "url": item.get("url") or ""}

    # ------------------------------------------------------------------ media
    @staticmethod
    def _playable_fresh(value: str) -> bool:
        """A resolved CDN URL is short-lived and can be bound to one address.

        googlevideo URLs carry their own expiry and the address they were
        signed for. This host has an unreliable IPv6 route, so an IPv6-bound
        URL fails even though the resolve succeeded; ask again instead.
        """
        params: dict[str, str] = {}
        for part in urlsplit(str(value or "")).query.split("&"):
            if "=" in part:
                key, _, item = part.partition("=")
                params[key] = unquote(item)
        expire = str(params.get("expire") or "")
        if expire.isdigit() and int(expire) < time.time() + 300:
            return False
        address = str(params.get("ip") or "")
        if ":" in address:
            return False
        return True

    def _media_opens(self, url: str) -> bool:
        """Probe a stream with the same backend Qt plays through.

        ffmpeg resolves host names on its own, so an IPv6-only route that
        yt-dlp avoided still fails here. A short null-output decode is enough
        to tell.
        """
        if str(url or "").startswith("file://"):
            return True
        tool = shutil.which("ffmpeg")
        if not tool and Path("/usr/bin/ffmpeg").exists():
            tool = "/usr/bin/ffmpeg"
        if not tool:
            return True
        try:
            completed = subprocess.run(
                [tool, "-hide_banner", "-loglevel", "error", "-t", "0.2", "-i", url, "-f", "null", "-"],
                capture_output=True,
                timeout=25,
                check=False,
            )
        except Exception:
            return False
        return completed.returncode == 0

    def _download_playable(self, url: str, tool: str) -> str:
        """Download a stream yt-dlp can fetch but the player cannot open."""
        key = hashlib.sha1(str(url).encode("utf-8")).hexdigest()[:20]
        folder = self.store.paths.cache / "media" / "files"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return ""
        cutoff = time.time() - 7 * 86400
        for stale in folder.glob("*"):
            try:
                if stale.is_file() and stale.stat().st_mtime < cutoff:
                    stale.unlink()
            except OSError:
                pass
        for existing in sorted(folder.glob(key + ".*")):
            if existing.is_file() and existing.stat().st_size > 0:
                return existing.as_uri()
        target = folder / (key + ".%(ext)s")
        try:
            completed = subprocess.run(
                [
                    tool,
                    "-4",
                    "-f",
                    "best[ext=mp4][height<=720]/best[height<=720]/best",
                    "--no-playlist",
                    "--no-warnings",
                    "--socket-timeout",
                    "15",
                    "--max-filesize",
                    "600M",
                    "-o",
                    str(target),
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
        except Exception:
            return ""
        if completed.returncode != 0:
            return ""
        for existing in sorted(folder.glob(key + ".*")):
            if existing.is_file() and existing.stat().st_size > 0:
                return existing.as_uri()
        return ""

    def _spotify_meta(self, url: str) -> dict[str, str]:
        try:
            text = http.get_text(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
                retries=0,
            )
        except Exception:
            return {}
        title = ""
        description = ""
        artist = ""
        for match in re.finditer(r"<meta\b[^>]*>", text[:800000], re.IGNORECASE):
            tag = match.group(0)
            prop = re.search(r'(?:property|name)\s*=\s*"([^"]+)"', tag)
            content = re.search(r'content\s*=\s*"([^"]*)"', tag)
            if not prop or not content:
                continue
            key = prop.group(1).lower()
            value = html_unescape(content.group(1))
            if key == "og:title" and not title:
                title = value
            elif key == "og:description" and not description:
                description = value
            elif key == "music:musician_description" and not artist:
                artist = value
        if not artist and description:
            artist = description.split("·", 1)[0].strip()
        return {"title": title, "artist": artist}

    def _resolve_youtube_search(self, query: str) -> str:
        tool = os.environ.get("LUCID_YTDLP") or shutil.which("yt-dlp")
        if not tool and Path("/usr/bin/yt-dlp").exists():
            tool = "/usr/bin/yt-dlp"
        if not tool or not str(query or "").strip():
            return ""
        try:
            found = subprocess.run(
                [tool, "-4", "--no-playlist", "--no-warnings", "--get-id", f"ytsearch1:{query}"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except Exception:
            return ""
        video = next((line.strip() for line in found.stdout.splitlines() if re.match(r"^[A-Za-z0-9_-]{6,}$", line.strip())), "")
        if not video:
            return ""
        return self._download_playable(f"https://www.youtube.com/watch?v={video}", tool)

    def _resolve_spotify(self, url: str) -> dict[str, Any]:
        """Fetch a Spotify track through spotdl's public metadata/matching.

        Spotify's own stream is DRM-protected, so the only way to play it in
        Qt is a downloaded copy. Keep the file beside other media and reuse it
        on the next click. If spotdl cannot match the track, the caller still
        has the rich embed and can open Spotify itself.
        """
        tool = os.environ.get("LUCID_SPOTDL") or shutil.which("spotdl")
        if not tool:
            local = Path.home() / ".local" / "bin" / "spotdl"
            if local.exists():
                tool = str(local)
        if not tool:
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "spotdl is not installed"}
        key = hashlib.sha1(("spotify:" + url).encode("utf-8")).hexdigest()[:20]
        folder = self.store.paths.cache / "media" / "files"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "media cache is not writable"}
        for existing in folder.glob(key + ".*"):
            if existing.is_file() and existing.suffix.lower() in (".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav") and existing.stat().st_size > 0:
                return {
                    "schema": "lucid.social/media",
                    "schema_version": model.SCHEMA_VERSION,
                    "ok": True,
                    "url": existing.as_uri(),
                    "source_url": url,
                    "cached": True,
                }
        try:
            completed = subprocess.run(
                [
                    tool,
                    "download",
                    url,
                    "--format",
                    "mp3",
                    "--bitrate",
                    "192k",
                    "--output",
                    str(folder / (key + ".{output-ext}")),
                    "--overwrite",
                    "force",
                    "--simple-tui",
                    "--log-level",
                    "ERROR",
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except Exception as exc:
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": _safe_error(exc)}
        for existing in folder.glob(key + ".*"):
            if existing.is_file() and existing.suffix.lower() in (".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav") and existing.stat().st_size > 0:
                return {
                    "schema": "lucid.social/media",
                    "schema_version": model.SCHEMA_VERSION,
                    "ok": True,
                    "url": existing.as_uri(),
                    "source_url": url,
                    "cached": False,
                }
        message = (completed.stderr or completed.stdout or "spotdl could not fetch this track").strip()
        meta = self._spotify_meta(url)
        query = " ".join(part for part in (meta.get("artist", ""), meta.get("title", "")) if part).strip()
        local = self._resolve_youtube_search(query)
        if local:
            return {
                "schema": "lucid.social/media",
                "schema_version": model.SCHEMA_VERSION,
                "ok": True,
                "url": local,
                "source_url": url,
                "cached": False,
            }
        return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": message[:500]}

    def resolve_image(self, url: str) -> dict[str, Any]:
        """Return a Qt-readable URL for an image the widget failed to decode.

        QML only calls this after an image error, so the download and any
        conversion happen at most once per URL; ``images.decodable`` reuses its
        cached local file afterwards.
        """
        url = str(url or "").strip()
        if url == "":
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "missing url"}
        rewritten = images.resizer_format(url)
        converted = images.decodable(
            self.config,
            rewritten,
            animated=rewritten.split("?", 1)[0].lower().endswith(".gif"),
        )
        if converted and converted != url:
            return {
                "schema": "lucid.social/media",
                "schema_version": model.SCHEMA_VERSION,
                "ok": True,
                "url": converted,
                "source_url": url,
                "cached": converted.startswith("file://"),
            }
        return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "image does not need conversion", "source_url": url}

    def resolve_media(self, url: str, *, refresh: bool = False) -> dict[str, Any]:
        """Resolve a watch page to a URL the Qt media player can open.

        YouTube's API/RSS never exposes a progressive file. On click (not in
        the feed path) we ask yt-dlp for one and cache the short-lived URL.
        Spotify goes through spotdl because its stream is DRM-protected.
        """
        url = str(url or "").strip()
        if url == "":
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "missing url"}
        host = (urlsplit(url).hostname or "").lower()
        youtube = _youtube_id(url)
        if youtube:
            url = f"https://www.youtube.com/watch?v={youtube}"
        if _host_is(host, ("spotify.com",)):
            cached = None if refresh else self.store.media(url, max_age=14 * 86400)
            if cached and cached.get("playable") and str(cached["playable"]).startswith("file://") and os.path.exists(urlsplit(str(cached["playable"])).path):
                return {
                    "schema": "lucid.social/media",
                    "schema_version": model.SCHEMA_VERSION,
                    "ok": True,
                    "url": str(cached["playable"]),
                    "source_url": url,
                    "cached": True,
                }
            value = self._resolve_spotify(url)
            if value.get("ok"):
                try:
                    self.store.put_media(url, str(value["url"]), verified=True)
                except Exception:
                    pass
            return value
        cached = None if refresh else self.store.media(url, max_age=7 * 86400)
        if cached and cached.get("playable"):
            playable = str(cached["playable"])
            usable = self._playable_fresh(playable)
            if usable and playable.startswith("file://"):
                usable = os.path.exists(urlsplit(playable).path)
            if usable and not playable.startswith("file://"):
                # Older entries were never probed by the player backend.
                verified = float(cached.get("verified_at") or 0)
                if time.time() - verified > 600:
                    usable = self._media_opens(playable)
                    if usable:
                        try:
                            self.store.put_media(url, playable, verified=True)
                        except Exception:
                            pass
            if usable:
                return {
                    "schema": "lucid.social/media",
                    "schema_version": model.SCHEMA_VERSION,
                    "ok": True,
                    "url": playable,
                    "source_url": url,
                    "cached": True,
                }
        tool = os.environ.get("LUCID_YTDLP") or shutil.which("yt-dlp")
        if not tool and Path("/usr/bin/yt-dlp").exists():
            tool = "/usr/bin/yt-dlp"
        if not tool:
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "yt-dlp is not installed"}
        try:
            completed = subprocess.run(
                [
                    tool,
                    "-4",
                    "-f",
                    "best[ext=mp4][height<=720]/best[height<=720]/best",
                    "--no-playlist",
                    "--no-warnings",
                    "--socket-timeout",
                    "15",
                    "--get-url",
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
        except Exception as exc:
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": _safe_error(exc)}
        if completed.returncode != 0:
            return {
                "schema": "lucid.social/media",
                "schema_version": model.SCHEMA_VERSION,
                "ok": False,
                "error": (completed.stderr or "yt-dlp could not resolve this video").strip()[:500],
            }
        playable = next((line.strip() for line in completed.stdout.splitlines() if line.strip().startswith("http")), "")
        if playable == "":
            return {"schema": "lucid.social/media", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "yt-dlp returned no playable URL"}
        if not self._media_opens(playable):
            # The resolver and the player do not share a network stack: a
            # googlevideo URL can be bound to an address ffmpeg cannot reach.
            # Keep a local copy in that case so opening still works.
            local = self._download_playable(url, tool)
            if local == "":
                return {
                    "schema": "lucid.social/media",
                    "schema_version": model.SCHEMA_VERSION,
                    "ok": False,
                    "error": "the video stream is unreachable from the player",
                }
            playable = local
        self.store.put_media(url, playable)
        return {
            "schema": "lucid.social/media",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "url": playable,
            "source_url": url,
            "cached": False,
        }

    def follow(self, source: str, handle: str, on: bool) -> dict[str, Any]:
        source = str(source or "").strip()
        handle = str(handle or "").strip().lstrip("@")
        if source == "twitter":
            value = x_browser.set_follow(self.config, handle, bool(on))
            return {
                "schema": "lucid.social/follow",
                "schema_version": model.SCHEMA_VERSION,
                "ok": bool(value.get("ok")),
                "following": bool(value.get("following")),
                "profile": value.get("profile") or {},
                "error": str(value.get("error") or ""),
            }
        if source == "bluesky":
            adapter = adapters.get("bluesky")
            value = adapter.follow(handle, self.config, bool(on)) if adapter is not None else {"ok": False, "error": "Bluesky is not configured"}
            return {
                "schema": "lucid.social/follow",
                "schema_version": model.SCHEMA_VERSION,
                "ok": bool(value.get("ok")),
                "following": bool(value.get("following")),
                "error": str(value.get("error") or ""),
            }
        return {
            "schema": "lucid.social/follow",
            "schema_version": model.SCHEMA_VERSION,
            "ok": False,
            "following": False,
            "error": "follow is not available for this source",
        }

    # ------------------------------------------------------------------ doctor
    def doctor(self) -> dict[str, Any]:
        streams = self.streams(refresh=True)
        sources = []
        for source in streams.get("sources") or []:
            sources.append(
                {
                    "id": source.get("id"),
                    "title": source.get("title"),
                    "configured": source.get("configured"),
                    "message": source.get("message"),
                    "streams": len(source.get("streams") or []),
                }
            )
        return {
            "schema": "lucid.social/doctor",
            "schema_version": model.SCHEMA_VERSION,
            "config_path": str(self.config.loaded_from or self.paths.config),
            "config_found": self.config.loaded_from is not None,
            "cache_dir": str(self.paths.cache),
            "state_dir": str(self.paths.state),
            "sources": sources,
            "errors": streams.get("errors") or [],
            "cached_streams": len(self.store.all_item_caches()),
        }

    def config_dump(self) -> dict[str, Any]:
        """Config with secrets removed, safe to print in diagnostics."""
        return _redact(self.config.data)

    def schema_dump(self) -> dict[str, Any]:
        repo = self.paths.repo
        out: dict[str, Any] = {"schema_version": model.SCHEMA_VERSION}
        for name in ("feed", "streams", "thread", "comment-request", "emojis", "gifs"):
            path = repo / "schema" / f"{name}.schema.json"
            out[name] = read_json(path, {})
            out[name + "_path"] = str(path)
        return out


def _comment_response(ok: bool, comment: dict[str, Any] | None, error: str, *, pending: bool, delivered: bool = False) -> dict[str, Any]:
    return {
        "schema": "lucid.social/comment",
        "schema_version": model.SCHEMA_VERSION,
        "ok": bool(ok),
        "comment": comment,
        "pending": bool(pending),
        "delivered": bool(delivered),
        "error": error,
    }


def _notification_text(item: dict[str, Any]) -> tuple[str, str]:
    names = {
        "hackernews": "Hacker News",
        "bluesky": "Bluesky",
        "twitter": "X",
        "youtube": "YouTube",
        "nexusmods": "Nexus Mods",
        "discord": "Discord",
    }
    source_id = str(item.get("source") or "")
    extra = item.get("extra") or {}
    latest = extra.get("latest") if source_id == "discord" else None
    if isinstance(latest, dict) and (latest.get("body") or latest.get("author")):
        author = latest.get("author") or {}
        who = str(author.get("display_name") or author.get("handle") or "Someone")
        source = str(
            item.get("source_title")
            or names.get(source_id, "")
            or source_id
            or "Lucid Social"
        )
        title = " ".join(str(latest.get("body") or "").split())
        text = ""
    else:
        author = item.get("author") or {}
        who = str(author.get("display_name") or author.get("handle") or "Someone")
        source = str(
            item.get("source_title")
            or names.get(source_id, "")
            or source_id
            or "Lucid Social"
        )
        title = " ".join(str(item.get("title") or "").split())
        text = " ".join(str(item.get("body") or "").split())
        if not title:
            title = text[:100] or "New post"
            text = ""
        elif text:
            text = text[:140]
    if len(title) > 110:
        title = title[:107] + "…"
    if len(text) > 160:
        text = text[:157] + "…"
    body = who + " · " + source
    if text:
        body += "\n" + text
    return title, body


def _safe_error(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    # Never echo a token even if a remote service reflects it in an error body.
    for marker in ("Bearer ", "Bot ", "apikey=", "key="):
        if marker in text:
            text = text.split(marker, 1)[0] + marker.strip() + " [redacted]"
    return text[:500]


def _redact(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: _redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v, key) for v in value]
    if any(word in key.lower() for word in ("token", "password", "secret", "api_key")):
        return "[redacted]" if value else ""
    return value
