from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Any

from .model import Window
from .procfs import descendant_tty_set, read_cmdline, read_comm, walk_descendants


@dataclass
class TmuxClient:
    pid: int
    tty: str
    session: str
    window_index: int
    window_name: str
    activity: int = 0


@dataclass
class TmuxMatch:
    session: str
    window_index: int
    window_name: str
    client_pid: int
    auto: bool = False
    panes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.session}:{self.window_index}"


class TmuxInspector:
    def __init__(self) -> None:
        self.binary = shutil.which("tmux") or "tmux"
        self._clients: tuple[float, list[TmuxClient]] = (0.0, [])
        self._panes: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._auto: dict[str, tuple[float, bool]] = {}

    def _run(self, args: list[str], timeout: float = 1.5) -> str:
        try:
            import subprocess

            result = subprocess.run(
                [self.binary] + args,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return result.stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    def clients(self, max_age: float = 0.75) -> list[TmuxClient]:
        now = time.time()
        if now - self._clients[0] < max_age:
            return self._clients[1]
        raw = self._run(
            [
                "list-clients",
                "-F",
                "#{client_pid}\t#{client_tty}\t#{session_name}\t#{window_index}\t#{window_name}\t#{client_activity}",
            ]
        )
        out: list[TmuxClient] = []
        for line in raw.splitlines():
            parts = line.split("\t")
            if len(parts) < 6:
                continue
            try:
                out.append(
                    TmuxClient(
                        pid=int(parts[0]),
                        tty=parts[1],
                        session=parts[2],
                        window_index=int(parts[3]),
                        window_name=parts[4],
                        activity=int(parts[5] or 0),
                    )
                )
            except ValueError:
                continue
        self._clients = (now, out)
        return out

    def panes(self, session: str, window_index: int, max_age: float = 2.0) -> list[dict[str, Any]]:
        key = f"{session}:{window_index}"
        now = time.time()
        cached = self._panes.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]
        raw = self._run(
            [
                "list-panes",
                "-t",
                key,
                "-F",
                "#{pane_index}\t#{pane_pid}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_title}",
            ]
        )
        out: list[dict[str, Any]] = []
        for line in raw.splitlines():
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            try:
                out.append(
                    {
                        "index": int(parts[0]),
                        "pid": int(parts[1]),
                        "command": parts[2],
                        "path": parts[3],
                        "title": parts[4],
                    }
                )
            except ValueError:
                continue
        self._panes[key] = (now, out)
        return out

    def window_has_process(
        self,
        session: str,
        window_index: int,
        pattern: str,
        max_age: float = 2.0,
    ) -> bool:
        key = f"{session}:{window_index}:{pattern}"
        now = time.time()
        cached = self._auto.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]

        regex = re.compile(pattern, re.I)
        found = False
        for pane in self.panes(session, window_index):
            if regex.search(str(pane.get("command", ""))) or regex.search(str(pane.get("title", ""))):
                found = True
                break
            pane_pid = int(pane.get("pid") or 0)
            if not pane_pid:
                continue
            for pid in walk_descendants(pane_pid, limit=2000):
                blob = f"{read_comm(pid)} {read_cmdline(pid)}"
                if regex.search(blob):
                    found = True
                    break
            if found:
                break
        self._auto[key] = (now, found)
        return found

    def match(
        self,
        window: Window,
        session_regex: str,
        min_window: int | None = None,
        max_window: int | None = None,
        auto_process_regex: str = "",
    ) -> TmuxMatch | None:
        if not window.pid:
            return None
        descendants = set(walk_descendants(window.pid, limit=4000))
        ttys = descendant_tty_set(window.pid) if descendants else set()
        try:
            session_re = re.compile(session_regex)
        except re.error:
            session_re = re.compile(re.escape(session_regex))

        candidates: list[TmuxClient] = []
        for client in self.clients():
            if not session_re.fullmatch(client.session):
                continue
            if min_window is not None and client.window_index < min_window:
                continue
            if max_window is not None and client.window_index > max_window:
                continue
            if client.pid in descendants or (client.tty and client.tty in ttys):
                candidates.append(client)

        if not candidates:
            return None
        # If several clients in the same terminal (unusual), prefer the one
        # most recently active.
        client = max(candidates, key=lambda item: item.activity)
        auto = False
        if auto_process_regex:
            auto = self.window_has_process(client.session, client.window_index, auto_process_regex)
        return TmuxMatch(
            session=client.session,
            window_index=client.window_index,
            window_name=client.window_name,
            client_pid=client.pid,
            auto=auto,
            panes=self.panes(client.session, client.window_index),
        )
