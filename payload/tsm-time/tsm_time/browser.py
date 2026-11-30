from __future__ import annotations

import base64
import json
import os
import re
import socket
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .model import Window
from .procfs import read_cmdline, walk_ancestors, walk_descendants
from .util import url_host

HELIUM_CLASS = re.compile(r"^(helium|crx_[a-z0-9]+|chrome-.+)$", re.I)
GOOGLE_HOST = re.compile(
    r"(^|\.)("
    r"google\.com|youtube\.com|youtu\.be|googleusercontent\.com|"
    r"goo\.gl|withgoogle\.com|gstatic\.com|googleapis\.com"
    r")$",
    re.I,
)
GITHUB_HOST = re.compile(r"(^|\.)github\.com$", re.I)


@dataclass
class Page:
    id: str
    title: str
    url: str
    ws_url: str
    port: int


def is_helium_window(window: Window) -> bool:
    cls = window.class_name or ""
    return bool(HELIUM_CLASS.match(cls))


def is_google_url(url: str) -> bool:
    return bool(GOOGLE_HOST.search(url_host(url)))


def is_github_url(url: str) -> bool:
    return bool(GITHUB_HOST.search(url_host(url)))


# ---------------------------------------------------------------------------
# A very small CDP-over-WebSocket client.  No third-party websocket package is
# installed on this machine, and the protocol subset we need is tiny.
# ---------------------------------------------------------------------------

def _ws_connect(url: str, timeout: float = 5.0) -> tuple[socket.socket, bytes]:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 80
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    sock = socket.create_connection((host, port), timeout=timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(request.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise OSError("DevTools websocket closed during handshake")
        buf += chunk
        if len(buf) > 65536:
            raise OSError("DevTools websocket handshake too large")
    header, rest = buf.split(b"\r\n\r\n", 1)
    if b" 101 " not in header.split(b"\r\n", 1)[0]:
        raise OSError(f"DevTools websocket rejected: {header.splitlines()[0]!r}")
    sock.settimeout(timeout)
    return sock, rest


def _ws_send(sock: socket.socket, payload: str) -> None:
    data = payload.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81])
    length = len(data)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack("!H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack("!Q", length)
    header += mask
    header += bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
    sock.sendall(header)


def _ws_recv(sock: socket.socket, buf: bytes) -> tuple[str, bytes]:
    def need(count: int) -> bytes:
        nonlocal buf
        while len(buf) < count:
            chunk = sock.recv(65536)
            if not chunk:
                raise OSError("DevTools websocket closed")
            buf += chunk
        out, buf = buf[:count], buf[count:]
        return out

    fragments = bytearray()
    fragment_opcode = 0
    while True:
        first, second = need(2)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", need(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", need(8))[0]
        mask = need(4) if masked else None
        data = need(length)
        if mask:
            data = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))

        if opcode == 0x8:
            raise OSError("DevTools websocket closed")
        if opcode == 0x9:  # ping
            # pong, unmasked server frame
            sock.sendall(bytes([0x8A, len(data)]) + data)
            continue
        if opcode == 0xA:  # pong
            continue
        if opcode == 0x0:
            fragments += data
            if len(fragments) > 4_000_000:
                raise OSError("DevTools response too large")
            if first & 0x80:
                return fragments.decode("utf-8", "replace"), buf
            continue
        if opcode in (0x1, 0x2):
            fragments = bytearray(data)
            fragment_opcode = opcode
            if first & 0x80:
                return fragments.decode("utf-8", "replace"), buf
            continue


