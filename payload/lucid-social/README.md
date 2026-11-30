# lucid-social

The feed engine behind Lucid's **Social** widget. It turns six very different
sites into one stable, documented shape so the widget can stay a widget and new
sources can be added without touching QML.

```
 Hacker News ─┐
 X / Twitter ─┤
 Bluesky ─────┼─ adapters ─► canonical model ─► lucid-social ─► SocialWidget.qml
 YouTube ─────┤   (parse)      lucid.social/feed@1   (cache,      (render)
 Nexus Mods ──┤                                   selection,
 Discord ─────┘                                   comments)
```

The widget knows only posts, authors, media, comments, likes and streams. It
never knows what a "skeet", a "submission", a "message reference" or a "mod
endorsement" is. That translation lives here, in one adapter per source.

## What is in the box

| Source | Reads | Likes | Comments | Auth |
|---|---|---|---|---|
| Hacker News | front page, new, best, ask, show, users | with HN login | with HN login | public / optional login |
| X / Twitter | Following, users, lists, search | browser or API sign-in | browser or API sign-in | logged-in browser, browser OAuth, or app/user tokens |
| Bluesky | What's Hot, authors, custom feeds, Following | with app password | with app password | public / app password |
| YouTube | channel and playlist RSS, trending, search | read-only | read comments, relay to post | browser OAuth, or optional API key |
| Nexus Mods | tracked-mod updates | read-only | no write API | API key |
| Discord | servers, channels, DMs, message bursts grouped | — | message | multiple personal user tokens |

Every source returns the same keys. Missing data is `null` / `[]` / `""`; it is
never omitted. That is what lets a future source plug in without a widget
release.

## Quick start

```bash
cd ~/src/lucid-social
./bin/lucid-social doctor
./bin/lucid-social streams
./bin/lucid-social feed --stream hackernews/front_page --limit 5
```

Hacker News and Bluesky's public feeds work without keys. YouTube RSS works
once a channel or playlist is configured; the other sources ask for a token in
the widget's source sheet.

Copy the example config and put secrets in the environment:

```bash
mkdir -p ~/.config/lucid-social
cp config/config.example.toml ~/.config/lucid-social/config.toml
export NEXUS_API_KEY=...
export DISCORD_USER_TOKEN=...      # personal account (see the warning in docs/SOURCES.md)
export LUCID_BSKY_APP_PASSWORD=...
```

Then open **Settings → Widgets**, add **Social**, and use the hub button at the
top left to choose sources. Sources that need a key or token ask for it in the
sheet; it is written to `credentials.toml` with mode 0600, never into the feed
cache or the widget settings. Each card stores its own source and stream toggles.
The card is 320 px wide at interface scale 1 (the ordinary 3-column width),
square by default, and resizes vertically only. The source sheet opens below
the fixed header, so the header contents never move. Discord can carry several
personal accounts at once through `[[sources.discord.accounts]]` or the
source sheet's account manager; each is namespaced as its own set of streams.

The widget lives in the Lucid shell source tree:

```bash
~/src/lucid-shell/lucidwidgets/SocialWidget.qml
~/src/lucid-shell/lucidwidgets/social/*.qml
```

Sync it to a running Lucid install with:

```bash
cd ~/src/lucid-shell
./install.sh            # full install
# or, for a manual live test:
cp lucidwidgets/SocialWidget.qml ~/.config/quickshell/lucidwidgets/
cp -r lucidwidgets/social ~/.config/quickshell/lucidwidgets/
cp Widgets.qml ~/.config/quickshell/Widgets.qml
```

## Command line

```bash
lucid-social streams [--json] [--refresh]
lucid-social emojis  [--json] [--refresh]   # every server emoji the accounts can see
lucid-social gifs    [--json] [--refresh]   # every favourite GIF the accounts saved
lucid-social feed    [--json] [--refresh] [--force] [--limit N]
                     [--stream ID]... [--exclude-source ID]... [--exclude-stream ID]...
lucid-social thread  [--json] --item ID [--refresh]
lucid-social context [--json] --item ID [--before MESSAGE_ID] [--limit N]
lucid-social like    [--json] --item ID --on|--off
lucid-social delete  [--json] --item ID
lucid-social comment [--json] --item ID [--body TEXT] [--reply-to COMMENT_ID] [--image PATH]...
lucid-social send    [--json] --channel ID [--account SLUG] [--body TEXT] [--image PATH]...
lucid-social channels [--json] [--include-stream ID]... [--exclude-stream ID]...
lucid-social presence [--json] [--source SOURCE] [--account SLUG]
lucid-social contacts [--json] [--source SOURCE] [--account SLUG]
lucid-social auth    [--json] --stdin   # {source,key,value}, for the widget
lucid-social schema  [--json]
lucid-social doctor  [--json]
lucid-social config  [--json]        # secrets redacted
lucid-social serve   [--socket PATH] # line-oriented JSON for integrations
```

