"""Read X through a logged-in browser instead of the paid API.

The browser is driven through Chrome DevTools Protocol (see ``browser.py``).
Only the rendered timeline DOM is read.  No post, reply, like, follow or
message control is ever clicked.  X can change its markup at any time, so the
extractor is intentionally best-effort and falls back to a short cache.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .. import browser, http, model
from ..config import Config
from ..store import read_json, write_json

# Bump when the extracted shape changes so old browser caches are ignored
# instead of keeping missing like counts or Discover more recommendations.
# 3: timeline grouping resolves real parents and stores synthesized roots.
# 4: pbs.twimg.com image URLs always name a real rendition.
# 6: the Discover-more cut is structural, so localised headings cannot leak
#    recommendation posts into a thread.
# 7: X author avatars keep the original profile image instead of _normal.
CACHE_VERSION = 7


def _source(config: Config) -> dict[str, Any]:
    return config.source("twitter")


def _endpoint(config: Config) -> str:
    return str(_source(config).get("browser_cdp") or "").strip()


def actions_enabled(config: Config) -> bool:
    value = _source(config).get("browser_actions", False)
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _cache_path(config: Config, key: str):
    token = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
    return config.paths.cache / "browser" / f"x-{token}.json"


def _refresh_ttl(config: Config) -> float:
    """Pick how long this scrape stays fresh.

    ``browser_refresh_seconds`` is the center of the window: 300 seconds gives
    a 3-7 minute wait.  Neither the value nor the shape is fixed: each scrape
    draws its own skew exponent, so the curve ranges from a gentle low bias to
    a strong cluster near three.  That keeps short waits common without
    turning the timing into a recognizable pattern.
    """
    base = float(_source(config).get("browser_refresh_seconds") or 180)
    if base <= 0:
        return 0.0
    low = base * 0.6
    high = base * 1.4
    skew = random.uniform(1.2, 3.2)
    return low + (high - low) * (random.random() ** skew)


def _read_cache(config: Config, key: str, fallback_ttl: float) -> list[dict[str, Any]]:
    value = read_json(_cache_path(config, key))
    if not isinstance(value, dict):
        return []
    if int(value.get("version") or 0) != CACHE_VERSION:
        return []
    now = time.time()
    expiry = value.get("expires_at")
    if expiry is not None:
        expired = now > float(expiry or 0)
    else:
        ttl = float(value.get("ttl") or fallback_ttl)
        expired = now - float(value.get("fetched_at") or 0) > ttl
    if expired:
        return []
    items = value.get("items")
    return items if isinstance(items, list) else []


def _write_cache(config: Config, key: str, items: list[dict[str, Any]], ttl: float) -> None:
    now = time.time()
    write_json(
        _cache_path(config, key),
        {"version": CACHE_VERSION, "fetched_at": int(now), "expires_at": now + max(0.0, ttl), "ttl": ttl, "items": items},
        indent=None,
    )


def _clear_cache(config: Config) -> None:
    folder = config.paths.cache / "browser"
    try:
        for path in folder.glob("x-*.json"):
            path.unlink()
    except OSError:
        pass


def _count(value: Any) -> int | None:
    if not isinstance(value, dict):
        return None
    text = str(value.get("value") or "").strip().replace(",", "")
    if text == "":
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    suffix = str(value.get("suffix") or "").upper()
    if suffix == "K":
        number *= 1_000
    elif suffix == "M":
        number *= 1_000_000
    elif suffix == "B":
        number *= 1_000_000_000
    return int(number)


def _url(config: Config, stream: dict[str, Any], paging: bool = False) -> str:
    name = str(stream.get("id") or "").split("/", 1)[-1]
    extra = stream.get("extra") or {}
    if name == "home":
        return "https://x.com/home"
    if name.startswith("user_"):
        # A profile timeline only exposes a short backlog in one session. Use
        # the live search page for cursor pages; it keeps loading older posts.
        handle = name[5:]
        tab = str(extra.get("filter") or "").lower()
        suffix = ""
        if tab == "replies":
            suffix = " filter:replies"
        elif tab == "media":
            suffix = " filter:media"
        if paging or suffix:
            return "https://x.com/search?q=" + browser.http.quote("from:" + handle + suffix) + "&src=typed_query&f=live"
        return "https://x.com/" + handle
    if name.startswith("list_"):
        return "https://x.com/i/lists/" + name[5:]
    if name.startswith("search_"):
        query = str(extra.get("query") or "")
        return "https://x.com/search?q=" + browser.http.quote(query) + "&src=typed_query&f=live"
    return ""


def _reply_path(config: Config, tweet_id: str):
    return _cache_path(config, "reply-" + str(tweet_id))


def _reply_info(config: Config, tweet_id: str) -> dict[str, Any]:
    """Resolve a tweet's real parent through the public syndication endpoint.

    The timeline DOM no longer prints "Replying to @…", so the parent id is
    the only reliable way to join a self-thread. The endpoint also returns the
    parent tweet itself, which lets a reply whose root is not on the page
    become a comment under that root.
    """
    token = str(tweet_id or "")
    if not token or config is None or getattr(config, "paths", None) is None:
        return {}
    path = _reply_path(config, token)
    cached = read_json(path)
    if isinstance(cached, dict) and time.time() - float(cached.get("fetched_at") or 0) < 3600:
        return cached.get("info") if isinstance(cached.get("info"), dict) else {}
    try:
        data = http.get_json(
            f"https://cdn.syndication.twimg.com/tweet-result?id={http.quote(token)}&lang=en&token=a",
            timeout=6,
        )
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    parent = data.get("parent") if isinstance(data.get("parent"), dict) else {}
    info = {
        "parent_id": str(data.get("in_reply_to_status_id_str") or parent.get("id_str") or ""),
        "parent": parent,
    }
    try:
        write_json(path, {"fetched_at": int(time.time()), "info": info}, indent=None)
    except OSError:
        pass
    return info


def _parent_media(parent: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    video = parent.get("video") if isinstance(parent.get("video"), dict) else {}
    variants = [
        value for value in video.get("variants") or []
        if value.get("type") == "video/mp4" and value.get("src")
    ]
    if variants:
        ratio = video.get("aspectRatio") or []
        out.append(
            model.media(
                "video",
                str(variants[min(len(variants) - 1, 2)]["src"]),
                thumbnail_url=str(video.get("poster") or ""),
                width=ratio[0] if isinstance(ratio, list) and len(ratio) > 1 else None,
                height=ratio[1] if isinstance(ratio, list) and len(ratio) > 1 else None,
                duration_ms=video.get("durationMs"),
                title="Video",
            )
        )
    for photo in parent.get("photos") or []:
        url = photo if isinstance(photo, str) else (photo.get("url") or photo.get("media_url_https") or "")
        if url:
            out.append(model.media("image", str(url), thumbnail_url=str(url)))
    if not out:
        for media in parent.get("mediaDetails") or []:
            if not isinstance(media, dict) or str(media.get("type") or "") != "photo":
                continue
            url = str(media.get("media_url_https") or "")
            info = media.get("original_info") or {}
            if url:
                out.append(
                    model.media(
                        "image",
                        url,
                        thumbnail_url=url,
                        width=info.get("width"),
                        height=info.get("height"),
                        alt=str(media.get("ext_alt_text") or ""),
                    )
                )
    return out


def _parent_item(info: dict[str, Any], stream: dict[str, Any], config: Config) -> dict[str, Any] | None:
    parent = (info or {}).get("parent") if isinstance((info or {}).get("parent"), dict) else {}
    parent_id = str((parent or {}).get("id_str") or (info or {}).get("parent_id") or "")
    if not parent_id:
        return None
    user = parent.get("user") or {}
    handle = str(user.get("screen_name") or "")
    actions = actions_enabled(config) if config is not None else False
    return model.item(
        f"twitter/{parent_id}",
        "twitter",
        model.author(
            str(user.get("id_str") or handle),
            handle,
            str(user.get("name") or handle),
            str(user.get("profile_image_url_https") or ""),
            f"https://x.com/{handle}" if handle else "",
        ),
        str(parent.get("text") or ""),
        parent.get("created_at") or None,
        url=f"https://x.com/{handle}/status/{parent_id}",
        media_list=_parent_media(parent),
        stats_obj=model.stats(
            likes=parent.get("favorite_count"),
            comments=parent.get("reply_count"),
            reposts=parent.get("retweet_count"),
        ),
        capabilities_obj=model.capabilities(like=actions, comment=actions, share=True, media=True),
        stream_ids=[str(stream.get("id") or "")],
        ref={"tweet_id": parent_id, "browser": True},
        extra={"browser": True},
    )


def _extract(
    page: browser.Page,
    limit: int,
    *,
    following: bool = False,
    before: str = "",
    before_id: str = "",
    cached_items: int = 0,
) -> list[dict[str, Any]]:
    start_px = 0
    if before:
        # One page for the card, not the whole profile tail. A smaller target
        # stops the scroll as soon as enough older posts exist.
        limit = min(max(1, limit), 30)
        scrolls = 24
        step = 2400
        dwell = 300
        attempts = 3
        try:
            cutoff_ms = int(model.parse_time(before).timestamp() * 1000)
        except Exception:
            cutoff_ms = 0
    else:
        scrolls = max(3, min(8, int(math.ceil(max(1, limit) / 8.0))))
        step = 900
        dwell = 250
        attempts = 3
        cutoff_ms = 0
    script = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const clean = s => String(s || '').replace(/\s+/g, ' ').trim();
  // X paints emoji as <img alt="🚀"> inside the tweet text, so innerText
  // silently drops them. Walk the real nodes and turn each image back into
  // its Unicode alt text; the widget then renders it with the Twemoji SVGs.
  const textOf = (root) => {
    let out = '';
    const walk = (node) => {
      if (!node) return;
      if (node.nodeType === Node.TEXT_NODE) {
        out += node.nodeValue || '';
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE)
        return;
      const tag = node.tagName;
      if (tag === 'IMG') {
        out += node.getAttribute('alt') || '';
        return;
      }
      if (tag === 'BR') {
        out += '\n';
        return;
      }
      const block = tag === 'DIV' || tag === 'P';
      if (block && out && !out.endsWith('\n'))
        out += '\n';
      for (const child of node.childNodes)
        walk(child);
      if (block && out && !out.endsWith('\n'))
        out += '\n';
    };
    walk(root);
    return out;
  };
  const seen = new Map();
  const nodes = new Map();
  // The signed-in account, so its replies can be told from the timeline's.
  const ownLink = document.querySelector('a[data-testid="AppTabBar_Profile_Link"]');
  const ownHandle = ownLink ? String(ownLink.getAttribute('href') || '').replace(/^\//, '').toLowerCase() : '';
  const want = __LIMIT__;
  const cutoffMs = __CUTOFF_MS__;
  const isOlder = (value) => cutoffMs <= 0 || Date.parse(value.created) < cutoffMs;
  const countOlder = () => {
    let total = 0;
    for (const value of seen.values())
      if (isOlder(value))
        total++;
    return total;
  };
  // A status page ends the conversation with a "Discover more" cell followed
  // by ordinary tweet articles. Match the cell by its own text first, but keep
  // a structural fallback: the heading is localised ("Découvrir plus", …), so
  // text alone misses non-English sessions and recommendation posts leak into
  // the thread. The rail is the only conversation cell with a heading and no
  // tweet that is followed by tweet cells.
  const discoverCell = () => {
    const cells = [...document.querySelectorAll('[data-testid="cellInnerDiv"]')];
    const titles = ['discover more', 'sourced from across x', 'découvrir plus',
                    'provenant de partout sur x', 'provenant de x'];
    for (const cell of cells) {
      const text = String(cell.innerText || '').replace(/\s+/g, ' ').trim().toLowerCase();
      if (text.length < 300 && titles.some(t => text.includes(t)))
        return cell;
    }
    for (let i = 0; i < cells.length; i++) {
      const cell = cells[i];
      if (cell.querySelector('article[data-testid="tweet"]'))
        continue;
      const heading = cell.querySelector('h2[role="heading"], [role="heading"]');
      if (!heading || !String(heading.innerText || '').trim())
        continue;
      let followedByTweet = false;
      for (let j = i + 1; j < cells.length; j++) {
        if (cells[j].querySelector('article[data-testid="tweet"]')) {
          followedByTweet = true;
          break;
        }
      }
      if (followedByTweet)
        return cell;
    }
    // The heading is sometimes outside the cell list. Find the heading node
    // itself and stop at the cell that contains it.
    const heading = [...document.querySelectorAll('h1,h2,[role="heading"]')]
      .find(node => /^(discover more|sourced from across x|découvrir plus|provenant de partout sur x)$/i.test(String(node.innerText || '').trim()));
    if (heading)
      return heading.closest('[data-testid="cellInnerDiv"]') || heading;
    return null;
  };
  const afterDiscover = (cell, node) =>
    !!cell && !!node && !!(cell.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING);
  const stat = (root, name) => {
    // Liking swaps the button's test id from like to unlike (and reposting
    // does the same for retweet), so the count must be read from either.
    const names = name === 'like' ? ['like', 'unlike']
      : (name === 'retweet' ? ['retweet', 'unretweet'] : [name]);
    for (const candidate of names) {
      const el = root.querySelector('[data-testid="' + candidate + '"]');
      const label = el ? (el.getAttribute('aria-label') || '') : '';
      if (label)
        return label;
    }
    return '';
  };
  const count = (label) => {
    const m = String(label || '').match(/([\d.,]+)\s*([KMB])?/i);
    return m ? {value: m[1], suffix: m[2] || ''} : {value: '', suffix: ''};
  };
  const collect = () => {
    // A status page ends the conversation with a "Discover more" rail made of
    // ordinary tweet articles. They are recommendations, not replies, so stop
    // at the heading's cell instead of adding them to the thread.
    const discover = discoverCell();
    for (const a of document.querySelectorAll('article[data-testid="tweet"]')) {
      if (afterDiscover(discover, a))
        continue;
      if (a.querySelector('[data-testid="placementTracking"]'))
        continue;
      const context = clean((a.querySelector('[data-testid="socialContext"]') || {}).innerText || '');
      if (/promoted|advertisement/i.test(context))
        continue;
      // X no longer prints "Replying to @…" in every timeline. A self-thread
      // still draws a short vertical connector above the avatar; that is the
      // only DOM signal that this tweet continues an earlier one.
      let threaded = false;
      const articleTop = a.getBoundingClientRect().top;
      for (const line of a.querySelectorAll('div')) {
        const style = getComputedStyle(line);
        if (style.width !== '2px')
          continue;
        const height = parseFloat(style.height);
        if (!(height > 2 && height < 40))
          continue;
        if (line.getBoundingClientRect().top - articleTop < 80) {
          threaded = true;
          break;
        }
      }
      const time = a.querySelector('time[datetime]');
      const link = time ? time.closest('a') : null;
      const status = link ? link.href : '';
      const idMatch = status.match(/\/status\/(\d+)/);
      if (!idMatch)
        continue;
      const id = idMatch[1];
      if (seen.has(id))
        continue;
      const user = a.querySelector('[data-testid="User-Name"]');
      const profile = user
        ? Array.from(user.querySelectorAll('a[href^="/"]'))
            .map(x => ({href: x.getAttribute('href') || '', text: clean(textOf(x))}))
            .filter(x => /^\/[A-Za-z0-9_]+$/.test(x.href))
        : [];
      const handle = (profile[0] ? profile[0].href : '').replace(/^\//, '');
      const name = (profile[0] ? profile[0].text : '') || handle;
      const handleText = (profile.find(x => x.text.startsWith('@')) || {text: '@' + handle}).text.replace(/^@/, '');
      let replyTo = '';
      for (const node of a.querySelectorAll('div,span')) {
        const label = String(node.innerText || '').trim();
        if (label.length < 120 && /^Replying to\b/i.test(label)) {
          const mentioned = label.match(/@([A-Za-z0-9_]+)/);
          if (mentioned) {
            replyTo = mentioned[1];
            break;
          }
        }
      }
      const text = String(textOf(a.querySelector('[data-testid="tweetText"]')) || '')
        .replace(/\r/g, '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
      const avatar = (a.querySelector('[data-testid="Tweet-User-Avatar"] img') || {}).src || '';
      const photoNodes = [
        ...a.querySelectorAll('[data-testid="tweetPhoto"] img'),
        ...a.querySelectorAll('a[href*="/photo/"] img')
      ];
      const photoSeen = new Set();
      const photos = [];
      const photoKey = (src) => {
        const match = String(src || '').match(/^https?:\/\/pbs\.twimg\.com\/media\/([^.?]+)/);
        return match ? match[1] : String(src || '');
      };
      for (const img of photoNodes) {
        const key = photoKey(img.src);
        if (!img.src || photoSeen.has(key))
          continue;
        photoSeen.add(key);
        photos.push({
          url: img.src, alt: img.alt || '',
          width: img.naturalWidth || 0, height: img.naturalHeight || 0
        });
      }
      const video = a.querySelector('[data-testid="videoPlayer"] video') || a.querySelector('[data-testid="videoComponent"] video');
      const hasVideo = !!(video || a.querySelector('[data-testid="videoPlayer"]') || a.querySelector('[data-testid="videoComponent"]'));
      const poster = (video && video.poster) || (a.querySelector('[data-testid="videoPlayer"] img') || {}).src || '';
      const card = a.querySelector('[data-testid="card.wrapper"]');
      const cardLink = card ? card.querySelector('a') : null;
      const cardImage = card ? card.querySelector('img') : null;
      const likeButton = a.querySelector('[data-testid="like"], [data-testid="unlike"]');
      const liked = !!likeButton && (
        likeButton.getAttribute('data-testid') === 'unlike'
        || /liked/i.test(likeButton.getAttribute('aria-label') || '')
      );
      const group = a.querySelector('[role="group"][aria-label]');
      const groupLabel = group ? (group.getAttribute('aria-label') || '') : '';
      const views = groupLabel.match(/([\d.,]+)\s*([KMB])?\s+views/i);
      nodes.set(id, a);
      seen.set(id, {
        id, status, created: time ? (time.getAttribute('datetime') || '') : '',
        name, handle: handleText, avatar, text, context, photos, liked,
        replyTo, selfReply: replyTo !== '' && replyTo.toLowerCase() === handleText.toLowerCase(),
        own: ownHandle !== '' && ownHandle === handleText.toLowerCase(),
        threaded,
        video: hasVideo ? {
          poster,
          width: video ? (video.videoWidth || 0) : 0,
          height: video ? (video.videoHeight || 0) : 0
        } : null,
        card: cardLink ? {
          url: cardLink.href,
          image: cardImage ? cardImage.src : '',
          width: cardImage ? (cardImage.naturalWidth || 0) : 0,
          height: cardImage ? (cardImage.naturalHeight || 0) : 0,
          text: clean(card.innerText)
        } : null,
        stats: {
          replies: count(stat(a, 'reply')),
          reposts: count(stat(a, 'retweet')),
          likes: count(stat(a, 'like')),
          views: views ? {value: views[1], suffix: views[2] || ''} : {value: '', suffix: ''}
        }
      });
    }
  };
  if (__FOLLOWING__) {
    const tab = Array.from(document.querySelectorAll('[role="tab"]')).find(t => /^Following$/i.test((t.innerText || '').trim()));
    if (tab) {
      tab.click();
      await sleep(1200);
    }
  }
  if (__START_PX__ > 0) {
    window.scrollTo(0, Math.min(__START_PX__, Math.max(0, document.body.scrollHeight - window.innerHeight)));
    await sleep(320);
    collect();
  } else {
    window.scrollTo(0, 0);
    await sleep(220);
    collect();
  }
  let stalled = 0;
  for (let i = 0; i < __SCROLLS__; i++) {
    if (cutoffMs > 0 && countOlder() >= want)
      break;
    const beforeCount = seen.size;
    window.scrollBy(0, __STEP__);
    // Most loads land within a couple of frames. Two checks per step keep
    // the cost of a deep page bounded; the collect walk is the expensive part.
    for (let attempt = 0; attempt < __ATTEMPTS__; attempt++) {
      await sleep(__DWELL__);
      collect();
      if (seen.size > beforeCount)
        break;
    }
    // The profile timeline ends at some depth. Three steps without a new
    // tweet means there is nothing older to collect, so stop instead of
    // grinding through the rest of the budget.
    if (seen.size === beforeCount)
      stalled++;
    else
      stalled = 0;
    if (stalled >= 3)
      break;
  }
  // The heading can load after some recommendation cells on a slow page.
  // Filter again against the final DOM instead of trusting collection order.
  const discover = discoverCell();
  const out = [];
  for (const [id, value] of seen) {
    if (afterDiscover(discover, nodes.get(id)))
      continue;
    if (cutoffMs > 0 && !isOlder(value))
      continue;
    out.push(value);
  }
  return out.slice(0, want);
})()
"""
    script = script.replace("__FOLLOWING__", "true" if following else "false")
    script = script.replace("__SCROLLS__", str(scrolls))
    script = script.replace("__STEP__", str(step))
    script = script.replace("__DWELL__", str(dwell))
    script = script.replace("__CUTOFF_MS__", str(cutoff_ms))
    script = script.replace("__START_PX__", str(start_px))
    script = script.replace("__ATTEMPTS__", str(attempts))
    script = script.replace("__LIMIT__", str(max(1, limit)))
    value = page.evaluate(script)
    return value if isinstance(value, list) else []


