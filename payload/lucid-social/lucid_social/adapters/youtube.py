"""YouTube.

Two access paths, deliberately separated:

* RSS feeds (no key) for a channel or playlist's newest uploads.
* Data API v3 (key) for trending, search, exact durations, stats and comments.

Posting comments requires OAuth and is left to the Lucid commenting relay; the
adapter reports comment capability as false and still displays the thread.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from .. import http, model, oauth
from ..config import Config
from ..util import first_sentence
from .base import Adapter, AdapterError

API = "https://www.googleapis.com/youtube/v3"
RSS_CHANNEL = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
RSS_PLAYLIST = "https://www.youtube.com/feeds/videos.xml?playlist_id={}"
WATCH = "https://www.youtube.com/watch?v={}"
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}
DURATION_RE = re.compile(r"^P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


class YouTubeAdapter(Adapter):
    id = "youtube"
    title = "YouTube"
    glyph = "movie"
    auth = "none for RSS; browser sign-in (OAuth 2.0) or API key for the Data API"
    homepage = "https://www.youtube.com"
    description = "Channel and playlist uploads over RSS, enriched with the Data API when signed in or a key is set."
    docs = "docs/SOURCES.md#youtube"
    oauth = {
        "provider": "youtube",
        "label": "Sign in with Google",
        "help": "One-time app setup: add the OAuth client ID below, then sign in.",
    }
    auth_fields = [
        {"key": "client_id", "label": "OAuth app client ID", "secret": False, "required": False, "placeholder": "From Google Cloud Console", "help": "Create an OAuth desktop client at console.cloud.google.com with redirect URI http://127.0.0.1:17655/callback. You can also set [oauth.youtube].client_id."},
        {"key": "client_secret", "label": "OAuth app client secret", "secret": True, "required": False, "placeholder": "From Google Cloud Console", "help": "Required for the desktop client."},
        {"key": "api_key", "label": "Data API key", "secret": True, "required": False, "placeholder": "AIza…", "help": "Optional fallback for trending, search, durations, stats and comments. Channel RSS works without it."},
    ]

    def _key(self, config: Config) -> str:
        return str(config.source(self.id).get("api_key") or "").strip()

    def _token(self, config: Config) -> str:
        return oauth.access_token("youtube", config)

    def _api_ready(self, config: Config) -> bool:
        return bool(self._token(config) or self._key(config))

    def configured(self, config: Config) -> tuple[bool, str]:
        source = config.source(self.id)
        if oauth.has_token("youtube", config):
            return True, "RSS + signed-in Data API"
        key = self._key(config)
        if key:
            return True, "RSS + Data API"
        if source.get("channels") or source.get("playlists"):
            return True, "RSS only — sign in or add an API key for trending, stats and comments"
        return False, "add an OAuth client ID and sign in, or add an API key"

    def capabilities(self, config: Config) -> dict[str, bool]:
        return model.capabilities(like=False, comment=False, share=True, media=True)

    def _channel(self, value: Any) -> tuple[str, str]:
        if isinstance(value, dict):
            return str(value.get("id") or "").strip(), str(value.get("title") or "").strip()
        return str(value or "").strip(), ""

    def streams(self, config: Config) -> list[dict[str, Any]]:
        source = config.source(self.id)
        api_ready = self._api_ready(config)
        out: list[dict[str, Any]] = []
        if api_ready:
            out.append(self.stream("trending", "Trending", subtitle="Most popular right now", kind="hot", glyph="movie"))
        for value in source.get("channels") or []:
            channel_id, title = self._channel(value)
            if not channel_id:
                continue
            out.append(
                self.stream(
                    f"channel_{channel_id}",
                    title or channel_id,
                    subtitle="Channel uploads",
                    kind="channel",
                    glyph="movie",
                    extra={"channel_id": channel_id},
                )
            )
        for value in source.get("playlists") or []:
            playlist_id, title = self._channel(value)
            if not playlist_id:
                continue
            out.append(
                self.stream(
                    f"playlist_{playlist_id}",
                    title or playlist_id,
                    subtitle="Playlist",
                    kind="playlist",
                    glyph="playlist_play",
                    extra={"playlist_id": playlist_id},
                )
            )
        for query in source.get("searches") or []:
            query = str(query).strip()
            if not query:
                continue
            out.append(
                self.stream(
                    f"search_{_slug(query)}",
                    f"Search: {query}",
                    subtitle="Newest videos",
                    kind="search",
                    glyph="search",
                    configured=api_ready,
                    extra={"query": query},
                )
            )
        return out

    def fetch(self, stream: dict[str, Any], config: Config, limit: int = 40, before: str = "", before_id: str = "") -> list[dict[str, Any]]:
        name = stream["id"].split("/", 1)[-1]
        extra = stream.get("extra") or {}
        api_ready = self._api_ready(config)
        if name == "trending":
            return self._from_api_videos(self._api("videos", {"part": "snippet,statistics,contentDetails", "chart": "mostPopular", "maxResults": limit}, config), stream, config)
        if name.startswith("channel_"):
            channel_id = extra.get("channel_id") or name[len("channel_"):]
            return self._from_rss(RSS_CHANNEL.format(http.quote(channel_id)), stream, config, limit)
        if name.startswith("playlist_"):
            playlist_id = extra.get("playlist_id") or name[len("playlist_"):]
            return self._from_rss(RSS_PLAYLIST.format(http.quote(playlist_id)), stream, config, limit)
        if name.startswith("search_"):
            query = extra.get("query") or ""
            if not api_ready:
                return []
            data = self._api(
                "search",
                {"part": "snippet", "type": "video", "order": "date", "maxResults": limit, "q": query},
                config,
            )
            ids = [entry.get("id", {}).get("videoId") for entry in data.get("items") or [] if entry.get("id")]
            return self._videos_by_id([i for i in ids if i], stream, config, limit)
        return []

    def _api(self, path: str, params: dict[str, Any], config: Config) -> dict[str, Any]:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        token = self._token(config)
        headers: dict[str, str] = {}
        if token:
            params.pop("key", None)
            headers["Authorization"] = f"Bearer {token}"
        else:
            key = self._key(config)
            if not key and not params.get("key"):
                raise AdapterError("YouTube sign-in or API key is required")
            if key:
                params["key"] = key
        return http.get_json(f"{API}/{path}?{http.qs(params)}", headers=headers)

    def _videos_by_id(self, ids: list[str], stream: dict[str, Any], config: Config, limit: int) -> list[dict[str, Any]]:
        if not self._api_ready(config) or not ids:
            return []
        data = self._api(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(ids[:50]),
                "maxResults": min(50, limit),
            },
            config,
        )
        return self._from_api_videos(data, stream, config)

    def _from_api_videos(self, data: dict[str, Any], stream: dict[str, Any], config: Config) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for value in data.get("items") or []:
            snippet = value.get("snippet") or {}
            stats = value.get("statistics") or {}
            thumbs = snippet.get("thumbnails") or {}
            best = thumbs.get("maxres") or thumbs.get("high") or thumbs.get("medium") or {}
            vid = value.get("id")
            if not vid:
                continue
            out.append(
                model.item(
                    f"{self.id}/{vid}",
                    self.id,
                    model.author(
                        snippet.get("channelId") or "",
                        snippet.get("channelTitle") or "",
                        snippet.get("channelTitle") or "",
                        "",
                        f"https://www.youtube.com/channel/{snippet.get('channelId', '')}",
                    ),
                    snippet.get("description") or "",
                    snippet.get("publishedAt"),
                    title=snippet.get("title") or "",
                    url=WATCH.format(vid),
                    media_list=[
                        model.media(
                            "video",
                            WATCH.format(vid),
                            thumbnail_url=best.get("url") or "",
                            width=best.get("width"),
                            height=best.get("height"),
                            duration_ms=_duration_ms((value.get("contentDetails") or {}).get("duration") or ""),
                            title=snippet.get("title") or "",
                            external_url=WATCH.format(vid),
                        )
                    ],
                    stats_obj=model.stats(
                        likes=stats.get("likeCount"),
                        comments=stats.get("commentCount"),
                        reposts=None,
                        score=stats.get("viewCount"),
                    ),
                    capabilities_obj=self.capabilities(config),
                    stream_ids=[stream["id"]],
                    ref={"video_id": vid},
                    extra={"external_embed": True, "views": stats.get("viewCount")},
                )
            )
        return out

    def _from_rss(self, url: str, stream: dict[str, Any], config: Config, limit: int) -> list[dict[str, Any]]:
        raw = http.get_bytes(url)
        root = ET.fromstring(raw)
        entries = root.findall("atom:entry", NS)[:limit]
        ids = [entry.findtext("yt:videoId", default="", namespaces=NS) for entry in entries]
        enriched: dict[str, dict[str, Any]] = {}
        if self._api_ready(config) and ids:
            data = self._api(
                "videos",
                {"part": "statistics,contentDetails", "id": ",".join(ids), "maxResults": min(50, len(ids))},
                config,
            )
            for value in data.get("items") or []:
                enriched[str(value.get("id"))] = value
        out: list[dict[str, Any]] = []
        for entry in entries:
            vid = entry.findtext("yt:videoId", default="", namespaces=NS)
            if not vid:
                continue
            title = entry.findtext("atom:title", default="", namespaces=NS)
            published = entry.findtext("atom:published", default="", namespaces=NS)
            author_name = entry.findtext("atom:author/atom:name", default="", namespaces=NS)
            channel_id = entry.findtext("yt:channelId", default="", namespaces=NS)
            group = entry.find("media:group", NS)
            description = ""
            thumbnail = ""
            views = None
            if group is not None:
                description = group.findtext("media:description", default="", namespaces=NS)
                thumb = group.find("media:thumbnail", NS)
                if thumb is not None:
                    thumbnail = thumb.get("url") or ""
                stat_node = group.find("media:community/media:statistics", NS)
                views = stat_node.get("views") if stat_node is not None else None
            extra = enriched.get(vid) or {}
            stats = extra.get("statistics") or {}
            duration = (extra.get("contentDetails") or {}).get("duration") or ""
            out.append(
                model.item(
                    f"{self.id}/{vid}",
                    self.id,
                    model.author(
                        channel_id,
                        author_name,
                        author_name,
                        "",
                        f"https://www.youtube.com/channel/{channel_id}",
                    ),
                    description or first_sentence(title),
                    published,
                    title=title,
                    url=WATCH.format(vid),
                    media_list=[
                        model.media(
                            "video",
                            WATCH.format(vid),
                            thumbnail_url=thumbnail,
                            width=1280,
                            height=720,
                            duration_ms=_duration_ms(duration),
                            title=title,
                            external_url=WATCH.format(vid),
                        )
                    ],
                    stats_obj=model.stats(
                        likes=stats.get("likeCount"),
                        comments=stats.get("commentCount"),
                        reposts=None,
                        score=stats.get("viewCount") or views,
                    ),
                    capabilities_obj=self.capabilities(config),
                    stream_ids=[stream["id"]],
                    ref={"video_id": vid},
                    extra={"external_embed": True, "views": stats.get("viewCount") or views},
                )
            )
        return out

    def thread(self, item: dict[str, Any], config: Config, limit: int = 60) -> list[dict[str, Any]]:
        vid = (item.get("ref") or {}).get("video_id")
        if not self._api_ready(config) or not vid:
            return []
        data = self._api(
            "commentThreads",
            {"part": "snippet,replies", "videoId": vid, "maxResults": min(50, limit), "order": "relevance"},
            config,
        )
        out: list[dict[str, Any]] = []
        for entry in data.get("items") or []:
            top = ((entry.get("snippet") or {}).get("topLevelComment") or {})
            out.extend(self._comment(top, item, 0, item["id"]))
            for reply in ((entry.get("replies") or {}).get("comments") or []):
                if len(out) >= limit:
                    break
                out.extend(self._comment(reply, item, 1, top.get("id") or item["id"]))
            if len(out) >= limit:
                break
        return out[:limit]

    def _comment(self, value: dict[str, Any], item: dict[str, Any], depth: int, parent: str) -> list[dict[str, Any]]:
        snippet = value.get("snippet") or {}
        if not value.get("id"):
            return []
        author = model.author(
            (snippet.get("authorChannelId") or {}).get("value") if isinstance(snippet.get("authorChannelId"), dict) else "",
            snippet.get("authorDisplayName") or "",
            snippet.get("authorDisplayName") or "",
            snippet.get("authorProfileImageUrl") or "",
            snippet.get("authorChannelUrl") or "",
        )
        return [
            model.comment(
                f"{self.id}/{value['id']}",
                item["id"],
                author,
                snippet.get("textOriginal") or snippet.get("textDisplay") or "",
                snippet.get("publishedAt"),
                parent_id=parent,
                depth=depth,
                url=f"https://www.youtube.com/watch?v={(item.get('ref') or {}).get('video_id', '')}&lc={value['id']}",
                stats_obj=model.stats(likes=snippet.get("likeCount"), comments=None),
                capabilities_obj=model.capabilities(like=False, comment=False),
                ref={"comment_id": value["id"]},
            )
        ]


def _duration_ms(value: str) -> int | None:
    match = DURATION_RE.match(value or "")
    if not match:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    total = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    return total * 1000 if total else None


def _slug(value: str) -> str:
    keep = "".join(ch if ch.isalnum() else "-" for ch in value)
    return "-".join(part for part in keep.split("-") if part)[:48] or "x"
