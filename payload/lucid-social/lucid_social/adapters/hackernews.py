"""Hacker News, through the public Firebase and Algolia APIs.

No key, no account, no scraping.  The score-filtered "new" stream uses
Algolia's date-ordered search so one request returns the newest stories above
the threshold, instead of scanning hundreds of zero-score submissions.  HN has
no public write API, so the card can
read, open and share but cannot like or reply here.  A future Lucid commenting
relay can still accept the outbox entry; the service reports the capability as
false so the UI does not promise something the source cannot do.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from .. import http, model
from ..config import Config
from ..store import read_json, write_json
from ..util import strip_html
from .base import Adapter, AdapterError

BASE = "https://hacker-news.firebaseio.com/v0"
ALGOLIA = "https://hn.algolia.com/api/v1/search_by_date"
WEB = "https://news.ycombinator.com/item?id="
# The scored "new" stream keeps a whole day of stories in its cache, so older
# posts are still available after they leave the newest few. Algolia's
# date-ordered search can return the entire day in one request.
PREFETCH_SECONDS = 86400
PREFETCH_LIMIT = 1000
PREFETCH_ATTRIBUTES = "objectID,title,url,author,story_text,comment_text,story_id,story_title,created_at_i,num_comments,points"
# Link previews are a best-effort extra: fetch only the current page's first
# few external links, cache each result on disk, and never block the feed on a
# slow site.
LINK_EMBED_MAX = 12
LINK_EMBED_TTL = 6 * 60 * 60
LINK_EMBED_FAIL_TTL = 30 * 60
LINK_EMBED_TIMEOUT = 8.0

LISTS = {
    "front_page": ("topstories", "Front page", "The stories everyone is arguing about", "hot"),
    "new": ("newstories", "New", "Everything as it arrives", "new"),
    "best": ("beststories", "Best", "The highest-scoring recent stories", "top"),
    "ask": ("askstories", "Ask HN", "Questions put to the room", "feed"),
    "show": ("showstories", "Show HN", "Things people made", "feed"),
    "jobs": ("jobstories", "Jobs", "Who is hiring", "feed"),
}


def to_auth(href: str) -> str:
    query = parse_qs(urlsplit(href).query)
    return str((query.get("auth") or [""])[0])


class _LinkMeta(HTMLParser):
    """Collect the head metadata a link preview needs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        values = {str(key).lower(): str(value) for key, value in attrs if key and value is not None}
        if name == "meta":
            key = (values.get("property") or values.get("name") or values.get("itemprop") or "").strip().lower()
            content = values.get("content")
            if key and content is not None:
                self.meta.setdefault(key, content)
        elif name == "link":
            rel = values.get("rel", "").lower().split()
            href = values.get("href")
            if href and "image_src" in rel:
                self.meta.setdefault("image_src", href)
        elif name == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def _first(meta: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = str(meta.get(key) or "").strip()
        if value:
            return value
    return ""


def _absolute(page_url: str, value: str) -> str:
    value = html_lib.unescape(str(value or "").strip())
    if not value or value.startswith(("data:", "javascript:")):
        return ""
    return urljoin(page_url, value)


def _public_url(url: str) -> bool:
    parts = urlsplit(str(url or ""))
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").strip().lower()
    if not host or host == "localhost":
        return False
    if re.match(r"^(127\.|10\.|0\.|169\.254\.|192\.168\.)", host):
        return False
    if re.match(r"^172\.(1[6-9]|2[0-9]|3[01])\.", host):
        return False
    if host in ("::1",):
        return False
    return True


def _direct_media(url: str) -> list[dict[str, Any]]:
    path = urlsplit(url).path.lower()
    if re.search(r"\.(png|jpe?g|gif|webp|avif)$", path):
        return [model.media("image", url, thumbnail_url=url, external_url=url, title=url)]
    if re.search(r"\.(mp4|webm|mov|mkv|ogv)$", path):
        return [model.media("video", url, external_url=url, title=url)]
    return []


def _embed_from_html(page_url: str, text: str) -> dict[str, Any]:
    """Best-effort Open Graph / Twitter-card extraction for one page."""
    parser = _LinkMeta()
    try:
        parser.feed(str(text or ""))
    except Exception:
        pass
    meta = parser.meta
    title = _first(meta, "og:title", "twitter:title") or parser.title.strip()
    description = _first(meta, "og:description", "twitter:description", "description")
    image = _absolute(page_url, _first(meta, "og:image:secure_url", "og:image:url", "og:image", "twitter:image:src", "twitter:image", "image_src"))
    video = _absolute(page_url, _first(meta, "og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"))
    video_type = _first(meta, "og:video:type", "twitter:player:stream:content_type")
    image_width = _first(meta, "og:image:width", "twitter:image:width")
    image_height = _first(meta, "og:image:height", "twitter:image:height")
    video_width = _first(meta, "og:video:width")
    video_height = _first(meta, "og:video:height")
    host = (urlsplit(page_url).hostname or "").lower()
    known_video_page = any(host == value or host.endswith("." + value) for value in (
        "youtube.com", "music.youtube.com", "youtu.be", "vimeo.com", "twitch.tv", "streamable.com",
    ))
    known_audio_page = any(host == value or host.endswith("." + value) for value in (
        "open.spotify.com", "spotify.com", "soundcloud.com", "bandcamp.com", "mixcloud.com",
    ))
    direct_video = bool(video and (video_type.lower().startswith("video/") or re.search(r"\.(mp4|webm|mov|mkv|ogv)(?:[?#]|$)", video, re.IGNORECASE)))

    media: list[dict[str, Any]] = []
    if known_audio_page:
        media.append(
            model.media(
                "audio",
                page_url,
                thumbnail_url=image,
                width=int(image_width) if image_width.isdigit() else None,
                height=int(image_height) if image_height.isdigit() else None,
                title=title,
                alt=description,
                external_url=page_url,
            )
        )
    elif video and (direct_video or known_video_page):
        media.append(
            model.media(
                "video",
                video if direct_video else page_url,
                thumbnail_url=image,
                width=int(video_width) if video_width.isdigit() else (int(image_width) if image_width.isdigit() else None),
                height=int(video_height) if video_height.isdigit() else (int(image_height) if image_height.isdigit() else None),
                mime=video_type,
                title=title,
                alt=description,
                external_url=page_url,
            )
        )
    elif image:
        media.append(
            model.media(
                "image",
                image,
                thumbnail_url=image,
                width=int(image_width) if image_width.isdigit() else None,
                height=int(image_height) if image_height.isdigit() else None,
                title=title,
                alt=description,
                external_url=page_url,
            )
        )
    return {"title": title, "description": description, "media": media}


class HackerNewsAdapter(Adapter):
    id = "hackernews"
    title = "Hacker News"
    glyph = "public"
    auth = "username/password"
    homepage = "https://news.ycombinator.com"
    description = "Stories, scores and comment trees from the public HN API."
    docs = "docs/SOURCES.md#hacker-news"
    auth_fields = [
        {
            "key": "username",
            "label": "Username",
            "secret": False,
            "required": False,
            "placeholder": "your HN username",
            "help": "Optional. Used only to log in for comments; reading works without it.",
        },
        {
            "key": "password",
            "label": "Password",
            "secret": True,
            "required": False,
            "placeholder": "HN password",
            "help": "Optional. The first successful login stores the session cookie; the password stays in credentials.toml (0600).",
        },
        {
            "key": "users",
            "label": "Users",
            "secret": False,
            "required": False,
            "placeholder": "pg, dang",
            "help": "Optional HN usernames to follow, in addition to your own submissions.",
        },
    ]

    def configured(self, config: Config) -> tuple[bool, str]:
        return True, ""

    def capabilities(self, config: Config) -> dict[str, bool]:
        source = config.source(self.id) if config is not None else {}
        can_write = bool(
            str(source.get("session") or "").strip()
            or (str(source.get("username") or "").strip() and str(source.get("password") or ""))
        )
        return model.capabilities(like=can_write, comment=can_write, share=True, media=False)

    def streams(self, config: Config) -> list[dict[str, Any]]:
        source = config.source(self.id)
        out = []
        wanted = source.get("streams") or list(LISTS)
        minimum = int(source.get("min_new_score", 7) or 0)
        for name in wanted:
            if name not in LISTS:
                continue
            _, title, subtitle, kind = LISTS[name]
            if name == "new" and minimum > 0:
                subtitle = f"Newest stories with {minimum}+ points"
            out.append(self.stream(name, title, subtitle=subtitle, kind=kind))
        for user in _users(source.get("users")):
            user = str(user).strip().lstrip("@")
            if not user:
                continue
            out.append(
                self.stream(
                    f"user_{user}",
                    f"u/{user}",
                    subtitle="Submitted by this account",
                    kind="user",
                    glyph="person",
                )
            )
        return out

    def fetch(self, stream: dict[str, Any], config: Config, limit: int = 40, before: str = "", before_id: str = "") -> list[dict[str, Any]]:
        name = stream["id"].split("/", 1)[-1]
        if name.startswith("user_"):
            # Algolia's author filter returns real stories with titles, dates
            # and points; the Firebase submitted list is mostly comments and
            # needs one item request each.
            user = name[5:]
            kind = "comment" if str((stream.get("extra") or {}).get("filter") or "") == "comments" else "story"
            params: dict[str, Any] = {
                "tags": f"{kind},author_{user}",
                "hitsPerPage": str(max(1, min(1000, int(limit or 40)))),
                "attributesToRetrieve": PREFETCH_ATTRIBUTES,
            }
            try:
                cutoff = int(model.parse_time(before).timestamp()) if before else 0
            except Exception:
                cutoff = 0
            if cutoff > 0:
                params["numericFilters"] = f"created_at_i<{cutoff}"
            query = http.qs(params)
            data = http.get_json(f"{ALGOLIA}?{query}") or {}
            if kind == "comment":
                items = [self._from_comment_hit(hit, stream, config) for hit in (data.get("hits") or [])]
            else:
                items = [self._from_hit(hit, stream, config) for hit in (data.get("hits") or [])]
            items = [i for i in items if i is not None]
            items.sort(key=lambda i: model.sort_key(i["created_at"]), reverse=True)
            return self._attach_embeds(items, config, limit)
        elif name == "new":
            minimum = int(config.source(self.id).get("min_new_score", 0) or 0)
            if minimum > 0:
                # New submissions are mostly zero-score, so the Firebase list
                # would need hundreds of item requests to find scored stories.
                # Algolia's date-ordered search fetches the whole past day in
                # one request; the cache then holds older stories as well as
                # the newest page the widget is currently showing.
                since = int(time.time()) - PREFETCH_SECONDS
                query = http.qs(
                    {
                        "tags": "story",
                        "numericFilters": f"points>={minimum},created_at_i>{since}",
                        "hitsPerPage": str(PREFETCH_LIMIT),
                        "attributesToRetrieve": PREFETCH_ATTRIBUTES,
                    }
                )
                data = http.get_json(f"{ALGOLIA}?{query}") or {}
                items = [self._from_hit(hit, stream, config) for hit in (data.get("hits") or [])]
                items = [i for i in items if i is not None]
                items.sort(key=lambda i: model.sort_key(i["created_at"]), reverse=True)
                return self._attach_embeds(items, config, limit)
            ids = list(http.get_json(f"{BASE}/newstories.json") or [])[:limit]
        else:
            if name not in LISTS:
                return []
            list_name = LISTS[name][0]
            ids = list(http.get_json(f"{BASE}/{list_name}.json") or [])[:limit]
        payload = self._items(ids)
        items = [self._to_item(value, stream, config) for value in payload if value and value.get("type") == "story"]
        items = [i for i in items if i is not None]
        items.sort(key=lambda i: model.sort_key(i["created_at"]), reverse=True)
        return self._attach_embeds(items[:limit], config, limit)

    def _embed_enabled(self, config: Config | None) -> bool:
        if config is None or getattr(config, "paths", None) is None:
            return False
        try:
            return bool(config.source(self.id).get("embed_links", True))
        except Exception:
            return True

    def _external_url(self, item: dict[str, Any]) -> str:
        extra = item.get("extra") or {}
        ref = item.get("ref") or {}
        return str(extra.get("external_url") or ref.get("external_url") or "")

    def _embed_path(self, config: Config, url: str):
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
        return config.paths.cache / "embeds" / f"{key}.json"

    def _load_embed(self, url: str, config: Config) -> dict[str, Any]:
        path = self._embed_path(config, url)
        cached = read_json(path)
        if isinstance(cached, dict):
            age = time.time() - float(cached.get("fetched_at") or 0)
            ttl = LINK_EMBED_TTL if cached.get("ok") else LINK_EMBED_FAIL_TTL
            if age < ttl:
                return cached

        result: dict[str, Any] = {
            "url": url,
            "fetched_at": int(time.time()),
            "ok": False,
            "title": "",
            "description": "",
            "media": [],
        }
        if _public_url(url):
            direct = _direct_media(url)
            if direct:
                result.update(ok=True, media=direct)
            else:
                try:
                    text = http.get_text(
                        url,
                        headers={
                            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
                            "Accept": "text/html,application/xhtml+xml",
                        },
                        timeout=LINK_EMBED_TIMEOUT,
                        retries=0,
                    )
                    value = _embed_from_html(url, text[:1_500_000])
                    result.update(ok=True, title=value["title"], description=value["description"], media=value["media"])
                except Exception:
                    pass
        write_json(path, result, indent=None)
        return result

    def _apply_embed(self, item: dict[str, Any], value: dict[str, Any], url: str) -> None:
        media = list(item.get("media") or [])
        for entry in media:
            if entry.get("kind") not in ("link", "embed"):
                continue
            if str(entry.get("external_url") or entry.get("url") or "") == url:
                if value.get("title"):
                    entry["title"] = value["title"]
                if value.get("description"):
                    entry["alt"] = value["description"]
                break
        for candidate in value.get("media") or []:
            if not isinstance(candidate, dict):
                continue
            if any(entry.get("kind") == candidate.get("kind") and entry.get("url") == candidate.get("url") for entry in media):
                continue
            media.append(candidate)
        item["media"] = media
        # A page that only exposes a title is still useful context. Use it as
        # the post body when the HN submission has no text of its own; do not
        # bury it in the filtered link card.
        page_title = str(value.get("title") or "").strip()
        if page_title and not (value.get("media") or []) and not str(item.get("body") or "").strip() and page_title != str(item.get("title") or "").strip():
            item["body"] = page_title

    def _attach_embeds(self, items: list[dict[str, Any]], config: Config | None, limit: int) -> list[dict[str, Any]]:
        if not items or not self._embed_enabled(config):
            return items
        count = min(len(items), max(0, int(limit)), LINK_EMBED_MAX)
        urls: list[str] = []
        seen: set[str] = set()
        for item in items[:count]:
            url = self._external_url(item)
            if url and url not in seen and _public_url(url):
                seen.add(url)
                urls.append(url)
        if not urls:
            return items
        values: dict[str, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=min(6, len(urls))) as pool:
            for url, value in zip(urls, pool.map(lambda value: self._load_embed(value, config), urls)):
                values[url] = value
        for item in items[:count]:
            url = self._external_url(item)
            if url in values:
                self._apply_embed(item, values[url], url)
        return items

    def _from_comment_hit(self, hit: dict[str, Any], stream: dict[str, Any], config: Config) -> dict[str, Any] | None:
        try:
            hn_id = int(hit.get("objectID"))
        except (TypeError, ValueError):
            return None
        body = strip_html(hit.get("comment_text") or "")
        story_id = hit.get("story_id")
        story_title = str(hit.get("story_title") or "")
        author = str(hit.get("author") or "unknown")
        return model.item(
            f"{self.id}/comment_{hn_id}",
            self.id,
            model.author(
                author,
                author,
                author,
                "",
                f"https://news.ycombinator.com/user?id={author}",
            ),
            body,
            hit.get("created_at_i"),
            title=story_title,
            url=f"{WEB}{story_id}" if story_id else f"{WEB}item?id={hn_id}",
            stats_obj=model.stats(likes=None, comments=None),
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"hn_id": hn_id, "comment_id": hn_id, "story_id": story_id},
            extra={"profile_comment": True},
        )

    def _from_hit(self, hit: dict[str, Any], stream: dict[str, Any], config: Config) -> dict[str, Any] | None:
        try:
            hn_id = int(hit.get("objectID"))
        except (TypeError, ValueError):
            return None
        title = hit.get("title") or ""
        external = hit.get("url") or ""
        author_name = hit.get("author") or "unknown"
        media_list = []
        if external:
            media_list.append(
                model.media(
                    "link",
                    external,
                    title=title,
                    external_url=external,
                    alt="Original article",
                )
            )
        return model.item(
            f"{self.id}/{hn_id}",
            self.id,
            model.author(
                author_name,
                author_name,
                author_name,
                "",
                f"https://news.ycombinator.com/user?id={author_name}",
            ),
            strip_html(hit.get("story_text") or ""),
            hit.get("created_at_i"),
            title=title,
            url=f"{WEB}{hn_id}",
            media_list=media_list,
            stats_obj=model.stats(
                # HN's score is the upvote count. Expose it as the like count
                # so the card shows it even when the reader is not logged in.
                likes=hit.get("points"),
                comments=hit.get("num_comments"),
                reposts=None,
                score=hit.get("points"),
            ),
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"hn_id": hn_id, "external_url": external},
            extra={"discussion_url": f"{WEB}{hn_id}", "external_url": external},
        )

    def _items(self, ids: list[Any]) -> list[dict[str, Any]]:
        def one(value: Any) -> dict[str, Any] | None:
            try:
                return http.get_json(f"{BASE}/item/{int(value)}.json")
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            return [v for v in pool.map(one, ids) if v]

    def _to_item(self, value: dict[str, Any], stream: dict[str, Any], config: Config) -> dict[str, Any] | None:
        if value.get("deleted") or value.get("dead"):
            return None
        hn_id = value.get("id")
        if not hn_id:
            return None
        author = model.author(
            value.get("by") or "unknown",
            value.get("by") or "",
            value.get("by") or "",
            "",
            f"https://news.ycombinator.com/user?id={value.get('by', '')}",
        )
        title = value.get("title") or ""
        body = strip_html(value.get("text") or "")
        external = value.get("url") or ""
        media_list = []
        if external:
            media_list.append(
                model.media(
                    "link",
                    external,
                    title=title,
                    external_url=external,
                    alt="Original article",
                )
            )
        stats_obj = model.stats(
            # The HN score is the upvote count; show it as the like count.
            likes=value.get("score"),
            comments=value.get("descendants"),
            reposts=None,
            score=value.get("score"),
        )
        return model.item(
            f"{self.id}/{hn_id}",
            self.id,
            author,
            body,
            value.get("time"),
            title=title,
            url=f"{WEB}{hn_id}",
            media_list=media_list,
            stats_obj=stats_obj,
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"hn_id": hn_id, "external_url": value.get("url") or ""},
            extra={"discussion_url": f"{WEB}{hn_id}", "external_url": value.get("url") or ""},
        )

    # ------------------------------------------------------------------ write
    def _login(self, config: Config) -> str:
        cached = getattr(self, "_session_cookie", "")
        if cached:
            return cached
        source = config.source(self.id)
        username = str(source.get("username") or "").strip()
        cookie = str(source.get("session") or "").strip()
        session_user = str(source.get("session_user") or "").strip()
        if cookie and (not username or not session_user or session_user == username):
            self._session_cookie = cookie
            return cookie
        password = str(source.get("password") or "")
        if not username or not password:
            return ""
        status, text, cookies = http.post_form_cookies(
            "https://news.ycombinator.com/login",
            {"acct": username, "pw": password, "goto": "news"},
            headers={"Referer": "https://news.ycombinator.com/login"},
        )
        cookie = str(cookies.get("user") or "")
        if not cookie:
            raise AdapterError("Hacker News login failed; check the username and password")
        self._session_cookie = cookie
        paths = getattr(config, "paths", None)
        if paths is not None:
            from .. import credentials

            credentials.save(paths, self.id, "session", cookie)
            if username:
                credentials.save(paths, self.id, "session_user", username)
        return cookie

    def _comment_fields(self, root: str, parent: str, cookie: str) -> dict[str, str]:
        fallback = {"parent": parent, "goto": f"item?id={root}"}
        try:
            html = http.get_text(
                f"https://news.ycombinator.com/item?id={root}",
                headers={"Cookie": f"user={cookie}"},
            )
        except Exception:
            return fallback
        forms = re.findall(r"<form\b[^>]*>(.*?)</form>", html, re.IGNORECASE | re.DOTALL)
        fallback_fields: dict[str, str] | None = None
        for body in forms:
            if 'name="parent"' not in body or 'name="text"' not in body:
                continue
            fields: dict[str, str] = {}
            for tag in re.findall(r"<input\b[^>]*>", body, re.IGNORECASE):
                name = re.search(r'name="([^"]+)"', tag)
                value = re.search(r'value="([^"]*)"', tag)
                if name:
                    fields[name.group(1)] = value.group(1) if value else ""
            if fallback_fields is None:
                fallback_fields = dict(fields)
            if str(fields.get("parent") or "") in ("", parent):
                fields["parent"] = parent
                fields["goto"] = f"item?id={root}"
                return fields
        if fallback_fields is not None:
            fallback_fields["parent"] = parent
            fallback_fields["goto"] = f"item?id={root}"
            return fallback_fields
        return fallback

    def post_comment(
        self,
        item: dict[str, Any],
        body: str,
        config: Config,
        reply_to: str = "",
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        if images:
            raise AdapterError("Hacker News does not support attachments")
        cookie = self._login(config)
        if not cookie:
            raise AdapterError("add your Hacker News username and password, or a session cookie")
        source = config.source(self.id)
        username = str(source.get("username") or "").strip() or "you"
        root = str((item.get("ref") or {}).get("hn_id") or "").strip()
        if not root:
            raise AdapterError("this post has no Hacker News id")
        parent = str(reply_to).rsplit("/", 1)[-1] if reply_to else root
        fields = self._comment_fields(root, parent, cookie)
        fields["text"] = body
        status, text = http.post_form(
            "https://news.ycombinator.com/comment",
            fields,
            headers={
                "Cookie": f"user={cookie}",
                "Origin": "https://news.ycombinator.com",
                "Referer": f"https://news.ycombinator.com/item?id={root}",
            },
        )
        lowered = text.lower()
        rejected = (
            "please log in",
            "unknown or expired link",
            "you have to be logged in",
            "posting too fast",
            "you're posting too fast",
            "you are posting too fast",
            "no such item",
            "bad request",
        )
        if status >= 400 or any(marker in lowered for marker in rejected):
            raise AdapterError("Hacker News rejected the comment; check the login or rate limit")
        comment_id = self._find_new_comment(parent, username, body)
        if comment_id is None and re.sub(r"\s+", " ", body).strip()[:80] in re.sub(r"\s+", " ", strip_html(text)):
            # The POST response already contains the new comment even when the
            # Firebase replica has not caught up yet.
            comment_id = self._find_new_comment(parent, username, body, attempts=2)
        created = model.utcnow()
        return model.comment(
            f"{self.id}/{comment_id or ('local-' + str(int(time.time())))}",
            item["id"],
            model.author(
                username,
                username,
                username,
                "",
                f"https://news.ycombinator.com/user?id={username}",
            ),
            body,
            created,
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            url=f"{WEB}{comment_id}" if comment_id else f"{WEB}{root}",
            capabilities_obj=model.capabilities(like=True, comment=True, share=True),
            ref={"hn_id": comment_id, "mine": True} if comment_id else {"mine": True},
        )

    def replies(self, comment: dict[str, Any], config: Config, limit: int = 20) -> list[dict[str, Any]]:
        """Direct HN replies to one of the user's comments."""
        ref = comment.get("ref") or {}
        cid = str(ref.get("hn_id") or "").strip()
        if not cid.isdigit():
            return []
        node = http.get_json(f"{BASE}/item/{cid}.json") or {}
        kids = [kid for kid in (node.get("kids") or [])[-limit:] if str(kid).isdigit()]
        values = self._items(kids)
        capabilities = self.capabilities(config)
        out: list[dict[str, Any]] = []
        for value in values:
            if not value or value.get("deleted") or value.get("dead"):
                continue
            rid = value.get("id")
            by = str(value.get("by") or "").strip()
            if not rid or not by:
                continue
            out.append(
                model.comment(
                    f"{self.id}/{rid}",
                    str(comment.get("post_id") or comment.get("id") or ""),
                    model.author(
                        by,
                        by,
                        by,
                        "",
                        f"https://news.ycombinator.com/user?id={by}",
                    ),
                    strip_html(value.get("text") or ""),
                    value.get("time"),
                    parent_id=str(comment.get("id") or f"{self.id}/{cid}"),
                    depth=int(comment.get("depth") or 0) + 1,
                    url=f"{WEB}{rid}",
                    capabilities_obj=model.capabilities(like=capabilities.get("like", False), comment=False),
                    ref={"hn_id": rid, "mine": False},
                )
            )
        return out

    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        cookie = self._login(config)
        if not cookie:
            raise AdapterError("add your Hacker News username and password, or a session cookie")
        ref = item.get("ref") or {}
        hn_id = str(ref.get("hn_id") or str(item.get("id") or "").rsplit("/", 1)[-1]).strip()
        if not hn_id.isdigit():
            raise AdapterError("this item has no Hacker News id")
        post_id = str(item.get("post_id") or item.get("id") or "")
        root = post_id.rsplit("/", 1)[-1] if post_id else hn_id
        if not root.isdigit():
            root = hn_id
        how = "up" if on else "un"
        auth = self._vote_auth(hn_id, cookie)
        url = f"https://news.ycombinator.com/vote?id={hn_id}&how={how}&auth={auth}&goto=item%3Fid%3D{root}"
        try:
            text = http.get_text(
                url,
                headers={
                    "Cookie": f"user={cookie}",
                    "Origin": "https://news.ycombinator.com",
                    "Referer": f"https://news.ycombinator.com/item?id={root}",
                },
            )
        except Exception as exc:
            raise AdapterError(f"Hacker News vote failed: {exc}") from exc
        if "please log in" in text.lower():
            raise AdapterError("Hacker News session expired; log in again")
        return bool(on)

    def _vote_auth(self, hn_id: str, cookie: str) -> str:
        """Extract the per-user CSRF token HN puts on vote links."""
        try:
            page = http.get_text(
                f"https://news.ycombinator.com/item?id={hn_id}",
                headers={"Cookie": f"user={cookie}"},
            )
        except Exception as exc:
            raise AdapterError(f"Hacker News vote failed: {exc}") from exc

        return _vote_auth_from_html(page, hn_id)

    def _find_new_comment(self, parent: str, username: str, body: str, attempts: int = 15) -> int | None:
        wanted = re.sub(r"\s+", " ", body).strip()
        for _ in range(max(1, attempts)):
            try:
                node = http.get_json(f"{BASE}/item/{int(parent)}.json") or {}
            except Exception:
                node = {}
            for kid in (node.get("kids") or [])[-25:]:
                try:
                    value = http.get_json(f"{BASE}/item/{int(kid)}.json") or {}
                except Exception:
                    continue
                if str(value.get("by") or "") != username:
                    continue
                if int(value.get("time") or 0) < time.time() - 300:
                    continue
                text = re.sub(r"\s+", " ", strip_html(value.get("text") or "")).strip()
                if text and (text == wanted or text.startswith(wanted[:80])):
                    return int(kid)
            time.sleep(0.7)
        return None

    def thread(self, item: dict[str, Any], config: Config, limit: int = 60) -> list[dict[str, Any]]:
        hn_id = (item.get("ref") or {}).get("hn_id")
        if not hn_id:
            return []
        root = http.get_json(f"{BASE}/item/{hn_id}.json") or {}
        source = config.source(self.id)
        own_name = str(source.get("username") or source.get("session_user") or "").strip()
        out: list[dict[str, Any]] = []
        seen: set[int] = set()

        def walk(ids: list[Any], depth: int, parent: str) -> None:
            if depth > 4 or len(out) >= limit:
                return
            fetched = self._items(ids[: max(0, limit - len(out))])
            for value in fetched:
                if len(out) >= limit:
                    return
                if not value or value.get("deleted") or value.get("dead"):
                    continue
                cid = value.get("id")
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                out.append(
                    model.comment(
                        f"{self.id}/{cid}",
                        item["id"],
                        model.author(
                            value.get("by") or "unknown",
                            value.get("by") or "",
                            value.get("by") or "",
                            "",
                            f"https://news.ycombinator.com/user?id={value.get('by', '')}",
                        ),
                        strip_html(value.get("text") or ""),
                        value.get("time"),
                        parent_id=parent,
                        depth=depth,
                        url=f"{WEB}{cid}",
                        capabilities_obj=model.capabilities(like=self.capabilities(config).get("like", False), comment=False),
                        ref={"hn_id": cid, "mine": bool(own_name and str(value.get("by") or "") == own_name)},
                    )
                )
                if value.get("kids"):
                    walk(value["kids"], depth + 1, f"{self.id}/{cid}")

        walk(root.get("kids") or [], 0, item["id"])
        return out


def _vote_auth_from_html(page: str, hn_id: str) -> str:
    """Extract the per-user vote token from HN's item HTML.

    HN has used both single- and double-quoted attributes for these links.
    """
    for marker in (f"up_{hn_id}", f"un_{hn_id}"):
        match = re.search(
            rf"id=['\"]{re.escape(marker)}['\"][^>]*href=['\"]([^'\"]+)['\"]",
            page,
            re.IGNORECASE,
        )
        if match:
            token = to_auth(html_lib.unescape(match.group(1)))
            if token:
                return token

    # Attribute order is not guaranteed; scan every vote link for this id.
    for match in re.finditer(r"href=['\"]([^'\"]*vote\?[^'\"]+)['\"]", page, re.IGNORECASE):
        href = html_lib.unescape(match.group(1))
        query = parse_qs(urlsplit(href).query)
        if str((query.get("id") or [""])[0]) != str(hn_id):
            continue
        token = (query.get("auth") or [""])[0]
        if token:
            return token
    raise AdapterError("Hacker News did not offer a vote link; the session may have expired")


def _users(value: Any) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,;\s]+", value)
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        name = str(item or "").strip().lstrip("@")
        if name and name not in out:
            out.append(name)
    return out
