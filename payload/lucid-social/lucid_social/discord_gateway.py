"""Discord Gateway websocket client.

The feed service is short-lived, so a small detached daemon owns one websocket
per personal account and writes MESSAGE_CREATE/UPDATE/DELETE events into the
shared live cache. The adapter reads that cache instead of polling REST for
every refresh; REST is only used for the first history seed and for channel
discovery.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import live
from .config import Config, Paths, load
from .adapters.discord import DiscordAdapter

GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
# guilds, guild messages, guild typing, DMs, DM typing, content. The typing
# intents are not privileged; they only carry TYPING_START.
INTENTS = (1 << 0) | (1 << 9) | (1 << 11) | (1 << 12) | (1 << 14) | (1 << 15)
PRESENCE_INTENT = 1 << 8
# Some tokens reject the privileged presence intent. The daemon retries
# without it, so messages still work and the status dot is simply absent.
PRESENCE_INTENT_ENABLED = True


class WebSocketError(RuntimeError):
    pass


class WebSocket:
    def __init__(self, url: str):
        self.url = url
        self.sock: ssl.SSLSocket | None = None
        self.buffer = b""
        self.fragments: list[str] = []
        self.close_code = 0

    def connect(self, timeout: float = 20.0) -> None:
        from urllib.parse import urlsplit

        parts = urlsplit(self.url)
        host = parts.hostname or "gateway.discord.gg"
        port = parts.port or 443
        raw = socket.create_connection((host, port), timeout=timeout)
        context = ssl.create_default_context()
        self.sock = context.wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "User-Agent: lucid-social/0.1\r\n"
            "\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WebSocketError("gateway closed during handshake")
            head += chunk
        header, self.buffer = head.split(b"\r\n\r\n", 1)
        first = header.split(b"\r\n", 1)[0]
        if b" 101 " not in first:
            raise WebSocketError(first.decode("latin1", "replace"))

    def _read_exact(self, count: int) -> bytes:
        while len(self.buffer) < count:
            assert self.sock is not None
            chunk = self.sock.recv(max(4096, count - len(self.buffer)))
            if not chunk:
                raise WebSocketError("gateway closed")
            self.buffer += chunk
        out, self.buffer = self.buffer[:count], self.buffer[count:]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self.sock is not None
        header = bytearray([0x80 | opcode])
        length = len(payload)
        mask = os.urandom(4)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send(self, value: dict[str, Any]) -> None:
        self._send_frame(1, json.dumps(value, separators=(",", ":")).encode())

    def recv(self) -> dict[str, Any]:
        while True:
            first, second = self._read_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 8:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 0
                self.close_code = code
                raise WebSocketError(f"gateway closed: {code}")
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode in (1, 2, 0):
                text = payload.decode("utf-8", "replace")
                if opcode == 0:
                    self.fragments.append(text)
                    if not fin:
                        continue
                    text = "".join(self.fragments)
                    self.fragments = []
                elif not fin:
                    self.fragments = [text]
                    continue
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    continue
            # ignore other control frames

    def close(self) -> None:
        try:
            if self.sock:
                self._send_frame(8, b"")
                self.sock.close()
        except Exception:
            pass


def _record_presences(config: Config, slug: str, values: list[Any]) -> None:
    for value in values:
        if not isinstance(value, dict):
            continue
        user = value.get("user") or {}
        # DEDUPE_USER_OBJECTS (capability 1 << 4) replaces the nested user
        # object with a bare user_id in READY/READY_SUPPLEMENTAL presences.
        user_id = str(user.get("id") or value.get("user_id") or "")
        live.set_presence(config.paths, slug, user_id, str(value.get("status") or ""))


def _record_presence_snapshot(config: Config, slug: str, data: dict[str, Any]) -> None:
    """Record every presence shape a user-account READY carries.

    User accounts receive friends and open-DM users in the top-level
    ``presences``/``merged_presences`` arrays; the old code only read the
    per-guild arrays and therefore missed most of the person list.
    """
    presences = data.get("presences")
    if isinstance(presences, list):
        _record_presences(config, slug, presences)
    merged = data.get("merged_presences")
    if isinstance(merged, dict):
        friends = merged.get("friends")
        if isinstance(friends, list):
            _record_presences(config, slug, friends)
        for group in merged.get("guilds") or []:
            if isinstance(group, list):
                _record_presences(config, slug, group)
    for guild in data.get("guilds") or []:
        if isinstance(guild, dict):
            _record_presences(config, slug, guild.get("presences") or [])


def _typing_name(config: Config, slug: str, channel_id: str, user_id: str) -> str:
    """Best display name for a typing user.

    Guild typing events carry the member; DM events do not, so fall back to
    the author name on a message this channel already has.
    """
    for message in reversed(live.channel_messages(config.paths, slug, channel_id) or []):
        author = (message or {}).get("author") or {}
        if str(author.get("id") or "") == str(user_id or ""):
            return str(author.get("global_name") or author.get("username") or "")
    return ""


def _listen_once(config: Config, adapter: DiscordAdapter, account: dict[str, Any]) -> None:
    slug = str(account.get("_slug") or "default")
    token = str(account.get("_token") or "")
    if not token:
        return
    ws = WebSocket(GATEWAY)
    ws.connect()
    hello = ws.recv()
    interval = float((hello.get("d") or {}).get("heartbeat_interval") or 41250) / 1000.0
    seq: int | None = None
    self_id = ""
    ws.send(
        {
            "op": 2,
            "d": {
                "token": token,
                "capabilities": 16381,
                "properties": {"os": "linux", "browser": "lucid", "device": "lucid"},
                "intents": INTENTS | (PRESENCE_INTENT if PRESENCE_INTENT_ENABLED else 0),
            },
        }
    )
    next_heartbeat = time.time() + interval
    while True:
        if time.time() >= next_heartbeat:
            ws.send({"op": 1, "d": seq})
            live.write_marker(config.paths, slug, self_id=self_id)
            next_heartbeat = time.time() + interval
        timeout = max(0.25, next_heartbeat - time.time())
        assert ws.sock is not None
        ws.sock.settimeout(timeout)
        try:
            packet = ws.recv()
        except socket.timeout:
            ws.send({"op": 1, "d": seq})
            live.write_marker(config.paths, slug, self_id=self_id)
            next_heartbeat = time.time() + interval
            continue
        op = packet.get("op")
        if packet.get("s") is not None:
            seq = packet["s"]
        if op == 10:
            interval = float((packet.get("d") or {}).get("heartbeat_interval") or 41250) / 1000.0
            next_heartbeat = time.time() + interval
        elif op == 1:
            ws.send({"op": 1, "d": seq})
        elif op == 7:
            raise WebSocketError("gateway requested reconnect")
        elif op == 9:
            raise WebSocketError("gateway invalid session")
        elif op == 0:
            kind = packet.get("t")
            data = packet.get("d") or {}
            if kind == "READY":
                self_id = str((data.get("user") or {}).get("id") or "")
                # Coverage starts now; messages before this are a gap the
                # adapter fills through REST for active channels only.
                live.write_marker(config.paths, slug, self_id=self_id, started_at=time.time())
                dms = {}
                for channel in data.get("private_channels") or []:
                    if not isinstance(channel, dict):
                        continue
                    cid = str(channel.get("id") or "")
                    recipients = channel.get("recipients") or []
                    if cid and len(recipients) == 1 and isinstance(recipients[0], dict):
                        uid = str(recipients[0].get("id") or "")
                        if uid:
                            dms[cid] = uid
                # User-account READY often omits private_channels. Ask the
                # REST API once so presence updates can be tied to a DM.
                if not dms:
                    try:
                        for channel in adapter._get("/users/@me/channels", config, account=account) or []:
                            if not isinstance(channel, dict):
                                continue
                            cid = str(channel.get("id") or "")
                            recipients = channel.get("recipients") or []
                            if cid and len(recipients) == 1 and isinstance(recipients[0], dict):
                                uid = str(recipients[0].get("id") or "")
                                if uid:
                                    dms[cid] = uid
                    except Exception:
                        pass
                live.set_dm_recipients(config.paths, slug, dms)
                live.reset_presence(config.paths, slug)
                _record_presence_snapshot(config, slug, data)
            elif kind == "READY_SUPPLEMENTAL":
                _record_presence_snapshot(config, slug, data)
            elif kind == "GUILD_CREATE":
                live.merge_members(
                    config.paths, slug, str(data.get("id") or ""),
                    [member.get("user") for member in data.get("members") or []
                     if isinstance(member, dict)],
                )
                _record_presences(config, slug, data.get("presences") or [])
            elif kind == "PRESENCE_UPDATE":
                user = data.get("user") or {}
                user_id = str(user.get("id") or data.get("user_id") or "")
                live.set_presence(config.paths, slug, user_id, str(data.get("status") or ""))
            elif kind == "MESSAGE_CREATE" and data.get("channel_id") and data.get("id"):
                live.upsert(config.paths, slug, str(data["channel_id"]), [data])
                live.write_marker(config.paths, slug, self_id=self_id)
                live.signal(config.paths, slug, str(data["channel_id"]), str(data["id"]))
            elif kind == "MESSAGE_UPDATE" and data.get("channel_id") and data.get("id"):
                live.upsert(config.paths, slug, str(data["channel_id"]), [data])
                live.signal(config.paths, slug, str(data["channel_id"]), str(data["id"]))
            elif kind == "MESSAGE_DELETE" and data.get("channel_id") and data.get("id"):
                live.delete(config.paths, slug, str(data["channel_id"]), str(data["id"]))
                live.signal(config.paths, slug, str(data["channel_id"]), str(data["id"]))
            elif kind == "TYPING_START" and data.get("channel_id") and data.get("user_id"):
                channel_id = str(data["channel_id"])
                user_id = str(data["user_id"])
                member = data.get("member") or {}
                user = member.get("user") or {}
                name = str(user.get("global_name") or user.get("username") or "")
                if not name:
                    name = _typing_name(config, slug, channel_id, user_id)
                live.set_typing(config.paths, slug, channel_id, user_id, name)


def run_account(slug: str) -> int:
    paths = Paths()
    config = load(paths)
    adapter = DiscordAdapter()
    account = adapter._account(config, slug)
    if account is None:
        print(f"lucid-social gateway: no Discord account {slug!r}", file=sys.stderr)
        return 1
    live.write_marker(paths, slug, started_at=0.0)
    live.ensure_typing(paths)
    while True:
        try:
            _listen_once(config, adapter, account)
        except KeyboardInterrupt:
            return 0
        except Exception:
            live.write_marker(paths, slug, started_at=0.0)
            time.sleep(3)
            continue


def ensure(config: Config, slug: str) -> None:
    """Start one detached gateway per account when it is not already alive."""
    if live.is_live(config.paths, slug):
        return
    env = dict(os.environ)
    repo = str(config.paths.repo)
    env["PYTHONPATH"] = repo + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    subprocess.Popen(
        [sys.executable, "-m", "lucid_social.discord_gateway", "--account", slug],
        cwd=repo,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )


def ensure_all(config: Config) -> None:
    if not config.source_enabled("discord"):
        return
    adapter = DiscordAdapter()
    for account in adapter._accounts(config):
        ensure(config, str(account.get("_slug") or "default"))


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="lucid-social-gateway")
    parser.add_argument("--account", default="")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if not args.all and args.account == "":
        parser.error("--account or --all is required")
    if args.all:
        config = load(Paths())
        for account in DiscordAdapter()._accounts(config):
            subprocess.Popen(
                [sys.executable, "-m", "lucid_social.discord_gateway", "--account", str(account.get("_slug") or "default")],
                cwd=str(config.paths.repo),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        return 0
    return run_account(args.account)


if __name__ == "__main__":
    raise SystemExit(main())
