# AGENTS.md — working on lucid-social

This file is for the next agent. It records the invariants, the live-test
commands, and the traps that cost time. Update it when you learn something that
would have saved you ten minutes.

## The one invariant

**Adapters parse. The model is stable. The widget sees only the model.**

If you are about to add a source-specific key to a feed item, stop. Put the
opaque identifier under `ref` or the display context under `extra`. If the
widget would need to branch on a source id, the model is missing a
capability/field — fix the model, schema, docs and widget together.

Anything that changes the shape of a feed item, stream, comment, media object
or capability must bump `SCHEMA_VERSION` (currently `1`) and be mirrored in:

- `lucid_social/model.py`
- `schema/*.schema.json`
- `docs/DATA-FORMAT.md`
- `~/src/lucid-shell/lucidwidgets/SocialWidget.qml` (`schemaVersion`)
- `tests/`

`./scripts/check-widget.sh` checks the obvious half of that.

## Current shape

- `lucid_social/model.py` — canonical constructors, normalisation, validation,
  item merge/dedupe.
- `lucid_social/service.py` — the only place cache, selection, feed merge,
  thread lookup, likes and comments meet.
- `lucid_social/adapters/base.py` — adapter contract.
- `lucid_social/adapters/*.py` — one per source. Registry in
  `adapters/__init__.py` controls picker order.
- `lucid_social/store.py` — cache under `~/.cache/lucid-social`, user state
  under `~/.local/state/lucid-social`.
- `lucid_social/cli.py` — CLI and optional Unix socket (`serve`).

Widget-side files (outside this repo, in `~/src/lucid-shell`):

- `lucidwidgets/SocialWidget.qml` — state, processes, header, feed/detail/picker.
- `lucidwidgets/social/SocialPostCard.qml`
- `lucidwidgets/social/SocialMedia.qml`
- `lucidwidgets/social/SocialCommentRow.qml`
- `lucidwidgets/social/SocialComposer.qml`
- `lucidwidgets/social/SocialSourcePicker.qml`
- `lucidwidgets/social/SocialAvatar.qml`
- `lucidwidgets/social/SocialLikeButton.qml`
- Catalogue entry in `Widgets.qml` (`id: "social"`).
- Generic vertical-only resize support in `WidgetFrame.qml`,
  `WidgetMenu.qml`, `Widgets.qml::sizeLimits`.
- Glyph mapping in `lucidwidgets/WidgetGlyph.qml` (`"social": "hub"`).

## Hard-won details

### Python interpreter

Use `/usr/bin/python3`, which is what `bin/lucid-social` invokes. The pyenv
Python on this machine accepted the command but could not open IPv4 sockets
(`Errno 113`). The system Python works. Do not switch the shebang to
`/usr/bin/env python3` without testing `feed` against Hacker News.

### IPv4

`lucid_social/http.py` temporarily prefers IPv4 DNS answers and falls back to
the resolver's order for IPv6-only hosts. This machine has IPv6 DNS answers but
an unreliable route for some of them. Do not "simplify" that away.

### WebP

Qt here has only gif/ico/jpeg/svg image plugins. Bluesky's CDN returns WebP by
default; the Bluesky adapter appends `@jpeg` (a CDN-side transcode) to image and
avatar URLs. If another source starts returning WebP, the widget will show its
fallback icon (or hide a rich image). Either transcode at the adapter edge or
install a Qt WebP image plugin — do not crop or silently drop the media.
`lucid_social/images.py` downloads a WebP asset once, converts it with
ImageMagick/ffmpeg, and caches a local `.gif`/`.jpg`. Nexus Mods uses it because
`staticdelivery.nexusmods.com` answers WebP even for `.jpg`/`.gif` names.
WordPress-style resizers (`?resize=…`) get `format=jpg` appended instead, and X
`pbs.twimg.com` URLs are rewritten from `format=webp` to `format=jpg`.

### No image cropping

`SocialMedia.qml` uses `Image.PreserveAspectFit` and `VideoOutput.PreserveAspectFit`
on purpose. Do not change these to `PreserveAspectCrop`; the product rule is
that a portrait image stays whole, letterboxed if necessary.

### Widget width and resizing