def _image_url(url: str) -> str:
    value = str(url or "")
    if "pbs.twimg.com/" not in value:
        return value
    value = value.replace("format=webp", "format=jpg").replace("format=avif", "format=jpg")
    # X often emits ``?format=jpg&name=`` with an empty size. pbs.twimg.com
    # answers that with 404, so every image embed looked broken. Name a real
    # rendition instead.
    parts = urlsplit(value)
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(key == "name" and item == "" for key, item in query):
        query = [(key, item if key != "name" else "large") for key, item in query]
        value = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    elif "format=" in parts.query and "name=" not in parts.query:
        value = value + "&name=large"
    return value


def _media(value: dict[str, Any], status: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for photo in value.get("photos") or []:
        if not isinstance(photo, dict):
            continue
        url = _image_url(str(photo.get("url") or ""))
        if not url:
            continue
        out.append(
            model.media(
                "image",
                url,
                thumbnail_url=url,
                alt=str(photo.get("alt") or ""),
                width=photo.get("width"),
                height=photo.get("height"),
                title="Photo",
                external_url=status,
            )
        )
    video = value.get("video")
    if isinstance(video, dict):
        poster = _image_url(str(video.get("poster") or ""))
        out.append(
            model.media(
                "video",
                status,
                thumbnail_url=poster,
                width=video.get("width"),
                height=video.get("height"),
                mime="",
                title="Video",
                external_url=status,
            )
        )
    card = value.get("card")
    if isinstance(card, dict):
        url = str(card.get("url") or "")
        if url and url != status:
            text = str(card.get("text") or "")
            out.append(
                model.media(
                    "link",
                    url,
                    thumbnail_url=_image_url(str(card.get("image") or "")),
                    width=card.get("width"),
                    height=card.get("height"),
                    title=text[:120],
                    alt=text,
                    external_url=url,
                )
            )
    return out


def _avatar_url(url: str) -> str:
    value = str(url or "")
    if "profile_images" not in value:
        return value
    # X serves 48/64/200/400 px renditions. Dropping the size suffix asks
    # pbs.twimg.com for the original upload, which is what the avatar faces
    # need for their 4× depth texture.
    return re.sub(r"_(normal|bigger|mini|200x200|400x400)(\.[a-zA-Z]+)", r"\2", value)


def _author(value: dict[str, Any]) -> dict[str, Any]:
    handle = str(value.get("handle") or "")
    return model.author(
        handle,
        handle,
        str(value.get("name") or handle),
        _avatar_url(str(value.get("avatar") or "")),
        f"https://x.com/{handle}" if handle else "",
    )


def _items(values: list[dict[str, Any]], stream: dict[str, Any], config: Config) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    actions = actions_enabled(config) if config is not None else False
    name = str(stream.get("id") or "").split("/", 1)[-1]
    tab = str((stream.get("extra") or {}).get("filter") or "").lower()
    profile_posts = name.startswith("user_") and tab in ("", "posts")
    for value in values:
        if not isinstance(value, dict):
            continue
        tweet_id = str(value.get("id") or "")
        status = str(value.get("status") or "")
        if not tweet_id or not status:
            continue
        stats = value.get("stats") or {}
        item = model.item(
            f"twitter/{tweet_id}",
            "twitter",
            _author(value),
            str(value.get("text") or ""),
            str(value.get("created") or "") or model.utcnow(),
            url=status,
            media_list=_media(value, status),
            stats_obj=model.stats(
                likes=_count(stats.get("likes")),
                comments=_count(stats.get("replies")),
                reposts=_count(stats.get("reposts")),
                score=_count(stats.get("views")),
            ),
            liked=value.get("liked") if isinstance(value.get("liked"), bool) else None,
            capabilities_obj=model.capabilities(like=actions, comment=actions, share=True, media=True),
            stream_ids=[str(stream.get("id") or "")],
            ref={"tweet_id": tweet_id, "conversation_id": tweet_id, "browser": True},
            extra={"browser": True, "context": str(value.get("context") or "")},
        )
        item["_self_reply"] = value.get("selfReply") is True
        item["_own"] = value.get("own") is True
        item["_reply_to"] = str(value.get("replyTo") or "").lstrip("@").lower()
        item["_threaded"] = value.get("threaded") is True
        out.append(item)

    # Resolve the real parent for every reply/thread continuation. The
    # timeline DOM no longer prints "Replying to @…"; the syndication payload
    # carries in_reply_to_status_id_str and the parent tweet itself.
    needs_parent = [
        item for item in out
        if item.get("_threaded") or item.get("_self_reply") or (item.get("_own") and item.get("_reply_to"))
    ]
    if needs_parent and config is not None and getattr(config, "paths", None) is not None:
        def annotate(item: dict[str, Any]) -> None:
            tweet_id = str((item.get("ref") or {}).get("tweet_id") or "")
            if not tweet_id:
                return
            info = _reply_info(config, tweet_id)
            item["_parent_id"] = str(info.get("parent_id") or "")
            item["_parent_value"] = info.get("parent") or {}

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(annotate, needs_parent))

    position = {id(value): index for index, value in enumerate(out)}
    by_id = {str(value.get("id")): value for value in out}
    synthetic: dict[str, dict[str, Any]] = {}
    grouped: list[dict[str, Any]] = []

    def attach(parent: dict[str, Any], item: dict[str, Any]) -> None:
        comment = model.comment(
            str(item.get("id") or ""),
            str(parent.get("id") or ""),
            item.get("author") or model.author("", "", "", "", ""),
            str(item.get("body") or ""),
            item.get("created_at"),
            parent_id=str(parent.get("id") or ""),
            depth=0,
            url=str(item.get("url") or ""),
            media_list=item.get("media") or [],
            stats_obj=item.get("stats") or model.stats(),
            liked=item.get("liked"),
            capabilities_obj=item.get("capabilities") or model.capabilities(),
            ref=dict(item.get("ref") or {}),
        )
        preview = list(parent.get("comments_preview") or [])
        preview.append(comment)
        if len(preview) > 8:
            preview = preview[-8:]
        parent["comments_preview"] = preview
        parent["kind"] = "thread"
        stats_obj = dict(parent.get("stats") or {})
        stats_obj["comments"] = max(int(stats_obj.get("comments") or 0), len(preview))
        parent["stats"] = stats_obj
        parent["comment_count"] = stats_obj["comments"]
        latest = dict((parent.get("extra") or {}).get("latest") or {})
        if str(item.get("created_at") or "") > str(latest.get("created_at") or ""):
            latest = {"created_at": item.get("created_at"), "author": item.get("author")}
        extra = dict(parent.get("extra") or {})
        extra["latest"] = latest
        parent["extra"] = extra

    for index, item in enumerate(out):
        self_reply = item.get("_self_reply") is True
        own = item.get("_own") is True
        reply_to = str(item.get("_reply_to") or "")
        threaded = item.get("_threaded") is True
        # Own commentary on somebody else's post belongs to that conversation,
        # not to the timeline as a standalone post.
        commentary = own and not self_reply and reply_to != ""
        if self_reply or commentary or threaded:
            parent = None
            parent_id = str(item.get("_parent_id") or "")
            if parent_id:
                candidate = by_id.get(f"twitter/{parent_id}")
                if candidate is not None and candidate is not item:
                    parent = candidate
                if parent is None and item.get("_parent_value"):
                    # The parent is not on the timeline page. Bring it in when
                    # this is a self-thread or the reader's own commentary;
                    # showing the reply alone would break the conversation.
                    candidate = synthetic.get(parent_id)
                    if candidate is None:
                        candidate = _parent_item(
                            {"parent_id": parent_id, "parent": item.get("_parent_value")},
                            stream,
                            config,
                        )
                        if candidate is not None:
                            parent_handle = str((candidate.get("author") or {}).get("handle") or "").lower()
                            reply_handle = str((item.get("author") or {}).get("handle") or "").lower()
                            if own or (parent_handle != "" and parent_handle == reply_handle):
                                synthetic[parent_id] = candidate
                                by_id[str(candidate.get("id"))] = candidate
                                grouped.append(candidate)
                            else:
                                candidate = None
                    parent = candidate
            if parent is None and not parent_id:
                # The lookup failed; fall back to the rendered neighbour for a
                # connector, or the nearest older same-author post.
                if self_reply:
                    wanted = str((item.get("author") or {}).get("handle") or "").lower()
                    window = 24 * 3600
                elif commentary:
                    wanted = reply_to
                    window = 7 * 86400
                else:
                    wanted = str((item.get("author") or {}).get("handle") or "").lower()
                    window = 12 * 3600
                parent_time = None
                for candidate in out:
                    if candidate is item or candidate.get("_self_reply") is True:
                        continue
                    if candidate.get("_own") is True and str(candidate.get("_reply_to") or "") != "":
                        continue
                    if str((candidate.get("author") or {}).get("handle") or "").lower() != wanted:
                        continue
                    if str(candidate.get("created_at") or "") >= str(item.get("created_at") or ""):
                        continue
                    try:
                        delta = (model.parse_time(item.get("created_at")) - model.parse_time(candidate.get("created_at"))).total_seconds()
                    except Exception:
                        continue
                    if delta < 0 or delta > window:
                        continue
                    if parent is None or str(candidate.get("created_at") or "") > str(parent_time or ""):
                        parent = candidate
                        parent_time = candidate.get("created_at")
                if parent is not None and threaded and not self_reply and not commentary:
                    if abs(position.get(id(parent), -99) - index) > 1:
                        parent = None
            if parent is not None:
                attach(parent, item)
                continue
            if commentary:
                continue
        grouped.append(item)

    # The reader's own posts are feed posts too. A reply may also live in its
    # parent's comments preview for context, but it must still have its own
    # root so the main feed can show it. Mark it so the promoted-comment filter
    # does not remove it as a duplicate.
    own_items = [item for item in out if item.get("_own") is True]
    grouped_ids = {str(item.get("id") or "") for item in grouped}
    for item in own_items:
        extra = dict(item.get("extra") or {})
        extra["own"] = True
        item["extra"] = extra
        if str(item.get("id") or "") in grouped_ids:
            continue
        grouped.append(item)
        grouped_ids.add(str(item.get("id") or ""))
    for item in grouped:
        if profile_posts and (item.get("_parent_id") or item.get("_threaded") or item.get("_self_reply")):
            continue
        item.pop("_self_reply", None)
        item.pop("_own", None)
        item.pop("_reply_to", None)
        item.pop("_threaded", None)
        item.pop("_parent_id", None)
        item.pop("_parent_value", None)
    return grouped