def cdp_call(
    ws_url: str,
    method: str,
    params: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    sock, buf = _ws_connect(ws_url, timeout=timeout)
    try:
        request_id = int(time.time() * 1000) % 2_000_000_000
        _ws_send(sock, json.dumps({"id": request_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            text, buf = _ws_recv(sock, buf)
            try:
                message = json.loads(text)
            except ValueError:
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise OSError(str(message["error"]))
            return message
        raise TimeoutError(f"DevTools {method} timed out")
    finally:
        try:
            sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Browser inspector
# ---------------------------------------------------------------------------

_ACCOUNT_JS = r"""
(async () => {
  try {
    const r = await fetch('https://accounts.google.com/ListAccounts?gpsia=1&source=ChromiumBrowser&json=standard',
                          {credentials: 'include'});
    const text = await r.text();
    const m = text.match(/postMessage\('([\s\S]*?)',\s*'/);
    if (!m) return [];
    let s = m[1];
    s = s.replace(/\\x([0-9a-fA-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
    s = s.replace(/\\\//g, '/');
    const parsed = JSON.parse(s);
    return (parsed[1] || []).map((account) => account && account[3]).filter(Boolean);
  } catch (error) {
    return {error: String(error)};
  }
})()
"""


_GITHUB_LOGIN_JS = r"""
(() => {
  const meta = document.querySelector('meta[name="user-login"]');
  if (meta && meta.content) return meta.content;
  const marked = document.querySelector('[data-login]');
  if (marked) return marked.getAttribute('data-login') || '';
  return '';
})()
"""


class BrowserInspector:
    def __init__(self, fallback_title: bool = True) -> None:
        self.fallback_title = fallback_title
        self._ports: dict[int, tuple[float, int | None]] = {}
        self._targets: dict[int, tuple[float, list[Page]]] = {}
        self._accounts: dict[int, tuple[float, list[str]]] = {}
        self._github: dict[int, tuple[float, str]] = {}

    # -- ports -------------------------------------------------------------

    def find_port(self, pid: int) -> int | None:
        if not pid:
            return None
        now = time.time()
        cached = self._ports.get(pid)
        if cached and now - cached[0] < 15:
            return cached[1]

        candidates: list[int] = []
        for item in [pid] + walk_descendants(pid, limit=400) + walk_ancestors(pid):
            if item and item not in candidates:
                candidates.append(item)

        port: int | None = None
        for item in candidates:
            match = re.search(r"--remote-debugging-port=(\d+)", read_cmdline(item))
            if match:
                port = int(match.group(1))
                break
        self._ports[pid] = (now, port)
        return port

    # -- targets -----------------------------------------------------------

    def list_targets(self, port: int, max_age: float = 0.8) -> list[Page]:
        now = time.time()
        cached = self._targets.get(port)
        if cached and now - cached[0] < max_age:
            return cached[1]
        pages: list[Page] = []
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1.0) as response:
                data = json.load(response)
            for item in data if isinstance(data, list) else []:
                if not isinstance(item, dict) or item.get("type") != "page":
                    continue
                ws_url = item.get("webSocketDebuggerUrl")
                if not ws_url:
                    continue
                pages.append(
                    Page(
                        id=str(item.get("id", "")),
                        title=str(item.get("title", "")),
                        url=str(item.get("url", "")),
                        ws_url=str(ws_url),
                        port=port,
                    )
                )
        except (OSError, ValueError, urllib.error.URLError):
            pages = []
        self._targets[port] = (now, pages)
        return pages

    def pages_for_window(self, window: Window) -> list[Page]:
        """Return the page(s) that plausibly belong to the focused Helium window."""
        if not is_helium_window(window):
            return []
        port = self.find_port(window.pid)
        if port is None:
            return []
        pages = self.list_targets(port)
        if not pages:
            return []

        wanted = window.title.strip().casefold()
        matches: list[Page] = []
        for page in pages:
            title = page.title.strip().casefold()
            if not wanted or not title:
                continue
            if title == wanted or title in wanted or wanted in title:
                matches.append(page)
        if matches:
            return matches

        # A PWA window sometimes has a static title while the page title is
        # different.  If there is exactly one page target, it is unambiguous.
        # With several targets and no title match we deliberately return
        # nothing: opening a websocket per candidate every tick would be
        # wasteful, and guessing the wrong tab would be worse than not
        # counting.
        if len(pages) == 1:
            return pages
        return []

    def active_page(self, window: Window) -> Page | None:
        pages = self.pages_for_window(window)
        return pages[0] if pages else None

    # -- GitHub account ----------------------------------------------------

    def github_login(self, page: Page, max_age: float = 300.0) -> str:
        """The signed-in GitHub login, or "" when logged out/unknown."""
        now = time.time()
        cached = self._github.get(page.port)
        if cached and now - cached[0] < max_age:
            return cached[1]
        login = ""
        try:
            result = cdp_call(
                page.ws_url,
                "Runtime.evaluate",
                {
                    "expression": _GITHUB_LOGIN_JS,
                    "returnByValue": True,
                },
                timeout=6.0,
            )
            value = result.get("result", {}).get("result", {}).get("value")
            if isinstance(value, str):
                login = value.strip()
        except (OSError, TimeoutError, ValueError):
            login = ""
        self._github[page.port] = (now, login)
        return login

    # -- Google account ----------------------------------------------------

    def google_emails(self, page: Page, max_age: float = 600.0) -> list[str] | None:
        """Return the Google accounts visible to this browser profile.

        None means "could not determine"; an empty list means "not signed in".
        """
        now = time.time()
        cached = self._accounts.get(page.port)
        if cached and now - cached[0] < max_age:
            return cached[1]

        # The active page may be any Google service.  Try it first, then any
        # other Google page in the same browser.
        candidates = [page] + [p for p in self.list_targets(page.port) if is_google_url(p.url) and p.id != page.id]
        for candidate in candidates:
            try:
                result = cdp_call(
                    candidate.ws_url,
                    "Runtime.evaluate",
                    {
                        "expression": _ACCOUNT_JS,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                    timeout=12.0,
                )
            except (OSError, TimeoutError, ValueError):
                continue
            value = result.get("result", {}).get("result", {}).get("value")
            if isinstance(value, list):
                emails = [str(x) for x in value if x]
                self._accounts[page.port] = (now, emails)
                return emails
            if isinstance(value, dict) and value.get("error"):
                continue

        # Title fallback: Gmail, for example, puts the address in the title.
        emails: list[str] = []
        for candidate in self.list_targets(page.port):
            emails.extend(re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", candidate.title))
        if emails:
            unique = sorted(set(emails))
            self._accounts[page.port] = (now, unique)
            return unique
        return None
