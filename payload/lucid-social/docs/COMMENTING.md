# Commenting integration

The Social widget never posts directly. It calls one service command:

```bash
lucid-social comment --json --item <feed-item-id> [--body "text"] \
  [--reply-to <comment-id>] [--image <path>]...
```

`lucid-social` chooses the delivery route in this order:

1. **Comment relay** — `comments.relay_command` in the config.
2. **Source-native write** — an adapter with `capabilities.comment: true`.
3. **Local outbox** — `comments.allow_local_outbox`, shown as `pending`.

The response is always:

```json
{
  "schema": "lucid.social/comment",
  "schema_version": 1,
  "ok": true,
  "comment": { "...": "canonical Comment" },
  "pending": false,
  "delivered": true,
  "error": ""
}
```

`pending: true` means the comment exists locally but not on the source. The
widget renders a small "queued" badge and merges it into the thread.

## Relay contract (the Lucid commenting system)

Set:

```toml
[comments]
relay_command = ["/home/me/src/lucid-comments/bin/post", "--json"]
allow_local_outbox = true
```

For every comment the service runs that argv (no shell), writes a
`lucid.social/comment-request` JSON document to **stdin**, and reads one JSON
document from **stdout**.

Request:

```json
{
  "schema": "lucid.social/comment-request",
  "schema_version": 1,
  "action": "comment",
  "item": { "...": "the full canonical FeedItem" },
  "body": "the comment text",
  "reply_to": "optional canonical comment id",
  "created_at": "2026-11-04T10:00:00Z"
}
```

Response: either a canonical Comment object, or `{ "comment": Comment }`.
The service validates/normalises it and returns it to the widget. A non-zero
exit or invalid JSON is reported as `ok: false` with the relay's stderr (no
tokens are added).

The request intentionally contains the whole item, including `ref` and `extra`,
because a comment system may need the source's native ids. If your relay talks
to a source directly, it can ignore the rest.

### Outbox

When there is no relay and the source cannot write, the comment is written to:

```
~/.local/state/lucid-social/outbox/<timestamp>-<hash>.json
```

with the same request shape plus a `comment` key. `pending` appears in the
thread; `thread` merges every outbox comment for that item.

A consumer (the Lucid commenting system, a batch poster, a human) can watch that
directory, deliver the comment, and then remove the file. Delivery is
idempotent by `comment.id`; `thread` dedupes.

### Event log

Every like/comment attempt is appended to:

```
~/.local/state/lucid-social/logs/events.jsonl
```

```json
{"at": 1793786400, "kind": "comment", "item_id": "demo/aurora", "comment_id": "demo/aurora#local-…", "pending": true, "source": "demo"}
```

This is an audit/observation stream, not a work queue. The outbox is the work
queue.

## Native adapters

| Source | Read comments | Post comment | Like |
|---|---|---|---|
| Bluesky | yes | app password | app password |
| Discord | yes (conversation-grouped) | personal user token | — |

On Discord, `comment` without `--reply-to` is sent as a plain channel message.
With `--reply-to` it is a native reply to that message; `replied_user` is false
so it does not ping. Each `--image` is uploaded with the message. An empty body
is allowed when at least one image is attached.
| X | yes (search) | user token | user token |
| YouTube | API key | no (relay/outbox) | no |
| Hacker News | yes | with HN login (website session) | with HN login |
| Nexus Mods | no | no (relay/outbox) | no |
| Demo | yes | local | local |

`capabilities.comment` is what the widget uses to choose the placeholder
("Add a comment…" vs "Queue a local comment…"). The composer is present either
way, so a relay can be added without a widget change.

## Socket option

For a long-lived comment system that prefers a connection to spawning a process:

```bash
lucid-social serve --socket /run/user/1000/lucid-social.sock
```

Each line is a JSON request; each response is one JSON line.

```json
{"command": "comment", "args": {"item": "demo/aurora", "body": "hello", "reply_to": ""}}
{"command": "thread", "args": {"item": "demo/aurora"}}
{"command": "ping"}
```

This is the same service layer as the CLI, so the relay and outbox rules still
apply. The widget itself uses the CLI (short-lived process per action) because
it needs no daemon supervision.

## Thread overlays

Native or relay-delivered comments are written to:

```
~/.local/state/lucid-social/thread-overlays.json
```

`thread` merges the source cache, the overlays and the outbox, deduping by
comment id. Grouped comments also expose `ref.message_ids`, so an overlay whose
message has been folded into a group is skipped instead of appearing a second
time next to the merged block. This is how a just-posted comment stays visible
before the next source refresh without duplicating it afterwards.

## Security

- Relay command is an argv array; the body is passed as JSON on stdin, never
  interpolated into a shell.
- `lucid-social config` redacts any key containing token/password/secret/api_key.
- Error messages are truncated and token markers are redacted before they reach
  the widget.
- The relay receives source `ref` ids; do not log the request if your source
  refs contain credentials (none of the shipped adapters do).
