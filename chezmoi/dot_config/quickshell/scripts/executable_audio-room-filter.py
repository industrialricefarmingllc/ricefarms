#!/usr/bin/env python3
"""Sweep the 'Lucid room' lowpass cutoff instead of switching it abruptly.

Usage: audio-room-filter.py <freq> [duration-ms]
With no duration the cutoff is set at once (used to make the filter
transparent before routing streams through it).
"""

import json
import math
import subprocess
import sys
import time

TRANSPARENT = 20000.0
# half the strength of the old 650 Hz room: one octave brighter
DUCK = 1300.0
ROOM = "lucid_room"


def node_id():
    try:
        out = subprocess.run(
            ["pw-dump"], capture_output=True, text=True, timeout=5
        ).stdout
        dump = json.loads(out or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    for obj in dump:
        props = obj.get("info", {}).get("props", {})
        if props.get("node.name") == ROOM:
            return obj.get("id")
    return None


def set_freq(node, hz):
    subprocess.run(
        [
            "pw-cli",
            "set-param",
            str(node),
            "Props",
            '{ params = [ "roomLowpass:Freq", %.2f ] }' % hz,
        ],
        capture_output=True,
        timeout=5,
    )


def main():
    if len(sys.argv) < 2:
        print("usage: audio-room-filter.py <freq> [duration-ms]", file=sys.stderr)
        return 2
    try:
        target = max(20.0, float(sys.argv[1]))
        duration = max(0, int(sys.argv[2])) / 1000.0 if len(sys.argv) > 2 else 0.0
    except ValueError:
        return 2
    node = node_id()
    if node is None:
        return 1
    if duration <= 0:
        set_freq(node, target)
        return 0

    # a frequency sweep is exponential to the ear
    start = DUCK if target >= 10000.0 else TRANSPARENT
    steps = max(6, int(duration / 0.035))
    for i in range(steps + 1):
        t = i / steps
        hz = math.exp(math.log(start) * (1 - t) + math.log(target) * t)
        set_freq(node, hz)
        time.sleep(duration / steps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
