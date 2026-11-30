"""Read a logged-in browser through the Chrome DevTools Protocol.

This is deliberately read-only.  It creates a background tab, runs a small DOM
extractor, and closes the tab; it never clicks post/like/reply controls.  The
browser must already be running with ``--remote-debugging-port`` on loopback.

The implementation has no third-party dependencies: a small RFC 6455 client is
enough for CDP's JSON messages.  Browser scraping is sensitive to markup changes
and to the provider's terms; callers should keep it opt-in and rate-limited.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
from typing import Any
from urllib.parse import urlsplit

from . import http


class BrowserError(RuntimeError):
    pass


class _WebSocket:
    def __init__(self, url: str, timeout: float = 30.0):
        parts = urlsplit(url)
        if parts.scheme != "ws":
            raise BrowserError("only loopback ws:// DevTools endpoints are supported")
        host = parts.hostname or "127.0.0.1"
        port = parts.port or 80
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise BrowserError(f"could not reach the browser at {host}:{port}: {exc}") from exc
        self.sock.settimeout(timeout)
        self._buffer = b""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        header = self._read_until(b"\r\n\r\n")
        if b" 101 " not in header.split(b"\r\n", 1)[0]:
            raise BrowserError("the browser refused the DevTools websocket")

    def _read_until(self, marker: bytes) -> bytes:
        while marker not in self._buffer:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("browser closed the DevTools connection")
            self._buffer += chunk
        index = self._buffer.index(marker) + len(marker)
        value, self._buffer = self._buffer[:index], self._buffer[index:]
        return value

    def _read_exact(self, size: int) -> bytes:
        while len(self._buffer) < size:
            chunk = self.sock.recv(max(4096, size - len(self._buffer)))
            if not chunk:
                raise BrowserError("browser closed the DevTools connection")
            self._buffer += chunk
        value, self._buffer = self._buffer[:size], self._buffer[size:]
        return value

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        frame = bytearray([0x81])
        length = len(payload)
        if length < 126:
            frame.append(0x80 | length)
        elif length < 65536:
            frame.append(0x80 | 126)
            frame += struct.pack("!H", length)
        else:
            frame.append(0x80 | 127)
            frame += struct.pack("!Q", length)
        mask = os.urandom(4)
        frame += mask
        frame += bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self.sock.sendall(frame)

    def recv_text(self) -> str:
        message = bytearray()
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
            if length > 50 * 1024 * 1024:
                raise BrowserError("DevTools response is too large")
            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
            if opcode == 0x8:
                raise BrowserError("browser closed the DevTools tab")
            if opcode == 0x9:
                # pong
                frame = bytearray([0x8A, 0x80 | len(payload)])
                mask = os.urandom(4)
                frame += mask + bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
                self.sock.sendall(frame)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x0):
                message += payload
                if fin:
                    return message.decode("utf-8", "replace")
                continue

    def close(self) -> None:
        try:
            self.sock.sendall(bytes([0x88, 0x80]))
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class _Connection:
    def __init__(self, url: str, timeout: float = 30.0):
        self.ws = _WebSocket(url, timeout)
        self.next_id = 0
        self.timeout = timeout

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        request_id = self.next_id
        self.ws.send_text(json.dumps({"id": request_id, "method": method, "params": params or {}}))
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            try:
                message = json.loads(self.ws.recv_text())
            except socket.timeout as exc:
                raise BrowserError("browser did not answer the DevTools request") from exc
            if message.get("id") != request_id:
                continue
            if isinstance(message.get("error"), dict):
                raise BrowserError(str(message["error"].get("message") or "DevTools error"))
            return message.get("result") or {}
        raise BrowserError("timed out waiting for the browser")

    def evaluate(self, expression: str, *, await_promise: bool = True) -> Any:
        value = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "userGesture": False,
            },
        )
        if value.get("exceptionDetails"):
            detail = value["exceptionDetails"]
            text = ((detail.get("exception") or {}).get("description") or detail.get("text") or "script error")
            raise BrowserError(str(text)[:500])
        return (value.get("result") or {}).get("value")

    def close(self) -> None:
        self.ws.close()


class Page:
    def __init__(self, browser: "Browser", target_id: str, ws_url: str):
        self.browser = browser
        self.target_id = target_id
        self.connection = _Connection(ws_url)
        self.connection.call("Page.enable")
        self.connection.call("Runtime.enable")
        try:
            self.connection.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False},
            )
        except BrowserError:
            pass

    def evaluate(self, expression: str, *, await_promise: bool = True) -> Any:
        return self.connection.evaluate(expression, await_promise=await_promise)

    def activate(self) -> None:
        """Make the tab foreground inside its own display.

        Used by the private Xvfb browser so lazy images load; it does not touch
        the user's normal browser window.
        """
        try:
            self.connection.call("Page.bringToFront")
        except BrowserError:
            pass

    def insert_text(self, text: str) -> None:
        self.connection.call("Input.insertText", {"text": str(text or "")})

    def wait_for(self, expression: str, timeout: float = 20.0, interval: float = 0.35) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.evaluate(expression, await_promise=False):
                    return True
            except BrowserError:
                pass
            time.sleep(interval)
        return False

    def close(self) -> None:
        try:
            self.connection.call("Page.close")
        except Exception:
            pass
        self.connection.close()

    def __enter__(self) -> "Page":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class Browser:
    def __init__(self, endpoint: str, timeout: float = 30.0):
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        if not self.endpoint:
            raise BrowserError("no browser DevTools endpoint is configured")
        try:
            self.version = http.get_json(self.endpoint + "/json/version", timeout=5.0, retries=0)
        except Exception as exc:
            raise BrowserError(
                f"could not read {self.endpoint}/json/version. Is the browser running with "
                "--remote-debugging-port on loopback?"
            ) from exc
        self.ws_url = str(self.version.get("webSocketDebuggerUrl") or "")
        if not self.ws_url:
            raise BrowserError("the browser did not expose a DevTools websocket")

    def targets(self) -> list[dict[str, Any]]:
        try:
            value = http.get_json(self.endpoint + "/json", timeout=5.0, retries=0)
        except Exception as exc:
            raise BrowserError(f"could not list browser tabs: {exc}") from exc
        return value if isinstance(value, list) else []

    def open(self, url: str, *, background: bool = True) -> Page:
        connection = _Connection(self.ws_url, self.timeout)
        try:
            result = connection.call(
                "Target.createTarget",
                {"url": url, "background": background},
            )
            target_id = str(result.get("targetId") or "")
            if not target_id:
                raise BrowserError("the browser did not create a tab")
        finally:
            connection.close()
        deadline = time.time() + self.timeout
        ws_url = ""
        while time.time() < deadline:
            for target in self.targets():
                if str(target.get("id") or "") == target_id:
                    ws_url = str(target.get("webSocketDebuggerUrl") or "")
                    if ws_url:
                        break
            if ws_url:
                break
            time.sleep(0.15)
        if not ws_url:
            raise BrowserError("the new browser tab did not expose DevTools")
        return Page(self, target_id, ws_url)


def evaluate_page(endpoint: str, url: str, expression: str, *, timeout: float = 30.0) -> Any:
    browser = Browser(endpoint, timeout=timeout)
    page = browser.open(url)
    try:
        if not page.wait_for("document.readyState === 'complete'", timeout=20.0):
            raise BrowserError("the page did not finish loading")
        if page.wait_for("!!document.querySelector('article[data-testid=\"tweet\"]')", timeout=15.0):
            pass
        elif "login" in str(page.evaluate("location.href", await_promise=False)).lower():
            raise BrowserError("the browser tab is not logged in")
        else:
            raise BrowserError("the page did not contain any posts")
        return page.evaluate(expression)
    finally:
        page.close()
