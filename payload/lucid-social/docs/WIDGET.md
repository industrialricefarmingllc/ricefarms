# The Social widget

Repository: `~/src/lucid-social`
Widget: `~/src/lucid-shell/lucidwidgets/SocialWidget.qml` + `lucidwidgets/social/`

The service is the source of truth for data; the widget is the source of truth
for presentation and per-card selection. The boundary is the four JSON shapes in
[schema/](../schema).

## Files

```
lucid-shell/
  Widgets.qml                              catalogue entry (id: "social")
  lucidwidgets/SocialWidget.qml            state, processes, header, views
  lucidwidgets/social/SocialPostCard.qml   one post + actions + preview
  lucidwidgets/social/SocialMedia.qml      image/video/file/link, never cropped
  lucidwidgets/social/SocialCommentRow.qml one comment + reply/like
  lucidwidgets/social/SocialComposer.qml   text field + reply chip + send
  lucidwidgets/social/SocialSourcePicker.qml source/stream switches
  lucidwidgets/social/SocialAvatar.qml     round author image/initial
  lucidwidgets/social/SocialLikeButton.qml heart + count + pop
  lucidwidgets/WidgetFrame.qml             generic vertical-only resize support
  lucidwidgets/WidgetMenu.qml              generic vertical-only menu wording
  lucidwidgets/WidgetGlyph.qml             "social": "hub"
```

## Adding it

**Settings → Widgets → Social → Feed**, or:

```bash
qs ipc call widgets add social feed
```

## Geometry

- 320 px wide at interface scale 1 — the same 3-column width as ordinary cards.
- 320×320 default: square.
- Resizable **vertically only**. The generic flag is
  `variant.resizeAxis = "vertical"`:
  - `Widgets.sizeLimits()` fixes `minW = maxW = 320 × interfaceScale`.
  - `WidgetFrame` shows only the top/bottom centre grips and ignores the
    horizontal component.
  - `WidgetMenu` hides "Full width" and says "drag the top or bottom edge".
- Minimum height 240; maximum 1800. The feed scrolls; the card does not need to
  grow for content.
- **Resize snapping**: every resizable card snaps in 50% steps of its catalogue
  reference (the shorter side of its default size). For the 320 square Social
  card that is 160 px, so vertical heights land on 320, 480, 640, 800… and the
  1:0.5, 1:1, 1:1.5, 1:2 shapes stay clean. The same generic rule applies to
  the visualiser (70 px), Games shelf (118 px) and GitHub year (88 px), for
  both dimensions being dragged. See `Widgets.resizeStep()`.

Do not add side/corner grips. Do not make the width fluid; the card should line
up with the 320 px column used by clock/weather/media cards.

## Per-card settings

Stored in the widget's own `opts`, so two Social cards can differ:

```json
{
  "socialSourcesOff": ["discord"],
  "socialStreamsOff": ["hackernews/new", "bluesky/discover"],
  "socialStreamsOn": ["discord/cherry/server_123"],
  "tone": "auto"
}
```

**Default-on vs opt-in.** Most streams start on (controlled by an off-list).
Streams with `default_selected: false` — all Discord servers/channels/DMs —
start off and are tracked by `socialStreamsOn`. Turning a source off does not
erase its individual stream choices; turning it back on restores them. Toggling a source/stream calls `loadFeed(false)` immediately (the
service cache is fast; no network needed).

Swipe a post left or right to hide it. Hidden ids are kept in
`socialHidden`, so the post stays gone across restarts and feed refreshes. The
page request grows with the hidden list, and hiding a post triggers a debounced
`feed` rebuild, so an older post from the stream cache fills the gap. The
gesture is disabled in the opened thread.

## Header and source picker

The header is fixed: the 36 px hub icon on the left, a 36 px search pill taking
all remaining width, a refresh indicator that only occupies space while a fetch
is running, and the **New Post** button at the far right (a paper-plane/send
glyph; it becomes an x while the panel is open, and clicking it cancels the
panel). There is no refresh button; startup always issues a forced feed refresh.
Clicking the hub opens the picker **below the header**; the header contents keep
their exact coordinates. Do not move the picker over the header. The New Post
button opens a full panel listing the selected Discord channels with the same
36 px composer at the bottom; sending uses `lucid-social send`. The channel list
is preloaded at startup and refreshed after source/stream changes, so opening
the panel is immediately searchable; it is never cleared by a background
refresh. Opening the panel focuses the header pill in channel mode and hands
focus to the message field only after a channel is chosen.