The Social card is deliberately **320 px wide at interface scale 1** (the same
3-column width as ordinary Lucid cards), **square by default** (320×320), and
resizable **only vertically**. `variant.resizeAxis === "vertical"` is a generic
Lucid widget-system flag: `Widgets.sizeLimits()` locks the width, `WidgetFrame`
shows only the top/bottom centre grips, and `WidgetMenu` hides "Full width".
Do not re-enable corner/side grips for this variant.

Resize snapping is generic: `Widgets.resizeStep()` returns half of the shorter
catalogue side (variant override: `resizeStep`), and `WidgetFrame.moveResize()`
snaps the dragged faces to that grid, anchored on the catalogue size and scaled
by interface scale + zoom. Social therefore snaps at 320, 480, 640… (160 px
steps); visualiser at 70 px, Games at 118 px, GitHub at 88 px. Do not add a
social-only snap bypass.

### Per-card state

Each widget stores its selection in its own `opts`:

- `socialSourcesOff` — array of source ids turned off in this card.
- `socialStreamsOff` — array of stream ids turned off in this card.
- `socialHidden` — feed item ids dismissed by a left/right swipe. The widget
  filters `shownItems`; never remove them from the service cache, and never
  apply them globally.

Off-lists (not on-lists) mean a new stream appearing later starts on. Do not
move these to a global prefs file; multiple Social cards must differ.

### Widget process discipline