def _status_id(value: dict[str, Any]) -> str:
    candidate = str((value.get("ref") or {}).get("tweet_id") or "")
    if not candidate:
        status = str(value.get("url") or "")
        candidate = status.rstrip("/").rsplit("/", 1)[-1]
    if not candidate:
        candidate = str(value.get("id") or "").rsplit("/", 1)[-1]
    return candidate if candidate.isdigit() else ""


def _article_finder(target_id: str) -> str:
    return """
  const targetId = """ + json.dumps(target_id) + """;
  const pick = () => [...document.querySelectorAll('article[data-testid="tweet"]')].find(a => {
    const time = a.querySelector('time[datetime]');
    const link = time ? time.closest('a') : null;
    return link && String(link.href).includes('/status/' + targetId);
  });
"""


def set_like(config: Config, item: dict[str, Any], on: bool, limit: int = 0) -> bool:
    endpoint = _endpoint(config)
    if not endpoint:
        raise browser.BrowserError("no browser DevTools endpoint is configured for X")
    if not actions_enabled(config):
        raise browser.BrowserError("browser actions are disabled")
    target_id = _status_id(item)
    status = str(item.get("url") or "")
    if not target_id or not status:
        raise browser.BrowserError("this post cannot be liked from the browser")
    page = browser.Browser(endpoint).open(status, background=True)
    try:
        if _source(config).get("browser_activate", True):
            page.activate()
        if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
            raise browser.BrowserError("X did not finish loading")
        if not page.wait_for("!!document.querySelector('article[data-testid=\"tweet\"]')", timeout=15.0):
            raise browser.BrowserError("X returned no posts")
        script = """
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
""" + _article_finder(target_id) + """
  let article = pick();
  if (!article) return {ok: false, error: 'post not found'};
  let button = article.querySelector('[data-testid="like"], [data-testid="unlike"]');
  if (!button) return {ok: false, error: 'like button not found'};
  const likedNow = () => {
    const current = pick()?.querySelector('[data-testid="like"], [data-testid="unlike"]');
    return !!current && (current.getAttribute('data-testid') === 'unlike' || /liked/i.test(current.getAttribute('aria-label') || ''));
  };
  if (likedNow() === """ + ("true" if on else "false") + """) return {ok: true, liked: likedNow(), changed: false};
  button.click();
  await sleep(1300);
  return {ok: likedNow() === """ + ("true" if on else "false") + """, liked: likedNow(), changed: true, error: 'like did not change'};
})()
"""
        result = page.evaluate(script)
        if not isinstance(result, dict) or result.get("ok") is not True:
            error = result.get("error") if isinstance(result, dict) else ""
            raise browser.BrowserError(str(error or "could not update the like"))
        _clear_cache(config)
        return True
    finally:
        page.close()


