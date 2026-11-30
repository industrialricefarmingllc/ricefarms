# The canonical data format

Version: **1** · envelope ids: `lucid.social/feed`, `lucid.social/streams`,
`lucid.social/thread`, `lucid.social/comment`, `lucid.social/like`,
`lucid.social/comment-request`.

The widget consumes this format and nothing else. The JSON Schemas in
`schema/` are normative; `lucid_social/model.py` is the executable version of
the same rules.

## Rules that apply everywhere

- **Every key is present.** A missing value is `null` for nullable scalars, `[]`
  for arrays, `""` for strings, `{}` for maps. Adapters should use the
  `model.*` builders rather than writing dicts by hand.
- **Timestamps** are ISO-8601 UTC with a `Z` suffix, e.g.
  `2026-11-04T09:55:38Z`. Seconds are enough; a source may provide fractional
  seconds.
- **Ids are opaque strings.** They must be stable across fetches. Namespacing
  by source and native id is the convention:
  `hackernews/50362980`, `bluesky/at://did:…/app.bsky.feed.post/…`,
  `discord/<channel>/<message>`, `youtube/<video>`, `nexusmods/<game>/<mod>`,
  `demo/aurora`.
- **`ref` is for the adapter.** It carries ids needed to fetch a thread, post a
  comment or toggle a like. The widget never reads it.
- **`extra` is for display context that has no first-class field yet.** Examples:
  `views`, `external_embed`, `quoted`. The widget may use known keys but must
  tolerate unknown ones.
- **Null ≠ zero.** `stats.likes: null` means the source does not expose likes.
  `0` means it exposes them and the count is zero.
- **Text is plain.** Adapters strip source HTML (`util.strip_html`). The widget
  linkifies URLs itself. `body_format` exists for future adapters; it is
  currently always `plain` in practice.

## `lucid.social/feed`

```json
{
  "schema": "lucid.social/feed",
  "schema_version": 2,
  "generated_at": "2026-11-04T10:00:00Z",
  "widget_id": "w138",
  "items": [],
  "streams": [],
  "errors": [],
  "stats": { "items": 0, "streams": 0, "cached": 0 }
}
```

### FeedItem

| field | type | notes |
|---|---|---|
| `id` | string | stable, unique across sources |
| `source` | string | adapter id (`hackernews`, `twitter`, …) |
| `stream_ids` | string[] | every stream that produced this item after merge |
| `kind` | `"post"` or `"thread"` | thread means the follow-ups are grouped comments |
| `author` | Author | |
| `title` | string | article/video/mod title, or `""` |
| `body` | string | plain text |
| `body_format` | `"plain"` / `"markdown"` / `"html"` | |
| `created_at` | timestamp | source publish time |
| `url` | string | canonical permalink on the source |
| `media` | Media[] | images, video, audio, files, links, embeds |
| `stats` | Stats | |
| `liked` | bool or null | null = unknown / unsupported; false = known not liked |
| `capabilities` | Capabilities | what *this item* allows (`react` enables emoji reactions) |
| `comments_preview` | Comment[] | up to 8, newest-first is not required; adapter order |
| `comment_count` | int or null | convenience copy of `stats.comments` |
| `ref` | object | adapter-private |
| `extra` | object | adapter-private display context |

The merged feed is sorted by `created_at` descending. Items that appear in
multiple streams are deduped by `id`; their `stream_ids` are unioned, and a
known like is never downgraded to `null` by a stream that did not carry it.

### Author

```json
{
  "id": "did:plc:…",
  "handle": "@ari@lucid.local",
  "display_name": "Ari",
  "avatar_url": "https://…",
  "profile_url": "https://…"
}
```

`id`, `handle`, `display_name` are required strings; the rest may be `""`.

### Stats

```json
{ "likes": 128, "comments": 3, "reposts": 14, "score": null }
```

All four keys exist. Each is a non-negative integer or `null`.
`score` is source-defined (HN points, YouTube views, Nexus downloads).

### Capabilities

```json
{ "like": true, "comment": true, "share": true, "media": true, "grouping": false }
```

- `like` / `comment`: the source can *write* this action through the adapter
  (or the configured relay, for comments). If false, the widget disables or
  queues rather than pretending.
- `share`: a canonical `url` exists.
- `media`: the source can produce media.
- `grouping`: bursts of messages become one thread (Discord).

### Media

| field | type | notes |
|---|---|---|
| `id` | string | stable hash of url/title |
| `kind` | `image` / `video` / `audio` / `file` / `link` / `embed` | |
| `url` | string | direct media URL, or a source page for a file/link |
| `thumbnail_url` | string | poster for video, thumb for link |
| `alt` | string | alt text / description |
| `width`, `height` | int or null | native pixels; used for layout |
| `duration_ms` | int or null | |
| `mime` | string | |
| `size_bytes` | int or null | |
| `filename` | string | for files |
| `title` | string | |
| `external_url` | string | where to open when `url` is not playable inline |

**The renderer must fit media, never crop it.** Width/height let the widget
reserve the right box; `PreserveAspectFit` handles anything unexpected.

`extra.external_embed = true` means the "video" is an external page (YouTube
watch URL) rather than a playable stream. The widget shows the poster and opens
the page instead of trying to decode it.

### Stream

