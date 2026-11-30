"""Command line interface.

The widget runs one short command per interaction:

    lucid-social feed --json --refresh ...
    lucid-social thread --json --item ...
    lucid-social comment --json --item ... --body ...
    lucid-social like --json --item ... --on

A daemon is optional; see `serve` for the line-oriented socket protocol used by
external comment systems that prefer a connection to a process per action.
"""

from __future__ import annotations

import argparse
import json
import os
import socketserver
import sys
from typing import Any

from . import adapters, credentials, model
from .config import Paths, load
from .service import SocialService

VERSION = "0.1.0"


def _print(value: Any, as_json: bool, human: str = "") -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))
    elif human:
        print(human)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _item_line(item: dict[str, Any]) -> str:
    author = (item.get("author") or {}).get("display_name") or (item.get("author") or {}).get("handle") or "?"
    title = item.get("title") or ""
    body = (item.get("body") or "").replace("\n", " ")[:90]
    likes = (item.get("stats") or {}).get("likes")
    comments = (item.get("stats") or {}).get("comments")
    extra = []
    if likes is not None:
        extra.append(f"{likes} likes")
    if comments is not None:
        extra.append(f"{comments} comments")
    return f"[{item.get('source')}] {author}: {title or body}" + (f"  ({', '.join(extra)})" if extra else "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lucid-social", description="Normalised social feeds for Lucid")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    parser.add_argument("--config", help="path to config.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    streams = sub.add_parser("streams", help="list sources and their streams")
    streams.add_argument("--refresh", action="store_true")
    streams.add_argument("--json", action="store_true")

    sources = sub.add_parser("sources", help="alias for streams")
    sources.add_argument("--refresh", action="store_true")
    sources.add_argument("--json", action="store_true")

    emojis = sub.add_parser("emojis", help="every custom emoji visible to the configured accounts")
    emojis.add_argument("--refresh", action="store_true")
    emojis.add_argument("--json", action="store_true")

    gifs = sub.add_parser("gifs", help="every favourite GIF stored by the configured accounts")
    gifs.add_argument("--refresh", action="store_true")
    gifs.add_argument("--json", action="store_true")

    feed = sub.add_parser("feed", help="the merged feed")
    feed.add_argument("--json", action="store_true")
    feed.add_argument("--refresh", action="store_true", help="refetch streams older than the cache TTL")
    feed.add_argument("--force", action="store_true", help="refetch every selected stream")
    feed.add_argument("--limit", type=int, default=None)
    feed.add_argument("--widget", default="", help="opaque widget id, echoed in the envelope")
    feed.add_argument("--before", default="", help="return posts older than this ISO timestamp")
    feed.add_argument("--before-id", default="", help="tie-break id for --before")
    feed.add_argument("--stream", action="append", default=[], help="only these stream ids")
    feed.add_argument("--include-stream", action="append", default=[], help="opt into a default-off stream")
    feed.add_argument("--exclude-source", action="append", default=[])
    feed.add_argument("--exclude-stream", action="append", default=[])

    search = sub.add_parser("search", help="search channels and the seven-day post index")
    search.add_argument("--json", action="store_true")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=200)
    search.add_argument("--before", default="", help="return posts older than this ISO timestamp")
    search.add_argument("--before-id", default="", help="tie-break id for --before")
    search.add_argument("--mode", default="", help="channel or posts; set on cursor pages")
    search.add_argument("--profile-filter", default="", help="profile tab: replies, media or comments")
    search.add_argument("--include-stream", action="append", default=[])
    search.add_argument("--exclude-source", action="append", default=[])
    search.add_argument("--exclude-stream", action="append", default=[])

    thread = sub.add_parser("thread", help="one post and its comments")
    thread.add_argument("--item", required=True)
    thread.add_argument("--limit", type=int, default=None)
    thread.add_argument("--refresh", action="store_true")
    thread.add_argument("--json", action="store_true")

    profile = sub.add_parser("profile", help="profile header and tab queries")
    profile.add_argument("--source", required=True)
    profile.add_argument("--handle", default="")
    profile.add_argument("--user-id", default="")
    profile.add_argument("--account", default="")
    profile.add_argument("--guild", default="")
    profile.add_argument("--channel", default="")
    profile.add_argument("--display-name", default="")
    profile.add_argument("--refresh", action="store_true")
    profile.add_argument("--json", action="store_true")

    follow = sub.add_parser("follow", help="follow or unfollow a profile")
    follow.add_argument("--source", required=True)
    follow.add_argument("--handle", default="")
    follow.add_argument("--on", action="store_true")
    follow.add_argument("--off", action="store_true")
    follow.add_argument("--json", action="store_true")

    context = sub.add_parser("context", help="messages before a thread root")
    context.add_argument("--item", required=True)
    context.add_argument("--before", default="")
    context.add_argument("--limit", type=int, default=40)
    context.add_argument("--json", action="store_true")

    delete = sub.add_parser("delete", help="delete a Discord message")
    delete.add_argument("--item", required=True)
    delete.add_argument("--account", default="")
    delete.add_argument("--json", action="store_true")

    like = sub.add_parser("like", help="like or unlike a post")
    like.add_argument("--item", required=True)
    group = like.add_mutually_exclusive_group(required=True)
    group.add_argument("--on", action="store_true")
    group.add_argument("--off", action="store_true")
    like.add_argument("--json", action="store_true")

    react = sub.add_parser("react", help="add or remove an emoji reaction")
    react.add_argument("--item", required=True)
    react.add_argument("--emoji", required=True)
    react.add_argument("--account", default="")
    react_group = react.add_mutually_exclusive_group(required=True)
    react_group.add_argument("--on", action="store_true")
    react_group.add_argument("--off", action="store_true")
    react.add_argument("--json", action="store_true")

    comment = sub.add_parser("comment", help="post a comment through the relay or the source")
    comment.add_argument("--item", required=True)
    comment.add_argument("--body", default="")
    comment.add_argument("--reply-to", default="")
    comment.add_argument("--channel", default="")
    comment.add_argument("--account", default="")
    comment.add_argument("--guild", default="")
    comment.add_argument("--image", action="append", default=[], help="attachment path (repeatable)")
    comment.add_argument("--json", action="store_true")

    send = sub.add_parser("send", help="send a message to a Discord channel")
    send.add_argument("--channel", required=True)
    send.add_argument("--account", default="")
    send.add_argument("--guild", default="")
    send.add_argument("--body", default="")
    send.add_argument("--image", action="append", default=[], help="attachment path (repeatable)")
    send.add_argument("--json", action="store_true")

    channels = sub.add_parser("channels", help="list writable channels for the selected streams")
    channels.add_argument("--include-stream", action="append", default=[])
    channels.add_argument("--exclude-stream", action="append", default=[])
    channels.add_argument("--json", action="store_true")

    presence = sub.add_parser("presence", help="current gateway presence for a source")
    presence.add_argument("--source", default="")
    presence.add_argument("--account", default="")
    presence.add_argument("--json", action="store_true")

    contacts = sub.add_parser("contacts", help="friends and DM recipients for a source")
    contacts.add_argument("--source", default="")
    contacts.add_argument("--account", default="")
    contacts.add_argument("--guild", action="append", default=[])
    contacts.add_argument("--json", action="store_true")

    dm = sub.add_parser("dm", help="find or create a direct-message channel")
    dm.add_argument("--account", default="")
    dm.add_argument("--user", required=True)
    dm.add_argument("--json", action="store_true")

    schema = sub.add_parser("schema", help="print the canonical JSON schemas")
    schema.add_argument("--json", action="store_true")

    doctor = sub.add_parser("doctor", help="check configuration and source health")
    doctor.add_argument("--json", action="store_true")

    config = sub.add_parser("config", help="print the effective config with secrets removed")
    config.add_argument("--json", action="store_true")

    gateway = sub.add_parser("gateway", help="run/ensure the Discord gateway websocket daemon")
    gateway.add_argument("--account", default="")
    gateway.add_argument("--all", action="store_true")
    gateway.add_argument("--ensure", action="store_true")
    gateway.add_argument("--json", action="store_true")

    open_item = sub.add_parser("open", help="open an item in its local source client")
    open_item.add_argument("--item", required=True)
    open_item.add_argument("--json", action="store_true")

    resolve = sub.add_parser("resolve", help="resolve a watch page to a playable media URL")
    resolve.add_argument("--url", required=True)
    resolve.add_argument("--refresh", action="store_true", help="ignore the cached playable URL")
    resolve.add_argument("--image", action="store_true", help="convert an image this Qt build cannot decode")
    resolve.add_argument("--json", action="store_true")

    auth = sub.add_parser("auth", help="save a source credential entered in the widget")
    auth.add_argument("--source", default="")
    auth.add_argument("--key", default="")
    auth.add_argument("--value", default=None)
    auth.add_argument("--clear", action="store_true")
    auth.add_argument("--account", default="")
    auth.add_argument("--account-name", default="")
    auth.add_argument("--remove-account", default="")
    auth.add_argument("--stdin", action="store_true", help="read {source,key,value} JSON from stdin")
    auth.add_argument("--oauth", action="store_true", help="open the browser sign-in flow")
    auth.add_argument("--json", action="store_true")

    serve = sub.add_parser("serve", help="line-oriented JSON socket for external integrations")
    serve.add_argument("--socket", default="")
    serve.add_argument("--json", action="store_true")

    return parser


