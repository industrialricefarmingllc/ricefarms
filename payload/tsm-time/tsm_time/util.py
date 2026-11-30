from __future__ import annotations

import datetime as _dt
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
from typing import Any, Iterable


def now_ts() -> float:
    return time.time()


def local_dt(ts: float | None = None) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(time.time() if ts is None else ts).astimezone()


def boot_date() -> _dt.date:
    """Local date of the current boot; the bar total is session-based."""
    try:
        with open("/proc/stat", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("btime "):
                    return local_dt(float(line.split()[1])).date()
    except (OSError, ValueError, IndexError):
        pass
    return local_dt().date()


def iso(ts: float | None = None) -> str:
    return local_dt(ts).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return _dt.datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return None


def expand_path(value: str) -> str:
    return os.path.abspath(os.path.expandvars(os.path.expanduser(value)))


def run(cmd: list[str], timeout: float = 2.0, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)


def command_output(cmd: list[str], timeout: float = 2.0, env: dict[str, str] | None = None) -> str:
    try:
        return run(cmd, timeout=timeout, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def atomic_write(path: str, text: str, mode: int = 0o644) -> None:
    """Write text to *path* without ever leaving a half-written file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=parent or None)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


# ---------------------------------------------------------------------------
# /proc helpers
# ---------------------------------------------------------------------------

def pid_exists(pid: int) -> bool:
    return bool(pid) and os.path.isdir(f"/proc/{pid}")


def _children_of(pid: int) -> list[int]:
    try:
        raw = open(f"/proc/{pid}/task/{pid}/children", encoding="utf-8").read().split()
        return [int(x) for x in raw]
    except (OSError, ValueError):
        return []


def _parent_of(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("PPid:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def walk_descendants(pid: int, limit: int = 6000) -> list[int]:
    seen: set[int] = set()
    out: list[int] = []
    stack = [pid]
    while stack and len(out) < limit:
        cur = stack.pop()
        if not cur or cur in seen:
            continue
        seen.add(cur)
        out.append(cur)
        stack.extend(_children_of(cur))
    return out


def walk_ancestors(pid: int, limit: int = 40) -> list[int]:
    out: list[int] = []
    cur = pid
    while cur and cur not in out and len(out) < limit:
        out.append(cur)
        cur = _parent_of(cur)
    return out


def read_cmdline(pid: int) -> str:
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        return ""


def read_comm(pid: int) -> str:
    try:
        return open(f"/proc/{pid}/comm", encoding="utf-8").read().strip()
    except OSError:
        return ""


def read_environ(pid: int) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        raw = open(f"/proc/{pid}/environ", "rb").read()
    except OSError:
        return out
    for pair in raw.split(b"\0"):
        if b"=" not in pair:
            continue
        key, value = pair.split(b"=", 1)
        out[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return out


def read_tty(pid: int) -> str:
    for fd in (0, 1, 2):
        try:
            tty = os.readlink(f"/proc/{pid}/fd/{fd}")
            if tty.startswith("/dev/"):
                return tty
        except OSError:
            continue
    return ""


def descendant_tty_set(pid: int) -> set[str]:
    out = set()
    for child in walk_descendants(pid):
        tty = read_tty(child)
        if tty:
            out.add(tty)
    return out


def process_has_marker(pid: int, patterns: Iterable[str], include_ancestors: bool = True) -> bool:
    """True if this process (or a descendant, or optionally an ancestor) matches."""
    pids = set(walk_descendants(pid))
    if include_ancestors:
        pids.update(walk_ancestors(pid))
    for candidate in pids:
        blob = f"{read_comm(candidate)} {read_cmdline(candidate)}"
        for pattern in patterns:
            if re.search(pattern, blob, re.I):
                return True
    return False


# ---------------------------------------------------------------------------
# text helpers
# ---------------------------------------------------------------------------

_HELIUM_SUFFIX = re.compile(
    r"\s+[–—\-]\s*(Helium|Chromium|Google Chrome|Brave|Vivaldi|Microsoft Edge)\s*$",
    re.I,
)


def norm_title(value: str | None) -> str:
    text = (value or "").strip()
    text = _HELIUM_SUFFIX.sub("", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def title_matches(left: str | None, right: str | None) -> bool:
    a, b = norm_title(left).casefold(), norm_title(right).casefold()
    if not a or not b:
        return False
    return a == b or a in b or b in a


def url_host(url: str | None) -> str:
    if not url:
        return ""
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def pretty_duration(seconds: float | int) -> str:
    seconds = max(0, int(round(seconds)))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}:{minutes:02d}"
    return f"{minutes}:{rem % 60:02d}" if seconds < 3600 else f"{hours}:{minutes:02d}"


def deep_get(data: Any, path: str, default: Any = None) -> Any:
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