def post_comment(config: Config, item: dict[str, Any], body: str, reply_to: str = "") -> dict[str, Any]:
    endpoint = _endpoint(config)
    if not endpoint:
        raise browser.BrowserError("no browser DevTools endpoint is configured for X")
    if not actions_enabled(config):
        raise browser.BrowserError("browser actions are disabled")
    text = str(body or "").strip()
    if not text:
        raise browser.BrowserError("comment is empty")
    target_id = ""
    if reply_to:
        target_id = str(reply_to).rstrip("/").rsplit("/", 1)[-1]
    if not target_id.isdigit():
        target_id = _status_id(item)
    if not target_id:
        raise browser.BrowserError("this post cannot be replied to from the browser")
    status = f"https://x.com/i/status/{target_id}"
    page = browser.Browser(endpoint).open(status, background=True)
    try:
        if _source(config).get("browser_activate", True):
            page.activate()
        if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
            raise browser.BrowserError("X did not finish loading")
        if not page.wait_for("!!document.querySelector('article[data-testid=\"tweet\"]')", timeout=15.0):
            raise browser.BrowserError("X returned no posts")
        open_script = """
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
""" + _article_finder(target_id) + """
  const article = pick();
  if (!article) return {ok: false, error: 'post not found'};
  const reply = article.querySelector('[data-testid="reply"]');
  if (!reply) return {ok: false, error: 'reply button not found'};
  reply.click();
  await sleep(900);
  const editor = document.querySelector('div[data-testid="tweetTextarea_0"][contenteditable="true"], div[role="textbox"][contenteditable="true"]');
  if (!editor) return {ok: false, error: 'reply composer did not open'};
  editor.focus();
  return {ok: true};
})()
"""
        opened = page.evaluate(open_script)
        if not isinstance(opened, dict) or opened.get("ok") is not True:
            error = opened.get("error") if isinstance(opened, dict) else ""
            raise browser.BrowserError(str(error or "could not open the reply composer"))
        page.insert_text(text)
        submit_script = """
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  await sleep(400);
  const buttons = [...document.querySelectorAll('button[data-testid="tweetButton"], button[data-testid="tweetButtonInline"]')];
  const visible = button => button && button.getBoundingClientRect().width > 0 && button.getBoundingClientRect().height > 0;
  const button = buttons.find(b => !b.disabled && visible(b)) || buttons.find(b => !b.disabled);
  if (!button) return {ok: false, error: 'reply button is disabled or missing'};
  button.click();
  let lastText = '';
  for (let i = 0; i < 20; i++) {
    await sleep(300);
    const editor = document.querySelector('div[data-testid="tweetTextarea_0"][contenteditable="true"], div[role="textbox"][contenteditable="true"]');
    if (!editor) return {ok: true};
    lastText = String(editor.innerText || '').trim();
    const toast = document.querySelector('[data-testid="toast"]');
    const message = toast ? String(toast.innerText || '') : '';
    if (message && /(error|failed|couldn.t|not sent|try again)/i.test(message))
      return {ok: false, error: message.slice(0, 200)};
    if (lastText === '') return {ok: true};
  }
  return {ok: false, composerOpen: true, error: lastText === '' ? '' : 'reply did not submit'};
})()
"""
        submitted = page.evaluate(submit_script)
        if not isinstance(submitted, dict) or submitted.get("ok") is not True:
            error = submitted.get("error") if isinstance(submitted, dict) else ""
            raise browser.BrowserError(str(error or "could not send the reply"))
        own = page.evaluate(r"""(() => {
          const link = document.querySelector('a[data-testid="AppTabBar_Profile_Link"]');
          if (link) {
            const image = link.querySelector('img');
            return {handle: String(link.getAttribute('href') || '').replace(/^\//, ''), avatar: image ? image.src : ''};
          }
          const switcher = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]');
          if (switcher) {
            const image = switcher.querySelector('img');
            const handle = String(switcher.innerText || '').match(/@([A-Za-z0-9_]+)/);
            return {handle: handle ? handle[1] : '', avatar: image ? image.src : ''};
          }
          return null;
        })()""", await_promise=False) or {}
        values = _extract(page, 12)
    finally:
        page.close()
    normalized = " ".join(text.split())
    found = None
    for value in values:
        if not isinstance(value, dict):
            continue
        if " ".join(str(value.get("text") or "").split()) != normalized:
            continue
        if own.get("handle"):
            if str(value.get("handle") or "") != str(own.get("handle")):
                continue
            if value.get("own") is False:
                continue
        found = value
        break
    if found is None:
        for value in values:
            if isinstance(value, dict) and " ".join(str(value.get("text") or "").split()) == normalized:
                found = value
                break
    _clear_cache(config)
    if found is not None:
        status_url = str(found.get("status") or status)
        tweet_id = str(found.get("id") or "")
        return model.comment(
            f"twitter/{tweet_id}" if tweet_id else f"twitter/browser-{int(time.time() * 1000)}",
            str(item.get("id") or ""),
            _author(found),
            str(found.get("text") or text),
            str(found.get("created") or "") or model.utcnow(),
            parent_id=str(reply_to or item.get("id") or ""),
            depth=1,
            url=status_url,
            media_list=_media(found, status_url),
            stats_obj=model.stats(
                likes=_count((found.get("stats") or {}).get("likes")),
                comments=_count((found.get("stats") or {}).get("replies")),
                reposts=_count((found.get("stats") or {}).get("reposts")),
                score=_count((found.get("stats") or {}).get("views")),
            ),
            capabilities_obj=model.capabilities(like=True, comment=True, share=True),
            ref={"tweet_id": tweet_id, "browser": True, "mine": True},
        )
    handle = str(own.get("handle") or "")
    return model.comment(
        f"twitter/browser-{int(time.time() * 1000)}",
        str(item.get("id") or ""),
        model.author(handle, handle, handle, str(own.get("avatar") or ""), f"https://x.com/{handle}" if handle else ""),
        text,
        model.utcnow(),
        parent_id=str(reply_to or item.get("id") or ""),
        depth=1,
        url=status,
        capabilities_obj=model.capabilities(like=True, comment=True, share=True),
        ref={"browser": True, "mine": True},
    )


