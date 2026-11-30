# Writing an adapter

An adapter is a source translator. It is allowed to be messy about the source's
API; it is not allowed to be messy about the output.

```
source HTTP/CLI → adapter.fetch() → model.item() → service cache → widget
```

The base contract is `lucid_social/adapters/base.py`.

```python
class Adapter:
    id: str
    title: str
    glyph: str
    auth: str
    homepage: str
    description: str

    def configured(self, config) -> tuple[bool, str]: ...
    def streams(self, config) -> list[dict]: ...
    def fetch(self, stream, config, limit) -> list[dict]: ...
    def thread(self, item, config, limit) -> list[dict]: ...
    def post_comment(self, item, body, config, reply_to="") -> dict: ...
    def set_like(self, item, on, config) -> bool: ...
    def capabilities(self, config) -> dict: ...
```

## Rules

1. **Never return a source object.** Every item/comment/media/stream goes
   through `lucid_social.model`.
2. **`configured()` must not raise.** Return `(False, "set token X")` when
   something is missing. The picker shows the message.
3. **`streams()` must be cheap and safe.** It runs during the picker's listing.
   Cache is handled by the service (streams TTL), but do not make 200 requests
   inside it. Use configured ids or one listing request.
4. **`fetch()` returns newest-first or unsorted?** The service sorts the merged
   feed. Return items in any order; `created_at` is what matters.
5. **`thread()` returns oldest-first** and should cap at `limit`. Depth is a
   display hint.
6. **Write methods raise `NotSupported` or `AdapterError`** and the service turns
   that into a capability/outbox result. Never fake a success.
7. **Refuse to invent.** If the source does not expose a like count, use
   `None`. If it cannot post, `capabilities.comment = False`.

## Streams

Every major stream should be listed, even if not selected:

- home / For You / Following
- individual person
- list / server / channel / playlist
- sorted-by-new
- hot/trending
- search

Use `self.stream(name, title, subtitle=..., kind=..., glyph=..., configured=...)`.
The id is namespaced (`self.sid(name)` → `source/name`). It must remain stable.

Dynamic parts belong in `extra`, e.g. `{"channel_id": "123", "query": "lucid"}`.

## Fetching

`fetch(stream, config, limit)` receives the exact stream dict returned by
`streams()` (cache round-trips `extra`). Use `util.strip_html`, `util.first_sentence`
and `model.iso` for the common conversions.

```python
def fetch(self, stream, config, limit=40):
    values = http.get_json(...)
    out = []
    for value in values[:limit]:
        out.append(model.item(
            f"{self.id}/{value['id']}",
            self.id,
            model.author(...),
            util.strip_html(value.get("text") or ""),
            value.get("created_at"),
            title=value.get("title") or "",
            url=...,
            media_list=[model.media(...)],
            stats_obj=model.stats(likes=..., comments=...),
            capabilities_obj=self.capabilities(config),
            stream_ids=[stream["id"]],
            ref={"native_id": value["id"]},
        ))
    return out
```

## Comments and likes

`post_comment` returns a canonical `model.comment`. `reply_to` is a canonical
comment id; parse the native id out of it if the API needs it. `set_like` returns
the new boolean state. Both are called only when `capabilities()` says yes.

If a source can read comments but not write them, return comments in `thread()`
and leave `capabilities.comment = False`. The widget will still show the thread
and route a new comment through the relay/outbox.

## Grouping

If the source is conversational, set `capabilities.grouping = True` and emit
`kind: "thread"` with folded follow-ups. The reference implementation is
`DiscordAdapter._group`:

- start a root for a fresh author/burst
- same author inside `group_window_seconds` → `model.comment(..., grouped=True)`
- explicit reply → attach to that root's comment
- root `stats.comments` = number of folded comments

Do not leave grouping to the widget; different cards would disagree.

## Errors

Raise `AdapterError` with a short, non-secret message. The service records it in
`errors[]` and keeps the previous cache. `HTTPError` already redacts nothing, so
never include a token in a URL you log; prefer headers for API keys.

## Registry

Add the class to `ADAPTER_CLASSES` in `adapters/__init__.py`. The tuple order is
the picker order. Then add:

- a row in `docs/SOURCES.md`
- a fixture test in `tests/test_adapters.py` (no network)
- a config example in `config/config.example.toml`
- `DEFAULTS["sources"][id]` in `lucid_social/config.py`

No widget changes are needed. If you are tempted to add one, re-read
AGENTS.md's one invariant.

## Cache interaction

The service caches per stream in `~/.cache/lucid-social/items/<hash>.json` with
`fetched_at`. `--refresh` only refetches streams older than `cache.ttl_seconds`;
`--force` refetches all. Your adapter does not need its own cache, except for
cheap session tokens (Bluesky login) or metadata (Discord guild names).

Stream lists are cached separately and invalidated by the config fingerprint.
