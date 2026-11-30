# Sources

Each section lists: the streams offered, what can be read, what can be written,
the exact config keys, and the known limits. "Like" means a real write through
the source API; reading a count is separate.

## Browser sign-in (OAuth)

X and YouTube can use their official OAuth 2.0 authorization-code flow with
PKCE. In the source sheet, **Sign in with X** or **Sign in with Google** opens
the system browser and waits on a loopback callback; the resulting access and
refresh tokens are written to `credentials.toml` (0600). The adapter refreshes
expired tokens automatically.

OAuth still needs an app registration. The app packager (or the user, once)
sets the client under `[oauth.x]` / `[oauth.youtube]` in `config.toml`, in the
**OAuth app client ID / secret** fields in the source sheet, or in
`LUCID_X_CLIENT_ID` / `LUCID_GOOGLE_CLIENT_ID` (and the matching
`*_CLIENT_SECRET` variables). The redirect URI must match the registered one:

```toml
[oauth.x]
client_id = "${LUCID_X_CLIENT_ID}"
client_secret = "${LUCID_X_CLIENT_SECRET}"   # optional for a public PKCE client
redirect_uri = "http://127.0.0.1:17654/callback"

[oauth.youtube]
client_id = "${LUCID_GOOGLE_CLIENT_ID}"
client_secret = "${LUCID_GOOGLE_CLIENT_SECRET}"
redirect_uri = "http://127.0.0.1:17655/callback"
```

Discord, Hacker News, Nexus Mods and Bluesky are intentionally not in this
list: Discord's user-context reading has no OAuth equivalent, HN has no OAuth,
Nexus uses API keys, and Bluesky's official third-party method is an app
password. Their existing credential fields remain.

## Hacker News

Public Firebase API, no key.

**Streams:** `front_page`, `new`, `best`, `ask`, `show`, `jobs`, and one
`user_<name>` per configured user. `new` keeps only stories with at least
`min_new_score` points (default **7**); when that gate is above zero it uses
Algolia's date-ordered search to fetch the whole past day (up to 1000
qualifying stories) in a single request instead of scanning hundreds of
zero-score submissions. The stream cache therefore keeps older articles after
the newest page rolls over. Set `min_new_score = 0` to see every submission as
it arrives.

HN has no API login. Reading needs no key. Optional **Username** and
**Password** fields in the widget (or `username`/`password` in `config.toml`)
log in through the website form when you post a comment; the first successful
login stores only the resulting `user` session cookie in `credentials.toml`.
The password is kept there as well (0600) unless you remove it later. This is an
unofficial web-session path, not an HN API.

The optional **Users** field (comma/space separated) adds a `user_<name>`
stream for each account's submissions.

```toml
[sources.hackernews]
enabled = true
streams = ["front_page", "new", "best", "ask", "show"]
users = ["pg", "dang"]
# Fetch Open Graph / Twitter-card previews for the current page's external
# links. Set false to keep only the plain link card.
embed_links = true
```

**Reads:** title, text (HTML stripped), score, comment count, author, time.
The score is also exposed as the like count, so the card shows upvotes whether
or not a login is configured. The external article becomes a `link` media
card; when the page advertises an Open Graph or Twitter-card image/video, an
image or video embed is added below it. If the page only exposes a title, that
title becomes the post body (unless the HN submission already has text), rather
than being hidden in a link-card preview. Preview fetches are best-effort and
limited to the first 12 external links of a page, with a six-hour cache
(failures are cached for 30 minutes) and no private/local hosts. The item URL
remains the HN discussion permalink; the link card and its icon still point at
the article.

**Writes:** comments and upvotes, through the website session after a login.
Vote links are parsed from both single- and double-quoted HN markup; the
per-user token is fetched from the item page and no browser visit is needed.
Direct replies to delivered own comments are read from the comment item's
`kids` for reply notifications. Replies go
through the comment form; likes use the same `vote?id=…&how=up|un` links the
site uses, including the per-item `auth` token scraped from the item page (HN
rejects votes without it). A second tap sends `how=un`. Without a login the
comment is queued locally (relay/outbox). The login path is unofficial and can
break if HN changes its pages.

