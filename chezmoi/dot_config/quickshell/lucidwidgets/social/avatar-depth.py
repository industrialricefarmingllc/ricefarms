#!/usr/bin/env python3
"""Prepare a square avatar and its depth map for the spatial mesh.

The QML side asks for one avatar at a time. This script downloads it, crops it
to a square, asks the existing depth engine for a depth map, and writes the
circular matte + transparent background the mesh renderer needs. Everything is
cached by URL/size/model so switching back to a person is instant.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw


def fail(message: str) -> int:
    print(json.dumps({"ok": False, "error": str(message)}))
    return 0


def download(url: str, target: Path) -> None:
    if url.startswith("file://"):
        target.write_bytes(Path(url[7:]).read_bytes())
        return
    request = urllib.request.Request(url, headers={"User-Agent": "lucid-avatar/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        target.write_bytes(response.read())


def circular_matte(size: int, target: Path) -> None:
    # The avatar clip is the shell's squircle (smoothing 0.5 -> exponent 4),
    # not a circle. A circle matte leaves the squircle corners to the flat
    # image and reads as a circle sitting inside the outline.
    import numpy as np

    big = max(64, size * 4)
    y, x = np.mgrid[-1:1:complex(big), -1:1:complex(big)]
    mask = (np.abs(x) ** 4 + np.abs(y) ** 4) <= 1.0
    image = Image.fromarray((mask * 255).astype(np.uint8), mode="L")
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    image.save(target)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--size", type=int, default=256)
    parser.add_argument("--model", default="da3-mono")
    parser.add_argument("--cache", default="")
    parser.add_argument("--engine", default="")
    args = parser.parse_args()

    url = str(args.url or "").strip()
    if not url:
        return fail("no avatar URL")
    size = max(64, min(512, int(args.size or 256)))
    cache_root = Path(args.cache or (Path.home() / ".cache/quickshell/lucid-avatar-depth"))
    key = hashlib.sha256(f"{url}\n{size}\n{args.model}".encode()).hexdigest()
    directory = cache_root / key
    directory.mkdir(parents=True, exist_ok=True)
    source_path = directory / "source.png"
    depth_path = directory / "depth.png"
    matte_path = directory / "matte.png"
    background_path = directory / "background.png"

    if not source_path.is_file():
        raw_path = directory / "download"
        try:
            download(url, raw_path)
            with Image.open(raw_path) as opened:
                image = opened.convert("RGB")
            side = min(image.width, image.height)
            left = (image.width - side) // 2
            top = (image.height - side) // 2
            image = image.crop((left, top, left + side, top + side))
            image = image.resize((size, size), Image.Resampling.LANCZOS)
            image.save(source_path)
            raw_path.unlink(missing_ok=True)
        except Exception as error:
            return fail(f"download: {error}")

    # Regenerate the matte on every run: it is cheap, and a cached circle from
    # an older build must not keep cutting the squircle avatar into a circle.
    circular_matte(size, matte_path)
    if not background_path.is_file():
        Image.new("RGBA", (1, 1), (0, 0, 0, 0)).save(background_path)

    if not depth_path.is_file():
        engine = Path(args.engine or (Path(__file__).resolve().parents[2]
            / "luciddocks" / "depth-engine.py"))
        if not engine.is_file():
            return fail(f"depth engine not found at {engine}")
        try:
            result = subprocess.run(
                [sys.executable, str(engine), "--image", str(source_path),
                 "--model", str(args.model)],
                capture_output=True, text=True, timeout=300,
                env={**os.environ, "OMP_NUM_THREADS": "4"},
            )
            value = json.loads(result.stdout or "{}")
            if not value.get("ok"):
                return fail(value.get("error") or "depth engine failed")
            generated = Path(str(value.get("depth") or ""))
            if not generated.is_file():
                return fail("depth engine produced no file")
            depth_path.write_bytes(generated.read_bytes())
        except Exception as error:
            return fail(f"depth: {error}")

    print(json.dumps({
        "ok": True,
        "image": str(source_path),
        "depth": str(depth_path),
        "matte": str(matte_path),
        "background": str(background_path),
        "width": size,
        "height": size,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