Quickshell instantiates the body once per output. Only `body.live` (the copy on
that card's screen, never a preview) may run `Process`es. The widget already
guards `loadStreams` / `loadFeed` with `w.live && !w.preview`; keep it that way
or two monitors will double-fetch.

The widget calls the service with an argv array, never a shell. Do not turn
`--body` text into a shell string.

### Credentials entered in the widget

Sources declare `auth_fields` in the streams envelope. The Social source sheet
renders them as inputs, including optional fields (Bluesky app password, X user
token, YouTube key). Saving calls:

```bash
lucid-social auth --json --stdin   # {"source": "...", "key": "...", "value": "..."}
lucid-social auth --json --oauth --source twitter
```

X and YouTube also declare `oauth` metadata; the sheet shows a browser sign-in
button. The flow uses PKCE + a loopback callback and stores refreshable tokens
in `credentials.toml`. Client registrations are app-level `[oauth.x]` /
`[oauth.youtube]` values, not user tokens.

`credentials.save()` writes `~/.config/lucid-social/credentials.toml` with mode
0600, merged **over** `config.toml` on load. Values are never echoed, never
cached, and never written to state/events. A blank value clears the key. The
config fingerprint changes, so the streams cache invalidates on the next call.
Do not put widget-entered secrets in `widgets.json` or `lucid-social` opts.
Sources with `supports_accounts` (Discord) use `auth_accounts` metadata and
`--account`/`--remove-account`; the service writes nested
`[sources.<id>.widget_accounts.<slug>]` tables and the adapter merges them over
config accounts by slug. The widget can add/replace/remove accounts without a
config edit.

### Comment integration

The widget never decides how to post. `lucid-social comment` does:

1. `comments.relay_command` if configured (stdin JSON → stdout comment), else
2. adapter native write API, else
3. local outbox + `pending: true`.

The outbox is `~/.local/state/lucid-social/outbox/*.json`. `thread` merges
`thread-overlays.json` and the outbox into the source's thread, deduping by
comment id and by the native `ref.message_ids` a grouped comment reports. If you add another write path, keep the response a canonical
Comment and record it in the event log.

### Cache vs state

- Cache is disposable: delete `~/.cache/lucid-social` any time; the widget
  refetches.
- State is the user's: local likes, pending comments, thread overlays, events.
  Never put a token or a secret in either.
- `streams.json` carries a config fingerprint. Config changes invalidate the
  source/stream list; without that, adding a Discord guild appears to do
  nothing until the cache expires.
- `threads/*.json` carries `THREAD_CACHE_VERSION` (in `service.py`). A cached
  chain whose limit covers the request is otherwise reused indefinitely, so an
  extractor fix (e.g. X "Discover more" rows leaking into comments) never
  reaches an already-cached thread. Bump the constant whenever thread
  extraction or grouping changes shape; bumping the adapter's browser cache
  version is not enough.

### Server emoji inventory

`lucid-social emojis` writes `~/.cache/lucid-social/emojis.json` (compact,
`lucid.social/emojis@1`). The launcher reads that file directly, so do not move
it under `items/` or change the path without updating `luciddocks/Dock.qml`.
The walk deliberately ignores the feed's `max_guilds` cap: it is every guild
the account is in, deduped by guild and by emoji id. The display URL is PNG/GIF
because this Qt build has no WebP image plugin; the `copy` URL is the
FakeNitro form (`.webp`/`.gif`, `size=48`, `name`, `lossless=true`). Keep those
two separate — the picker paints one and copies the other.

### Favourite GIF inventory

`lucid-social gifs` writes `~/.cache/lucid-social/gifs.json` (compact,
`lucid.social/gifs@2`). The launcher reads that file directly, like the emoji
inventory, so keep the path and the `url`/`src`/`image` split stable. Discord
stores the stars in the frecency settings protobuf (`settings-proto/2`), not in
a public list; one request per account is enough. The map key is the URL that
gets sent in chat, `src` is the media URL, and `image` is what the picker paints
(Tenor/Klipy resolve theirs from the page's Open Graph GIF, cached in
`gif-previews.json`). Every resolved preview is also downloaded to
`~/.cache/lucid-social/gifs/<id>.<ext>` and `image` becomes that local file;
the launcher can then turn off its image memory cache and unload previews when
the tab closes. Entries without a decodable preview stay in the cache with
`unavailable: true` so they can still be copied.

### Searching and paging

`search` returns `mode`, `has_more`, `next_before` and `next_before_id`. The
widget sends the cursor back as `--before`/`--before-id` and echoes `--mode`
while the result list scrolls. `mode: "channel"` (an exact stream title, a
partial title with no text hits, or an `@handle`) walks that stream's own
history, because a channel's older posts do not contain its name: Discord pages
REST `/channels/.../messages?before=`, X scrolls the profile deeper and filters
by the cursor, Hacker News users page Algolia's author search, Bluesky passes
the page timestamp as `getAuthorFeed`'s cursor, and YouTube reads the public
channel RSS (no paging, and no key needed). An exact title resolves against
*every* configured stream, not only the card's selected ones, so naming a
channel opens it. `mode: "posts"` pages the seven-day index.

Profile queries are `@handle` (X), `u/name` (Hacker News), `bsky/handle`
(Bluesky) and `yt/channel_id` (YouTube). The widget derives these from the
author and the source, so an author tap never depends on a saved stream.
Adapters take `before`/`before_id` on `fetch`; sources that ignore them simply
stop paging instead of repeating the newest page. Do not mark a stream's cache
`exhausted` from a short cursor page.

Discord threads page forward from the ``around`` window to
`extra.latest` before grouping. The window only guarantees the root and about
fifty messages after it; without the forward pass the newest grouped block is
missing and arrives later as a separate row.

### Media URLs and playback

Discord signs attachment and proxy URLs with `ex`/`is`/`hm`. A cached message
keeps those strings, so after they age the thumbnail is a 404. `_messages`
detects an expired URL in the live window and re-reads the channel's newest REST
page at most once an hour (`resigned_at` in the live channel record), which
re-signs every attachment in that page. Items that have already fallen outside
the live window cannot be re-signed without another page fetch.

`resolve_media` forces yt-dlp to IPv4 and probes the returned URL with ffmpeg,
the backend Qt plays through. A googlevideo URL can be valid for yt-dlp's own
downloader yet unreachable for ffmpeg because it is bound to one address; when
the probe fails the stream is downloaded once to `cache/media/files` and
returned as `file://`. A failed playback retries with `resolve --refresh`, so a
stale cache entry is never replayed forever.

### X replies and commentary

X no longer prints "Replying to @…" in the timeline. The connector line above
an avatar only says "this continues something"; it does not identify the
parent, and the adjacent same-author tweet can be the wrong parent. Resolve the
real parent through
`https://cdn.syndication.twimg.com/tweet-result?id=<id>&lang=en&token=a`, which
also returns the parent tweet. When the parent is not on the page and this is a
self-thread or the reader's own reply, synthesize the parent root and attach
the reply to it; otherwise leave the reply as a post. Results are cached for an
hour (`browser/x-reply-*`). The feed also drops any item whose id appears as a
comment (`_drop_promoted_comments`), because an old cache can still hold the
standalone copy after regrouping.


### Split emoji messages and thread reconciliation

`post_comment`/`send_message` send a custom emoji as its own message so the
Discord client paints it, but the local echo keeps the original body and now
lists every sent id in `ref.message_ids`. Those ids are **bare snowflakes**:
when matching a local row against a grouped server comment, compare the last
segment of the local `discord/<channel>/<message>` id, not the whole string,
or a reply grouped under an earlier root never matches and is appended twice.
The widget treats the feed's
`comments_preview` rows as provisional (`ref.preview`): a thread load never
re-appends them, and an emoji-only row is dropped when a same-author text row
within two minutes already carries the same emoji ids.

### Discord feed grouping

The feed regroups each channel's current window from scratch on every fetch.
Incremental extension (`_continue_groups`) kept old and new group boundaries
alive, which produced overlapping roots, media appended out of order and
half-built previews. `merge_item_cache` now drops any cached root that shares a
message id with the incoming grouping, so the canonical fresh group replaces
it. Keep the window rebuild and the overlap prune together; either alone
reintroduces duplicates or reorders media.

`_coalesce_discord_stream` may merge two cached roots only when their message
id sets intersect. Time overlap alone is not enough: two conversations can be
active at once, and merging disjoint sets drops every message unique to one of
them (which then looks missing when its thread is opened).

### Thread grouping and order

`_group` sorts its input by parsed timestamp and snowflake before grouping; a
rolling cache can hand it messages from different endpoints, and appending one
out of order leaves it at the bottom of its group. Comments are normalized to
second precision, so every service and widget sort breaks equal timestamps
with the first message snowflake.

`Store.find_item` reads `recent-items.json` (the feed the reader actually saw)
before `sent-items.json` (the ungrouped local echo of a message just sent) and
the per-stream item caches. Preferring the echo made a grouped post lose its
OP follow-ups to the comment list the moment its thread opened. Both the
service thread response and the widget merge filter any comment row whose
message ids intersect the root item's `ref.message_ids`: a message shown in
the post body in the feed must never appear again as a comment.

`comments_preview` can hold a group plus its own tail as separate rows after an
incremental extend. `_drop_covered_rows` keeps the outermost row; the widget
prunes again (`dropCoveredComments`) before rendering. These nested rows were
what made a group's last message appear as its own comment.

A sent comment is folded into the latest same-author group, so its pending id
is not the rendered row id. Keep `_localSeq` when grouping and find the row by
that sequence. The send sets a bottom-mode anchor on the row (the new text is
at the group tail), and every later height change restores it.

Every grouped row keeps `segment_ids`, `segment_times`, `segment_media` and
`segment_reactions` aligned with `body_segments`. A media-only message still
gets an empty-string slot; dropping that slot while keeping its id makes the
thread expander skip the message entirely. Do not overwrite the segments built
by `_comment` in the grouping loop, and treat a cached group whose array
lengths disagree as stale.

### Thread viewport anchoring

`detailScroll` does not preserve a pixel offset. It keeps
`threadViewAnchor = {id, mode, offset, seq}` for the first row visible under
the viewport: context rows (`comment:<id>`), the root (`root:<id>`), the
summary row, a comment, or a collapsed branch row. `captureThreadViewAnchor`
runs after a wheel/drag/keyboard gesture settles and before thread/context
model updates; `restoreThreadViewAnchor` puts that row back at the same screen
offset whenever `contentHeight` changes (media decode, context insertion,
refresh, regroup). A `bottom` anchor fixes the row's bottom (used by sends).
`threadBottomFollow` is the only special case: it pins the content bottom until
the reader takes control. Do not reintroduce bottom-offset heuristics or reload
windows; they fight the anchor and made initial load, scroll-up and send each
move the viewport differently.

The thread list must not rebuild on periodic refreshes. `commentView` depends
on the scalar `detailSource`, never `detailPost` identity. A feed refresh (every
3 s while hovered) no longer replaces `detailPost`; consuming a thread response
is the only thing that updates the open root. The typing/error line has a fixed
height so a typing indicator appearing or expiring cannot resize `detailScroll`.

Do **not** wrap the thread context/comment Repeaters in `ScriptModel` or a
`ListModel`. With this Qt/Quickshell combination the delegates were created
(correct parent and height) but the surrounding `Column` never gave them a y,
collapsing the thread to a 169 px card. `ScriptModel` is fine for the feed
`ListView`; the thread rows are plain Repeaters over the JS view arrays.

Flicker on send/refresh came from replacing `detailPost` identity. Both
`consumeThread` and count-only `patchPost` calls did this, which rebuilt the
open detail card's media delegates. Keep the root object while it is open and
pass `touchDetail=false` for comment-count/stat patches; only a real post edit
or a like/reaction should replace the detail object. Keep this rule when
changing thread refresh code.

Discord DM stream extras and channel targets carry the recipient `user_id`;
`threadTitleAuthor` turns the DM name shown in the thread header into a profile
target, while channel names stay inert.

`captureThreadViewAnchor` stores `offset = contentY - rowY`. Restore is
`rowY + offset` for a top anchor, NOT `rowY - offset`: the minus form mirrors
the viewport by twice the row's hidden height and made every refresh jump
upward (reproduced on a no-comment Discord thread: y 4833 → 4053 → 3433 with
the old sign, stable at 4833 with the correct one). A bottom anchor stores the
screen y of the row's bottom and restores `rowY + rowHeight - offset`.
Reaching the very bottom by wheel/drag re-enables `threadBottomFollow`, so
context/media loading below cannot strand the viewport above the newest
content. The comment summary always shows the numeric count (`0 comments`);
do not reintroduce the "No comments yet" sentence, which made an empty thread
change its UI between loading and ready.

The live scroll harness is part of the widget. Every board instance gets a
unique target (`social-<screen>-<random>`); list them with
`qs ipc show | rg '^target social'`. Only the instance whose card is actually
visible is polished — an offscreen board clone can report a 169 px detail with
zero-height/unlaid delegates, which is not the user's view. Confirm
`hovered`/the card's screen before trusting measurements.
`state` returns contentY/contentHeight/viewport, anchor, comment/view/context
counts and the root's message/media counts. `load`, `open <id>`,
`openNoCommentsDiscord`, `scrollBy <dy>`, `bottom`, `refresh` and `close` drive
it. Use `state` before and after `refresh` (and idle samples a few seconds
apart) to prove a scroll fix on the running shell.
`./scripts/check-thread-scroll.sh social-<screen>-<tag> [item-id]` automates the
regression: it opens a zero-comment Discord thread, scrolls to the bottom,
refreshes four times, checks the idle position and summary, then repeats from
mid-thread. Do not touch the card while it runs.

### X search paging cost

A cursor page is capped at 30 posts and scrolls with an adaptive wait (three
300 ms attempts, then a stall counter) instead of a fixed multi-second sleep.
The profile timeline only exposes a limited backlog per session; a page can
legitimately return nothing, and the service then reports `has_more: false`.
Do not mark that as a permanent end: X can serve more on a later session, and
an early exit is indistinguishable from a short scroll budget.

The widget starts the next X page about 2,400 dp before the bottom and keeps a
look-ahead page buffered while the search is open. A scrape is still several
seconds; the buffer is what makes scrolling feel immediate.

### Profiles and profile search

`lucid-social profile` resolves source metadata and returns both the header
fields and the search query for each supported tab. X reads the logged-in
browser (bio, banner, counts, follow state; follow clicks are opt-in through
`browser_actions`), Hacker News uses Firebase + Algolia, Bluesky uses the
actor API and app-password follow records, YouTube scrapes the public channel
page, and Discord uses `/users/<id>/profile`.

The feed under a profile is an ordinary search. `@handle` (X), `u/name` (HN),
`bsky/handle`, `yt/channel_id`, and `dchannel`/`dguild` (Discord) all page with
the same `before`/`before_id` contract. Discord user search calls the message
search endpoint with `author_id` and `max_id`; this is the only way to reach
years of messages rather than the loaded feed window. Never route a Discord
profile through the local item cache.

Profile tab filters are `--profile-filter replies|media|comments`; X turns them
into search operators, HN into an Algolia `comment` tag, and Bluesky into the
`posts_with_replies` author filter.

### Media providers

Link/embed media is promoted in `_enrich_media_entry`. YouTube and YouTube
Music become a video with a canonical watch URL and `i.ytimg.com` poster;
Spotify, SoundCloud, Bandcamp and direct audio files become audio; Vimeo,
Twitch, TikTok and Streamable become video. Title/thumbnail metadata comes
from the provider oEmbed endpoint and is cached. `resolve_media` normalizes
YouTube Music, uses yt-dlp for video/audio, and uses spotdl for Spotify with a
Spotify metadata + YouTube search fallback because Spotify streams are DRM
protected. X image URLs must name a real pbs rendition (`name=large`); an empty
`name=` returns 404. `_fix_x_images` repairs old cached rows at serve time.

### Reactor avatars

Discord message payloads carry reaction counts, not people. When a thread is
opened, `_enrich_reaction_users` makes one `GET …/reactions/<emoji>?limit=4`
per chip (budgeted, parallel) and stores `{key: [{name, avatar}]}` under
`ref.reaction_users` or `ref.segment_reaction_users` (aligned with segments).
It runs on cached threads too and skips chips that already have a mapping.
The feed fills a small budget for visible previews. The widget stacks up to
three avatars on the chip, merging every segment mapping. No schema change:
the mapping lives under the opaque `ref`.

### Typing

Discord `TYPING_START` is written to `typing.json` (per account and channel)
by the gateway; the widget watches that file and expires entries after about
nine seconds, since Discord sends no stop event. The guild and DM typing intents
are in `INTENTS`. X/Twitter has no typing event, so the field stays empty there.

### Reading the thread

`thread` returns a flat comment chain with `parent_id`/`depth`. The widget builds
the nested view above it (`SocialWidget.buildCommentView`): children sorted by
time, thread rails, per-branch collapse, and a "Load more" button that asks the
service for 20/40/60 comments. The service re-fetches when the requested limit is
larger than the cached `limit`; do not make the widget slice a stale short chain.
There is no load-more button: flat chains auto-fetch 20/40/60 near the bottom,
nested chains fill to 60 once and use branch collapse.

### Presentation rules

- Every post sits in its own opaque `Theme.surfaceHigh` card, not directly on the body.
- No source-name label and no author handle: show the display name and time.
- No "grouped"/"replying to" labels.
- The thread is a flat timeline with one left rail; branch children are pruned
  to two and replaced by a text "Show N more replies" row.
- The source-link button is a filled primary icon button with no border.
- Copy/download belong to real media only. A `link`/`embed` card shows just its
  open button; do not offer to copy or download a web page.
- The gateway is a long-lived detached process. Changing `discord_gateway.py`
  or `live.py` does not reach it through `ensure_all` because the marker is
  still live; kill the `lucid_social.discord_gateway` processes so the next
  feed call starts them on the new code.
- Discord gateway writes `events.json`; the widget watches it and refreshes the
  feed/thread after a 220 ms debounce. It is a bounded list (last 100), not
  latest-only: a burst on an unrelated channel used to overwrite the event that
  should have woken this card. `write_json` replaces the file atomically, and an
  inotify watch does not reliably follow that inode change, so the widget also
  polls (~1.2 s), dedupes by the gateway `at` stamp, and picks the newest event
  relevant to its selected streams. Without the poll, the first event woke the
  feed and later messages waited for the 60 s fallback.
- Container backgrounds are opaque Material colors (`surfaceContainer`,
  `surfaceHigh`, `*Container`), never low-opacity tints; only video scrims and
  hairline dividers are translucent.
- Feed bodies longer than 280 characters truncate with `…`; detail shows all.
- `link`/`embed` media are **not** rendered as separate media cards. The first
  such URL becomes a small `link` icon beside the body/title. The top-right
  source permalink keeps `open_in_new`, so the two links are distinguishable.
- Scroll: a wheel notch moves 3× the usual amount and is eased with a short
  `NumberAnimation`; PageUp/PageDown move a screenful, Home/End go to the ends. `WidgetLayer` routes those keys to the
  hovered card, which forwards to `handleScrollKey`; keep that hook intact.
- The comment composer is a pill (`TextField variant: "search"`, chat icon),
  matching Mesh studio's prompt field.
- The composer consumes Ctrl+V. Image clipboard data and `text/uri-list` files
  become attachments; only when the clipboard has neither is it pasted as
  plain text. Never let TextEdit's default paste run beside an attachment — it
  inserts the clipboard's text/html thumbnail or path as well.

### Tests

```bash
cd ~/src/lucid-social
/usr/bin/python3 -m unittest discover -s tests -v
```

Adapter tests are network-free and use inline fixtures. Live checks:

```bash
./bin/lucid-social doctor --json
./bin/lucid-social feed --json --force --stream hackernews/front_page --limit 3
./bin/lucid-social feed --json --force --stream bluesky/discover --limit 3
LUCID_SOCIAL_CONFIG=/tmp/only-youtube.toml ./bin/lucid-social feed --json --force --limit 3
```

### Live widget test

The running shell reads `~/.config/quickshell`, not this repo. After editing
QML:

```bash
cd ~/src/lucid-shell
cp lucidwidgets/SocialWidget.qml ~/.config/quickshell/lucidwidgets/
cp lucidwidgets/social/*.qml ~/.config/quickshell/lucidwidgets/social/
cp Widgets.qml ~/.config/quickshell/Widgets.qml
cp lucidwidgets/WidgetFrame.qml ~/.config/quickshell/lucidwidgets/  # if touched
cp lucidwidgets/WidgetMenu.qml ~/.config/quickshell/lucidwidgets/   # if touched
```

Quickshell hot-reloads on file change and may briefly answer "Not ready to
accept queries yet". Then:

```bash
qs ipc call widgets add social feed
qs ipc call widgets list
journalctl --user -u quickshell -n 80 --no-pager | rg 'Social|Unsupported|Error'
```

Clean the service item cache after changing an adapter so the widget sees new
URLs/shapes:

```bash
rm -rf ~/.cache/lucid-social/items
```

### Keyboard focus

`WidgetLayer.wantsKeyboard` is an explicit whitelist of widget types that may
ask the compositor for keys. Social must stay in it, or clicking a TextField
looks focused while typing goes to another window. The composer and every
credential/account field call `host.beginEdit()` on focus and `host.endEdit()`
on blur/Escape; keep that pairing when adding another input.

### QML traps found

- `Quickshell.env()` returns `undefined` for unset variables, not `""`. The
  service path must coalesce it; otherwise the Process command starts with an
  empty argv[0].
- QML loads `Image.source` even when an ancestor is invisible. Guard the URL by
  kind (`media.kind === "image" ? ... : ""`), or a file attachment will be
  decoded as an image.
- Inline `Repeater` delegates need `required property var modelData` (and
  `required property int index` where used) in this codebase's Qt version.
- `Behavior` on attached `Layout.preferredHeight` is not reliable; animate a
  child `height` inside a clip instead.
- `LText` is `qs.lucidui`; every component using it needs
  `import qs.lucidui`. Missing it produces "LText is not a type".
- Do not add a second `VideoOutput`; bind `MediaPlayer.videoOutput` to the one
  visible output (see `lucidwidgets/social/SocialMedia.qml`).

### Freshness, not loading chrome

The Social card shows no spinners or hourglasses. Entering the card refreshes
the feed, and while the pointer is over it a three-second loop re-reads the
service with `--refresh` (network only when a source is past its own TTL).
Discord changes arrive earlier through the gateway event file. The 60-second
timer is a quiet fallback. Do not reintroduce a loading icon: an empty card for
a moment is the intended state, and the header status line shows the stream
count rather than "Loading…".

### Animation rule

Every state transition must be animated: picker open/close, source
expansion/collapse, feed→detail and back, loading→empty→ready, like. Use the
M3 expressive curves from `Theme` (`curveFastSpatial`, `curveDefaultSpatial`,
`curveEffects`; `durEnter`/`durExit`). A new visibility toggle that just flips
`visible` is a bug.

### Header stability

The source picker opens **below** the fixed header. The header's hub icon,
"Social" title/status and refresh icon keep exactly the same coordinates while
the picker is open. Do not move the picker back over the header or change the
header height on toggle. The picker's list uses the post-card content inset
(14 px inside the content area), so source icons line up with post avatars; do
not pull it out to the outer header margin.

The profile header is a prepended row in the same feed `ListView`. Feed anchor
capture/restore must use `feedValues` (the actual model), never `shownItems`:
indexing the post-only array while the profile header is at index 0 selects
the wrong delegate. Bumping `feedScrollEpoch` when the header is added or
removed invalidates an in-flight `restoreFeedAnchor`, which otherwise shifts
the main feed by the header height and leaves blank space at the top.

### Secrets

`config.toml` is gitignored. Use `${ENV_VAR}` expansion; `lucid-social config`
redacts token/password/secret/api_key keys. Error strings pass through
`_safe_error` before reaching the widget. Never log a request with an
Authorization header.

## When adding a source

1. Copy `adapters/hackernews.py` as the simplest shape, or `bluesky.py` if you
   need auth and write actions.
2. Implement `configured`, `streams`, `fetch`; override `thread`, `post_comment`,
   `set_like`, `capabilities` only where the source supports them.
3. Map into `model.item`, `model.comment`, `model.stream`; no raw dicts.
4. Add it to `ADAPTER_CLASSES` in `adapters/__init__.py`.
5. Add a network-free fixture test and a row in `docs/SOURCES.md`.
6. If it groups messages, set `grouping: true` and emit `kind: "thread"` with
   follow-ups in `comments_preview`/thread.
7. No widget changes. If you need one, see the one invariant above.

## Current known limitations

- X: "For You" is not exposed by the API; home requires a user-context
  token/sign-in or the browser reader. Search is paid/rate-limited and may
  return an error row while other streams work. Browser OAuth needs a registered
  `[oauth.x]` client. The optional `lucid-x-browser.service` reads a logged-in
  private Helium profile on Xvfb; likes/replies are disabled unless
  `browser_actions` is true, and browser scraping can break or violate X's
  terms.
- YouTube: posting comments still uses the relay/outbox path. Reading comments,
  durations and stats needs an API key or browser sign-in. RSS alone has no
  duration and only exposes the newest ~15 uploads, so a channel profile is
  short without the API. Browser OAuth needs a registered `[oauth.youtube]`
  client.
- Discord: personal user tokens only. Multiple accounts come from
  `[[sources.discord.accounts]]` or from the source sheet (`auth_accounts`,
  written to `credentials.toml` as `widget_accounts`). Each account inherits
  source-level settings and can override guilds/channels/DMs/limits. Streams
  are namespaced by account slug (`discord/<account>/...`); the single legacy
  default account keeps the old ids. A user token adds DMs/group DMs and
  `auto_guilds`, but Discord's terms do not officially allow third-party
  clients; the config example carries that warning. Forum channels are listed
  but their threads are not enumerated yet. `open_item()` launches the local
  Electron Discord with the account's `DISCORD_USER_DATA_DIR` and a
  `discord://-/channels/...` URL. It auto-detects the instance by matching the
  account's own id in each local profile's `Local Storage/leveldb`; do not
  default `DISCORD_USER_DATA_DIR` to `~/.config/discord` (Electron treats that
  as a base and creates `~/.config/discord/discord`, a new logged-out profile).
  `local_data_dir` / `local_binary` remain optional overrides; when nothing
  matches, unset the env var and let the primary instance handle it.
- Nexus Mods: no comment/endorsement API; read-only.
- Hacker News: reads use the public API; replies and upvotes use the optional
  website login and are only enabled when a session cookie or
  username/password is present.
- The demo adapter is a test fixture, not a product source. Do not register it
  again; use Hacker News or Bluesky for public first-run content. Service tests
  inject it through `adapters._ADAPTERS` in `setUp`.

### Auth field contract

`auth_fields` on a source is an array of
`{key,label,secret,required,placeholder,help}`. `auth` validates the key against
this list before writing. If you add a credential to an adapter, add its field
here and a row to `config/config.example.toml` if it belongs in hand-written
config too.
