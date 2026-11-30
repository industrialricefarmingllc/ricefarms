from __future__ import annotations

import glob
import logging
import os
import re
import select
import struct
import time
from dataclasses import dataclass

LOG = logging.getLogger(__name__)

EVENT = struct.Struct("llHHi")  # struct input_event on 64-bit Linux
EV_KEY, EV_REL, EV_ABS = 1, 2, 3


@dataclass
class InputBatch:
    first: float | None = None
    last: float | None = None
    count: int = 0

    @property
    def any(self) -> bool:
        return self.count > 0

    def add(self, ts: float) -> None:
        self.first = ts if self.first is None else min(self.first, ts)
        self.last = ts if self.last is None else max(self.last, ts)
        self.count += 1


class InputMonitor:
    """Reads all readable /dev/input/event* devices.

    Hyprland does not expose input events over its IPC socket, so this is the
    direct, compositor-independent source.  The user is in the ``input`` group
    on this machine, which is what makes it work without root.
    """

    def __init__(self) -> None:
        self.fds: dict[int, str] = {}
        self.buffers: dict[int, bytearray] = {}
        self.failed: set[str] = set()
        self.last_open_attempt = 0.0
        self.open_devices()

    @staticmethod
    def _wanted_devices() -> set[str] | None:
        """Only keyboards, pointers and touch/tablet devices.

        Reading every event node would also read a gamepad's drifting axes as
        "interaction".  /proc/bus/input/devices tells us which event nodes
        belong to a keyboard/mouse/touch device without needing libinput.
        """
        try:
            with open("/proc/bus/input/devices", encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            return None
        wanted: set[str] = set()
        blocks = re.split(r"\n\s*\n", text)
        for block in blocks:
            name_match = re.search(r'^N: Name="([^"]*)"', block, re.M)
            handlers_match = re.search(r"^H: Handlers=(.*)$", block, re.M)
            if not name_match or not handlers_match:
                continue
            name = name_match.group(1).lower()
            handlers = handlers_match.group(1).lower()
            is_pointer = "mouse" in handlers or "touchpad" in handlers
            is_keyboard = "kbd" in handlers or "keyboard" in name
            is_touch = any(word in name for word in ("touch", "stylus", "tablet", "pen"))
            if not (is_pointer or is_keyboard or is_touch):
                continue
            for event in re.findall(r"\bevent(\d+)\b", handlers):
                wanted.add(f"/dev/input/event{event}")
        return wanted or None

    def open_devices(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self.last_open_attempt < 30:
            return
        self.last_open_attempt = now
        wanted = self._wanted_devices()
        paths = sorted(glob.glob("/dev/input/event*"))
        if wanted is not None:
            paths = [path for path in paths if path in wanted]
        for path in paths:
            if any(existing == path for existing in self.fds.values()):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            self.fds[fd] = path
            self.buffers[fd] = bytearray()
        if not self.fds:
            LOG.warning("no readable keyboard/pointer /dev/input/event* devices; interaction will be focus-only")

    @property
    def available(self) -> bool:
        return bool(self.fds)

    def _event_time(self, tv_sec: int, tv_usec: int) -> float:
        value = float(tv_sec) + float(tv_usec) / 1_000_000.0
        # input_event time is normally CLOCK_REALTIME.  Be forgiving if a
        # kernel/driver hands us monotonic time instead.
        if abs(value - time.time()) > 86400:
            return time.time()
        return value

    @staticmethod
    def _is_interaction(kind: int, code: int, value: int) -> bool:
        if kind == EV_KEY:
            # 1 = press, 2 = autorepeat; releases are not activity.
            return value in (1, 2)
        if kind == EV_REL:
            # Wheel, horizontal wheel and relative pointer motion.
            return value != 0
        if kind == EV_ABS:
            # Touch, tablet, joystick.
            return True
        return False

    def poll(self) -> InputBatch:
        batch = InputBatch()
        # Cheap unless 30 seconds have passed; this is also how hot-plugged
        # keyboards/pointers join without restarting the daemon.
        self.open_devices()
        if not self.fds:
            return batch

        try:
            readable, _, _ = select.select(list(self.fds), [], [], 0)
        except (OSError, ValueError):
            self.close()
            return batch

        for fd in readable:
            path = self.fds.get(fd, "")
            try:
                chunk = os.read(fd, EVENT.size * 128)
            except BlockingIOError:
                continue
            except OSError:
                self._drop(fd)
                continue
            if not chunk:
                continue
            buf = self.buffers.setdefault(fd, bytearray())
            buf.extend(chunk)
            usable = len(buf) - (len(buf) % EVENT.size)
            for offset in range(0, usable, EVENT.size):
                tv_sec, tv_usec, kind, code, value = EVENT.unpack_from(buf, offset)
                if self._is_interaction(kind, code, value):
                    batch.add(self._event_time(tv_sec, tv_usec))
            del buf[:usable]
            if len(buf) > EVENT.size * 512:
                del buf[:]

        return batch

    def _drop(self, fd: int) -> None:
        path = self.fds.pop(fd, "")
        self.buffers.pop(fd, None)
        try:
            os.close(fd)
        except OSError:
            pass
        if path:
            self.failed.add(path)

    def close(self) -> None:
        for fd in list(self.fds):
            try:
                os.close(fd)
            except OSError:
                pass
        self.fds.clear()
        self.buffers.clear()
        self.last_open_attempt = 0.0
