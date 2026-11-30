"""Tiny HTTP client built on the standard library.

The service deliberately has no third-party dependencies: it runs inside a
desktop session and must never fail because a virtualenv moved.  JSON, plain
text and XML are all the source adapters need.
"""

from __future__ import annotations

import gzip
import http.cookiejar
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

USER_AGENT = "lucid-social/0.1 (+https://github.com/lucid)"

# Some desktops have IPv6 DNS answers but no working IPv6 route.  curl handles
# that by falling through to the next address; urllib does not.  Put IPv4
# first, but keep the IPv6 answers behind it so a host with no IPv4 route can
# still connect on the other family.
_ORIGINAL_GETADDRINFO = socket.getaddrinfo


def _prefer_ipv4(host: str, port: Any, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0):
    found = _ORIGINAL_GETADDRINFO(host, port, family, type, proto, flags)
    if family not in (0, socket.AF_UNSPEC):
        return found
    v4 = [entry for entry in found if entry[0] == socket.AF_INET]
    if not v4:
        return found
    return v4 + [entry for entry in found if entry[0] != socket.AF_INET]


socket.getaddrinfo = _prefer_ipv4


class HTTPError(RuntimeError):
    def __init__(self, status: int, url: str, body: str = ""):
        self.status = status
        self.url = url
        self.body = body[:600]
        message = f"HTTP {status} from {urllib.parse.urlsplit(url).netloc}"
        if self.body:
            message += f": {self.body}"
        super().__init__(message)


def _decode(response: Any, raw: bytes) -> bytes:
    encoding = (response.headers.get("Content-Encoding") or "").lower()
    if encoding == "gzip":
        return gzip.decompress(raw)
    if encoding == "deflate":
        return zlib.decompress(raw)
    return raw


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | str | dict[str, Any] | None = None,
    timeout: float = 15.0,
    retries: int = 1,
) -> bytes:
    if isinstance(body, dict):
        body = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json", **(headers or {})}
    elif isinstance(body, str):
        body = body.encode("utf-8")
    attempt = 0
    last: Exception | None = None
    while attempt <= retries:
        req = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Encoding": "gzip, deflate",
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return _decode(response, response.read())
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                attempt += 1
                time.sleep(0.6 * attempt)
                last = exc
                continue
            raise HTTPError(exc.code, url, raw.decode("utf-8", "replace")) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            if attempt < retries:
                attempt += 1
                time.sleep(0.4 * attempt)
                continue
            raise HTTPError(0, url, str(exc)) from exc
    raise HTTPError(0, url, str(last or "request failed"))


def get_bytes(url: str, **kwargs: Any) -> bytes:
    return request(url, **kwargs)


def get_text(url: str, **kwargs: Any) -> str:
    return request(url, **kwargs).decode("utf-8", "replace")


def get_json(url: str, **kwargs: Any) -> Any:
    text = get_text(url, **kwargs)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPError(200, url, f"invalid JSON: {exc}") from exc


def post_json(url: str, payload: dict[str, Any] | list[Any], **kwargs: Any) -> Any:
    text = request(url, method="POST", body=payload, **kwargs).decode("utf-8", "replace")
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPError(200, url, f"invalid JSON: {exc}") from exc


def post_multipart(
    url: str,
    fields: dict[str, Any],
    files: list[tuple[str, str, bytes, str]],
    **kwargs: Any,
) -> Any:
    """POST multipart/form-data. `files` entries are (field, name, data, type)."""
    boundary = "----lucid" + os.urandom(16).hex()
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    for field, filename, data, content_type in files:
        safe = str(filename).replace('"', "")
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{safe}"\r\n'
                f"Content-Type: {content_type or 'application/octet-stream'}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", **(kwargs.pop("headers", None) or {})}
    text = request(url, method="POST", body=body, headers=headers, **kwargs).decode("utf-8", "replace")
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPError(200, url, f"invalid JSON: {exc}") from exc


def post_form(
    url: str,
    fields: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, str]:
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Content-Type": "application/x-www-form-urlencoded",
            **(headers or {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def post_form_cookies(
    url: str,
    fields: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, str, dict[str, str]]:
    """POST a form and collect cookies set anywhere in the redirect chain."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    data = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Content-Type": "application/x-www-form-urlencoded",
            **(headers or {}),
        },
    )
    try:
        with opener.open(req, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace")
            status = response.status
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        status = exc.code
    cookies = {cookie.name: cookie.value for cookie in jar}
    return status, text, cookies


def delete(url: str, **kwargs: Any) -> None:
    request(url, method="DELETE", **kwargs)


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def qs(params: dict[str, Any]) -> str:
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    return urllib.parse.urlencode(clean)
