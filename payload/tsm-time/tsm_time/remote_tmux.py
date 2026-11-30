from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .model import Window
from .procfs import read_cmdline, read_comm, read_environ, walk_descendants

# Runs on the remote host via: ssh <host> python3 -
# It returns only the state needed to decide whether the attached client is
# showing the tsm window.  Nothing is written there, and nothing is logged.
REMOTE_SCRIPT = r'''
import json, os, re, subprocess, time

def out(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""

def read(pid, name):
    try:
        return open("/proc/%d/%s" % (pid, name), "rb").read()
    except OSError:
        return b""

def comm(pid):
    return read(pid, "comm").decode("utf-8", "replace").strip()

def cmdline(pid):
    return read(pid, "cmdline").replace(b"\0", b" ").decode("utf-8", "replace").strip()

def env(pid):
    result = {}
    for pair in read(pid, "environ").split(b"\0"):
        if b"=" in pair:
            key, value = pair.split(b"=", 1)
            result[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return result

def ppid(pid):
    for line in read(pid, "status").decode("utf-8", "replace").splitlines():
        if line.startswith("PPid:"):
            try:
                return int(line.split()[1])
            except (ValueError, IndexError):
                return 0
    return 0

def ancestors(pid):
    result = []
    cur = pid
    while cur and cur not in result and len(result) < 40:
        result.append(cur)
        cur = ppid(cur)
    return result

def descendants(pid):
    result = []
    stack = [pid]
    seen = set()
    while stack and len(result) < 3000:
        cur = stack.pop()
        if not cur or cur in seen:
            continue
        seen.add(cur)
        result.append(cur)
        try:
            children = open("/proc/%d/task/%d/children" % (cur, cur)).read().split()
            stack.extend(int(x) for x in children)
        except (OSError, ValueError):
            pass
    return result

def has_opencode(pid):
    regex = re.compile(r"(^|/)opencode(\.exe)?($|\s)", re.I)
    for item in descendants(pid):
        if regex.search(comm(item) + " " + cmdline(item)):
            return True
    return False

def socket_ports(pid):
    inodes = set()
    try:
        for fd in os.listdir("/proc/%d/fd" % pid):
            try:
                link = os.readlink("/proc/%d/fd/%s" % (pid, fd))
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
    except OSError:
        return []
    ports = set()
    for proto in ("udp", "udp6", "tcp", "tcp6"):
        try:
            lines = open("/proc/net/" + proto).read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 9 and parts[9] in inodes:
                try:
                    ports.add(int(parts[1].rsplit(":", 1)[1], 16))
                except (ValueError, IndexError):
                    pass
    return sorted(ports)

def parse_tsv(text, count):
    rows = []
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) >= count:
            rows.append(fields)
    return rows

clients_raw = out(["tmux", "list-clients", "-F",
                   "#{client_pid}\t#{client_tty}\t#{session_name}\t#{window_index}\t#{window_name}\t#{client_activity}"])
panes_raw = out(["tmux", "list-panes", "-a", "-F",
                 "#{session_name}\t#{window_index}\t#{pane_index}\t#{pane_pid}\t#{pane_current_command}\t#{pane_title}\t#{pane_current_path}\t#{window_name}"])

# opencode's own session state is the authority.  A finished session has
# time.idle set; a running one has time.busy and no idle.  The pane title can
# remain stale after a session finishes, so it is not used for the decision.
opencode_bin = os.path.expanduser("~/.opencode/bin/opencode")
sessions_raw = out([opencode_bin, "api", "GET", "/api/session"]) if os.path.exists(opencode_bin) else ""
active_dirs = set()
active_sessions = []
now_ms = int(time.time() * 1000)
try:
    session_data = json.loads(sessions_raw) if sessions_raw.strip() else {}
except ValueError:
    session_data = {}
for item in session_data.get("data", []) if isinstance(session_data, dict) else []:
    if not isinstance(item, dict):
        continue
    timing = item.get("time") or {}
    idle = timing.get("idle")
    busy = timing.get("busy")
    updated = timing.get("updated") or timing.get("created") or 0
    # A follow-up run reuses the session record: busy becomes newer than the
    # previous idle, while outcome can still say "succeeded" from the prior
    # turn.  busy > idle (or no idle yet) is the real running signal.
    last_activity = max(updated or 0, busy or 0)
    active = bool(
        busy
        and (not idle or busy > idle)
        and last_activity >= now_ms - 6 * 3600 * 1000
    )
    if not active:
        continue
    location = ((item.get("location") or {}).get("directory") or "").rstrip("/")
    if location:
        active_dirs.add(location)
    active_sessions.append({
        "id": item.get("id", ""),
        "title": item.get("title", ""),
        "directory": location,
        "busy": busy,
        "updated": updated,
    })

windows = {}
for row in parse_tsv(panes_raw, 8):
    session, window, pane, pane_pid, command, title, path, window_name = row[:8]
    try:
        key = (session, int(window))
        pane_pid_i = int(pane_pid)
    except ValueError:
        continue
    entry = windows.setdefault(key, {"session": session, "window": key[1],
                                     "window_name": window_name, "panes": [], "opencode": False})
    pane_process = has_opencode(pane_pid_i)
    pane_path = (path or "").rstrip("/")
    pane_session = bool(pane_process and pane_path in active_dirs)
    entry["panes"].append({"index": pane, "pid": pane_pid_i, "command": command,
                           "title": title, "path": path, "opencode": pane_process,
                           "session": pane_session})
    if pane_session:
        entry["opencode"] = True

clients = []
for row in parse_tsv(clients_raw, 6):
    pid_s, tty, session, window, window_name, activity = row[:6]
    try:
        pid = int(pid_s)
        window_i = int(window)
        activity_i = int(activity or 0)
    except ValueError:
        continue
    e = env(pid)
    ssh = e.get("SSH_CONNECTION", "").split()
    ssh_client_ip = ssh[0] if len(ssh) >= 1 else ""
    ssh_client_port = int(ssh[1]) if len(ssh) >= 2 and ssh[1].isdigit() else 0
    mosh_port = 0
    mosh_pid = 0
    for item in ancestors(pid):
        if "mosh-server" in comm(item) or "mosh-server" in cmdline(item):
            ports = socket_ports(item)
            mosh_port = ports[0] if ports else 0
            mosh_pid = item
            break
    win = windows.get((session, window_i), {})
    clients.append({
        "pid": pid,
        "tty": tty,
        "session": session,
        "window": window_i,
        "window_name": window_name or win.get("window_name", ""),
        "activity": activity_i,
        "ssh_client_ip": ssh_client_ip,
        "ssh_client_port": ssh_client_port,
        "mosh_server_pid": mosh_pid,
        "mosh_port": mosh_port,
        "kitty_window_id": e.get("KITTY_WINDOW_ID", ""),
        "opencode": bool(win.get("opencode")),
        "panes": win.get("panes", []),
    })

print(json.dumps({"clients": clients, "windows": list(windows.values()),
                  "active_sessions": active_sessions}, ensure_ascii=False))
'''


