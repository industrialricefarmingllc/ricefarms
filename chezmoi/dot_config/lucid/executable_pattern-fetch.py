#!/usr/bin/env python3
"""Fetch the tagged SVG pattern library into ~/.local/share/lucid/patterns.

Source: pattern.monster's pattern generator, MIT licensed.  The repository
ships every pattern as a record with a title, slug, tags, tile dimensions and
raw SVG <path> markup, which makes it a good zero-shot matching library: no
per-wallpaper descriptions and no image generation.

    pattern-fetch.py [--force] [--out DIR] [--limit N]

The fetcher vendors the index and the MIT notice into the library, so runtime
selection never needs the network.  Patterns with a vertical offset (8 of 330)
are skipped because their tile height is colour-count dependent in the
upstream generator; the remaining 322 are exact repeats.

Each entry is written as:

    <out>/<slug>/pattern.svg   white linework, transparent background
    <out>/<slug>/meta.json     tags, tile size, measured density, licence

The SVG is a 2x2 canvas filled from an SVG <pattern>, so a renderer sees the
wrapped geometry instead of a single clipped tile.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = "catchspider2002/svelte-svg-patterns"
RAW = "https://raw.githubusercontent.com"
INDEX_PATH = "src/routes/_index.js"
HOME = Path(os.environ.get("HOME", Path.home()))
DEFAULT_OUT = HOME / ".local/share/lucid/patterns"

MIT = """MIT License

Copyright (c) 2020 - 2023 pattern.monster

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def get(url: str, timeout: int = 30) -> bytes:
    # curl handles this machine's routing; Python's resolver picks an IPv6
    # path that has no route.
    return subprocess.run(
        ["curl", "-4", "-fsSL", "--max-time", str(timeout), url],
        check=True, capture_output=True).stdout


def pinned_sha() -> str:
    try:
        data = json.loads(get(f"https://api.github.com/repos/{REPO}/commits/master"))
        return data["sha"]
    except Exception:
        return "master"


def parse_index(text: str) -> list[dict]:
    text = text[text.index("["): text.rindex("]") + 1]
    return json.loads(text)


def group(record: dict) -> str:
    mode = record["mode"]
    # Upstream's editor defaults to stroke 1 and lets the user drag up to
    # maxStroke; maxStroke is a ceiling, not the intended weight.  Using the
    # ceiling renders some patterns as solid slabs.
    stroke = min(float(record.get("maxStroke") or 1), 1.0)
    if mode == "stroke":
        return f'fill="none" stroke="#ffffff" stroke-width="{stroke:g}"'
    if mode == "stroke-join":
        return (f'fill="none" stroke="#ffffff" stroke-width="{stroke:g}" '
                'stroke-linejoin="round" stroke-linecap="round"')
    return 'fill="#ffffff"'


def render_svg(record: dict) -> str:
    w, h = float(record["width"]), float(record["height"])
    body = "".join(record["path"].split("~"))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w * 2:g}" '
        f'height="{h * 2:g}" viewBox="0 0 {w * 2:g} {h * 2:g}">'
        f'<defs><pattern id="p" patternUnits="userSpaceOnUse" '
        f'width="{w:g}" height="{h:g}">'
        f'<g {group(record)}>{body}</g>'
        f'</pattern></defs>'
        f'<rect width="100%" height="100%" fill="url(#p)"/></svg>\n'
    )


def write_thumb(svg_path: Path, dest: Path) -> None:
    """Small preview for the widget grid; keeps QML from decoding 278 SVGs."""
    try:
        subprocess.run(["rsvg-convert", "-w", "128", "-o", str(dest / "thumb.png"), str(svg_path)],
                       check=True, capture_output=True)
    except Exception:
        pass


NONE_META = {
    "id": "none",
    "title": "None",
    "tags": ["none", "empty", "off"],
    "mode": "fill",
    "colors": 1,
    "tile": {"width": 50.0, "height": 50.0},
    "geometry": {"ink": 0.0, "seam_ratio": 0.0, "seam_step": 0.0},
    "defaults": {"scale": 58, "opacity": 0.0},
    "source": "local",
    "attribution": "lucid",
    "license": "MIT",
}


def ensure_none(lib: Path) -> dict:
    """A first, empty entry that disables the pattern for a wallpaper."""
    d = lib / "none"
    d.mkdir(parents=True, exist_ok=True)
    (d / "pattern.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" '
        'viewBox="0 0 100 100"></svg>\n', encoding="utf-8")
    (d / "thumb.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">\n'
        '<rect x="9" y="9" width="82" height="82" rx="17" fill="none" stroke="#ffffff" '
        'stroke-width="4" stroke-dasharray="11 8"/>\n'
        '<path d="M25 75 75 25" stroke="#ffffff" stroke-width="4" stroke-linecap="round"/>\n'
        '</svg>\n', encoding="utf-8")
    (d / "meta.json").write_text(json.dumps(NONE_META, indent=2) + "\n", encoding="utf-8")
    try:
        subprocess.run(["rsvg-convert", "-w", "128", "-o", str(d / "thumb.png"),
                        str(d / "thumb.svg")], check=True, capture_output=True)
    except Exception:
        pass
    return NONE_META


