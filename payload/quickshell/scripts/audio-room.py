#!/usr/bin/env python3
"""Route the other playback streams through PipeWire's 'Lucid room' filter.

The filter chain daemon (filter-chain.service, 50-lucid-room.conf) provides a
sink named lucid_room with a 650 Hz lowpass. While it is in use the original
sink of every moved stream is remembered here, so ducking can be undone after
a shell restart as well.
"""

import json
import pathlib
import subprocess
import sys

ROOM = "lucid_room"
STATE = pathlib.Path.home() / ".local/state/lucid-gate/audio-room.json"
# never route the lesson itself or the keyboard clicker
SKIP = ("quickshell", "qs-web", "qtwebengine", "duolingo", "buckle")


def pactl_json(*args):
    try:
        out = subprocess.run(
            ["pactl", "-f", "json", *args], capture_output=True, text=True, timeout=5
        ).stdout
        return json.loads(out or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def sinks():
    return {s.get("index"): s.get("name") for s in pactl_json("list", "sinks")}


def app_of(item):
    props = item.get("properties", {})
    return (
        str(props.get("application.name", ""))
        + "|"
        + str(props.get("application.process.binary", ""))
    ).lower()


def load_state():
    try:
        value = json.loads(STATE.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state) + "\n")


def duck():
    names = sinks()
    if ROOM not in names.values():
        return 0
    state = load_state()
    moved = 0
    for item in pactl_json("list", "sink-inputs"):
        app = app_of(item)
        if any(skip in app for skip in SKIP):
            continue
        index = item.get("index")
        current = names.get(item.get("sink"))
        if index is None or current is None or current == ROOM:
            continue
        state[str(index)] = current
        subprocess.run(
            ["pactl", "move-sink-input", str(index), ROOM],
            capture_output=True,
            timeout=5,
        )
        moved += 1
    save_state(state)
    return moved


def unduck():
    state = load_state()
    for index, sink in state.items():
        subprocess.run(
            ["pactl", "move-sink-input", str(index), str(sink)],
            capture_output=True,
            timeout=5,
        )
    save_state({})
    return len(state)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("duck", "unduck"):
        print("usage: audio-room.py duck|unduck", file=sys.stderr)
        return 2
    print(duck() if sys.argv[1] == "duck" else unduck())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