@dataclass
class RemoteClient:
    pid: int
    tty: str
    session: str
    window: int
    window_name: str
    activity: int
    ssh_client_ip: str = ""
    ssh_client_port: int = 0
    mosh_server_pid: int = 0
    mosh_port: int = 0
    kitty_window_id: str = ""
    opencode: bool = False
    panes: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RemoteClient":
        return cls(
            pid=int(data.get("pid") or 0),
            tty=str(data.get("tty") or ""),
            session=str(data.get("session") or ""),
            window=int(data.get("window") or 0),
            window_name=str(data.get("window_name") or ""),
            activity=int(data.get("activity") or 0),
            ssh_client_ip=str(data.get("ssh_client_ip") or ""),
            ssh_client_port=int(data.get("ssh_client_port") or 0),
            mosh_server_pid=int(data.get("mosh_server_pid") or 0),
            mosh_port=int(data.get("mosh_port") or 0),
            kitty_window_id=str(data.get("kitty_window_id") or ""),
            opencode=bool(data.get("opencode")),
            panes=list(data.get("panes") or []),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "tty": self.tty,
            "session": self.session,
            "window": self.window,
            "window_name": self.window_name,
            "activity": self.activity,
            "ssh_client_ip": self.ssh_client_ip,
            "ssh_client_port": self.ssh_client_port,
            "mosh_server_pid": self.mosh_server_pid,
            "mosh_port": self.mosh_port,
            "kitty_window_id": self.kitty_window_id,
            "opencode": self.opencode,
            "panes": self.panes,
        }


@dataclass
class RemoteMatch:
    host: str
    session: str
    window: int
    window_name: str
    client_pid: int
    auto: bool = False
    panes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.session}:{self.window}"


@dataclass
class LocalConnections:
    connected: bool = False
    mosh_ports: set[int] = field(default_factory=set)
    ssh_ports: set[int] = field(default_factory=set)
    kitty_ids: set[str] = field(default_factory=set)


