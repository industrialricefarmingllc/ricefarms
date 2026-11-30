from __future__ import annotations

import logging
import os
import re
from typing import Any

from .browser import BrowserInspector, is_github_url, is_google_url
from .model import Classification, Window
from .remote_tmux import RemoteTmuxInspector
from .tmux import TmuxInspector
from .util import expand_path
from .zed import ZedInspector

LOG = logging.getLogger(__name__)


class Classifier:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.browser = BrowserInspector(
            fallback_title=bool((config.get("fallbacks") or {}).get("browser_title", True))
        )
        self.tmux = TmuxInspector()
        self.remote_tmux: dict[str, RemoteTmuxInspector] = {}
        self._background_targets: list[dict[str, Any]] = []
        for target in config.get("targets", []):
            if target.get("type") == "remote_tmux":
                host = str(target.get("host") or "dev")
                if host not in self.remote_tmux:
                    self.remote_tmux[host] = RemoteTmuxInspector(host)
                if target.get("background_opencode"):
                    self._background_targets.append(target)
        zed_projects: list[Any] = []
        for target in config.get("targets", []):
            if target.get("type") == "zed":
                zed_projects.extend(target.get("projects", []) or [])
        self.zed = ZedInspector(zed_projects)
        self._neutral_class = [
            re.compile(p, re.I) for p in (config.get("neutral") or {}).get("class_regex", [])
        ]
        self._neutral_title = [
            re.compile(p, re.I) for p in (config.get("neutral") or {}).get("title_regex", [])
        ]

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _re(pattern: str | None) -> re.Pattern[str] | None:
        if not pattern:
            return None
        try:
            return re.compile(pattern, re.I)
        except re.error:
            return None

    def _class_matches(self, window: Window, pattern: str | None) -> bool:
        regex = self._re(pattern)
        return bool(regex and regex.search(window.class_name or ""))

    def _title_matches(self, window: Window, pattern: str | None) -> bool:
        regex = self._re(pattern)
        return bool(regex and regex.search(window.title or ""))

    def _is_config_neutral(self, window: Window) -> bool:
        for regex in self._neutral_class:
            if regex.search(window.class_name or ""):
                return True
        for regex in self._neutral_title:
            if regex.search(window.title or ""):
                return True
        return False

    @staticmethod
    def _env_matches(window: Window, env: dict[str, str]) -> bool:
        if not env or not window.pid:
            return False
        from .procfs import read_environ, walk_ancestors, walk_descendants

        pids = [window.pid]
        pids.extend(walk_ancestors(window.pid))
        pids.extend(walk_descendants(window.pid, limit=1000))
        seen: set[int] = set()
        for pid in pids:
            if not pid or pid in seen:
                continue
            seen.add(pid)
            values = read_environ(pid)
            for key, wanted in env.items():
                actual = values.get(key)
                if actual is None:
                    continue
                if expand_path(actual) == expand_path(wanted):
                    return True
        return False

    # -- target types ------------------------------------------------------

    def _match_process(self, window: Window, target: dict[str, Any]) -> Classification | None:
        if not self._class_matches(window, target.get("class_regex")):
            return None
        env = target.get("env") or {}
        if env and not self._env_matches(window, env):
            return None
        detail = f"class={window.class_name}"
        if env:
            detail += " · profile=" + ", ".join(f"{k}={v}" for k, v in env.items())
        return Classification(
            kind="target",
            target_id=str(target.get("id", "")),
            label=str(target.get("label", target.get("id", ""))),
            detail=detail,
        )

    def _match_zed(self, window: Window, target: dict[str, Any]) -> Classification | None:
        found = self.zed.match(window, target.get("class_regex") or r"^(dev\.zed\.Zed.*|zed)$")
        if not found:
            return None
        return Classification(
            kind="target",
            target_id=str(target.get("id", "")),
            label=str(target.get("label", target.get("id", ""))),
            detail=f"project={found.path} ({'db verified' if found.verified else 'title match'})",
            evidence={"project": found.project, "path": found.path, "verified": found.verified},
        )

    def _match_tmux(self, window: Window, target: dict[str, Any]) -> Classification | None:
        if target.get("class_regex") and not self._class_matches(window, target.get("class_regex")):
            return None
        match = self.tmux.match(
            window,
            str(target.get("session", "tsm")),
            min_window=target.get("min_window"),
            max_window=target.get("max_window"),
            auto_process_regex=str(target.get("auto_process_regex") or ""),
        )
        if not match:
            return None
        neutral = bool(target.get("neutral"))
        return Classification(
            kind="neutral" if neutral else "target",
            target_id=str(target.get("id", "")),
            label=str(target.get("label", target.get("id", ""))),
            detail=f"{match.key} {match.window_name!r}" + (" · opencode" if match.auto else ""),
            auto=(not neutral) and match.auto,
            evidence={
                "session": match.session,
                "window": match.window_index,
                "window_name": match.window_name,
                "panes": match.panes,
                "opencode": match.auto,
                "presence": bool(target.get("presence", False)),
            },
        )

    def _match_remote_tmux(self, window: Window, target: dict[str, Any]) -> Classification | None:
        if target.get("class_regex") and not self._class_matches(window, target.get("class_regex")):
            return None
        host = str(target.get("host") or "dev")
        inspector = self.remote_tmux.get(host)
        if not inspector:
            return None
        match = inspector.match(window, target)
        if not match:
            return None
        neutral = bool(target.get("neutral"))
        return Classification(
            kind="neutral" if neutral else "target",
            target_id=str(target.get("id", "")),
            label=str(target.get("label", target.get("id", ""))),
            detail=f"{host}:{match.key} {match.window_name!r}" + (" · opencode" if match.auto else ""),
            auto=(not neutral) and match.auto,
            evidence={
                "host": host,
                "session": match.session,
                "window": match.window,
                "window_name": match.window_name,
                "client_pid": match.client_pid,
                "panes": match.panes,
                "opencode": match.auto,
                "presence": bool(target.get("presence", False)),
            },
        )

    @staticmethod
    def _active_google_email(page, emails: list[str]) -> str:
        """Which signed-in account the page is actually using.

        Gmail and the other multi-account Google services put the account
        index in the path (/u/0/, /u/1/, ...), and Google's ListAccounts
        returns accounts in that same order.  The title is an even stronger
        signal when it carries the address (Gmail does).
        """
        title = (page.title or "").casefold()
        for email in emails:
            if email.casefold() in title:
                return email.casefold()
        match = re.search(r"/u/(\d+)(?:/|$)", page.url or "")
        if match:
            index = int(match.group(1))
            if 0 <= index < len(emails):
                return emails[index].casefold()
        return emails[0].casefold() if emails else ""

    def _match_browser(self, window: Window, target: dict[str, Any]) -> Classification | None:
        pages = self.browser.pages_for_window(window)
        url_regex = self._re(target.get("url_regex"))
        google_service = bool(target.get("google_service"))
        google_email = str(target.get("google_email") or "").casefold()
        github_user = str(target.get("github_user") or "").casefold()

        if pages:
            for page in pages:
                matched = False
                detail_parts: list[str] = []
                if url_regex and url_regex.search(page.url):
                    matched = True
                    detail_parts.append(f"url={page.url}")
                if google_service and is_google_url(page.url):
                    emails = self.browser.google_emails(page)
                    if emails:
                        active_email = self._active_google_email(page, emails)
                        if google_email and active_email == google_email:
                            matched = True
                            detail_parts.append(f"google={google_email}")
                        elif not google_email:
                            matched = True
                            detail_parts.append(f"google={active_email or 'signed in'}")
                    elif emails is None:
                        detail_parts.append("google account unknown")
                if github_user and is_github_url(page.url):
                    login = self.browser.github_login(page)
                    if login and login.casefold() == github_user:
                        matched = True
                        detail_parts.append(f"github={login}")
                if matched:
                    return Classification(
                        kind="target",
                        target_id=str(target.get("id", "")),
                        label=str(target.get("label", target.get("id", ""))),
                        detail=" · ".join(detail_parts) or page.title,
                        evidence={"url": page.url, "title": page.title},
                    )
            # Content was available and did not match.  Do not fall back to a
            # class/title guess: that would count the wrong tab.
            return None

        # No DevTools port (or no page target).  Degraded but explicit title /
        # PWA class matching keeps the common case working.
        if self._class_matches(window, target.get("class_regex")):
            return Classification(
                kind="target",
                target_id=str(target.get("id", "")),
                label=str(target.get("label", target.get("id", ""))),
                detail=f"class fallback · {window.class_name}",
            )
        if self.config.get("fallbacks", {}).get("browser_title", True) and self._title_matches(
            window, target.get("title_regex")
        ):
            return Classification(
                kind="target",
                target_id=str(target.get("id", "")),
                label=str(target.get("label", target.get("id", ""))),
                detail=f"title fallback · {window.title}",
            )
        return None

    # -- public ------------------------------------------------------------

    def background_opencode(self) -> bool:
        """Any opencode process in the configured remote tsm context."""
        for target in self._background_targets:
            host = str(target.get("host") or "dev")
            inspector = self.remote_tmux.get(host)
            if not inspector:
                continue
            if inspector.background_opencode(
                str(target.get("background_window_name") or "tsm"),
                str(target.get("background_path_suffix") or "dev/tsm"),
            ):
                return True
        return False

    def classify(self, window: Window | None) -> Classification:
        if window is None:
            return Classification(kind="neutral", target_id="", label="No focused window", detail="")

        matches: list[Classification] = []
        for target in self.config.get("targets", []):
            kind = target.get("type")
            result: Classification | None = None
            try:
                if kind == "process":
                    result = self._match_process(window, target)
                elif kind == "zed":
                    result = self._match_zed(window, target)
                elif kind == "tmux":
                    result = self._match_tmux(window, target)
                elif kind == "remote_tmux":
                    result = self._match_remote_tmux(window, target)
                elif kind == "browser":
                    result = self._match_browser(window, target)
            except Exception as exc:  # a broken adapter must not kill the daemon
                LOG.warning("target %s failed: %s", target.get("id", "?"), exc)
                result = None
            if result:
                if bool(target.get("neutral")):
                    result.kind = "neutral"
                matches.append(result)

        if matches:
            for match in matches:
                if match.kind == "neutral":
                    return match
            for match in matches:
                if match.auto:
                    return match
            return matches[0]

        if self._is_config_neutral(window):
            return Classification(
                kind="neutral",
                label="Shell surface",
                detail=f"class={window.class_name} title={window.title!r}",
            )
        return Classification(
            kind="cancel",
            label="Not tracked",
            detail=f"class={window.class_name} title={window.title!r}",
        )
