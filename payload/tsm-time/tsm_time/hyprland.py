from __future__ import annotations

import glob
import json
import os
import shutil
from typing import Any

from .model import Window
from .util import command_output


class Hyprland:
    def __init__(self) -> None:
        self.binary = shutil.which("hyprctl") or "hyprctl"
        self.env = os.environ.copy()
        self._signature = ""

    def _runtime_dir(self) -> str:
        return self.env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"

    def _candidate_sockets(self) -> list[str]:
        pattern = os.path.join(self._runtime_dir(), "hypr", "*", ".socket.sock")
        return sorted(glob.glob(pattern), key=lambda p: os.path.getmtime(p), reverse=True)

    def ensure_instance(self) -> bool:
        current = self.env.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        if current:
            sock = os.path.join(self._runtime_dir(), "hypr", current, ".socket.sock")
            if os.path.exists(sock):
                self._signature = current
                return True

        candidates = self._candidate_sockets()
        if not candidates:
            return False
        signature = os.path.basename(os.path.dirname(candidates[0]))
        self.env["HYPRLAND_INSTANCE_SIGNATURE"] = signature
        self._signature = signature
        return True

    def _run_json(self, args: list[str]) -> Any:
        if not self.ensure_instance():
            return None
        try:
            raw = command_output([self.binary] + args, timeout=2.0, env=self.env)
        except Exception:
            return None
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def active_window(self) -> Window | None:
        data = self._run_json(["activewindow", "-j"])
        if not isinstance(data, dict):
            return None
        return Window.from_hypr(data)

    def clients(self) -> list[Window]:
        data = self._run_json(["clients", "-j"])
        if not isinstance(data, list):
            return []
        out: list[Window] = []
        for item in data:
            window = Window.from_hypr(item if isinstance(item, dict) else None)
            if window:
                out.append(window)
        return out

    def ok(self) -> bool:
        return bool(self._run_json(["version", "-j"]) or self.ensure_instance())