```json
{
  "id": "hackernews/front_page",
  "source": "hackernews",
  "source_title": "Hacker News",
  "title": "Front page",
  "subtitle": "The stories everyone is arguing about",
  "kind": "hot",
  "glyph": "public",
  "avatar_url": "",
  "configured": true,
  "capabilities": { "like": false, "comment": false, "share": true, "media": false, "grouping": false, "react": false },
  "extra": {}
}
```

`default_selected: false` makes a stream opt-in for a new card. Discord
servers, channels and DMs use this, so adding an account does not flood the
feed. `configured: false` means the stream exists in principle but needs credentials.
The picker shows it dimmed and disabled; `feed` skips it. A source's
`auth_fields` lists what the picker can ask for; `auth_accounts` lists existing
identities (id, label, token key, configured, removable) without exposing any
token. The service writes values to `credentials.toml` (0600) via
`lucid-social auth`, merged over the config.

### SourceError

```json
{ "source": "youtube", "stream_id": "youtube/channel_UC…", "message": "HTTP 403 …", "fatal": false }
```

Errors never abort the other streams. A stale cache is kept and returned with
the error row.

## `lucid.social/streams`

```json
{
  "schema": "lucid.social/streams",
  "schema_version": 2,
  "generated_at": "2026-11-04T10:00:00Z",
  "generated_at_unix": 1793786400,
  "config_fingerprint": "…",
  "sources": [
    {
      "id": "discord",
      "title": "Discord",
      "description": "…",
      "glyph": "chat",
      "configured": true,
      "auth": "personal user token",
      "message": "",
      "homepage": "https://discord.com",
      "docs": "docs/SOURCES.md#discord",
      "streams": [],
      "supports_accounts": true,
      "auth_fields": [
        { "key": "user_token", "label": "Personal user token", "secret": true, "required": false, "placeholder": "Your account token", "help": "" }
      ],
      "auth_accounts": [
        { "id": "personal", "label": "Personal", "token_key": "user_token", "configured": true, "removable": true, "detail": "Personal account" }
      ]
    }
  ],
  "errors": []
}
```

The streams cache is reused only while `config_fingerprint` matches the current
effective config and the TTL has not expired. This is what makes "I added a
guild" take effect immediately.

## `lucid.social/thread`

```json
{
  "schema": "lucid.social/thread",
  "schema_version": 2,
  "generated_at": "…",
  "item_id": "demo/aurora",
  "item": { },
  "comments": [ ],
  "errors": []
}
```

Comments are sorted by `created_at` ascending. `depth` is a display hint
(`0…8`). `parent_id` points at the item or another comment id. The widget
indents by `depth` and draws a rail; it does not need to rebuild the tree.

`pending: true` marks a comment that exists only locally (outbox or overlay).

## Comment

| field | type | notes |
|---|---|---|
| `id` | string | stable |
| `post_id` | string | root feed item id |
| `parent_id` | string | item id or another comment id |
| `depth` | int 0…8 | |
| `author` | Author | |
| `body` | string | plain |
| `body_format` | `plain`/`markdown`/`html` | |
| `created_at` | timestamp | |
| `url` | string | permalink |
| `media` | Media[] | |
| `stats` | Stats | |
| `liked` | bool or null | |
| `capabilities` | Capabilities | `react` enables emoji reactions |
| `grouped` | bool | true when this was a consecutive message folded into the root |
| `pending` | bool | local-only |
| `ref` | object | |

## Grouping (the Discord rule)

`reactions` is a list of `{emoji, name, id, image, animated, count, me}` entries.
Unicode emoji use `emoji`; server emoji use `id`/`name`/`image`. `me` marks
the signed-in account's reaction. `capabilities.react` says whether the source
can add and remove reactions; only Discord implements it today.

A source with `capabilities.grouping: true` may fold consecutive messages into
a thread:

1. If a message is a reply to an earlier message in the fetched set, it becomes
   a comment on that message's root.
2. Else, if it is within the source's window (Discord default: 7200 s) of the
   current conversation, it joins the current root. If the author is the same
   as the last block and nothing interrupted, the message is appended to that
   block (`grouped: true`); otherwise it starts a new comment in the same
   conversation.
3. Else it starts a new root (`kind: "thread"`). Your own messages never start
   a root; they are comments when a conversation is already open.

The root's `stats.comments`/`comment_count` is the number of folded comments.
The rule is implemented in `DiscordAdapter._group`; it is data, not a widget
heuristic.

## Writes

`lucid.social/comment`:

```json
{
  "schema": "lucid.social/comment",
  "schema_version": 2,
  "ok": true,
  "comment": { },
  "pending": false,
  "delivered": true,
  "error": ""
}
```

`pending: true` and `delivered: false` means the comment is in the local
outbox. `lucid.social/like` returns `{ ok, item_id, liked, item?, error }`.

`lucid.social/comment-request` is the relay stdin format. See
[COMMENTING.md](COMMENTING.md).

## Versioning

- Additive, optional fields still require a version bump if a widget could
  break by ignoring them? **No** — adding a key inside `extra`/`ref` is free.
- Adding a required key, changing a type/enum, renaming a key, or changing
  merge/group semantics **requires `SCHEMA_VERSION + 1`** and a lockstep widget
  update (the widget rejects a different version and shows an error).
- Never reuse a removed field name with a different meaning.

The widget checks `schema` and `schema_version` and refuses mismatched
payloads rather than rendering half a feed.
