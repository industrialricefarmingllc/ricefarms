"""Bluesky / AT Protocol.

Public reads use the unauthenticated AppView.  An app password unlocks the
Following timeline, replies and likes.  The adapter never stores the password;
it is expanded from the environment when a command runs.
"""

from __future__ import annotations

from typing import Any

from .. import http, model
from ..config import Config
from ..util import first_sentence
from .base import Adapter, AdapterError

PUBLIC = "https://public.api.bsky.app/xrpc"
AUTHED = "https://bsky.social/xrpc"
WHATS_HOT = "at://did:plc:z72i7hdynmk6r22z27h6tvur/app.bsky.feed.generator/whats-hot"
WEB = "https://bsky.app/profile/{handle}/post/{rkey}"


class BlueskyAdapter(Adapter):
    id = "bluesky"
    title = "Bluesky"
    glyph = "cloud"
    auth = "app password for Following / replies / likes; public otherwise"
    homepage = "https://bsky.app"
    description = "Public author feeds and What's Hot, plus Following with an app password."
    docs = "docs/SOURCES.md#bluesky"
    auth_fields = [
        {"key": "handle", "label": "Handle", "secret": False, "required": False, "placeholder": "you.bsky.social", "help": "Enables the Following timeline."},
        {"key": "app_password", "label": "App password", "secret": True, "required": False, "placeholder": "xxxx-xxxx-xxxx-xxxx", "help": "Create one in Bluesky settings; never use your main password."},
    ]

    def __init__(self) -> None:
        self._session: dict[str, Any] | None = None
        self._session_key = ""

    # ------------------------------------------------------------- connection
    def _creds(self, config: Config | None) -> tuple[str, str]:
        source = config.source(self.id) if config is not None else {}
        return str(source.get("handle") or "").lstrip("@").strip(), str(source.get("app_password") or "").strip()

    def _login(self, config: Config) -> dict[str, Any]:
        handle, password = self._creds(config)
        if not handle or not password:
            raise AdapterError("Bluesky handle and app_password are required for authenticated actions")
        key = handle + "\0" + password
        if self._session and self._session_key == key:
            return self._session
        session = http.post_json(f"{AUTHED}/com.atproto.server.createSession", {"identifier": handle, "password": password})
        self._session = session
        self._session_key = key
        return session

    def _authed(self, config: Config) -> bool:
        handle, password = self._creds(config)
        return bool(handle and password)

    def _get(self, method: str, params: dict[str, Any], config: Config, *, auth: bool = False) -> Any:
        base = AUTHED if auth else PUBLIC
        headers = {}
        if auth:
            session = self._login(config)
            headers["Authorization"] = f"Bearer {session['accessJwt']}"
        return http.get_json(f"{base}/{method}?{http.qs(params)}", headers=headers)

    def configured(self, config: Config) -> tuple[bool, str]:
        handle, password = self._creds(config)
        if handle and password:
            return True, f"Public feeds and @{handle}"
        if handle or password:
            return True, "Public feeds only — set both handle and app_password for Following and replies"
        return True, "Public feeds only — add handle + app_password for Following, likes and replies"

    def capabilities(self, config: Config) -> dict[str, bool]:
        authed = self._authed(config)
        return model.capabilities(like=authed, comment=authed, share=True, media=True)

    # ---------------------------------------------------------------- streams
    def streams(self, config: Config) -> list[dict[str, Any]]:
        source = config.source(self.id)
        authed = self._authed(config)
        out = [
            self.stream(
                "discover",
                "What's Hot",
                subtitle="Bluesky's public discovery feed",
                kind="hot",
                glyph="cloud",
            )
        ]
        if source.get("home"):
            out.append(
                self.stream(
                    "home",
                    "Following",
                    subtitle="Your home timeline",
                    kind="home",
                    glyph="group",
                    configured=authed,
                )
            )
        for handle in source.get("handles") or []:
            handle = str(handle).strip().lstrip("@")
            if not handle:
                continue
            out.append(self.stream(f"user_{handle}", f"@{handle}", subtitle="Author feed", kind="user", glyph="person"))
        for feed in source.get("feeds") or []:
            feed = str(feed).strip()
            if not feed:
                continue
            out.append(self.stream(f"feed_{_slug(feed)}", _feed_title(feed), subtitle="Custom feed", kind="feed", extra={"feed": feed}))
        for query in source.get("searches") or []:
            query = str(query).strip()
            if not query:
                continue
            out.append(
                self.stream(
                    f"search_{_slug(query)}",
                    f"Search: {query}",
                    subtitle="Latest matching posts",
                    kind="search",
                    configured=authed,
                    extra={"query": query},
                )
            )
        return out

    # ------------------------------------------------------------------ fetch
    def fetch(self, stream: dict[str, Any], config: Config, limit: int = 40, before: str = "", before_id: str = "") -> list[dict[str, Any]]:
        name = stream["id"].split("/", 1)[-1]
        if name == "home":
            data = self._get("app.bsky.feed.getTimeline", {"limit": min(limit, 100)}, config, auth=True)
            posts = [entry.get("post") for entry in data.get("feed") or []]
        elif name == "discover":
            data = self._get("app.bsky.feed.getFeed", {"feed": WHATS_HOT, "limit": min(limit, 100)}, config)
            posts = [entry.get("post") for entry in data.get("feed") or []]
        elif name.startswith("user_"):
            handle = name[5:]
            tab = str((stream.get("extra") or {}).get("filter") or "")
            feed_filter = "posts_with_replies" if tab == "replies" else "posts_no_replies"
            params: dict[str, Any] = {"actor": handle, "limit": min(limit, 100), "filter": feed_filter}
            # getAuthorFeed's cursor is the timestamp of the last page item, so
            # the search cursor can be passed back directly.
            if before:
                params["cursor"] = before
            data = self._get("app.bsky.feed.getAuthorFeed", params, config)
            posts = [entry.get("post") for entry in data.get("feed") or []]
        elif name.startswith("feed_"):
            feed = (stream.get("extra") or {}).get("feed") or ""
            data = self._get("app.bsky.feed.getFeed", {"feed": feed, "limit": min(limit, 100)}, config)
            posts = [entry.get("post") for entry in data.get("feed") or []]
        elif name.startswith("search_"):
            query = (stream.get("extra") or {}).get("query") or ""
            data = self._get("app.bsky.feed.searchPosts", {"q": query, "limit": min(limit, 100), "sort": "latest"}, config, auth=True)
            posts = data.get("posts") or []
        else:
            return []
        items = [self._to_item(post, stream, config) for post in posts if post]
        return [i for i in items if i][:limit]

    def profile(self, handle: str, config: Config) -> dict[str, Any]:
        handle = str(handle or "").lstrip("@")
        if not handle:
            return {}
        authed = self._authed(config)
        try:
            data = self._get("app.bsky.actor.getProfile", {"actor": handle}, config, auth=authed)
        except Exception:
            return {}
        if not isinstance(data, dict):
            return {}
        viewer = data.get("viewer") or {}
        own_did = ""
        if authed:
            try:
                own_did = str((self._login(config) or {}).get("did") or "")
            except Exception:
                own_did = ""
        return {
            "id": str(data.get("did") or ""),
            "handle": str(data.get("handle") or handle),
            "display_name": str(data.get("displayName") or handle),
            "bio": str(data.get("description") or ""),
            "avatar_url": str(data.get("avatar") or ""),
            "banner_url": str(data.get("banner") or ""),
            "counts": {
                "posts": data.get("postsCount"),
                "followers": data.get("followersCount"),
                "following": data.get("followsCount"),
            },
            "can_follow": bool(authed and own_did and str(data.get("did") or "") != own_did),
            "following": bool(viewer.get("following")),
            "url": f"https://bsky.app/profile/{data.get('handle') or handle}",
        }

    def follow(self, handle: str, config: Config, on: bool) -> dict[str, Any]:
        if not self._authed(config):
            return {"ok": False, "error": "Bluesky app password is required"}
        target = self.profile(handle, config)
        subject = str(target.get("id") or "")
        if not subject:
            return {"ok": False, "error": "could not resolve that account"}
        session = self._login(config)
        own_did = str(session.get("did") or "")
        headers = {"Authorization": f"Bearer {session['accessJwt']}"}
        following_uri = ""
        try:
            data = self._get("app.bsky.graph.getFollows", {"actor": own_did, "limit": 100}, config, auth=True) or {}
            for entry in data.get("follows") or []:
                if str((entry or {}).get("did") or "") == subject:
                    following_uri = str((entry or {}).get("viewer", {}).get("following") or entry.get("uri") or "")
                    if not following_uri:
                        following_uri = str(entry.get("uri") or "")
                    break
        except Exception:
            following_uri = ""
        try:
            if on and not following_uri:
                http.post_json(
                    f"{AUTHED}/com.atproto.repo.createRecord",
                    {
                        "repo": own_did,
                        "collection": "app.bsky.graph.follow",
                        "record": {
                            "$type": "app.bsky.graph.follow",
                            "subject": subject,
                            "createdAt": model.iso(),
                        },
                    },
                    headers=headers,
                )
            elif not on and following_uri:
                rkey = following_uri.rsplit("/", 1)[-1]
                http.post_json(
                    f"{AUTHED}/com.atproto.repo.deleteRecord",
                    {"repo": own_did, "collection": "app.bsky.graph.follow", "rkey": rkey},
                    headers=headers,
                )
            else:
                return {"ok": True, "following": bool(on)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:300]}
        return {"ok": True, "following": bool(on)}

    def _to_item(self, post: dict[str, Any], stream: dict[str, Any], config: Config) -> dict[str, Any] | None:
        uri = post.get("uri") or ""
        if not uri:
            return None
        record = post.get("record") or {}
        author = post.get("author") or {}
        handle = author.get("handle") or ""
        rkey = uri.rsplit("/", 1)[-1]
        viewer = post.get("viewer") or {}
        return model.item(
            f"{self.id}/{uri}",
            self.id,
            model.author(
                author.get("did") or handle,
                handle,
                author.get("displayName") or handle,
                _img(author.get("avatar") or ""),
                f"https://bsky.app/profile/{handle}",
            ),
            record.get("text") or "",
            record.get("createdAt") or post.get("indexedAt"),
            url=WEB.format(handle=handle, rkey=rkey),
            media_list=self._media(post.get("embed") or {}, record.get("embed") or {}),
            stats_obj=model.stats(
                likes=post.get("likeCount"),
                comments=post.get("replyCount"),
                reposts=post.get("repostCount"),
            ),
            liked=bool(viewer.get("like")),
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"uri": uri, "cid": post.get("cid") or "", "viewer_like": viewer.get("like") or ""},
            extra={"quoted": first_sentence(((post.get("embed") or {}).get("record") or {}).get("value", {}).get("text", ""), 140) if isinstance((post.get("embed") or {}).get("record"), dict) else ""},
        )

    def _media(self, view: dict[str, Any], raw: dict[str, Any]) -> list[dict[str, Any]]:
        kind = str(view.get("$type") or "")
        out: list[dict[str, Any]] = []
        if "images#view" in kind:
            for image in view.get("images") or []:
                ratio = image.get("aspectRatio") or {}
                out.append(
                    model.media(
                        "image",
                        _img(image.get("fullsize") or image.get("thumb") or ""),
                        thumbnail_url=_img(image.get("thumb") or ""),
                        alt=image.get("alt") or "",
                        width=ratio.get("width"),
                        height=ratio.get("height"),
                    )
                )
        elif "video#view" in kind:
            ratio = view.get("aspectRatio") or {}
            out.append(
                model.media(
                    "video",
                    view.get("playlist") or "",
                    thumbnail_url=_img(view.get("thumbnail") or ""),
                    alt=view.get("alt") or "",
                    width=ratio.get("width"),
                    height=ratio.get("height"),
                    mime="application/vnd.apple.mpegurl",
                )
            )
        elif "external#view" in kind:
            ext = view.get("external") or {}
            out.append(
                model.media(
                    "link",
                    ext.get("uri") or "",
                    thumbnail_url=_img(ext.get("thumb") or ""),
                    title=ext.get("title") or "",
                    alt=ext.get("description") or "",
                    external_url=ext.get("uri") or "",
                )
            )
        elif "recordWithMedia#view" in kind:
            out.extend(self._media(view.get("media") or {}, raw))
            record = view.get("record") or {}
            value = (record.get("record") or {}).get("value") or {}
            if value.get("text"):
                out.append(
                    model.media(
                        "link",
                        f"https://bsky.app/profile/{(record.get('author') or {}).get('handle', '')}/post/{str(record.get('uri', '')).rsplit('/', 1)[-1]}",
                        title=first_sentence(value.get("text"), 140),
                        external_url=f"https://bsky.app/profile/{(record.get('author') or {}).get('handle', '')}/post/{str(record.get('uri', '')).rsplit('/', 1)[-1]}",
                    )
                )
        elif "record#view" in kind:
            record = view.get("record") or {}
            value = record.get("value") or {}
            if value.get("text"):
                url = f"https://bsky.app/profile/{(record.get('author') or {}).get('handle', '')}/post/{str(record.get('uri', '')).rsplit('/', 1)[-1]}"
                out.append(model.media("link", url, title=first_sentence(value.get("text"), 140), external_url=url))
        return out

    # ----------------------------------------------------------------- thread
    def thread(self, item: dict[str, Any], config: Config, limit: int = 60) -> list[dict[str, Any]]:
        uri = (item.get("ref") or {}).get("uri")
        if not uri:
            return []
        data = self._get("app.bsky.feed.getPostThread", {"uri": uri, "depth": 6, "parentHeight": 0}, config)
        root = (data.get("thread") or {}).get("replies") or []
        out: list[dict[str, Any]] = []

        def walk(nodes: list[Any], depth: int, parent: str) -> None:
            for node in nodes:
                if len(out) >= limit:
                    return
                if not isinstance(node, dict) or node.get("$type", "").endswith("#notFoundPost"):
                    continue
                post = node.get("post") or {}
                if not post:
                    continue
                record = post.get("record") or {}
                author = post.get("author") or {}
                handle = author.get("handle") or ""
                cid = post.get("cid") or ""
                post_uri = post.get("uri") or ""
                out.append(
                    model.comment(
                        f"{self.id}/{post_uri}",
                        item["id"],
                        model.author(
                            author.get("did") or handle,
                            handle,
                            author.get("displayName") or handle,
                            _img(author.get("avatar") or ""),
                            f"https://bsky.app/profile/{handle}",
                        ),
                        record.get("text") or "",
                        record.get("createdAt") or post.get("indexedAt"),
                        parent_id=parent,
                        depth=depth,
                        url=WEB.format(handle=handle, rkey=post_uri.rsplit("/", 1)[-1]),
                        media_list=self._media(post.get("embed") or {}, record.get("embed") or {}),
                        stats_obj=model.stats(
                            likes=post.get("likeCount"),
                            comments=post.get("replyCount"),
                            reposts=post.get("repostCount"),
                        ),
                        liked=bool((post.get("viewer") or {}).get("like")),
                        capabilities_obj=self.capabilities(config),
                        ref={"uri": post_uri, "cid": cid, "viewer_like": (post.get("viewer") or {}).get("like") or ""},
                    )
                )
                if node.get("replies"):
                    walk(node["replies"], depth + 1, f"{self.id}/{post_uri}")

        walk(root, 0, item["id"])
        return out

    # ------------------------------------------------------------------ write
    def post_comment(self, item: dict[str, Any], body: str, config: Config, reply_to: str = "", images: list[str] | None = None) -> dict[str, Any]:
        if images:
            raise AdapterError("this source does not support attachments")

        session = self._login(config)
        root_uri = (item.get("ref") or {}).get("uri") or ""
        root_cid = (item.get("ref") or {}).get("cid") or ""
        if not root_uri:
            raise AdapterError("this post has no AT URI")
        parent_uri = root_uri
        parent_cid = root_cid
        if reply_to:
            candidate = str(reply_to)
            parent_uri = candidate.split("/", 1)[-1] if candidate.startswith(self.id + "/") else ""
            if parent_uri:
                try:
                    found = self._get("app.bsky.feed.getPosts", {"uris": parent_uri}, config)
                    parent_cid = ((found.get("posts") or [{}])[0].get("cid") or parent_cid)
                except Exception:
                    pass
        record: dict[str, Any] = {
            "$type": "app.bsky.feed.post",
            "text": body,
            "createdAt": model.iso(),
            "reply": {"root": {"uri": root_uri, "cid": root_cid}, "parent": {"uri": parent_uri, "cid": parent_cid}},
        }
        created = http.post_json(
            f"{AUTHED}/com.atproto.repo.createRecord",
            {
                "repo": session["did"],
                "collection": "app.bsky.feed.post",
                "record": record,
            },
            headers={"Authorization": f"Bearer {session['accessJwt']}"},
        )
        uri = created.get("uri") or ""
        cid = created.get("cid") or ""
        return model.comment(
            f"{self.id}/{uri}",
            item["id"],
            model.author(session.get("did", ""), session.get("handle", ""), session.get("handle", ""), ""),
            body,
            model.utcnow(),
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            capabilities_obj=self.capabilities(config),
            ref={"uri": uri, "cid": cid},
        )

    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        session = self._login(config)
        token = {"Authorization": f"Bearer {session['accessJwt']}"}
        uri = (item.get("ref") or {}).get("uri") or ""
        cid = (item.get("ref") or {}).get("cid") or ""
        if on:
            if (item.get("ref") or {}).get("viewer_like"):
                return True
            http.post_json(
                f"{AUTHED}/com.atproto.repo.createRecord",
                {
                    "repo": session["did"],
                    "collection": "app.bsky.feed.like",
                    "record": {
                        "$type": "app.bsky.feed.like",
                        "subject": {"uri": uri, "cid": cid},
                        "createdAt": model.iso(),
                    },
                },
                headers=token,
            )
            return True
        like_uri = (item.get("ref") or {}).get("viewer_like") or ""
        if not like_uri:
            return False
        rkey = like_uri.rsplit("/", 1)[-1]
        http.delete(
            f"{AUTHED}/com.atproto.repo.deleteRecord?repo={http.quote(session['did'])}&collection=app.bsky.feed.like&rkey={http.quote(rkey)}",
            headers=token,
        )
        return False


def _slug(value: str) -> str:
    keep = "".join(ch if ch.isalnum() else "-" for ch in value)
    return "-".join(part for part in keep.split("-") if part)[:48] or "x"


def _feed_title(uri: str) -> str:
    name = uri.rstrip("/").rsplit("/", 1)[-1]
    return name.replace("-", " ").title() or "Custom feed"


def _img(url: str) -> str:
    """Bluesky's CDN serves WebP by default; Qt here has no WebP plugin.
    The `@jpeg` suffix is a CDN-side transcode, not a different asset."""
    if not url:
        return ""
    if url.startswith("https://cdn.bsky.app/") and not url.endswith(("@jpeg", "@png", "@jpg")):
        return url + "@jpeg"
    return url