def _socket_ports(pid: int) -> set[int]:
    inodes: set[str] = set()
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
    except OSError:
        return set()
    ports: set[int] = set()
    for proto in ("tcp", "tcp6", "udp", "udp6"):
        try:
            with open(f"/proc/net/{proto}", encoding="utf-8") as fh:
                lines = fh.read().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 9 and parts[9] in inodes:
                try:
                    ports.add(int(parts[1].rsplit(":", 1)[1], 16))
                except (ValueError, IndexError):
                    pass
    return ports


class RemoteTmuxInspector:
    """Read-only remote tmux state, refreshed in a background thread."""

    def __init__(self, host: str, interval: float = 1.5, timeout: float = 6.0) -> None:
        self.host = host
        self.interval = max(0.5, interval)
        self.timeout = max(2.0, timeout)
        self._lock = threading.Lock()
        self._clients: list[RemoteClient] = []
        self._windows: list[dict[str, Any]] = []
        self._active_dirs: set[str] = set()
        self._fetched = 0.0
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._mux_cache: tuple[float, set[int]] = (0.0, set())
        self._local_cache: dict[tuple[int, str], tuple[float, LocalConnections]] = {}
        self._thread = threading.Thread(target=self._loop, name=f"remote-tmux-{host}", daemon=True)
        self._thread.start()
        self._ready.wait(3.0)

    # -- remote state ------------------------------------------------------

    def _fetch(self) -> tuple[list[RemoteClient], list[dict[str, Any]], set[str]]:
        try:
            result = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=3",
                    "-o",
                    "LogLevel=ERROR",
                    self.host,
                    "python3",
                    "-",
                ],
                input=REMOTE_SCRIPT,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(str(exc)) from exc
        if result.returncode != 0 or not result.stdout.strip():
            raise RuntimeError("remote tmux probe failed")
        try:
            data = json.loads(result.stdout)
        except ValueError as exc:
            raise RuntimeError("remote tmux probe returned invalid JSON") from exc
        clients = [RemoteClient.from_dict(item) for item in data.get("clients", []) if isinstance(item, dict)]
        windows = [item for item in data.get("windows", []) if isinstance(item, dict)]
        active_dirs = {
            str(item.get("directory", "")).rstrip("/")
            for item in data.get("active_sessions", [])
            if isinstance(item, dict) and item.get("directory")
        }
        return clients, windows, active_dirs

    def _loop(self) -> None:
        while not self._stop.is_set():
            ok = False
            try:
                clients, windows, active_dirs = self._fetch()
                ok = True
            except Exception:
                clients, windows, active_dirs = [], [], set()
            with self._lock:
                self._clients = clients
                self._windows = windows
                self._active_dirs = active_dirs
                self._fetched = time.time()
            self._ready.set()
            self._stop.wait(self.interval if ok else max(5.0, self.interval * 3))

    def snapshot(self, max_age: float = 10.0) -> list[RemoteClient]:
        with self._lock:
            if time.time() - self._fetched > max_age:
                return []
            return list(self._clients)

    def snapshot_windows(self, max_age: float = 10.0) -> list[dict[str, Any]]:
        with self._lock:
            if time.time() - self._fetched > max_age:
                return []
            return list(self._windows)

    def snapshot_active_dirs(self, max_age: float = 10.0) -> set[str]:
        with self._lock:
            if time.time() - self._fetched > max_age:
                return set()
            return set(self._active_dirs)

    @staticmethod
    def _under_suffix(path: str, suffix: str) -> bool:
        path = path.replace("\\", "/").rstrip("/").casefold()
        suffix = suffix.strip("/").casefold()
        if not suffix:
            return True
        return path == suffix or path.endswith("/" + suffix) or ("/" + suffix + "/") in path

    @classmethod
    def _pane_has_active_session(
        cls,
        pane: dict[str, Any],
        suffix: str,
        active_dirs: set[str],
    ) -> bool:
        if not pane.get("opencode"):
            return False
        path = str(pane.get("path") or "").replace("\\", "/").rstrip("/").casefold()
        if not path:
            return False
        for folder in active_dirs:
            folder = folder.replace("\\", "/").rstrip("/").casefold()
            if not folder or not cls._under_suffix(folder, suffix):
                continue
            if path == folder or path.startswith(folder + "/") or folder.startswith(path + "/"):
                return True
        return False

    def background_opencode(self, window_name: str = "tsm", path_suffix: str = "dev/tsm") -> bool:
        """An opencode session under the configured project tree."""
        active_dirs = self.snapshot_active_dirs()
        if not active_dirs:
            return False
        for window in self.snapshot_windows():
            for pane in window.get("panes", []):
                if self._pane_has_active_session(pane, path_suffix, active_dirs):
                    return True
        return False

    def close(self) -> None:
        self._stop.set()

    # -- local connection identity ----------------------------------------

    def _host_matches(self, text: str) -> bool:
        if not text:
            return False
        if re.search(r"(?<![A-Za-z0-9_.])" + re.escape(self.host) + r"(?![A-Za-z0-9_.-])", text):
            return True
        try:
            address = socket.gethostbyname(self.host)
        except OSError:
            address = ""
        return bool(address and address in text)

    def _ssh_master_ports(self) -> set[int]:
        now = time.time()
        if now - self._mux_cache[0] < 5.0:
            return self._mux_cache[1]
        ports: set[int] = set()
        for pid_name in os.listdir("/proc"):
            if not pid_name.isdigit():
                continue
            pid = int(pid_name)
            cmd = read_cmdline(pid)
            if not cmd or "[mux]" not in cmd or not self._host_matches(cmd):
                continue
            ports.update(_socket_ports(pid))
        self._mux_cache = (now, ports)
        return ports

    def local_connections(self, window: Window, max_age: float = 1.0) -> LocalConnections:
        key = (window.pid, window.title)
        now = time.time()
        cached = self._local_cache.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]

        local = LocalConnections()
        if not window.pid:
            return local
        has_ssh = False
        for pid in walk_descendants(window.pid, limit=3000):
            comm = read_comm(pid)
            cmd = read_cmdline(pid)
            blob = f"{comm} {cmd}"
            env = read_environ(pid)
            kitty_id = env.get("KITTY_WINDOW_ID", "")
            if kitty_id:
                local.kitty_ids.add(kitty_id)
            if "mosh-client" in blob:
                match = re.search(r"\|\s*\S+\s+(\d+)\s*$", cmd)
                if match and not self._host_matches(cmd):
                    continue
                local.connected = True
                if match:
                    local.mosh_ports.add(int(match.group(1)))
            elif comm == "ssh" or cmd.startswith("ssh ") or cmd.startswith("ssh:"):
                if not self._host_matches(blob):
                    continue
                has_ssh = True
                local.connected = True
                local.ssh_ports.update(_socket_ports(pid))
        if has_ssh and not local.ssh_ports:
            local.ssh_ports.update(self._ssh_master_ports())
        self._local_cache[key] = (now, local)
        return local

    # -- matching ----------------------------------------------------------

    def match(self, window: Window, target: dict[str, Any]) -> RemoteMatch | None:
        clients = self.snapshot()
        if not clients:
            return None
        local = self.local_connections(window)
        if not local.connected:
            return None

        session_re = None
        if target.get("session"):
            try:
                session_re = re.compile(str(target["session"]))
            except re.error:
                session_re = re.compile(re.escape(str(target["session"])))
        name_re = None
        if target.get("window_name"):
            try:
                name_re = re.compile(str(target["window_name"]), re.I)
            except re.error:
                name_re = re.compile(re.escape(str(target["window_name"])), re.I)
        wanted_index = target.get("window_index")

        candidates: list[RemoteClient] = []
        for client in clients:
            if session_re and not session_re.fullmatch(client.session):
                continue
            if name_re and not name_re.search(client.window_name):
                continue
            if wanted_index is not None and client.window != int(wanted_index):
                continue
            candidates.append(client)
        if not candidates:
            return None

        exact: list[RemoteClient] = []
        for client in candidates:
            if client.mosh_port and client.mosh_port in local.mosh_ports:
                exact.append(client)
            elif client.ssh_client_port and client.ssh_client_port in local.ssh_ports:
                exact.append(client)

        chosen: RemoteClient | None = None
        if exact:
            chosen = max(exact, key=lambda item: item.activity)
        else:
            kitty = [item for item in candidates if item.kitty_window_id and item.kitty_window_id in local.kitty_ids]
            if len(kitty) == 1:
                chosen = kitty[0]
            elif len(candidates) == 1:
                # Best effort for an SSH multiplexed session whose local port
                # identity cannot be recovered: there is only one view anyway.
                chosen = candidates[0]
        if not chosen:
            return None
        suffix = str(target.get("background_path_suffix") or "dev/tsm")
        active_dirs = self.snapshot_active_dirs()
        auto = any(self._pane_has_active_session(pane, suffix, active_dirs) for pane in chosen.panes)
        return RemoteMatch(
            host=self.host,
            session=chosen.session,
            window=chosen.window,
            window_name=chosen.window_name,
            client_pid=chosen.pid,
            auto=auto,
            panes=chosen.panes,
        )