The search pill filters the visible posts immediately over their title, body,
author display name or handle, and their stream/channel name (a strict fuzzy
match: exact substring first, then in-order characters scored by position and
word starts). It then asks `lucid-social search`: that command checks channel
and stream names first, and when one matches it scopes the search to those
streams and lazily pulls their latest posts. Otherwise it searches every
selected stream. Results come from a local SQLite index of the last seven days,
including fetched thread comments, and are merged with the visible page so a
post that arrived seconds ago still appears while the index catches up. While
the New Post panel is open, the same pill searches channels (title and account/
server) and returns to the post query when the panel closes. A leading `@` or
`#` is ignored for the name match. With the card hovered, `Ctrl+F` focuses and
selects the search pill; the shortcut is disabled otherwise so it is not taken
from other windows. In the New Post
panel, Up/Down move the highlighted channel and Enter selects it and focuses
the message field. Escape, the clear cross, or the header x cancels the panel
and returns to the full feed. Sending a root puts a real-looking row at the top
of the feed immediately, closes the panel, merges the service response into
that same row without a flash, then opens its generated thread and focuses that
thread's reply composer.

The picker:

- one row per source with a switch; the row body expands to the stream list
- one row per stream with its own switch and `configured` state
- X and YouTube show a **Sign in with browser** button. It runs the provider's
  OAuth flow with a loopback callback and saves the refreshable token; the
  manual fields remain as a fallback.
- Reactions are a first-class capability (`capabilities.react`). Discord
  renders reaction chips on posts and comments; the `mood` chip opens the
  shared emoji grid (Unicode Twemoji + server emoji), and clicking a chip
  toggles the account's own reaction.
- X also accepts a **Browser session** DevTools endpoint. With the bundled
  `lucid-x-browser.service`, reads come from a private logged-in Helium tab on
  a virtual display, so no API credits are spent and the normal browser is not
  disturbed. Reads are randomized to avoid a fixed scraping clock: a
  **Browser refresh seconds** value of 300 waits 3-7 minutes. Both the value
  and the skew are randomized each time, weighted toward the short end, so
  short waits are common without a recognizable timing pattern. Likes and replies are off unless **Allow browser likes and replies**
  is set; enabling them performs real actions in the virtual browser.
- a source that needs a key or token shows an **input**, not an error: the
  fields use the same pill as the comment composer, come from the source's
  `auth_fields`, are saved through `lucid-social auth` into
  `credentials.toml` (0600), and reload the list. Hacker News has no API
  credential, but exposes an optional **Users** field for its user streams.
- optional account fields (Bluesky app password, X user token, YouTube key) are
  available in the same expanded section
- Discord uses `auth_accounts`: the sheet lists every personal account with a
  replace-token pill and a delete control for widget-owned entries, plus an
  **Add account** name/token form. Accounts saved there live in
  `credentials.toml` under `widget_accounts`; config accounts with the same slug
  are overridden. Each account has its own `discord/<account>/…` stream set.
- the list uses the same 14 px content inset as the feed's post cards, so a
  source icon lines up with a post avatar rather than the outer header margin
- expansion/collapse animates height and opacity; the chevron rotates 180°
- the sheet itself fades/scales in with the M3 expressive curve

## Views and animation

Every transition is animated:

- **Feed → detail**: detail slides 22 px, fades, scales 0.97→1; feed recedes
  (opacity 1→0.65, scale 1→0.98) and stays underneath until the detail covers it.
- **Detail → feed**: the same in reverse using `durExit`.
- **Source expand**: `height` and `opacity` animate; `clip: true`.
- **Picker**: `opacity` + `scale` (0.985→1) with `durEnter`/`durExit`.
- **Loading → empty → ready**: the empty column crossfades.
- **Like**: the heart fills and overshoots 1.32 then settles; the count changes
  in place.
- **Cards**: a short stagger (max 12 × 26 ms) fades each card in.
- **Delete**: a delete icon sits immediately left of the relative time, and only
  for messages this account can delete (our own posts and replies). Deleting
  removes the source message(s), the thread cache and any local overlay;
  failures stay visible.