`feed` is cache-first and returns immediately; `--refresh` refetches streams
older than the TTL, `--force` refetches everything selected. The widget calls
`feed --refresh` on its own cadence and never blocks on a network request in
the render path.

## Server emoji

`lucid-social emojis` walks every guild every configured Discord account is in
(not just the streams selected in a card), collapses duplicate emoji ids across
servers, and writes `~/.cache/lucid-social/emojis.json`. The payload is
`lucid.social/emojis@1`; each entry carries the PNG/GIF URL the launcher paints
and a `copy` URL in the same form FakeNitro uses when Vencord/Equicord sends an
emoji outside its server:

```
https://cdn.discordapp.com/emojis/<id>.webp?size=48&name=<name>&lossless=true
```

Animated emoji switch `.webp` to `.gif`. The cache lives for six hours
(`cache.emoji_ttl_seconds`); `--refresh` forces a walk.

## Favourite GIFs

`lucid-social gifs` reads the GIF-picker favourites from
`/users/@me/settings-proto/2` once per configured Discord account, decodes the
`FrecencyUserSettings` protobuf, and writes
`~/.cache/lucid-social/gifs.json` (`lucid.social/gifs@2`). Each entry carries
the URL Discord sends in chat (`url`) and the media metadata Discord stored
(`src`, `format`, width, height and order). Favourites shared by two accounts
collapse to one entry.

Tenor and Klipy store a video URL for their previews, so the service resolves
the favourite page's Open Graph GIF as `image` and caches it separately in
`gif-previews.json` for 30 days. Resolved previews are then downloaded into
`~/.cache/lucid-social/gifs/` and `gifs.json` points at those local files, so
the launcher never depends on a provider still serving the GIF. An entry whose
preview cannot be resolved is still kept, marked `unavailable`, and can still
be copied. The inventory cache lives for six hours (`cache.gif_ttl_seconds`);
`--refresh` re-walks it and fills in any missing local previews.

## Data format

The normative documents are:

- [schema/feed.schema.json](schema/feed.schema.json)
- [schema/streams.schema.json](schema/streams.schema.json)
- [schema/gifs.schema.json](schema/gifs.schema.json)
- [schema/thread.schema.json](schema/thread.schema.json)
- [schema/comment-request.schema.json](schema/comment-request.schema.json)
- [docs/DATA-FORMAT.md](docs/DATA-FORMAT.md)

Core rules:

1. **One envelope, one version.** `schema: "lucid.social/feed"`,
   `schema_version: 2`.
2. **No source fields leak.** Source-specific identifiers live under `ref`,
   free-form adapter context under `extra`. The widget ignores both.
3. **Media is fitted, never cropped.** The model carries native `width` and
   `height`; the widget uses `PreserveAspectFit`.
4. **Null means "the source does not expose this", not zero.** A missing like
   count is `null`; zero is `0`.
5. **Grouping is data.** A burst of Discord messages (or any source with
   `grouping: true`) becomes one `kind: "thread"` item whose follow-ups are
   comments. The widget only renders the chain.

## Comments and Lucid's commenting system

`lucid-social` is the only component that knows how to post to a source. The
widget calls:

```bash
lucid-social comment --json --item <id> --body "..."
```

If the source has a native write API, the adapter posts directly. If a
`comments.relay_command` is configured, the canonical request is sent to that
process on stdin and a canonical comment is read from stdout. Otherwise the
comment is queued in `~/.local/state/lucid-social/outbox/` and shown as
`pending`; a comment system can consume that directory later. See
[docs/COMMENTING.md](docs/COMMENTING.md).

## Development

```bash
cd ~/src/lucid-social
/usr/bin/python3 -m unittest discover -s tests -v
./scripts/check-widget.sh
```

No third-party Python packages are required. `bin/lucid-social` uses
`/usr/bin/python3` deliberately: a pyenv interpreter on this machine could not
open IPv4 sockets, while the system Python could. Set `LUCID_SOCIAL_BIN` to
point the widget at another checkout.

## Repository map

```
bin/lucid-social           entry point
lucid_social/model.py      canonical builders, normalisation, validation
lucid_social/service.py    cache, selection, merge, thread, like, comment
lucid_social/adapters/     one file per source + base contract
lucid_social/store.py      cache + user state (likes, outbox, events)
schema/                    normative JSON Schemas
docs/                      data format, adapters, sources, comments, widget
config/config.example.toml  every key, with env placeholders
tests/                     model, service and adapter tests
demo-media/                media used by the test-only demo fixture
```

## License

MIT.
