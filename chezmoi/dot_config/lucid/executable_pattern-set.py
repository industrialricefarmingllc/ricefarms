#!/usr/bin/env python3
"""Store a pattern choice with the wallpaper and apply it now.

    pattern-set.py --wallpaper-key file:/path/to/wallpaper.png --pattern flower-4
    pattern-set.py --wallpaper-key we:2816556618 --auto

The library lives under ~/.local/share/lucid/patterns/library.  The per-
wallpaper map is ~/.config/lucid/patterns/wallpapers.json; pattern.json keeps
the latest choice so a wallpaper without an entry still has a texture.  The
refresh script rebuilds the live tile after every change, and also consults
the map when the wallpaper changes.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

HOME = Path(os.environ.get("HOME", Path.home()))
LIB = HOME / ".local/share/lucid/patterns/library"
CONFIG = HOME / ".config/lucid/pattern.json"
MAP = HOME / ".config/lucid/patterns/wallpapers.json"
LAST = HOME / ".cache/skwd-wall-v2/last-applied.json"
REFRESH = HOME / ".config/lucid/pattern-refresh.sh"


def current_key() -> str:
    doc = read(LAST, {})
    any = doc.get("any") or doc.get("landscape") or doc.get("portrait") or {}
    if not isinstance(any, dict):
        return ""
    if String_(any.get("type")) == "we" and String_(any.get("we_id")) != "":
        return "we:" + String_(any.get("we_id"))
    if String_(any.get("path")) != "":
        return "file:" + String_(any.get("path"))
    return ""


def String_(value) -> str:
    return "" if value is None else str(value)


def read(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def apply_choice(pattern_id: str, commit: bool = True) -> dict:
    meta = read(LIB / pattern_id / "meta.json", {})
    if not meta:
        raise SystemExit(f"pattern-set: no library entry {pattern_id!r}")
    if pattern_id == "none":
        config = read(CONFIG, {})
        config.update({
            "enabled": False,
            "provider": "library",
            "source": "",
            "patternId": "none",
            "pinned": True,
            "aspect": 1.0,
            "seam": "none",
            "opacity": 0.0,
            "intensity": config.get("intensity") or 1.0,
        })
        if commit:
            write(CONFIG, config)
        return {
            "id": "none",
            "aspect": 1.0,
            "scale": config.get("scale") or 320,
            "opacity": 0.0,
        }
    tile = meta.get("tile") or {}
    width = float(tile.get("width") or 1)
    height = float(tile.get("height") or 1)
    defaults = meta.get("defaults") or {}

    config = read(CONFIG, {})
    config.update({
        "enabled": True,
        "provider": "library",
        "source": str(LIB / pattern_id / "pattern.svg"),
        "patternId": pattern_id,
        "pinned": True,
        "aspect": round(width / height, 6) if height else 1.0,
        "seam": "none",
        "colour": config.get("colour") or "primary",
        "scale": config.get("scale") or defaults.get("scale") or 320,
        "opacity": config.get("opacity") or defaults.get("opacity") or 0.2,
        "intensity": config.get("intensity") or 1.0,
    })
    if commit:
        write(CONFIG, config)
    return {
        "id": pattern_id,
        "aspect": config["aspect"],
        "scale": config["scale"],
        "opacity": config["opacity"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallpaper-key", required=True)
    ap.add_argument("--pattern", default="")
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--defer", action="store_true",
                    help="store the map entry without applying it to the current wallpaper")
    args = ap.parse_args()

    key = args.wallpaper_key.strip()
    if not key:
        raise SystemExit("pattern-set: empty wallpaper key")

    mapping = read(MAP, {})
    # A deferred pick for the wallpaper that is already on screen should apply
    # now; QML's key can lag a fresh apply by one file read.
    defer = args.defer and key != current_key()
    if args.auto:
        mapping.pop(key, None)
        write(MAP, mapping)
    else:
        if not args.pattern:
            raise SystemExit("pattern-set: --pattern or --auto required")
        # Map first: the config write wakes the path unit, and it must see the
        # new entry when it rebuilds the tile.
        entry = apply_choice(args.pattern, commit=False)
        mapping[key] = entry
        write(MAP, mapping)
        if not defer:
            apply_choice(args.pattern, commit=True)

    if not defer and REFRESH.exists():
        subprocess.run([str(REFRESH)], check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