- **Cards are cards**: each post and each source row has its own opaque
  `Theme.surfaceHigh` container using `SquircleRect` at `Theme.rad(20)` with
  `Prefs.squircleF`, matching the shell's card corners, and a 1 px outline; it is not drawn directly on the widget body.
  The body, picker, file/link/audio rows, icon tiles and reply chip use opaque
  Material containers (`surfaceContainer`, `surfaceHigh`, `*Container`), not
  low-opacity tints. Scrims on video and hairline dividers are the only
  translucent layers. Feed bodies over
  280 characters end in `…`; the detail view shows the full body.
- **Links**: `link`/`embed` media are removed from the media stack. Their target
  becomes a small `link` icon by the body/title. URLs generated inside a body
  carry an inline `Theme.primary` colour, because `TextEdit` has no
  `linkColor` property and otherwise falls back to Qt's default deep blue. The top-right source permalink
  button is currently hidden; its `open` logic remains in place for when the
  control comes back.
- **Thread view**: a flat Bluesky/Twitter-style timeline. The header names the
  channel/stream being read instead of saying "Thread": a specific Discord
  channel or DM stands alone (`#general`, `Kakimito`). For a Discord DM whose
  presence is available, a small status circle sits immediately to the right
  of that name (green online, amber idle, red do-not-disturb, grey offline);
  sources without presence simply omit it. It is not drawn on author names or
  anywhere outside that channel-name container. Generic stream
  names are prefixed with their source (`Hacker News · New`). For Discord threads,
  the view opens on the root post and older channel messages load above it as
  you scroll up, with no fixed limit. Replies share one left rail and avatar
  column with no indentation. Direct replies to the post are always shown, but
  replies to a reply stay hidden behind a text **Show N replies** link
  until that parent is explicitly expanded; expanding reveals its direct
  children while their own sub-replies remain hidden. Each comment body sits
  in its own filled `surfaceHigh` card with the same radius and hairline
  border as a post card; the avatar, rail, author, time and actions stay
  outside the card, and media/embeds remain below it. The main top-level
  thread auto-loads further pages as you scroll. There is no load-more button
  and no "replying to" or "grouped" label. A small curved
  reply arrow sits immediately left of each comment's relative time; there is
  no Reply row under the message. The left rail starts at the first avatar and
  is continuous through a top-level comment's whole reply tree. When that tree
  ends, the rail stops at its last avatar and starts again at the next
  top-level comment's avatar, so separate branches are not drawn as one line.
  Collapsed **Show N replies** rows carry the rail down to the link and end the
  branch there. Discord threads are always a flat timeline: a message that
  references another comment is not moved into a nested "Show N replies"
  branch. Nested reply trees and their collapse control remain for sources
  that actually model them (Bluesky, HN, ...). HN siblings are ordered oldest
  first within each parent; the adapter returns HN's child tree and the card
  sorts each parent by `created_at`. Thread opening follows a per-source policy, not a remembered
  per-thread position: Discord always starts at the newest message (scrolling
  from the feed preview before the full thread request returns, then
  re-targeting the same animation), while every other source keeps the root
  post at the top and does not scroll. Sending a reply follows the newest
  message only when the thread was already pinned to the bottom. Scrolling
  eases over `durQuick`, and the scroll area ignores manual wheel/drag/page
  input until the animation finishes. Grouped Discord messages keep their message boundaries
  and render with a 2 px gap; explicit newlines inside a body get the same
  2 px spacing.
- **New-post notifications**: a widget feed call sends a `notify-send`
  notification for each post id it has not seen before, under the app name
  **Lucid Social**. The first call seeds
  `~/.local/state/lucid-social/notified-items.json` without announcing the
  backlog; every id in the selected stream caches is recorded so a prefetched
  article that appears later is not mistaken for new. Delivery, DND, muting and
  the notification sound stay in Lucid's normal notification server. The
  Discord notifications use the conversation's newest message (stored as
  `extra.latest` by the adapter) instead of only the root post. The
  notification carries the post id as an `x-lucid-social-item` hint; clicking
  it switches to an empty workspace on the focused monitor (or any empty
  workspace if that monitor has none) and opens the matching thread in the
  Social widget. If every workspace already has a window, the workspace is left
  alone and only the thread opens.
- **Replies to your comments**: delivered own comments are kept in
  `~/.local/state/lucid-social/own-comments.json`. On the same widget
  notification pass, HN direct replies (`kids`) are checked at most every 30
  seconds; new replies get a **New reply to your comment** notification and
  the root post id as the click target. The first check seeds existing replies
  silently, so enabling this never replays the backlog. Other sources get this
  when their adapter exposes `replies`.