def _service(args: argparse.Namespace) -> SocialService:
    paths = Paths()
    if args.config:
        paths.config = Path(os.path.expanduser(args.config))
    return SocialService(load(paths))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    service = _service(args)

    if args.command in ("streams", "sources"):
        value = service.streams(refresh=args.refresh)
        if args.json:
            _print(value, True)
        else:
            lines = []
            for source in value.get("sources") or []:
                state = "ready" if source.get("configured") else "setup"
                lines.append(f"{source.get('title')} [{source.get('id')}] — {state}" + (f" — {source.get('message')}" if source.get("message") else ""))
                for stream in source.get("streams") or []:
                    mark = "on " if stream.get("configured") else "off"
                    lines.append(f"  {mark} {stream.get('id')}  {stream.get('title')}" + (f"  · {stream.get('subtitle')}" if stream.get("subtitle") else ""))
            _print(value, False, "\n".join(lines))
        return 0

    if args.command == "emojis":
        value = service.emojis(refresh=args.refresh)
        if args.json:
            _print(value, True)
        else:
            stats = value.get("stats") or {}
            lines = [
                f"{stats.get('emojis', 0)} custom emoji from {stats.get('guilds', 0)} servers "
                f"across {stats.get('accounts', 0)} accounts"
            ]
            for error in value.get("errors") or []:
                lines.append(f"  ! {error.get('guild') or error.get('source')}: {error.get('message')}")
            _print(value, False, "\n".join(lines))
        return 0

    if args.command == "gifs":
        value = service.gifs(refresh=args.refresh)
        if args.json:
            _print(value, True)
        else:
            stats = value.get("stats") or {}
            lines = [f"{stats.get('gifs', 0)} favourite GIFs across {stats.get('accounts', 0)} accounts"]
            for error in value.get("errors") or []:
                lines.append(f"  ! {error.get('account') or error.get('source')}: {error.get('message')}")
            _print(value, False, "\n".join(lines))
        return 0

    if args.command == "feed":
        value = service.feed(
            refresh=args.refresh,
            force=args.force,
            only_streams=args.stream,
            include_streams=args.include_stream,
            exclude_sources=args.exclude_source,
            exclude_streams=args.exclude_stream,
            widget_id=args.widget,
            limit=args.limit,
            before=args.before,
            before_id=args.before_id,
        )
        _print(value, args.json, "\n".join(_item_line(i) for i in value.get("items") or []))
        return 0

    if args.command == "search":
        value = service.search(
            args.query,
            limit=args.limit,
            before=args.before,
            before_id=args.before_id,
            mode=args.mode,
            include_streams=args.include_stream,
            exclude_sources=args.exclude_source,
            exclude_streams=args.exclude_stream,
            profile_filter=getattr(args, "profile_filter", ""),
        )
        _print(value, args.json, "\n".join(_item_line(i) for i in value.get("items") or []))
        return 0

    if args.command == "profile":
        value = service.profile(
            args.source,
            args.handle,
            user_id=args.user_id,
            account=args.account,
            guild_id=args.guild,
            channel_id=args.channel,
            display_name=args.display_name,
            refresh=args.refresh,
        )
        _print(value, args.json)
        return 0

    if args.command == "follow":
        value = service.follow(args.source, args.handle, bool(args.on) and not bool(args.off))
        _print(value, args.json)
        return 0 if value.get("ok") else 1

    if args.command == "thread":
        value = service.thread(args.item, refresh=args.refresh, limit=args.limit)
        if args.json:
            _print(value, True)
        else:
            lines = [_item_line(value.get("item") or {})]
            for comment in value.get("comments") or []:
                author = (comment.get("author") or {}).get("display_name") or "?"
                lines.append("  " * (int(comment.get("depth") or 0) + 1) + f"{author}: {(comment.get('body') or '').replace(chr(10), ' ')[:100]}")
            _print(value, False, "\n".join(lines))
        return 0

    if args.command == "context":
        value = service.context(args.item, args.before, args.limit)
        if args.json:
            _print(value, True)
        else:
            for comment in value.get("comments") or []:
                author = (comment.get("author") or {}).get("display_name") or "?"
                print(f"{author}: {(comment.get('body') or '').replace(chr(10), ' ')[:100]}")
        return 0

    if args.command == "delete":
        value = service.delete(args.item, getattr(args, "account", ""))
        if args.json:
            _print(value, True)
        else:
            print("deleted " + args.item if value.get("ok") else (value.get("error") or "failed"))
        return 0 if value.get("ok") else 1

    if args.command == "like":
        value = service.like(args.item, bool(args.on))
        _print(value, args.json, ("liked " if value.get("liked") else "unliked ") + args.item if value.get("ok") else value.get("error", "failed"))
        return 0 if value.get("ok") else 1

    if args.command == "react":
        value = service.react(args.item, args.emoji, bool(args.on), getattr(args, "account", ""))
        _print(value, args.json, ("reacted to " if value.get("on") else "removed reaction from ") + args.item if value.get("ok") else value.get("error", "failed"))
        return 0 if value.get("ok") else 1

    if args.command == "comment":
        value = service.comment(args.item, args.body, args.reply_to,
            images=args.image, channel=args.channel, account=args.account,
            guild_id=args.guild)
        if args.json:
            _print(value, True)
        else:
            if value.get("ok"):
                print(("queued " if value.get("pending") else "posted ") + str((value.get("comment") or {}).get("id")))
            else:
                print(value.get("error") or "failed")
        return 0 if value.get("ok") else 1

    if args.command == "send":
        value = service.send_message(args.channel, args.account, args.body, images=args.image, guild_id=args.guild)
        if args.json:
            _print(value, True)
        else:
            if value.get("ok"):
                print("sent " + str((value.get("comment") or {}).get("id")))
            else:
                print(value.get("error") or "failed")
        return 0 if value.get("ok") else 1

    if args.command == "channels":
        value = service.channels(args.include_stream, args.exclude_stream)
        if args.json:
            _print(value, True)
        else:
            for channel in value.get("channels") or []:
                print(f"{channel.get('title')}  ({channel.get('subtitle')})")
        return 0

    if args.command == "presence":
        value = service.presence(args.source, args.account)
        if args.json:
            _print(value, True)
        else:
            for user_id, status in (value.get("users") or {}).items():
                print(f"{user_id}  {status}")
        return 0

    if args.command == "dm":
        value = service.dm(args.account, args.user)
        _print(value, args.json, str(value.get("channel_id") or value.get("error") or ""))
        return 0 if value.get("ok") else 1

    if args.command == "contacts":
        value = service.contacts(args.source, args.account, args.guild)
        if args.json:
            _print(value, True)
        else:
            for person in value.get("people") or []:
                print(f"{person.get('id')}  {person.get('display_name') or person.get('handle')}")
        return 0

    if args.command == "gateway":
        from .discord_gateway import ensure_all, run_account

        if args.ensure:
            ensure_all(service.config)
            _print({"schema": "lucid.social/gateway", "schema_version": model.SCHEMA_VERSION, "ok": True}, args.json, "gateway ensured")
            return 0
        if args.all:
            ensure_all(service.config)
            _print({"schema": "lucid.social/gateway", "schema_version": model.SCHEMA_VERSION, "ok": True}, args.json, "gateway started")
            return 0
        if args.account == "":
            _print({"schema": "lucid.social/gateway", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "--account is required"}, True)
            return 1
        return run_account(args.account)

    if args.command == "open":
        value = service.open_item(args.item)
        _print(value, args.json, value.get("url", value.get("error", "")))
        return 0 if value.get("ok") else 1

    if args.command == "resolve":
        value = service.resolve_image(args.url) if args.image else service.resolve_media(args.url, refresh=args.refresh)
        _print(value, args.json, value.get("url", value.get("error", "")))
        return 0 if value.get("ok") else 1

    if args.command == "auth":
        request: dict[str, Any] = {
            "source": args.source,
            "key": args.key,
            "value": args.value,
        }
        if args.stdin:
            try:
                request.update(json.loads(sys.stdin.read() or "{}"))
            except json.JSONDecodeError as exc:
                _print({"schema": "lucid.social/auth", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": f"invalid stdin JSON: {exc}"}, True)
                return 1
        source_id = str(request.get("source") or "").strip()
        if args.oauth:
            result = service.oauth_login(source_id)
            _print(result, True)
            return 0 if result.get("ok") else 1
        key = str(request.get("key") or "").strip()
        value = "" if args.clear else str(request.get("value") or "")
        account = str(request.get("account") or args.account or "").strip()
        account_name = str(request.get("name") or request.get("account_name") or args.account_name or "").strip()
        remove_account = str(request.get("remove_account") or args.remove_account or "").strip()
        adapter = adapters.get(source_id)
        if adapter is None:
            _print({"schema": "lucid.social/auth", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "unknown source"}, True)
            return 1
        allowed = {field.get("key") for field in adapter.auth_fields}
        if key not in allowed and not remove_account:
            _print({"schema": "lucid.social/auth", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": f"{source_id} does not accept {key!r}"}, True)
            return 1
        account_id = ""
        if remove_account:
            if not adapter.supports_accounts:
                _print({"schema": "lucid.social/auth", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "this source does not support accounts"}, True)
                return 1
            credentials.remove_account(service.paths, source_id, remove_account)
            account_id = remove_account
        elif account or account_name:
            if not adapter.supports_accounts:
                _print({"schema": "lucid.social/auth", "schema_version": model.SCHEMA_VERSION, "ok": False, "error": "this source does not support accounts"}, True)
                return 1
            if not account_name:
                account_name = account
            account_id = account or _slug(account_name)
            if value == "":
                credentials.remove_account(service.paths, source_id, account_id)
            else:
                credentials.save_account(service.paths, source_id, account_id, {"name": account_name, key: value})
        else:
            path = credentials.save(service.paths, source_id, key, value)
        fresh = load(service.paths)
        configured, message = adapter.configured(fresh)
        result = {
            "schema": "lucid.social/auth",
            "schema_version": model.SCHEMA_VERSION,
            "ok": True,
            "source": source_id,
            "key": key,
            "configured": configured,
            "message": message,
            "credentials": str(service.paths.credentials),
            "account": account_id,
            "cleared": value == "",
        }
        _print(result, args.json, ("cleared " if value == "" else "saved ") + source_id + "/" + key)
        return 0

    if args.command == "schema":
        _print(service.schema_dump(), True)
        return 0

    if args.command == "doctor":
        value = service.doctor()
        if args.json:
            _print(value, True)
        else:
            lines = [
                f"config: {value.get('config_path')} ({'found' if value.get('config_found') else 'missing — defaults in use'})",
                f"cache:  {value.get('cache_dir')}",
                f"state:  {value.get('state_dir')}",
            ]
            for source in value.get("sources") or []:
                lines.append(f"{source.get('id'):12} {'ready' if source.get('configured') else 'setup':5}  {source.get('streams')} streams  {source.get('message') or ''}")
            for error in value.get("errors") or []:
                lines.append(f"error: {error.get('source')}: {error.get('message')}")
            _print(value, False, "\n".join(lines))
        return 0

    if args.command == "config":
        _print(service.config_dump(), args.json)
        return 0

    if args.command == "serve":
        return _serve(service, args.socket)

    return 2


# ---------------------------------------------------------------- socket serve

def _serve(service: SocialService, path: str) -> int:
    socket_path = path or str(service.paths.state / "lucid-social.sock")
    os.makedirs(os.path.dirname(socket_path), exist_ok=True)
    try:
        os.unlink(socket_path)
    except FileNotFoundError:
        pass

    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            for raw in self.rfile:
                try:
                    request = json.loads(raw.decode("utf-8"))
                    response = _dispatch(service, request)
                    code = 0
                except Exception as exc:  # pragma: no cover - defensive boundary
                    response = {"schema": "lucid.social/error", "schema_version": model.SCHEMA_VERSION, "error": str(exc)}
                    code = 1
                payload = json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n"
                self.wfile.write(payload)
                self.wfile.flush()
                if code:
                    continue

    class Server(socketserver.UnixStreamServer):
        allow_reuse_address = True

    with Server(socket_path, Handler) as server:
        print(socket_path)
        sys.stdout.flush()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def _dispatch(service: SocialService, request: dict[str, Any]) -> dict[str, Any]:
    command = str(request.get("command") or "")
    args = request.get("args") or {}
    if command in ("streams", "sources"):
        return service.streams(refresh=bool(args.get("refresh")))
    if command == "feed":
        return service.feed(
            refresh=bool(args.get("refresh")),
            force=bool(args.get("force")),
            only_streams=args.get("streams") or (),
            include_streams=args.get("include_streams") or (),
            exclude_sources=args.get("exclude_sources") or (),
            exclude_streams=args.get("exclude_streams") or (),
            widget_id=str(args.get("widget_id") or ""),
            limit=args.get("limit"),
        )
    if command == "emojis":
        return service.emojis(refresh=bool(args.get("refresh")))
    if command == "gifs":
        return service.gifs(refresh=bool(args.get("refresh")))
    if command == "search":
        return service.search(
            str(args.get("query") or ""),
            limit=args.get("limit"),
            before=str(args.get("before") or ""),
            before_id=str(args.get("before_id") or ""),
            mode=str(args.get("mode") or ""),
            include_streams=args.get("include_streams") or (),
            exclude_sources=args.get("exclude_sources") or (),
            exclude_streams=args.get("exclude_streams") or (),
            profile_filter=str(args.get("profile_filter") or ""),
        )
    if command == "thread":
        return service.thread(str(args.get("item") or ""), refresh=bool(args.get("refresh")), limit=args.get("limit"))
    if command == "like":
        return service.like(str(args.get("item") or ""), bool(args.get("on")))
    if command == "react":
        return service.react(str(args.get("item") or ""), str(args.get("emoji") or ""), bool(args.get("on")), str(args.get("account") or ""))
    if command == "comment":
        return service.comment(
            str(args.get("item") or ""),
            str(args.get("body") or ""),
            str(args.get("reply_to") or ""),
            images=args.get("images") or args.get("image") or [],
        )
    if command == "send":
        return service.send_message(
            str(args.get("channel") or ""),
            str(args.get("account") or ""),
            str(args.get("body") or ""),
            images=args.get("images") or args.get("image") or [],
            guild_id=str(args.get("guild_id") or args.get("guild") or ""),
        )
    if command == "channels":
        return service.channels(args.get("include_stream") or [], args.get("exclude_stream") or [])
    if command == "delete":
        return service.delete(str(args.get("item") or ""), str(args.get("account") or ""))
    if command == "context":
        return service.context(
            str(args.get("item") or ""),
            str(args.get("before") or ""),
            int(args.get("limit") or 40),
        )
    if command == "doctor":
        return service.doctor()
    if command == "ping":
        return {"schema": "lucid.social/pong", "schema_version": model.SCHEMA_VERSION, "at": model.iso()}
    raise ValueError(f"unknown command: {command}")


def _slug(value: str) -> str:
    keep = "".join(ch if ch.isalnum() else "-" for ch in str(value).lower())
    return "-".join(part for part in keep.split("-") if part)[:40] or "account"


if __name__ == "__main__":
    raise SystemExit(main())