**Comments:** recursive `kids` up to depth 4 and `feed.max_comments`. The thread
is fetched on demand, not with the feed.

## X / Twitter

API v2 at `https://api.x.com/2`. Paid and rate-limited.

**Cost:** X has no free read tier. The API is pay-per-use; OAuth login is free,
but each Post/User resource read consumes credits. There are small first-use
credit incentives, and resources are deduplicated within a UTC day. Owned Read
endpoints (your own posts, likes, bookmarks, follows, lists) cost less than
general timeline/search reads. Use linked-tweet previews via vxtwitter for
free when you do not need the timeline.

**Browser session (no API cost):** the widget can read the rendered Following
timeline from a logged-in browser instead of the API. Set:

```toml
[sources.twitter]
browser_cdp = "http://127.0.0.1:9223"
browser_refresh_seconds = 300  # 3-7 minutes with randomized skew toward 3
```

The Lucid session ships a `lucid-x-browser.service` user unit. It starts a
private Helium profile on Xvfb display `:99` with DevTools on loopback port
`9223`, copies only X/Twitter cookies from the real Helium profile, and runs
with extensions disabled. It is invisible to the normal session and does not
touch the user's browser window. Install it from the repo:

```bash
install -Dm755 scripts/lucid-x-browser ~/.local/bin/lucid-x-browser
install -Dm644 scripts/systemd/lucid-x-browser.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now lucid-x-browser.service
```

Restart the unit after logging into X in the real browser to refresh the
cookie copy:

```bash
systemctl --user restart lucid-x-browser.service
```

If the logged-in profile is not the default Helium `Default` profile, add a
systemd drop-in with `Environment=LUCID_X_SOURCE_PROFILE=/path/to/profile`.
The unit already reads the real profile's cookies only; other sites' sessions
are not copied into the virtual profile.

The browser path reads posts, media and reply pages from the DOM. Likes and
replies are off by default; set `browser_actions = true` (or the source-sheet
field) to enable them through the same session. Enabling actions means real
clicks on X's controls, so automated use can be rate-limited or flagged. The
whole path is brittle when X changes markup, and browser scraping may violate
X's terms. Use the API/OAuth path if a supported, contractual integration is
required.

**Sign-in:** use **Sign in with X** in the source sheet. It requests the
read-only scopes `tweet.read`, `users.read` and `offline.access` by default, so
consent works with a basic app. Add `like.write` / `tweet.write` to
`[oauth.x].scopes` if the app tier allows writes; the token's granted scope
gates the like/reply controls. The older `bearer_token` and `user_token` fields
remain available for manual setup.

```toml
[sources.twitter]
enabled = true
bearer_token = "${X_BEARER_TOKEN}"   # app-only reads
user_token = "${X_USER_TOKEN}"       # home, likes, replies
users = ["jack"]
lists = ["1234567890"]
queries = ["lucid -filter:retweets"]
home = true
```

**Streams:** `home` (Following, reverse chronological), `user_<handle>`,
`list_<id>`, `search_<slug>`. **"For You" is not offered** because the API does
not expose it; it is intentionally absent rather than faked.

**Reads:** text with `t.co` links expanded, media (photo, video/gif, highest
bitrate mp4), public metrics, author.

**Likes / replies:** require `user_token` with `like.write` / `tweet.write`.
`capabilities.like/comment` are true only then.

**Comments:** recent-search `conversation_id:<id>`; direct replies and nested
references get depth 1/2. If the search endpoint is unavailable on the plan, the
thread returns empty with an error row.

**Limits:** recent search covers ~7 days; exact quotas depend on the API tier.

## Bluesky

AT Protocol. Public AppView reads; app password for authenticated actions.

```toml
[sources.bluesky]
enabled = true
handle = "you.bsky.social"
app_password = "${LUCID_BSKY_APP_PASSWORD}"
handles = ["bsky.app"]
feeds = ["at://did:plc:…/app.bsky.feed.generator/whats-hot"]
searches = ["lucid"]
home = true
```