- **Mixed feed**: items from every selected source are sorted by `created_at`
  descending and deduped by id. The service does it and the card repeats it
  defensively. A Discord gateway event triggers a debounced feed refresh
  (220 ms) within about a second, not just the one-minute timer. When the feed
  is scrolled down, the post at the top of the viewport is re-anchored across
  the model replacement, so new posts above it never shift or truncate the
  visible position. The card keeps every page it has loaded and asks the
  service for the next older page when the list nears the bottom; there is no
  fixed 20-post end. The service pages with `feed --before <iso timestamp>`
  and deepens each source cache on demand (`feed.prefetch_per_stream`, default
  30; `feed.max_prefetch`, default 200), so scrolling continues until the
  sources run out of history.
- **Discord links**: the source-link button is currently hidden. Its handler
  still asks `lucid-social open` to reuse the local Discord instance for that
  account and jump to the message.
  The instance is auto-detected from the account id in each profile's
  `Local Storage/leveldb`; no setup is normally needed.
- **Video**: a video is played inline after `lucid-social resolve` resolves
  non-file pages with `yt-dlp`; source/link icons are hidden whenever a post
  carries video media.
- **Discord**: likes are not shown. Messages you sent from the widget are
  stored as roots and merged into the selected stream's page, so they stay in
  the main feed; your other messages inside a conversation remain comments. A burst groups all authors
  inside the time window into one thread; context messages follow the same
  window, measured from the start of each author's block.
- **Scroll**: the wheel is 2.4× and eased (a short `NumberAnimation`, so notches
  flow into each other), PageUp/PageDown move a screenful, Home/End jump to the
  ends. `WidgetLayer` routes those keys to the hovered card.
- **Composer**: a 36 px pill field (same height as the search bar) and a 36 px
  filled send button, in both threads and the New Post panel. Pasting an image with Ctrl+V saves it under
  `~/.cache/lucid-social/paste` and shows a removable thumbnail above the
  input; images are sent with the message.
- **Inner container**: the feed, thread and New Post views share one
  `SquircleClip` below the header, so their scrolling content is cut to the same
  rounded viewport instead of a square inner rectangle.
- **Selection**: post and reply bodies are read-only `TextEdit`s, so any
  rendered line can be selected and copied with the normal keyboard shortcut.
  A tap that does not drag still opens the post card; dragging selects text,
  and a tap on a link opens the link instead of the card.
- **Comment embeds**: URLs in Discord comment bodies become media inline.
  Tenor, Klipy and Giphy links are treated as GIFs: a direct `.gif`/`.mp4`
  autoplays and loops muted, while a page link becomes a poster/play card that
  resolves through the media service. The raw URL is removed whenever its
  media is embedded, in both comments and post bodies.
  YouTube/Vimeo/Twitch/Streamable links resolve as video, direct video files
  play inline, and image URLs render as pictures; the raw URL is removed from
  the text. Link media for the same URL is dropped so it is not shown twice.
- **Emoji and inset**: post bodies and thread comments render Unicode emoji as
  Twemoji (from `assets/twemoji`) inline at 2 px above the surrounding text
  size. Discord custom emoji (`<:name:id>` and `<a:name:id>`) and the links
  Vencord/Equicord FakeNitro sends for fake emoji — either
  `[name](https://cdn.discordapp.com/emojis/<id>.webp?...)` or the bare URL —
  render as the CDN image inline. WebP links are requested as PNG because this
  Qt build has no WebP plugin. Animated emoji keep their GIF URL: the rich text
  carries a transparent placeholder for layout and a live `AnimatedImage` sits
  exactly over that square slot, so only the animated frame is visible — a
  static first frame cannot show through transparent frames, and the emoji
  never becomes a separate embed. Static emoji are sized by height only, so
  non-square custom emoji keep their proportions. A fake emoji's link/embed
  card is suppressed so it is not shown twice. Comment snippets on post cards
  use the same renderer at the preview text size (no jumbo), so custom and
  Unicode emoji show there too, and they identify each commenter by display
  name plus Discord username (`name @handle`).
