"""X / Twitter API v2.

Reads need an app bearer token.  Home, likes and replies need a user-context
token (OAuth 2.0 user access token).  "For You" is not exposed by the API, so
it is intentionally absent from the stream list rather than faked.

The API is paid and rate-limited; failures are reported per stream and never
take down the other sources.
"""

from __future__ import annotations

import re
from typing import Any

from .. import http, model, oauth
from . import x_browser
from ..config import Config
from .base import Adapter, AdapterError

API = "https://api.x.com/2"
FIELDS = "created_at,public_metrics,attachments,entities,author_id,conversation_id,referenced_tweets,lang"
EXPANSIONS = "attachments.media_keys,author_id,referenced_tweets.id"
MEDIA_FIELDS = "url,preview_image_url,type,width,height,duration_ms,alt_text,variants"
USER_FIELDS = "profile_image_url,name,username"


def _avatar_url(value: str) -> str:
    """Ask X for the original avatar, not the 48 px _normal crop."""
    url = str(value or "")
    if "profile_images" in url:
        url = re.sub(r"_(normal|bigger|mini|200x200)(\.[a-zA-Z]+)", r"\2", url)
    return url


class TwitterAdapter(Adapter):
    id = "twitter"
    title = "X"
    glyph = "close"
    auth = "logged-in browser (no API cost; optional likes/replies), browser sign-in (OAuth 2.0), or app/user tokens"
    homepage = "https://x.com"
    description = "Home, users, lists and search — as much as the paid API exposes."
    docs = "docs/SOURCES.md#x--twitter"
    oauth = {
        "provider": "x",
        "label": "Sign in with X",
        "help": "One-time app setup: add the OAuth client ID below. X API reads are pay-per-use; OAuth sign-in itself is free.",
    }
    auth_fields = [
        {"key": "browser_cdp", "label": "Browser session (no API cost)", "secret": False, "required": False, "placeholder": "http://127.0.0.1:9222", "help": "Read the timeline from your logged-in Helium/Chromium tab. Start it with --remote-debugging-port=9222. Read-only unless browser actions are enabled below; scraping is brittle and may violate X's terms."},
        {"key": "browser_actions", "label": "Allow browser likes and replies", "secret": False, "required": False, "placeholder": "true", "help": "Enables the like and reply controls through the same browser session. Off by default. Automated actions can be rate-limited or flagged by X."},
        {"key": "browser_refresh_seconds", "label": "Browser refresh seconds", "secret": False, "required": False, "placeholder": "300", "help": "Center of the randomized reload window; each scrape waits 60%-140% of this. The draw and its skew are randomized, weighted toward the short end rather than uniform (3-7 minutes for 300). Other sources keep their normal cadence; the browser cache absorbs the rest."},
        {"key": "client_id", "label": "OAuth app client ID", "secret": False, "required": False, "placeholder": "From the X developer portal", "help": "Create an app at developer.x.com with redirect URI http://127.0.0.1:17654/callback. You can also set [oauth.x].client_id."},
        {"key": "client_secret", "label": "OAuth app client secret", "secret": True, "required": False, "placeholder": "Optional for a public PKCE client", "help": "Only needed for a confidential client."},
        {"key": "bearer_token", "label": "App bearer token", "secret": True, "required": False, "placeholder": "AAAA…", "help": "Optional fallback for app-only reads."},
        {"key": "user_token", "label": "User token (optional)", "secret": True, "required": False, "placeholder": "For home, likes and replies", "help": "Manual fallback; browser sign-in stores this for you."},
    ]

    def _bearer(self, config: Config | None) -> str:
        source = config.source(self.id) if config is not None else {}
        bearer = str(source.get("bearer_token") or "").strip()
        if bearer:
            return bearer
        # A user-context token can read the same endpoints, just with the
        # signed-in account's rate limits and visibility.
        return oauth.access_token("x", config) if config is not None else ""

    def _user_token(self, config: Config | None) -> str:
        return oauth.access_token("x", config) if config is not None else ""

    def _browser(self, config: Config | None) -> str:
        return str((config.source(self.id) if config is not None else {}).get("browser_cdp") or "").strip()

    def _get(self, path: str, config: Config, params: dict[str, Any], *, user: bool = False) -> Any:
        token = self._user_token(config) if user else self._bearer(config)
        if not token:
            raise AdapterError("X token is not set")
        return http.get_json(
            f"{API}{path}?{http.qs(params)}",
            headers={"Authorization": f"Bearer {token}"},
        )

    def configured(self, config: Config) -> tuple[bool, str]:
        source = config.source(self.id)
        if self._browser(config):
            if x_browser.actions_enabled(config):
                return True, "browser session — likes and replies enabled"
            return True, "browser session — read-only, no API credits"
        if oauth.has_token("x", config) or str(source.get("bearer_token") or "").strip():
            if oauth.has_token("x", config):
                return True, "signed in with X"
            return True, "app bearer context — sign in in the browser for home, likes and replies"
        return False, "add an OAuth client ID below and sign in, or set an X bearer token"

    def capabilities(self, config: Config) -> dict[str, bool]:
        source = config.source(self.id)
        user = bool(self._user_token(config))
        scope = str(source.get("user_token_scope") or "")
        # A manually entered user token has no recorded scope, so keep the old
        # assumption. OAuth read-only tokens must not claim write capability.
        writable = user and (scope == "" or "tweet.write" in scope or "like.write" in scope)
        browser_actions = self._browser(config) and x_browser.actions_enabled(config)
        return model.capabilities(like=writable or browser_actions, comment=writable or browser_actions, share=True, media=True)

    def streams(self, config: Config) -> list[dict[str, Any]]:
        source = config.source(self.id)
        browser = bool(self._browser(config))
        bearer = bool(self._bearer(config))
        user = bool(self._user_token(config))
        out: list[dict[str, Any]] = []
        if source.get("home") or browser:
            out.append(
                self.stream(
                    "home",
                    "Following",
                    subtitle="Reverse-chronological home timeline",
                    kind="home",
                    glyph="group",
                    configured=browser or user,
                    default_selected=bool(source.get("home")) or browser,
                )
            )
        for handle in source.get("users") or []:
            handle = str(handle).strip().lstrip("@")
            if not handle:
                continue
            out.append(self.stream(f"user_{handle}", f"@{handle}", subtitle="Posts", kind="user", glyph="person", configured=browser or bearer))
        for list_id in source.get("lists") or []:
            list_id = str(list_id).strip()
            if not list_id:
                continue
            out.append(self.stream(f"list_{list_id}", f"List {list_id}", subtitle="List timeline", kind="list", glyph="group", configured=browser or bearer))
        for query in source.get("queries") or []:
            query = str(query).strip()
            if not query:
                continue
            out.append(
                self.stream(
                    f"search_{_slug(query)}",
                    f"Search: {query}",
                    subtitle="Recent matching posts",
                    kind="search",
                    glyph="search",
                    configured=browser or bearer,
                    extra={"query": query},
                )
            )
        return out

    def fetch(
        self,
        stream: dict[str, Any],
        config: Config,
        limit: int = 40,
        before: str = "",
        before_id: str = "",
    ) -> list[dict[str, Any]]:
        if self._browser(config):
            return x_browser.fetch(config, stream, limit, before=before, before_id=before_id)
        name = stream["id"].split("/", 1)[-1]
        extra = stream.get("extra") or {}
        params: dict[str, Any] = {
            "max_results": min(100, max(10, limit)),
            "tweet.fields": FIELDS,
            "expansions": EXPANSIONS,
            "media.fields": MEDIA_FIELDS,
            "user.fields": USER_FIELDS,
        }
        if name == "home":
            me = self._get("/users/me", config, {"user.fields": USER_FIELDS}, user=True)
            uid = (me.get("data") or {}).get("id")
            if not uid:
                return []
            data = self._get(f"/users/{uid}/timelines/reverse_chronological", config, params, user=True)
        elif name.startswith("user_"):
            handle = name[5:]
            user_data = self._get(f"/users/by/username/{http.quote(handle)}", config, {"user.fields": USER_FIELDS})
            uid = (user_data.get("data") or {}).get("id")
            if not uid:
                return []
            data = self._get(f"/users/{uid}/tweets", config, params)
        elif name.startswith("list_"):
            list_id = name[5:]
            data = self._get(f"/lists/{list_id}/tweets", config, params)
        elif name.startswith("search_"):
            query = extra.get("query") or ""
            data = self._get("/tweets/search/recent", config, {**params, "query": query})
        else:
            return []
        return self._items(data, stream, config)

    def _items(self, data: dict[str, Any], stream: dict[str, Any], config: Config) -> list[dict[str, Any]]:
        includes = data.get("includes") or {}
        users = {str(u.get("id")): u for u in includes.get("users") or []}
        media = {str(m.get("media_key")): m for m in includes.get("media") or []}
        out: list[dict[str, Any]] = []
        for tweet in data.get("data") or []:
            author = users.get(str(tweet.get("author_id"))) or {}
            handle = author.get("username") or ""
            metrics = tweet.get("public_metrics") or {}
            text = expand_entities(tweet.get("text") or "", tweet.get("entities") or {})
            out.append(
                model.item(
                    f"{self.id}/{tweet.get('id')}",
                    self.id,
                    model.author(
                        tweet.get("author_id") or handle,
                        handle,
                        author.get("name") or handle,
                        _avatar_url(author.get("profile_image_url") or ""),
                        f"https://x.com/{handle}",
                    ),
                    text,
                    tweet.get("created_at"),
                    url=f"https://x.com/{handle}/status/{tweet.get('id')}",
                    media_list=self._media(tweet, media),
                    stats_obj=model.stats(
                        likes=metrics.get("like_count"),
                        comments=metrics.get("reply_count"),
                        reposts=metrics.get("retweet_count"),
                        score=metrics.get("impression_count"),
                    ),
                    liked=None,
                    capabilities_obj=self.capabilities(config),
                    stream_ids=[stream["id"]],
                    ref={"tweet_id": tweet.get("id"), "conversation_id": tweet.get("conversation_id") or tweet.get("id")},
                    extra={"external_embed": True},
                )
            )
        return out

    def _media(self, tweet: dict[str, Any], media: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for key in (tweet.get("attachments") or {}).get("media_keys") or []:
            value = media.get(str(key))
            if not value:
                continue
            kind = str(value.get("type") or "")
            if kind == "photo":
                out.append(
                    model.media(
                        "image",
                        value.get("url") or "",
                        width=value.get("width"),
                        height=value.get("height"),
                        alt=value.get("alt_text") or "",
                    )
                )
            elif kind in ("video", "animated_gif"):
                variants = [v for v in value.get("variants") or [] if v.get("content_type") == "video/mp4" and v.get("url")]
                variants.sort(key=lambda v: int(v.get("bit_rate") or 0), reverse=True)
                out.append(
                    model.media(
                        "video",
                        variants[0]["url"] if variants else (value.get("preview_image_url") or ""),
                        thumbnail_url=value.get("preview_image_url") or "",
                        width=value.get("width"),
                        height=value.get("height"),
                        duration_ms=value.get("duration_ms"),
                        alt=value.get("alt_text") or "",
                    )
                )
        return out

    def thread(self, item: dict[str, Any], config: Config, limit: int = 60, refresh: bool = False) -> list[dict[str, Any]]:
        if self._browser(config):
            return x_browser.thread(config, item, limit, refresh=refresh)
        ref = item.get("ref") or {}
        conversation = ref.get("conversation_id") or ref.get("tweet_id")
        if not conversation:
            return []
        params = {
            "query": f"conversation_id:{conversation} -is:retweet",
            "max_results": min(100, max(10, limit)),
            "tweet.fields": FIELDS,
            "expansions": EXPANSIONS,
            "media.fields": MEDIA_FIELDS,
            "user.fields": USER_FIELDS,
        }
        try:
            data = self._get("/tweets/search/recent", config, params)
        except Exception:
            return []
        includes = data.get("includes") or {}
        users = {str(u.get("id")): u for u in includes.get("users") or []}
        media = {str(m.get("media_key")): m for m in includes.get("media") or []}
        known: dict[str, str] = {}
        raw = list(data.get("data") or [])
        raw.sort(key=lambda t: model.sort_key(t.get("created_at")))
        out: list[dict[str, Any]] = []
        for tweet in raw[:limit]:
            tweet_id = str(tweet.get("id") or "")
            if not tweet_id:
                continue
            author = users.get(str(tweet.get("author_id"))) or {}
            handle = author.get("username") or ""
            parent_id = item["id"]
            depth = 0
            for reference in tweet.get("referenced_tweets") or []:
                if reference.get("type") == "replied_to":
                    parent_id = known.get(str(reference.get("id")), item["id"])
                    depth = 1 if parent_id == item["id"] else 2
                    break
            metrics = tweet.get("public_metrics") or {}
            out.append(
                model.comment(
                    f"{self.id}/{tweet_id}",
                    item["id"],
                    model.author(
                        tweet.get("author_id") or handle,
                        handle,
                        author.get("name") or handle,
                        _avatar_url(author.get("profile_image_url") or ""),
                        f"https://x.com/{handle}",
                    ),
                    expand_entities(tweet.get("text") or "", tweet.get("entities") or {}),
                    tweet.get("created_at"),
                    parent_id=parent_id,
                    depth=depth,
                    url=f"https://x.com/{handle}/status/{tweet_id}",
                    media_list=self._media(tweet, media),
                    stats_obj=model.stats(likes=metrics.get("like_count"), comments=metrics.get("reply_count"), reposts=metrics.get("retweet_count")),
                    capabilities_obj=self.capabilities(config),
                    ref={"tweet_id": tweet_id},
                )
            )
            known[tweet_id] = f"{self.id}/{tweet_id}"
        return out

    def _me(self, config: Config) -> str:
        data = self._get("/users/me", config, {"user.fields": USER_FIELDS}, user=True)
        return str((data.get("data") or {}).get("id") or "")

    def post_comment(self, item: dict[str, Any], body: str, config: Config, reply_to: str = "", images: list[str] | None = None) -> dict[str, Any]:
        if self._browser(config):
            if images:
                raise AdapterError("browser replies do not support attachments")
            if not x_browser.actions_enabled(config):
                raise AdapterError("browser actions are disabled for the X source")
            return x_browser.post_comment(config, item, body, reply_to)
        if images:
            raise AdapterError("this source does not support attachments")

        if not self._user_token(config):
            raise AdapterError("X replies need user_token with tweet.write scope")
        target = (item.get("ref") or {}).get("tweet_id") or ""
        if reply_to:
            candidate = str(reply_to).rsplit("/", 1)[-1]
            if candidate.isdigit():
                target = candidate
        value = http.post_json(
            f"{API}/tweets",
            {"text": body, "reply": {"in_reply_to_tweet_id": target}},
            headers={"Authorization": f"Bearer {self._user_token(config)}"},
        )
        tweet = value.get("data") or {}
        return model.comment(
            f"{self.id}/{tweet.get('id')}",
            item["id"],
            model.author("me", "", "You"),
            tweet.get("text") or body,
            model.utcnow(),
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            url=f"https://x.com/i/status/{tweet.get('id')}",
            capabilities_obj=self.capabilities(config),
            ref={"tweet_id": tweet.get("id"), "mine": True},
        )

    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        if self._browser(config):
            if not x_browser.actions_enabled(config):
                raise AdapterError("browser actions are disabled for the X source")
            return x_browser.set_like(config, item, on)
        if not self._user_token(config):
            raise AdapterError("X likes need user_token with like.write scope")
        uid = self._me(config)
        tweet_id = (item.get("ref") or {}).get("tweet_id") or ""
        if on:
            http.post_json(
                f"{API}/users/{uid}/likes",
                {"tweet_id": tweet_id},
                headers={"Authorization": f"Bearer {self._user_token(config)}"},
            )
            return True
        http.delete(
            f"{API}/users/{uid}/likes/{tweet_id}",
            headers={"Authorization": f"Bearer {self._user_token(config)}"},
        )
        return False


def expand_entities(text: str, entities: dict[str, Any]) -> str:
    for value in entities.get("urls") or []:
        short = value.get("url")
        expanded = value.get("expanded_url") or value.get("display_url")
        if short and expanded:
            text = text.replace(short, expanded)
    return text


def _slug(value: str) -> str:
    keep = "".join(ch if ch.isalnum() else "-" for ch in value)
    return "-".join(part for part in keep.split("-") if part)[:48] or "x"