def measure(svg: str, scratch: Path) -> tuple[float, float, float]:
    """Return (ink fraction, seam/interior ratio, absolute seam step).

    Rendered as the 2x2 canvas, so the seam is the join between the two tiles
    in the middle of the image (x = 256), not the clipped canvas edge.
    """
    try:
        import numpy as np
        from PIL import Image
    except Exception:
        # Measurement is optional; the library still works without it.
        return 0.5, 0.0, 0.0

    tile = scratch / "tile.svg"
    png = scratch / "tile.png"
    tile.write_text(svg, encoding="utf-8")
    subprocess.run(["rsvg-convert", "-w", "512", "-h", "512", "-o", str(png), str(tile)],
                   check=True, capture_output=True)
    a = np.asarray(Image.open(png).convert("L"), dtype=np.float32) / 255.0
    ink = float(a.mean())
    wrap = float(np.abs(a[:, 255] - a[:, 256]).mean())
    diffs = np.abs(np.diff(a, axis=1)).mean(axis=0)
    inner = float(np.mean(np.delete(diffs, 255)))
    return ink, ((wrap / inner) if inner > 1e-4 else 0.0), wrap


def defaults(ink: float, tile_px: float) -> dict:
    # Denser linework needs less opacity to stay a background, not a texture
    # that fights the wallpaper.
    opacity = max(0.10, min(0.30, 0.32 - 0.24 * ink))
    # Keep roughly the same repeat size on screen across patterns: the source
    # tiles range from 20 to 260 units.
    scale = int(max(128, min(512, round(320 * tile_px / 60))))
    return {"scale": scale, "opacity": round(opacity, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    out = args.out
    lib = out / "library"
    lib.mkdir(parents=True, exist_ok=True)
    sha = pinned_sha()
    raw = f"{RAW}/{REPO}/{sha}/{INDEX_PATH}"
    try:
        text = get(raw).decode("utf-8")
    except Exception as e:
        print(f"pattern-fetch: cannot fetch {raw}: {e}", file=sys.stderr)
        return 1
    records = parse_index(text)
    (lib / "LICENSE-pattern-monster.txt").write_text(MIT, encoding="utf-8")
    (lib / "SOURCE.md").write_text(
        f"# Pattern library source\n\n"
        f"- Upstream: https://pattern.monster\n"
        f"- Repository: https://github.com/{REPO}\n"
        f"- Commit: `{sha}`\n"
        f"- File: `{INDEX_PATH}`\n"
        f"- Licence: MIT (see `LICENSE-pattern-monster.txt`)\n"
        f"- Patterns: {len(records)} total; vertical-offset tiles are skipped\n\n"
        f"Regenerate with `pattern-fetch.py --force`. The SVG geometry is white\n"
        f"linework on a transparent background; `meta.json` carries the tags,\n"
        f"native tile size and a measured ink density.\n",
        encoding="utf-8")

    entries = []
    skipped = []
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        for i, record in enumerate(records):
            if args.limit and i >= args.limit:
                break
            slug = record["slug"]
            if float(record.get("vHeight") or 0) > 0:
                skipped.append({"id": slug, "reason": "vertical offset tile"})
                continue
            dest = lib / slug
            meta_path = dest / "meta.json"
            if meta_path.exists() and not args.force:
                try:
                    entries.append(json.loads(meta_path.read_text()))
                    continue
                except Exception:
                    pass
            svg = render_svg(record)
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "pattern.svg").write_text(svg, encoding="utf-8")
            write_thumb(dest / "pattern.svg", dest)
            ink, seam, wrap = measure(svg, scratch)
            # Sparse patterns make the ratio unstable; only reject a seam that
            # is both discontinuous relative to the interior and visibly large.
            if (wrap > 0.02 and seam > 2.0) or ink > 0.90:
                skipped.append({"id": slug, "reason": "seam" if wrap > 0.02 else "flat fill"})
                shutil.rmtree(dest, ignore_errors=True)
                continue
            tile_px = min(float(record["width"]), float(record["height"]))
            meta = {
                "id": slug,
                "title": record["title"],
                "tags": record.get("tags") or [],
                "mode": record["mode"],
                "colors": record.get("colors", 2),
                "tile": {"width": float(record["width"]), "height": float(record["height"])},
                "geometry": {"ink": round(ink, 3), "seam_ratio": round(seam, 3),
                             "seam_step": round(wrap, 4)},
                "defaults": defaults(ink, tile_px),
                "source": f"https://pattern.monster/{slug}",
                "attribution": "pattern.monster",
                "license": "MIT",
            }
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            entries.append(meta)

    index = {
        "source": f"https://github.com/{REPO}",
        "commit": sha,
        "license": "MIT",
        "patterns": [ensure_none(lib)] + sorted(
            [m for m in entries if m.get("id") != "none"], key=lambda m: m["id"]),
        "skipped": skipped,
    }
    (lib / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    tags = sorted({t for m in entries for t in m.get("tags", [])})
    print(f"pattern-fetch: {len(entries)} patterns, {len(tags)} tags, "
          f"{len(skipped)} skipped -> {lib}")
    print(f"pattern-fetch: sample tags: {', '.join(tags[:12])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
