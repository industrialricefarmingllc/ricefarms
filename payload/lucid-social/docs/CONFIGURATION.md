# Configuration

## Where it lives

Checked in order:

1. `$LUCID_SOCIAL_CONFIG`
2. `$XDG_CONFIG_HOME/lucid-social/config.toml` (default
   `~/.config/lucid-social/config.toml`)
3. `<repo>/config/config.toml` (not committed; `.gitignore`d)
4. built-in defaults

The effective file is reported by `lucid-social doctor` and
`lucid-social config` (with secrets redacted).

```bash
mkdir -p ~/.config/lucid-social
cp config/config.example.toml ~/.config/lucid-social/config.toml
```

## Secrets

The widget can write keys and tokens from its source sheet. Those go to
`credentials.toml` next to `config.toml`, mode 0600, and override the same key
in `config.toml`. `lucid-social config` redacts them. A blank value clears the
key. You can delete the file at any time to fall back to config/env.

Any string in either file supports `${VAR}` and `${VAR:-fallback}`. Secrets
never need to be in the file:

```toml
[sources.nexusmods]
api_key = "${NEXUS_API_KEY}"

[sources.discord]
user_token = "${DISCORD_USER_TOKEN}"
```

`lucid-social config` replaces any key containing `token`, `password`, `secret`
or `api_key` with `[redacted]`. The config fingerprint stored in the streams
cache is a hash, not the values.

## Keys

### Top level

| key | default | meaning |
|---|---|---|
| `schema` | `1` | config schema; reserved |

### `[feed]`

| key | default | meaning |
|---|---|---|
| `limit` | `20` | items merged into one feed |
| `comment_preview` | `3` | comments included in feed payloads |
| `max_comments` | `60` | comments loaded in the thread |
| `refresh_seconds` | `60` | hint for the widget cadence |
| `group_window_seconds` | `7200` | fallback burst window for grouping (2 h) |

### `[cache]`

| key | default | meaning |
|---|---|---|
| `ttl_seconds` | `45` | a stream older than this refetches on `--refresh` |
| `streams_ttl_seconds` | `3600` | source/stream list cache |

The streams cache is also invalidated whenever `Config.fingerprint` changes
(any key, including adding a guild/channel).

### `[comments]`

| key | default | meaning |
|---|---|---|
| `relay_command` | `[]` | argv array/string for the Lucid commenting integration |
| `allow_local_outbox` | `true` | queue comments locally when nothing can post |
| `author_name` | `You` | display name for local/pending comments |
| `author_handle` | `@you@lucid.local` | handle for local/pending comments |

See [COMMENTING.md](COMMENTING.md).

### `[sources.<id>]`

Every adapter has an `enabled` flag. `enabled = false` hides the source from the
picker entirely.

#### hackernews

```toml
[sources.hackernews]
enabled = true
streams = ["front_page", "new", "best", "ask", "show"]
users = []        # or the widget's optional Users field
min_new_score = 7
```

#### twitter

```toml
[sources.twitter]
enabled = true
bearer_token = "${X_BEARER_TOKEN}"
user_token = "${X_USER_TOKEN}"
users = []
lists = []
queries = []
home = false
```

#### bluesky

Bluesky is disabled in the built-in defaults. Enable it here when you want its
public discover/author feeds in a card; the `bsky.app` handle is only an
example, not a default.

```toml
[sources.bluesky]
enabled = true
handle = ""
app_password = "${LUCID_BSKY_APP_PASSWORD}"
handles = ["bsky.app"]
feeds = []
searches = []
home = false
```

#### youtube

```toml
[sources.youtube]
enabled = true
api_key = "${YOUTUBE_API_KEY}"
channels = []      # ["UC…"] or [{ id = "UC…", title = "Name" }]
playlists = []
searches = []
```

#### nexusmods

```toml
[sources.nexusmods]
enabled = true
api_key = "${NEXUS_API_KEY}"
```

The single `notifications` stream follows the mods you track on Nexus. The
tracked list is cached for five minutes; each mod's details for thirty.

#### discord

```toml
[sources.discord]
enabled = true
user_token = "${DISCORD_USER_TOKEN}"   # personal account
guilds = []
channels = []
auto_guilds = true      # list every guild you are a member of
include_channel_streams = false  # one stream per server
max_guilds = 50
include_dms = true      # DM and group-DM streams
max_dms = 20
group_window_seconds = 7200
max_channels_per_guild = 10
reaction_emoji = "❤️"

# Multiple personal accounts; this array replaces the top-level user_token.
# [[sources.discord.accounts]]
# name = "personal"
# user_token = "${DISCORD_USER_TOKEN}"
# include_dms = true
# auto_guilds = true
#
# [[sources.discord.accounts]]
# name = "alt"
# user_token = "${DISCORD_TOKEN_ALT}"
# include_dms = true
```

#### demo

```toml
[sources.demo]
enabled = true
```

## Precedence and reload

- Values are deep-merged over `DEFAULTS` in `lucid_social/config.py`.
- Changing the file changes the fingerprint; the next `streams` call rebuilds
  the source list, and the widget's feed refresh picks up new stream ids.
- Secrets are expanded at load time; exporting a new variable is enough (the
  next process reads it).
- Config does not live in the widget. The widget stores only selection
  off-lists and its own tone option.

## Validation

There is no separate validator command; `doctor` lists sources, configured
state, messages, stream counts and any listing errors. A bad TOML fails with a
clear parse error from `tomllib`. A missing file is not an error — defaults are
used and `config_found: false` is reported.
