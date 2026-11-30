"""Browser OAuth 2.0 (authorization code + PKCE) for sources that support it.

Only providers with a real public OAuth flow are listed here.  X and Google /
YouTube are the two sources this service can read or write without asking the
user to copy an access token out of a browser's developer tools.  Discord and
Hacker News do not offer the user-context OAuth access this widget needs, and
Nexus Mods / Bluesky use API keys or app passwords, so they keep their existing
credential paths.

The flow listens on a loopback redirect URI, opens the system browser, and
writes the resulting access/refresh token to the private credentials file.
Client IDs belong to the app packager, not the end user: they live under
``[oauth.<provider>]`` in the config or in the matching environment variables.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import credentials, http
from .config import Config, Paths


class OAuthError(RuntimeError):
    pass


PROVIDERS: dict[str, dict[str, Any]] = {
    "x": {
        "source": "twitter",
        "title": "X",
        "authorize": "https://twitter.com/i/oauth2/authorize",
        "token": "https://api.x.com/2/oauth2/token",
        "callback": "http://127.0.0.1:17654/callback",
        "scopes": [
            "tweet.read",
            "users.read",
            "offline.access",
        ],
        "access_key": "user_token",
        "refresh_key": "user_refresh_token",
        "expires_key": "user_token_expires_at",
        "scope_key": "user_token_scope",
    },
    "youtube": {
        "source": "youtube",
        "title": "YouTube",
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "callback": "http://127.0.0.1:17655/callback",
        "scopes": [
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/youtube.force-ssl",
        ],
        "access_key": "oauth_access_token",
        "refresh_key": "oauth_refresh_token",
        "expires_key": "oauth_expires_at",
        "scope_key": "oauth_scope",
        "offline": True,
    },
}


def provider_for_source(source_id: str) -> str:
    if source_id == "twitter":
        return "x"
    if source_id == "youtube":
        return "youtube"
    return ""


def _settings(provider: str, config: Config) -> dict[str, Any]:
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise OAuthError("unknown OAuth provider")
    node = config.setting(f"oauth.{provider}", {}) or {}
    if not isinstance(node, dict):
        node = {}
    source = config.source(str(spec["source"]))
    scopes = node.get("scopes")
    if isinstance(scopes, str):
        scopes = [part for part in scopes.replace(",", " ").split() if part]
    if not isinstance(scopes, list) or not scopes:
        scopes = spec["scopes"]
    env_prefix = "LUCID_GOOGLE" if provider == "youtube" else "LUCID_X"
    return {
        "client_id": str(node.get("client_id") or source.get("client_id") or os.environ.get(env_prefix + "_CLIENT_ID", "")).strip(),
        "client_secret": str(node.get("client_secret") or source.get("client_secret") or os.environ.get(env_prefix + "_CLIENT_SECRET", "")).strip(),
        "redirect_uri": str(node.get("redirect_uri") or source.get("redirect_uri") or spec["callback"]).strip(),
        "scopes": [str(value) for value in scopes if str(value).strip()],
        "offline": bool(node.get("offline", spec.get("offline", False))),
    }


def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def authorize_url(provider: str, config: Config, state: str, challenge: str) -> str:
    spec = PROVIDERS[provider]
    settings = _settings(provider, config)
    if not settings["client_id"]:
        raise OAuthError(
            f"{spec['title']} OAuth needs an app client ID. Add it under "
            f"\"OAuth app client ID\" in the source sheet, or set [oauth.{provider}] client_id "
            f"(or the matching environment variable) once."
        )
    params = {
        "response_type": "code",
        "client_id": settings["client_id"],
        "redirect_uri": settings["redirect_uri"],
        "scope": " ".join(settings["scopes"]),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if provider == "youtube":
        params["access_type"] = "offline"
        params["prompt"] = "consent"
        params["include_granted_scopes"] = "true"
    return spec["authorize"] + "?" + http.qs(params)


def open_browser(url: str) -> bool:
    if os.environ.get("LUCID_SOCIAL_NO_BROWSER") == "1":
        return False
    opener = shutil.which("xdg-open")
    try:
        if opener:
            subprocess.Popen(
                [opener, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        return bool(webbrowser.open(url))
    except Exception:
        return False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        callback_path = getattr(self.server, "callback_path", "/callback")
        if parsed.path != callback_path:
            self.send_response(404)
            self.end_headers()
            return
        params = parse_qs(parsed.query, keep_blank_values=True)
        self.server.result = {key: value[-1] for key, value in params.items()}
        body = (
            "<!doctype html><meta charset='utf-8'><title>Lucid Social</title>"
            "<style>body{font:16px system-ui;margin:4rem;color:#ddd;background:#1b1b1f}"
            "h1{font-size:1.4rem}</style><h1>Signed in</h1>"
            "<p>You can close this window and return to Lucid Social.</p>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _exchange(provider: str, config: Config, fields: dict[str, Any]) -> dict[str, Any]:
    spec = PROVIDERS[provider]
    settings = _settings(provider, config)
    payload = dict(fields)
    payload["client_id"] = settings["client_id"]
    headers: dict[str, str] = {}
    if settings["client_secret"]:
        if provider == "x":
            raw = f"{settings['client_id']}:{settings['client_secret']}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        else:
            payload["client_secret"] = settings["client_secret"]
    status, text = http.post_form(spec["token"], payload, headers=headers, timeout=20.0)
    if status >= 400:
        detail = text.strip().replace("\n", " ")[:300]
        raise OAuthError(f"OAuth token request failed ({status}): {detail}")
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise OAuthError(f"OAuth token response was not JSON: {exc}") from exc
    if not isinstance(value, dict) or not value.get("access_token"):
        raise OAuthError("OAuth token response did not contain an access token")
    return value


def login(provider: str, config: Config, *, timeout: float = 180.0, open_browser_ui: bool = True) -> dict[str, Any]:
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise OAuthError("unknown OAuth provider")
    settings = _settings(provider, config)
    if not settings["client_id"]:
        raise OAuthError(
            f"{spec['title']} OAuth needs an app client ID. Add it under "
            f"\"OAuth app client ID\" in the source sheet, or set [oauth.{provider}] client_id "
            f"(or the matching environment variable) once."
        )
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(32)
    url = authorize_url(provider, config, state, challenge)
    parsed = urlsplit(settings["redirect_uri"])
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    if not port:
        raise OAuthError("the OAuth redirect URI needs an explicit loopback port")
    # Bind before opening the browser so a busy port is reported immediately.
    try:
        server = HTTPServer((host, port), _Handler)
    except OSError as exc:
        raise OAuthError(f"could not listen on {host}:{port} for the OAuth callback: {exc}") from exc
    server.callback_path = parsed.path or "/callback"
    server.result = {}
    server.timeout = 1.0
    if open_browser_ui and not open_browser(url):
        server.server_close()
        raise OAuthError("could not open a browser; open this URL manually: " + url)
    print("lucid-social: complete sign-in in the browser", file=sys.stderr)
    deadline = time.time() + max(10.0, timeout)
    answer: dict[str, str] | None = None
    try:
        while time.time() < deadline:
            server.handle_request()
            if server.result:
                answer = dict(server.result)
                break
    finally:
        server.server_close()
    if answer is None:
        raise OAuthError("timed out waiting for the browser sign-in")
    if answer.get("state") != state:
        raise OAuthError("OAuth state did not match")
    if answer.get("error"):
        raise OAuthError(answer.get("error_description") or answer["error"])
    code = str(answer.get("code") or "")
    if not code:
        raise OAuthError("the browser returned no authorization code")
    return _exchange(
        provider,
        config,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings["redirect_uri"],
            "code_verifier": verifier,
        },
    )


def refresh(provider: str, config: Config, refresh_token: str) -> dict[str, Any]:
    return _exchange(
        provider,
        config,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
    )


def _existing(paths: Paths, source_id: str) -> dict[str, Any]:
    data = credentials.read(paths)
    return dict(((data.get("sources") or {}).get(source_id) or {}))


def store_tokens(paths: Paths, provider: str, value: dict[str, Any]) -> dict[str, Any]:
    spec = PROVIDERS[provider]
    source_id = str(spec["source"])
    current = _existing(paths, source_id)
    access = str(value.get("access_token") or "")
    refresh_token = str(value.get("refresh_token") or current.get(spec["refresh_key"]) or "")
    expires_in = int(value.get("expires_in") or 0)
    expires_at = int(time.time()) + expires_in if expires_in > 0 else 0
    stored = {
        str(spec["access_key"]): access,
        str(spec["refresh_key"]): refresh_token,
        str(spec["expires_key"]): str(expires_at),
        str(spec["scope_key"]): str(value.get("scope") or current.get(spec["scope_key"]) or ""),
    }
    for key, text in stored.items():
        if text:
            credentials.save(paths, source_id, key, text)
    return stored


def apply_tokens(config: Config, provider: str, value: dict[str, Any]) -> None:
    source_id = str(PROVIDERS[provider]["source"])
    sources = config.data.setdefault("sources", {})
    source = sources.setdefault(source_id, {})
    source.update(value)


def access_token(provider: str, config: Config) -> str:
    spec = PROVIDERS.get(provider)
    if spec is None:
        return ""
    source_id = str(spec["source"])
    source = config.source(source_id)
    token = str(source.get(spec["access_key"]) or "").strip()
    expires = float(source.get(spec["expires_key"]) or 0)
    if token and (expires <= 0 or time.time() < expires - 60):
        return token
    refresh_token = str(source.get(spec["refresh_key"]) or "").strip()
    if not refresh_token:
        return token
    settings = _settings(provider, config)
    if not settings["client_id"]:
        return token
    try:
        value = refresh(provider, config, refresh_token)
    except Exception:
        return token
    stored = store_tokens(config.paths, provider, value)
    apply_tokens(config, provider, stored)
    return str(stored.get(str(spec["access_key"])) or token)


def has_token(provider: str, config: Config) -> bool:
    spec = PROVIDERS.get(provider)
    if spec is None:
        return False
    source = config.source(str(spec["source"]))
    return bool(str(source.get(spec["access_key"]) or source.get(spec["refresh_key"]) or "").strip())


def clear(provider: str, paths: Paths) -> None:
    spec = PROVIDERS.get(provider)
    if spec is None:
        return
    source_id = str(spec["source"])
    for key in (spec["access_key"], spec["refresh_key"], spec["expires_key"], spec["scope_key"]):
        credentials.clear(paths, source_id, str(key))
