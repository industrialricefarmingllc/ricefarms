from __future__ import annotations

import copy
import json
import os
from typing import Any

from .util import atomic_write, deep_merge, expand_path


DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    # Five minutes, as requested.  A session stops at last_interaction + grace
    # unless a neutral window (e.g. the tsm tmux window 0) is what is focused.
    "grace_seconds": 300,
    # A session only becomes eligible once its interactions span at least this
    # long; the waiting time is included once it passes the gate.
    "eligibility_seconds": 5,
    # Focusing an unrelated window keeps the session running for this long
    # before it stops; a valid/neutral window cancels this timeout.
    "cancel_timeout_seconds": 5,
    "poll_seconds": 1.0,
    "status_seconds": 1.0,
    # How often to scan all windows for "is a tracked target open?"  This only
    # controls the bar chip's visibility, not time accounting.
    "presence_seconds": 3.0,
    "flush_seconds": 15.0,
    # Sessions separated by less than this are written as one range.
    "merge_gap_seconds": 60,
    # Any accumulated session shorter than this is ignored by the engine.
    "min_session_seconds": 5,
    "data_dir": "~/.local/share/tsm-time",
    "time_file": "~/.local/share/tsm-time/time.txt",
    "status_file": "~/.local/share/tsm-time/status.json",
    "state_file": "~/.local/share/tsm-time/state.json",
    # Diagnostic only: one line per source interval, including overlapping
    # background sources.  Never used when summing time.
    "source_log_file": "~/.local/share/tsm-time/sources.log",
    # Day progress notes; mirrored onto the latest time range in time.txt.
    "progress_file": "~/.local/share/tsm-time/progress.json",
    # Windows that neither contribute time nor cancel a session in progress.
    # The shell's own surfaces (bar, launcher ghosts, panels) should not break
    # a session just because you clicked the bar.
    "neutral": {
        "class_regex": [
            r"^org\.quickshell$",
            # Local kitty windows are resting places, not cancellations.  A
            # target kitty window (the remote tsm window) still matches its
            # target before this fallback.
            r"^kitty$",
        ],
        "title_regex": [
            r"^lucid-",
        ],
    },
    # Optional compatibility switches.  Leave these alone unless a source is
    # unavailable and you want a degraded fallback.
    "fallbacks": {
        # If /dev/input cannot be opened, treat focus as interaction.  This is
        # less accurate (it counts while you read), so it is off by default.
        "focus_is_interaction": False,
        # If Helium has no DevTools port, match its window title instead of URL.
        "browser_title": True,
    },
    "targets": [
        {
            "id": "zed-tsm",
            "label": "Zed · tsm/web + tsm/invoicer",
            "type": "zed",
            "class_regex": r"^(dev\.zed\.Zed.*|zed|zed-editor)$",
            "projects": ["tsm/web", "tsm/invoicer"],
            "requires_interaction": True,
        },
        {
            "id": "remote-tmux-tsm",
            "label": "dev tmux · tsm window",
            "type": "remote_tmux",
            "host": "dev",
            "class_regex": "^kitty$",
            "window_name": r"^tsm$",
            # An opencode process in the active tsm window counts without input.
            "requires_interaction": True,
            # ...and keeps counting even when another window is focused.
            "background_opencode": True,
            "background_window_name": "tsm",
            "background_path_suffix": "dev/tsm",
        },
        {
            "id": "remote-tmux-zero",
            "label": "dev tmux · window 0 (neutral)",
            "type": "remote_tmux",
            "host": "dev",
            "class_regex": "^kitty$",
            "window_index": 0,
            "neutral": True,
            # Window 0 does not add time, but the tsm context is still open;
            # keep the bar counter visible while it is the only tsm window.
            "presence": True,
        },
        {
            "id": "discord-4",
            "label": "Discord 4",
            "type": "process",
            "class_regex": r"^discord$",
            "env": {
                "DISCORD_USER_DATA_DIR": "~/.config/discord-alt3",
            },
            "requires_interaction": True,
        },
        {
            "id": "slack",
            "label": "Slack",
            "type": "browser",
            "url_regex": r"^https?://([^/]+\.)?(app\.)?slack\.com(/|$)",
            # The locally installed PWA is this web-app id.  This keeps the
            # target working if the DevTools port is unavailable.
            "class_regex": r"^crx_dahmocpndepadpcmdalgamopimngdgin$",
            "title_regex": r"\bSlack\b",
            "requires_interaction": True,
        },
        {
            "id": "helium-tsm",
            "label": "Helium · tradeskillmaster / tsm.localhost",
            "type": "browser",
            "url_regex": r"^https?://([^/]*\.)?(tradeskillmaster\.[^/]+|tsm\.localhost(?::\d+)?)(/|$)",
            "title_regex": r"TradeSkillMaster",
            "requires_interaction": True,
        },
        {
            "id": "helium-github-reoquitous",
            "label": "Helium · GitHub (reoquitous)",
            "type": "browser",
            "github_user": "reoquitous",
            "requires_interaction": True,
        },
        {
            "id": "helium-google-reo",
            "label": "Helium · Google (reo@tradeskillmaster.com)",
            "type": "browser",
            "google_service": True,
            "google_email": "reo@tradeskillmaster.com",
            "requires_interaction": True,
        },
    ],
}


def default_config_path() -> str:
    return expand_path("~/.config/tsm-time/config.json")


def _prepare(config: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(config)
    out["data_dir"] = expand_path(str(out.get("data_dir", "~/.local/share/tsm-time")))
    for key in ("time_file", "status_file", "state_file", "source_log_file", "progress_file"):
        if not out.get(key):
            out[key] = os.path.join(out["data_dir"], os.path.basename(DEFAULT_CONFIG[key]))
        out[key] = expand_path(str(out[key]))
    for target in out.get("targets", []):
        for key, value in (target.get("env") or {}).items():
            target["env"][key] = expand_path(str(value))
        for project in target.get("projects", []) or []:
            if isinstance(project, dict):
                project["path"] = expand_path(str(project.get("path", "")))
    return out


def load_config(path: str | None = None) -> dict[str, Any]:
    path = expand_path(path or default_config_path())
    if not os.path.exists(path):
        write_default_config(path)
        return _prepare(copy.deepcopy(DEFAULT_CONFIG))

    try:
        with open(path, encoding="utf-8") as fh:
            user = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"tsm-time: cannot read {path}: {exc}") from exc

    merged = deep_merge(DEFAULT_CONFIG, user if isinstance(user, dict) else {})
    # A user who supplies targets means exactly those targets (do not silently
    # append the built-in ones).
    if isinstance(user, dict) and "targets" in user:
        merged["targets"] = user["targets"]
    return _prepare(merged)


def write_default_config(path: str | None = None) -> str:
    path = expand_path(path or default_config_path())
    atomic_write(path, json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + "\n")
    return path