**Streams:** `discover` (What's Hot, public), `home` (Following, needs auth),
`user_<handle>`, `feed_<slug>`, `search_<slug>` (needs auth).

**Reads:** post text, images, video (HLS playlist + poster), external cards,
quotes, like/reply/repost counts, viewer like.

**Likes:** `app.bsky.feed.like` create/delete, needs app password.
**Replies:** `com.atproto.repo.createRecord` with a reply ref; needs app password.

**Comments:** `app.bsky.feed.getPostThread` depth 6, flattened with depth.

**WebP note:** `cdn.bsky.app` serves WebP by default. The adapter appends
`@jpeg` (CDN-side transcode) because Qt here has no WebP plugin. This is a
rendering fix, not a different asset.

## YouTube

RSS for channel/playlist uploads; optional Data API v3 for trending, search,
exact durations, stats and comments.

**Sign-in:** use **Sign in with Google** in the source sheet. It requests
`youtube.readonly` and `youtube.force-ssl` and replaces the API-key query
parameter with an OAuth bearer token. An `api_key` still works as a fallback.

```toml
[sources.youtube]
enabled = true
api_key = "${YOUTUBE_API_KEY}"
channels = [
  { id = "UCBJycsmduvYEL83R_U4JriQ", title = "Marques Brownlee" },
]
playlists = ["PL…"]
searches = ["lucid desktop"]
```

**Streams:** `trending` (key), `channel_<id>`, `playlist_<id>`,
`search_<slug>` (key). Channels/playlists work without a key via
`https://www.youtube.com/feeds/videos.xml`.

**Reads:** title, description, publish time, thumbnail, views, and — with a key
or OAuth sign-in — like/comment counts and ISO-8601 duration. The media is a `video` item whose
URL is the YouTube watch page; `extra.external_embed = true` marks it as a
watch page, and the widget resolves it on click through `yt-dlp` into a
progressive mp4 it can play inline. YouTube's external-link icons are hidden in
the card because the video is the action.

**Writes:** none implemented. Posting a comment still uses the relay/outbox
path. Reading comments needs `commentThreads` plus a key or OAuth sign-in.
Inline playback
needs `yt-dlp` on PATH (or `LUCID_YTDLP`); resolved URLs are cached for three
hours.

**Limits:** RSS has no duration; YouTube may return 404 for deleted videos.

## Nexus Mods

Keyed v1 API, account-scoped.

```toml
[sources.nexusmods]
enabled = true
api_key = "${NEXUS_API_KEY}"
```

**Stream:** `notifications` — updates to the mods on your Nexus tracked list.

The public API has no notifications endpoint. This stream mirrors the useful
part of the site's bell: it reads `/user/tracked_mods.json`, fetches each mod's
details, and sorts them by last update. The tracked list is cached for five
minutes and each mod's details for thirty, so a one-minute feed refresh makes
only a small number of requests. Mods without a recent update simply fall out
of the feed's time window.

**Reads:** name, summary, author, mod page, picture, version, file name,
endorsements/downloads where present. The mod page becomes the `link`/file
target; the picture is an image.

**Writes:** none in the API. Endorsements and comments are web-session actions.
`capabilities.like/comment` are false.

**Rate limits:** v1 is rate-limited; the normal cache TTL is intentionally
respected. A 429 becomes a per-stream error, not a card failure.

## Discord

Personal user tokens only. This logs in as you, which adds your DMs and every
guild you are a member of; Discord's terms do not officially allow third-party
clients, so using one can put the account at risk. The adapter sends the token
bare (`Authorization: <token>`), exactly as the web client does.

```toml
[sources.discord]
enabled = true
user_token = "${DISCORD_USER_TOKEN}"
guilds = ["123456789012345678"]
channels = ["234567890123456789"]      # explicit, in addition to guilds
auto_guilds = true                     # every guild you are in
include_channel_streams = false         # one stream per server
max_guilds = 50
include_dms = true                     # DMs + group DMs
max_dms = 20
group_window_seconds = 7200
max_channels_per_guild = 5
```

**Multiple accounts** are supported both in config and from the widget source
sheet. Every Discord stream starts **off**; turning the Discord source on
reveals its servers/DMs, and each one is opted into per card.

```toml
[[sources.discord.accounts]]
name = "personal"
user_token = "${DISCORD_USER_TOKEN}"
include_dms = true
auto_guilds = true

[[sources.discord.accounts]]
name = "alt"
user_token = "${DISCORD_TOKEN_ALT}"
include_dms = true
```

Each account inherits the top-level keys and can override guilds, channels,
DMs, limits and grouping. In the widget, open Discord in the source sheet and
use **Add account** / **Replace token** / delete. Those entries live in
`credentials.toml` under `widget_accounts`; a matching config account is
overridden, and a new one is added. Stream ids are namespaced
`discord/<account>/...`; a single legacy account keeps the old ids. Each post,
comment routes back to the account that fetched it; likes are not offered.

**Streams:**

- With `guilds` (or `auto_guilds = true` / `guilds = ["*"]`), one
  `server_<guild>` stream merging its most recently active readable
  text/announcement channels, capped at `max_channels_per_guild`. Activity
  comes from the gateway's live cache; before any traffic, channels are taken
  in position order. Per-channel rows are omitted for auto-discovered servers
  unless `include_channel_streams = true`.
- Explicit `channels` become channel streams even if their guild is not listed.
- With `include_dms` (default true), `dm_<channel>` streams for direct messages
  and group DMs; the title is the other person's display name (or group name).

**Reads:** message content, author (global name, avatar), attachments (image,
video, audio, file), embeds (image/video/link), timestamps. User mentions
(`<@123>`, `<@!123>`) are shown as `@Display Name` using the message's mention
table; role mentions are left alone.

The gateway websocket is the normal source. REST is used only when starting
with an empty cache (seed the newest page) or when the current websocket
session began after the newest recorded message. That gap is filled backwards
from the newest message until it meets the cache, for the active channels of
selected streams only, and at most once per gateway session. A failed fill is
retried on the next refresh.

**Grouping:** a conversation stays one root post. Consecutive messages from the
same author are merged into that author's post/comment block; a different
author starts a new comment in the same conversation. This is Discord's own
grouping behaviour, and it applies only while messages are inside
`group_window_seconds` of each other. The widget renders Discord comments as
one flat timeline; Discord reply references do not create nested "Show N
replies" branches. The window is measured from the first
message in the author's block, so a long run of messages can never merge into a
block whose total span is longer than the window. A gap starts a new root. Real replies
attach to the message they answer. Your own messages stay inside a
conversation's comment chain while that block is active, but an own message
after a quiet gap starts a new root like anyone else's; otherwise a recent
post from the Discord client would never enter the feed. A message sent from
the widget's New Post panel is explicitly marked as a new root so it becomes
its own thread. The sent item is also kept in `sent-items.json` and merged into the
feed page for the selected server/DM stream (matched by account and channel or
guild), so the post remains visible even before the gateway echo arrives.

The gateway cache is a rolling window, so grouping continues the newest cached
root and only groups messages it has not seen yet; otherwise every refresh
would re-root the same conversation at the window's oldest message. Overlapping
roots left behind by older cache versions are coalesced after a fetch into one
post per continuous conversation block. Opening a coalesced block pages forward
from its root to that block's latest activity, so Discord's bottom scroll lands
on the newest message rather than the end of the first 100-message page.

**Opening locally:** `lucid-social open --item <id>` (the card's source-link
button is currently hidden) launches the local Discord binary with
this account's `DISCORD_USER_DATA_DIR` and a `discord://-/channels/...` URL, so
the right instance focuses and, where Discord supports it, jumps to the
message. The adapter auto-detects the instance by matching the account id in
each Discord profile's `Local Storage/leveldb`, so no mapping is normally
needed. `local_data_dir` / `local_binary` are optional overrides; when nothing
matches it opens the primary instance rather than creating a new nested
profile/login.

**Search:** `lucid-social search --query <text> [--limit N]` checks channel and
stream names first; a channel match scopes the query to those streams and
lazily fetches their latest posts. The content query reads a local SQLite index
(`~/.cache/lucid-social/search.sqlite3`) of posts and fetched thread comments
from the last seven days, so scrolling back through old conversations does not
need a source request. New feed pages and deeper fetches are indexed as they
arrive; the first search backfills the index from existing item and thread
caches.

Search results page like the feed. The envelope carries `mode`, `has_more`,
`next_before` and `next_before_id`; the widget passes the cursor back as
`--before`/`--before-id` and the mode as `--mode` while scrolling. A channel
view (`mode: "channel"`, an exact stream title, or an `@handle`/`from:handle`)
walks that stream's own history: Discord pages REST messages backwards from the
cursor, X scrolls the profile further and filters older posts, and a Hacker News
user pages Algolia's author search. A keyword search (`mode: "posts"`) pages the
seven-day index. Both report `has_more: false` once a source returns nothing
older.

**Presence:** the gateway asks for `GUILD_PRESENCES` and stores
`PRESENCE_UPDATE`/`READY` statuses in `presence.json` per account. DM channel
ids are mapped to their recipient once via `GET /users/@me/channels`; a DM
thread header then shows that user's online/idle/dnd/offline status. Tokens
that reject the privileged presence intent reconnect without it, so messages
keep flowing and the dot is simply absent. Sources without presence never set
the field.

**Typing:** `TYPING_START` (guild and DM typing intents) is written to
`typing.json` per account and channel, with an expiry instead of a stop event
because Discord never sends one. The widget watches that file and shows
"X is typing…" above an open thread's composer after a one-second expiry tick.
X/Twitter has no typing event in either the API or the browser timeline, so its
reader never sets the field.

**Delete:** `lucid-social delete --item <id>` deletes every message id owned by
a grouped reply/post. Discord only permits your own messages, or others when
the account has Manage Messages; refusals surface as errors.

**Comments:** typing in an open thread sends a plain channel message. An
explicit reply — the comment icon on the post, or **Reply** on a comment — is
sent as a native Discord reply with a `message_reference` to that message.
Replies never ping the author (`replied_user = false`) and mentions are not
parsed. Attachments are uploaded as multipart files (up to 10, 25 MB each).
A body containing FakeNitro CDN emoji links is sent as the text plus each link
in its own message: Discord only turns a lone link into the emoji, while an
inline link stays visible. The original body is kept in the returned item so
the widget still renders the emoji inline. There is no like action; reactions
are not mapped to the card.

**Emoji inventory:** `lucid-social emojis` lists every custom emoji in every
guild each configured account is in, not only the selected stream guilds. It
walks `/users/@me/guilds` past the stream `max_guilds` cap, fetches
`/guilds/<id>/emojis` once per guild, and dedupes by emoji id. The result is
cached in `~/.cache/lucid-social/emojis.json` for `cache.emoji_ttl_seconds`
(default six hours). Deleted or unavailable emoji simply disappear on the next
walk. Launcher copy links use FakeNitro's form: WebP at `size=48`, plus `name`
and `lossless`; animated emoji use GIF.

**Favourite GIFs:** `lucid-social gifs` reads
`/users/@me/settings-proto/2` once per account and decodes the
`FrecencyUserSettings.favorite_gifs` protobuf. Each entry keeps the map key
(the URL Discord sends in chat) and the stored media URL, format, dimensions
and order. Duplicate URLs across accounts collapse to one entry. The result is
cached in `~/.cache/lucid-social/gifs.json` for `cache.gif_ttl_seconds`
(default six hours). Tenor and Klipy previews that are video or WebP are turned
into a decodable GIF thumbnail (the page's Open Graph image, or a small local
transcode) so the launcher can paint them.

**Limits:** a user token can only see what your account can. Forum channels are
listed but thread enumeration is not implemented yet. Rate limits are per
account. The DM list is capped by `max_dms`; guild auto-listing by `max_guilds`.

## Demo (test fixture, not shipped)

The old `demo` adapter is no longer registered or shown in the picker. It stays
in the tree only as a network-free fixture for `tests/test_adapters.py` and
`tests/test_service.py`, with its media in `demo-media/`. Nothing in the widget
or service can select it.

## Adding a source

See [ADAPTERS.md](ADAPTERS.md). No widget change is allowed; if you need one,
the model is missing something.