def _item_is_older(item: dict[str, Any], before: str, before_id: str) -> bool:
    if not before:
        return True
    created = str(item.get("created_at") or "")
    if created < before:
        return True
    if created > before or not before_id:
        return False
    return str(item.get("id") or "") < before_id


def _merge_cache(cached: list[dict[str, Any]], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Union by id, newest first, so deeper pages add to the cache."""
    by_id: dict[str, dict[str, Any]] = {}
    for value in list(cached) + list(items):
        if isinstance(value, dict) and value.get("id"):
            by_id[str(value["id"])] = value
    return sorted(by_id.values(), key=lambda value: str(value.get("created_at") or ""), reverse=True)


def _parse_compact(value: Any) -> int | None:
    text = str(value or "").strip().replace(",", "")
    match = re.search(r"([\d.]+)\s*([KMB])?", text, re.IGNORECASE)
    if not match:
        return None
    try:
        number = float(match.group(1))
    except ValueError:
        return None
    suffix = (match.group(2) or "").upper()
    if suffix == "K":
        number *= 1_000
    elif suffix == "M":
        number *= 1_000_000
    elif suffix == "B":
        number *= 1_000_000_000
    return int(number)


_PROFILE_SCRIPT = r"""(() => {
  const q = (s) => document.querySelector(s);
  const t = (e) => e ? String(e.innerText || '').trim() : '';
  const user = q('[data-testid="UserName"]');
  const spans = user ? Array.from(user.querySelectorAll('span')).map(t).filter(Boolean) : [];
  const handle = (spans.find(x => x.startsWith('@')) || '').replace(/^@/, '');
  const desc = q('[data-testid="UserDescription"]');
  const loc = q('[data-testid="UserLocation"]');
  const link = q('[data-testid="UserUrl"] a');
  const joined = q('[data-testid="UserJoinDate"]');
  const followers = Array.from(document.querySelectorAll('a[href]'))
    .find(a => /\/verified_followers$|\/followers$/.test(a.getAttribute('href') || ''));
  const following = Array.from(document.querySelectorAll('a[href]'))
    .find(a => /\/following$/.test(a.getAttribute('href') || ''));
  const posts = Array.from(document.querySelectorAll('a[href]'))
    .find(a => (a.getAttribute('href') || '').toLowerCase() === ('/' + handle).toLowerCase() && /posts/i.test(t(a)));
  const postsCount = ((document.body.innerText || '').match(/([\d.,]+[KMB]?)\s+Posts/i) || [])[1] || '';
  const images = Array.from(document.images).map(i => i.src || '');
  const banner = images.find(src => src.includes('profile_banners')) || '';
  const avatar = images.find(src => src.includes('profile_images') && /_200x200/.test(src))
    || images.find(src => src.includes('profile_images') && /_400x400/.test(src)) || '';
  const unfollow = q('[data-testid$="-unfollow"]');
  // Only look for a Follow button when this account is not already followed;
  // recommended-account Follow buttons can appear earlier in the DOM.
  const follow = unfollow ? null : q('[data-testid$="-follow"]');
  return {
    name: spans[0] || handle,
    handle,
    bio: t(desc),
    location: t(loc),
    website: link ? link.href : '',
    joined: t(joined),
    followers: t(followers),
    following: t(following),
    posts: postsCount || t(posts),
    avatar,
    banner,
    followingYou: !!unfollow,
    following: !!unfollow,
    canFollow: !!(follow || unfollow),
    followLabel: t(unfollow) || t(follow),
    tabs: Array.from(document.querySelectorAll('[role="tab"]')).map(t).filter(Boolean)
  };
})()"""

def _profile_path(config: Config, handle: str):
    return _cache_path(config, "profile-" + handle.lower())


def _read_profile_cache(config: Config, handle: str) -> dict[str, Any]:
    value = read_json(_profile_path(config, handle))
    if not isinstance(value, dict):
        return {}
    if int(value.get("version") or 0) != 3:
        return {}
    if time.time() - float(value.get("fetched_at") or 0) > 1800:
        return {}
    data = value.get("profile")
    return data if isinstance(data, dict) else {}


def _write_profile_cache(config: Config, handle: str, profile: dict[str, Any]) -> None:
    try:
        write_json(_profile_path(config, handle), {"version": 3, "fetched_at": int(time.time()), "profile": profile}, indent=None)
    except OSError:
        pass


def profile(config: Config, handle: str, *, refresh: bool = False) -> dict[str, Any]:
    """Read a profile header through the same logged-in browser as the feed."""
    handle = str(handle or "").strip().lstrip("@")
    if not handle:
        return {}
    if not refresh:
        cached = _read_profile_cache(config, handle)
        if cached:
            return cached
    endpoint = _endpoint(config)
    if not endpoint:
        return {}
    page = browser.Browser(endpoint).open("https://x.com/" + handle, background=True)
    try:
        if _source(config).get("browser_activate", True):
            page.activate()
        if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
            return {}
        if not page.wait_for("!!document.querySelector('[data-testid=\"UserName\"]')", timeout=20.0):
            return {}
        # Lazy header images need one tiny scroll to enter the viewport.
        page.evaluate("window.scrollTo(0, 8)", await_promise=False)
        time.sleep(1.2)
        page.evaluate("window.scrollTo(0, 0)", await_promise=False)
        time.sleep(0.8)
        value = page.evaluate(_PROFILE_SCRIPT)
    finally:
        page.close()
    if not isinstance(value, dict):
        return {}
    banner = str(value.get("banner") or "")
    if "profile_banners" in banner:
        banner = re.sub(r"/\d+x\d+$", "/1500x500", banner)
    avatar = _avatar_url(str(value.get("avatar") or ""))
    out = {
        "handle": str(value.get("handle") or handle),
        "display_name": str(value.get("name") or handle),
        "bio": str(value.get("bio") or ""),
        "location": str(value.get("location") or ""),
        "website": str(value.get("website") or ""),
        "joined": str(value.get("joined") or ""),
        "banner_url": banner,
        "avatar_url": avatar,
        "followers": _parse_compact(value.get("followers")),
        "following_count": _parse_compact(value.get("following")),
        "posts": _parse_compact(value.get("posts")),
        "following_you": value.get("followingYou") is True,
        "can_follow": value.get("canFollow") is True and actions_enabled(config),
        "following": value.get("following") is True,
        "url": "https://x.com/" + handle,
    }
    out["follow_label"] = "Following" if out["following"] else "Follow"
    _write_profile_cache(config, handle, out)
    return out


def set_follow(config: Config, handle: str, on: bool) -> dict[str, Any]:
    """Click the profile's own Follow/Unfollow button when actions are enabled."""
    handle = str(handle or "").strip().lstrip("@")
    if not handle:
        return {"ok": False, "error": "missing handle"}
    if not actions_enabled(config):
        return {"ok": False, "error": "X browser actions are disabled"}
    endpoint = _endpoint(config)
    if not endpoint:
        return {"ok": False, "error": "no browser DevTools endpoint"}
    page = browser.Browser(endpoint).open("https://x.com/" + handle, background=True)
    try:
        if _source(config).get("browser_activate", True):
            page.activate()
        if not page.wait_for("!!document.querySelector('[data-testid=\"UserName\"]')", timeout=20.0):
            return {"ok": False, "error": "the profile did not load"}
        selector = '[data-testid$="-unfollow"]' if on is False else '[data-testid$="-follow"]'
        clicked = page.evaluate(
            "(() => { const b = document.querySelector('" + selector + "'); if (!b) return false; b.click(); return true; })()",
            await_promise=False,
        )
        if not clicked:
            return {"ok": False, "error": "the follow button is not available"}
        time.sleep(1.5)
    finally:
        page.close()
    data = profile(config, handle, refresh=True)
    return {
        "ok": True,
        "following": bool(data.get("following")),
        "profile": data,
    }


def _following_path(config: Config):
    return config.paths.cache / "browser" / "x-following.json"


FOLLOWING_VERSION = 2


def _read_following(config: Config, ttl: float) -> list[dict[str, Any]]:
    value = read_json(_following_path(config))
    if not isinstance(value, dict):
        return []
    if int(value.get("version") or 0) != FOLLOWING_VERSION:
        return []
    if time.time() - float(value.get("fetched_at") or 0) > ttl:
        return []
    people = value.get("people")
    return people if isinstance(people, list) else []


def _write_following(config: Config, people: list[dict[str, Any]]) -> None:
    write_json(
        _following_path(config),
        {"version": FOLLOWING_VERSION, "fetched_at": time.time(), "people": people},
        indent=None,
    )


FOLLOWING_SCRIPT = r"""
(() => {
  const out = [];
  const seen = new Set();
  const cells = document.querySelectorAll('[data-testid="UserCell"]');
  for (const cell of cells) {
    const link = cell.querySelector('a[href^="/"]');
    if (!link) continue;
    const handle = (link.getAttribute('href') || '').split('/')[1] || '';
    if (!handle || seen.has(handle.toLowerCase())) continue;
    seen.add(handle.toLowerCase());
    const img = cell.querySelector('img[src*="profile_images"]');
    const lines = (cell.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
    out.push({handle, name: lines[0] || handle, avatar: img ? img.src : ''});
  }
  return out;
})()
"""


def _scrape_following(config: Config, limit: int) -> list[dict[str, Any]]:
    endpoint = _endpoint(config)
    if not endpoint:
        return []
    page = None
    try:
        page = browser.Browser(endpoint).open(
            "https://x.com/following", background=True
        )
        if _source(config).get("browser_activate", True):
            page.activate()
        if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
            return []
        if not page.wait_for(
            "!!document.querySelector('[data-testid=\"UserCell\"]')", timeout=20.0
        ):
            return []
        found: dict[str, dict[str, Any]] = {}
        for _ in range(8):
            values = page.evaluate(FOLLOWING_SCRIPT, await_promise=False) or []
            for value in values:
                if not isinstance(value, dict):
                    continue
                handle = str(value.get("handle") or "").strip().lstrip("@")
                if not handle or handle.lower() in found:
                    continue
                found[handle.lower()] = value
            if len(found) >= limit:
                break
            page.evaluate(
                "window.scrollTo(0, document.body.scrollHeight)",
                await_promise=False,
            )
            time.sleep(1.2)
        people: list[dict[str, Any]] = []
        for value in found.values():
            handle = str(value.get("handle") or "").strip().lstrip("@")
            person = model.author(
                handle,
                handle,
                str(value.get("name") or handle),
                _avatar_url(str(value.get("avatar") or "")),
                f"https://x.com/{handle}",
            )
            person["followed"] = True
            people.append(person)
        if people:
            _write_following(config, people)
        return people[:limit]
    except Exception:
        return []
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass


def contacts(config: Config, limit: int = 80) -> dict[str, Any]:
    """Actual followed people, for the person picker."""
    wanted = max(10, min(200, int(limit)))
    people = _read_following(config, 600)
    if not people:
        people = _scrape_following(config, wanted)
    if not people:
        # The Following timeline is a smaller fallback when the profile page
        # cannot be read (logged out, X changed markup, ...).
        try:
            items = _read_cache(config, "twitter/home", _refresh_ttl(config))
        except Exception:
            items = []
        seen: set[str] = set()
        for item in items:
            author = item.get("author") or {}
            handle = str(author.get("handle") or "").strip().lstrip("@")
            if not handle or handle.lower() in seen:
                continue
            seen.add(handle.lower())
            person = model.author(
                handle,
                handle,
                str(author.get("display_name") or handle),
                _avatar_url(str(author.get("avatar_url") or "")),
                f"https://x.com/{handle}",
            )
            person["followed"] = True
            people.append(person)
    return {
        "schema": "lucid.social/contacts",
        "schema_version": model.SCHEMA_VERSION,
        "source": "twitter",
        "people": people[:wanted],
    }


def fetch(
    config: Config,
    stream: dict[str, Any],
    limit: int = 40,
    before: str = "",
    before_id: str = "",
) -> list[dict[str, Any]]:
    endpoint = _endpoint(config)
    if not endpoint:
        raise browser.BrowserError("no browser DevTools endpoint is configured for X")
    ttl = _refresh_ttl(config)
    tab = str((stream.get("extra") or {}).get("filter") or "").lower()
    key = "items:v2:" + str(stream.get("id") or "") + (("|" + tab) if tab else "")
    cached = _read_cache(config, key, ttl) if ttl > 0 else []
    # A sparse Following timeline can return fewer than ten posts. A fresh
    # cache still means "do not open another browser tab"; the next scheduled
    # refresh will pick up the rest.
    if before:
        deeper = [item for item in cached if _item_is_older(item, before, before_id)]
        if len(deeper) >= limit:
            return deeper[:limit]
    elif cached and len(cached) >= limit:
        return cached[:limit]
    url = _url(config, stream, paging=bool(before))
    if not url:
        return []
    try:
        page = browser.Browser(endpoint).open(url, background=True)
        try:
            if _source(config).get("browser_activate", True):
                page.activate()
            if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
                raise browser.BrowserError("X did not finish loading")
            if not page.wait_for("!!document.querySelector('article[data-testid=\"tweet\"]')", timeout=15.0):
                text = str(page.evaluate("document.body.innerText.slice(0, 1500)", await_promise=False) or "")
                if "sign in" in text.lower() or "log in" in text.lower() or "/i/flow/login" in str(page.evaluate("location.href", await_promise=False)):
                    raise browser.BrowserError("log in to X in the browser tab first")
                raise browser.BrowserError("X returned no posts")
            values = _extract(
                page,
                limit,
                following=str(stream.get("id") or "").endswith("/home"),
                before=before,
                before_id=before_id,
                cached_items=len(cached),
            )
        finally:
            page.close()
    except Exception:
        if cached:
            deeper = [item for item in cached if _item_is_older(item, before, before_id)]
            return deeper[:limit] if before else cached[:limit]
        raise
    items = _items(values, stream, config)
    if before:
        items = [item for item in items if _item_is_older(item, before, before_id)]
    merged = _merge_cache(cached, items)
    if merged:
        _write_cache(config, key, merged, ttl)
    return items[:limit]


def thread(config: Config, item: dict[str, Any], limit: int = 60, refresh: bool = False) -> list[dict[str, Any]]:
    endpoint = _endpoint(config)
    if not endpoint:
        raise browser.BrowserError("no browser DevTools endpoint is configured for X")
    status = str(item.get("url") or "")
    tweet_id = str((item.get("ref") or {}).get("tweet_id") or "")
    if not status and tweet_id:
        status = f"https://x.com/i/status/{tweet_id}"
    if not status:
        return []
    ttl = _refresh_ttl(config)
    key = "thread:v2:" + str(item.get("id") or status)
    cached = [] if refresh else (_read_cache(config, key, ttl) if ttl > 0 else [])
    if cached:
        return cached[:limit]
    try:
        page = browser.Browser(endpoint).open(status, background=True)
        try:
            if _source(config).get("browser_activate", True):
                page.activate()
            if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
                raise browser.BrowserError("X did not finish loading")
            if not page.wait_for("!!document.querySelector('article[data-testid=\"tweet\"]')", timeout=15.0):
                raise browser.BrowserError("X returned no posts")
            values = _extract(page, max(limit + 5, 20))
        finally:
            page.close()
    except Exception:
        if cached:
            return cached[:limit]
        raise
    out: list[dict[str, Any]] = []
    actions = actions_enabled(config) if config is not None else False
    for value in values:
        if not isinstance(value, dict):
            continue
        tweet_id = str(value.get("id") or "")
        if not tweet_id or tweet_id == str((item.get("ref") or {}).get("tweet_id") or ""):
            continue
        status_url = str(value.get("status") or "")
        stats = value.get("stats") or {}
        ref = {"tweet_id": tweet_id, "browser": True}
        # The extractor already knows which timeline cards are the signed-in
        # account's own. Without this, a reply fetched from X replaced the
        # local overlay and lost its "mine" flag, so the composer/thread forgot
        # the correct own author and showed someone else's face.
        if value.get("own") is True:
            ref["mine"] = True
        out.append(
            model.comment(
                f"twitter/{tweet_id}",
                str(item.get("id") or ""),
                _author(value),
                str(value.get("text") or ""),
                str(value.get("created") or "") or model.utcnow(),
                parent_id=str(item.get("id") or ""),
                depth=1,
                url=status_url,
                media_list=_media(value, status_url),
                stats_obj=model.stats(
                    likes=_count(stats.get("likes")),
                    comments=_count(stats.get("replies")),
                    reposts=_count(stats.get("reposts")),
                    score=_count(stats.get("views")),
                ),
                liked=value.get("liked") if isinstance(value.get("liked"), bool) else None,
                capabilities_obj=model.capabilities(like=actions, comment=actions, share=True),
                ref=ref,
            )
        )
        if len(out) >= limit:
            break
    if out:
        _write_cache(config, key, out, ttl)
    return out