- **Emoji suggestions**: typing `:name` in a composer opens a selectable,
  keyboard-driven list ranked by the LucidMoji search. It merges the Unicode
  catalogue with the Discord custom emoji inventory, so custom entries show
  their CDN image. Unicode picks insert the glyph; custom picks insert the
  FakeNitro CDN link. Discord sends those links as separate messages so they
  turn into emoji on the platform instead of leaving a visible URL inline; the
  widget keeps the original body so the feed still draws the emoji inline.
  A message that is only emoji (up to 27)
  is jumbo at 48 px, like Discord. Comment rows supply their own 12 px
  left/right inset width; do not override it with `parent.width`, or the row
  overflows the thread on the right.

Curves come from `Theme`: `curveFastSpatial`, `curveDefaultSpatial`,
`curveEffects`; durations from `Theme.durEnter` / `durExit` / `durFastSpatial` /
`durDefaultSpatial`. If you add a state toggle, animate it.

## Media

- Images and video use `PreserveAspectFit`, always. No crop.
- Native `width`/`height` reserve the right box; unknown dimensions use 16:9.
- Tall media letterboxes and is capped (`430` feed, `620` detail). When an
  embed has no width/height metadata, the card learns the real aspect from the
  decoded image and sizes itself to it instead of assuming 16:9, so the picture
  fills the card instead of shrinking inside a letterbox.
- Tapping a picture or video pops it out of the card into a full-screen
  lightbox centered on the screen. The container is fixed at its final size and
  animates only its centre and scale around the picture's own centre, so at the
  start it sits exactly over the painted media rect on the widget (pillars and
  letterboxing included) and grows out of the spot the user tapped. It uses the
  M3 spatial curve. The gutters are 10% of the screen on every side, with a
  64 px minimum. The scrim closes on click; a close button rides inside the
  media's top-right corner.
- A refresh keeps the post under the viewport in place: the anchor is captured
  before the merge, restored only after its delegate exists, and applied again
  after the layout settles. Newer posts stay above the anchor instead of the
  current place becoming the list's top.
- The feed deliberately decodes pictures at the card's display size (and uses a
  thumbnail when the source provides one), not the original resolution. The
  lightbox first paints that exact cached texture under the full-res image,
  then cross-fades to the original once it has loaded, so opening never shows a
  blank card while the larger image is fetched and decoded. For GIFs the
  placeholder hides as soon as the animated source is ready, so its static
  frame cannot remain behind the animation.
- GIF pictures (`image/gif`, `.gif` attachments, embeds and direct links)
  animate in both the feed and the lightbox with `AnimatedImage`. A link-only
  GIF embed is promoted to the image path instead of a link card. Tenor, Klipy
  and Giphy page links keep using the muted, looping video path.
- The lightbox plays direct video files immediately and resolves video pages
  with `lucid-social resolve` (`yt-dlp`). A resolved stream starts by itself as
  soon as it finishes loading (including HLS manifests), and a progress glyph
  replaces the play glyph while it loads, so no second click is needed.
  GIF-like media autoplays muted and loops. Posts with a video hide the
  separate source/body link so only the poster/player remains.
- Bodies keep the source's newlines, including blank lines. HTML paragraphs
  (`<p>`, `<div>`, headings, blockquotes) become double newlines; `<br>` stays
  a single line break.
- Files are a tonal card with name/size and open externally.
- Links use a thumbnail row and open externally.

## Data calls

The widget runs short-lived `Process`es; only the `live` copy (on the card's
screen, never a preview) runs them:

```text
lucid-social streams --json
lucid-social feed --json --limit 20 --widget <uid> [--refresh] [--before <iso> --before-id <id>]
  [--exclude-source <id>]... [--exclude-stream <id>]...
lucid-social thread --json --item <id> --limit 60
lucid-social context --json --item <id> [--before <message_id>] [--limit 40]
lucid-social delete --json --item <id>
lucid-social like --json --item <id> --on|--off
lucid-social comment --json --item <id> [--body <text>] [--reply-to <id>] [--image <path>]...
lucid-social send --json --channel <id> --account <slug> [--body <text>] [--image <path>]...
lucid-social channels --json [--include-stream <id>]... [--exclude-stream <id>]...
lucid-social presence --json [--source discord] [--account <slug>]
lucid-social contacts --json [--source discord] [--account <slug>]
lucid-social auth --json --stdin   # {source,key,value} from the credential form
lucid-social open --json --item <id> # Discord: local instance at the message
```

`presence` is a local read of the gateway's `presence.json`; it never opens a
network connection. The Social Person companion card polls it every 15 s while
it is live and the selected person is on Discord. People on sources without
presence count as online when their latest feed post is less than 24 h old.

