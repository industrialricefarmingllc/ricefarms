#!/usr/bin/env python3
"""Tint a monochrome seamless motif with the current palette and rasterize it.

The motif is expected to be a transparent SVG whose visible geometry uses
#ffffff / currentColor.  The output is a transparent, palette-coloured SVG and
a 512x512 power-of-two PNG for Image.Tile in Quickshell.

    pattern-tint.py --motif default.svg --palette matugen.json --out DIR
"""
import argparse
import json
import os
import re
import subprocess
import sys


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_spec(png_path, out_dir):
    """Bake a specular map from the pattern's coverage.

    The liquid-glass rim uses a diagonal light at 0.5 + 25 deg from the edge
    normal (about 36 deg above horizontal, from the top right).  Treat the
    pattern alpha as a shallow embossed height field and store the response at
    that direction, so the shader only has to sample a map.
    """
    try:
        import numpy as np
        from PIL import Image, ImageFilter
    except Exception:
        return
    try:
        im = Image.open(png_path).convert("RGBA")
        height = im.getchannel("A").filter(ImageFilter.GaussianBlur(1.0))
        h = np.asarray(height, dtype=np.float32) / 255.0
        # Wrap gradients: the tile repeats, so the outer edge is a seam and not
        # a real silhouette.
        gx = (np.roll(h, -1, axis=1) - np.roll(h, 1, axis=1)) * 0.5
        gy = (np.roll(h, -1, axis=0) - np.roll(h, 1, axis=0)) * 0.5
        bump = 4.0
        n = np.dstack((-gx * bump, -gy * bump, np.ones_like(h)))
        n /= np.linalg.norm(n, axis=2, keepdims=True) + 1e-6
        light = np.array([0.805, -0.593, 0.62], dtype=np.float32)
        light /= np.linalg.norm(light)
        spec = np.clip((n * light).sum(axis=2), 0.0, 1.0) ** 28
        spec *= np.clip(h * 1.5, 0.0, 1.0)
        scale = float(np.percentile(spec, 99.8))
        spec = np.clip(spec / max(scale, 1e-4), 0.0, 1.0)
        Image.fromarray((spec * 255).astype(np.uint8), "L").save(
            os.path.join(out_dir, "spec.png"))
    except Exception:
        return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--motif", required=True)
    ap.add_argument("--palette", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--color", default="")
    ap.add_argument("--size", type=int, default=512)
    ap.add_argument("--seam", default="none", choices=["none", "mirror"])
    ap.add_argument("--aspect", type=float, default=1.0,
                    help="width/height of one motif tile; renders non-square SVGs without stretching")
    args = ap.parse_args()

    palette = read_json(args.palette, {})
    color = args.color or palette.get("primary") or palette.get("source_color") or "#ffb1c0"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#ffb1c0"

    os.makedirs(args.out, exist_ok=True)
    svg_path = os.path.join(args.out, "tile.svg")
    png_path = os.path.join(args.out, "tile.png")

    if args.motif.lower().endswith((".png", ".webp", ".jpg", ".jpeg")):
        # A generated motif is a luminance mask: white lines become the accent,
        # black background stays transparent.  This keeps the model's soft
        # edges instead of thresholding them away.
        from PIL import Image, ImageOps, ImageStat

        rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        mask = Image.open(args.motif).convert("L").resize((args.size, args.size), Image.LANCZOS)
        # Model output polarity is not consistent: some tiles are white lines on
        # black, some are black lines on white.  Normalise the range, then flip
        # bright-field images so the linework is the opaque part.
        mask = ImageOps.autocontrast(mask, cutoff=1)
        if ImageStat.Stat(mask).mean[0] > 127:
            mask = ImageOps.invert(mask)
        # Soft stencil: drop the mid-gray field, keep a narrow antialiased edge.
        # A plain luminance mask turned a low-contrast generation into a flat
        # tint; this keeps only linework.
        mask = mask.point(lambda v: 0 if v < 60 else (255 if v > 160 else int((v - 60) * 255 / 100)))

        if args.seam == "mirror":
            # Centre-half mirror: all four outer edges become the same crop
            # edge, so the tile wraps exactly even when the model left margins.
            w, h = mask.size
            half = mask.crop((w // 4, h // 4, 3 * w // 4, 3 * h // 4))
            mirrored = Image.new("L", (w, h))
            mirrored.paste(half, (0, 0))
            mirrored.paste(half.transpose(Image.FLIP_LEFT_RIGHT), (w // 2, 0))
            mirrored.paste(half.transpose(Image.FLIP_TOP_BOTTOM), (0, h // 2))
            mirrored.paste(half.transpose(Image.ROTATE_180), (w // 2, h // 2))
            mask = mirrored
        tile = Image.new("RGBA", mask.size, (*rgb, 0))
        tile.putalpha(mask)
        tile.save(png_path)
        write_spec(png_path, args.out)
        # No vector tile for a raster motif yet; the runtime only needs the PNG.
        meta = {
            "color": color,
            "size": args.size,
            "aspect": 1.0,
            "motif": os.path.abspath(args.motif),
            "tile_png": png_path,
            "raster": True,
        }
        with open(os.path.join(args.out, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        print(png_path)
        return

    with open(args.motif, "r", encoding="utf-8") as f:
        svg = f.read()

    # The placeholder uses #ffffff; accept currentColor too so a designer can
    # drop in a mask without knowing the convention.
    svg = svg.replace("#ffffff", color).replace("#FFFFFF", color)
    svg = svg.replace("currentColor", color)
    # A motif may carry a full-opacity fill=white; keep alpha untouched (the
    # QML overlay owns the final opacity).
    svg = re.sub(r'(fill|stroke)="white"', lambda m: f'{m.group(1)}="{color}"', svg)

    os.makedirs(args.out, exist_ok=True)
    svg_path = os.path.join(args.out, "tile.svg")
    png_path = os.path.join(args.out, "tile.png")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write(svg)

    # rsvg-convert preserves the SVG's alpha and handles masks/patterns that
    # ImageMagick's SVG delegate sometimes flattens.  A non-square motif must
    # be rasterized at its own aspect; forcing size x size turns hexagons into
    # stretched hexagons.
    aspect = args.aspect if args.aspect and args.aspect > 0 else 1.0
    height = max(1, round(args.size / aspect))
    cmd = ["rsvg-convert", "-w", str(args.size), "-h", str(height),
           "-o", png_path, svg_path]
    try:
        subprocess.run(cmd, check=True)
    except FileNotFoundError:
        subprocess.run(["magick", "-background", "none", "-density", "384",
                        svg_path, "-resize", f"{args.size}x{height}", png_path],
                       check=True)

    write_spec(png_path, args.out)

    meta = {
        "color": color,
        "size": args.size,
        "aspect": aspect,
        "motif": os.path.abspath(args.motif),
        "tile_svg": svg_path,
        "tile_png": png_path,
    }
    with open(os.path.join(args.out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(png_path)


if __name__ == "__main__":
    sys.exit(main())