- Startup: `streams` once, `feed` once.
- The service splits each request between selected streams (minimum 5 per
  stream), so adding more sources does not download a full page from each. The
  first request prefetches a deeper cache; older pages use `--before <iso>
  --before-id <id>` and expand a stream's cache only when the cursor page is
  short.
- Timer: `feed --refresh` every 60 s while the feed is on screen, as a fallback
  for sources without a websocket. Gateway events refresh the feed at most once
  a second; an open Discord thread updates even faster.
- Opening a post: `thread`; the feed preview is shown immediately.
- Like: optimistic update, then `like`; revert on failure. Taps are queued, so
  a rapid second tap on the same heart reaches the service as `--off` instead
  of being dropped while the first request is in flight.
- Comment: insert a real-looking "You" row immediately, with no schedule
  badge, including local pasted-image previews; clear the composer and reply
  target, then run `comment`. Each send owns its own process and row, so
  several comments can be in flight at once without waiting; rows are inserted
  in send order and keep a sequence tie-break if timestamps collide. The
  response merges into that same row in place instead of removing and re-adding
  it, and never jumps the thread to the row: the view only follows when it was
  already pinned to the bottom. A failure removes that row, restores the text,
  images and reply target (when the composer is empty), and shows the error.
  Thread refreshes preserve every local row until the server's copy is merged
  into it.
- New Post: `channels` is preloaded with the selected Discord DMs/channels;
  `send` posts to the selected channel with the same attachment handling. An
  optimistic root is added to the feed and the panel closes before the request
  returns. The service response is merged into that same row (id, author,
  media and ref), and the sent item is also stored separately so it keeps
  appearing in later feed pages instead of depending on the gateway echo.
- Thread context: `context --item <id> [--before <message_id>]` pages through
  channel messages before the root. The widget loads the next page when the
  thread is scrolled to the top.
- `Quickshell.env("LUCID_SOCIAL_BIN")` can override the executable; default is
  `~/src/lucid-social/bin/lucid-social`.
- If the executable is missing, the card shows a setup/error state rather than a
  blank card.

`WidgetBody.preview` (settings gallery) uses the built-in sample posts and never
starts a process. Add to `sampleItems()` when adding a new visual shape to the
preview.

## Sync checklist

When changing the model/schema:

1. `SCHEMA_VERSION` + `schema/*.schema.json` + `docs/DATA-FORMAT.md`
2. `widgets/SocialWidget.qml` `schemaVersion`
3. `./scripts/check-widget.sh`
4. copy QML to `~/.config/quickshell` and open a card
5. `rm -rf ~/.cache/lucid-social/items` if adapter output changed

When changing the widget:

```bash
cd ~/src/lucid-shell
cp lucidwidgets/SocialWidget.qml ~/.config/quickshell/lucidwidgets/
cp lucidwidgets/social/*.qml ~/.config/quickshell/lucidwidgets/social/
# if you touched the generic frame/menu/catalogue:
cp Widgets.qml ~/.config/quickshell/Widgets.qml
cp lucidwidgets/WidgetFrame.qml ~/.config/quickshell/lucidwidgets/
cp lucidwidgets/WidgetMenu.qml ~/.config/quickshell/lucidwidgets/
```

Then `qs ipc call widgets add social feed` and watch:

```bash
journalctl --user -u quickshell -n 80 --no-pager | rg 'Social|Unsupported|Error'
```

## Troubleshooting

| Symptom | Check |
|---|---|
| "Feed service unavailable" | `~/src/lucid-social/bin/lucid-social doctor`; `LUCID_SOCIAL_BIN` |
| No streams listed | `lucid-social streams --json`; source `configured`/`message` |
| Empty card, sources fine | `lucid-social feed --json --force`; errors[] |
| Remote images blank | Qt image plugins (WebP); see AGENTS.md |
| Card has a stale selection | `widgets.json` opts; off-lists are per card |
| Header jumps on hub click | picker must be inside the content area, not the root |
| Card can be resized sideways | `resizeAxis: "vertical"` missing, or generic frame changes reverted |
| QML `LText is not a type` | missing `import qs.lucidui` in a social component |
| Typing goes to another window | `social` missing from `WidgetLayer.wantsKeyboard`, or an input lost its `beginEdit`/`endEdit` hooks |
| Processes double-run | `w.live && !w.preview` guard removed |
