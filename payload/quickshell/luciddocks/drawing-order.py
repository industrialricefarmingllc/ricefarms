#!/usr/bin/python3
"""Turn skwd's strokes.bin into a per-pixel drawing order map.

skwd's renderer rerasterises the stroke coverage every frame: each stroke has
a start/end time, and the pixel is inked at the earliest time a stroke covers
it. Baking that earliest time per pixel gives us the same reveal with one
texture fetch: the drawing shader inks a pixel when its phase passes the value
in this map.

Usage: drawing-order.py <manifest.json> <strokes.bin> <order.png>
"""
import json
import struct
import sys

from PIL import Image, ImageDraw

MAGIC = b"SKDS"
VERSION = 1
WORD = 4
STROKE_WORDS = 5
POINT_WORDS = 2
MIN_POINTS = 2
MAX_WIDTH = 256.0


def decode(path):
    data = open(path, "rb").read()
    if not data.startswith(MAGIC):
        raise SystemExit("bad strokes magic")
    body = data[len(MAGIC):]
    if len(body) % WORD:
        raise SystemExit("bad strokes length")
    words = struct.unpack("<%dI" % (len(body) // WORD), body)
    pos = 0

    def next_word():
        nonlocal pos
        value = words[pos]
        pos += 1
        return value

    if next_word() != VERSION:
        raise SystemExit("bad strokes version")
    count = next_word()
    strokes = []
    for _ in range(count):
        start, end, width = struct.unpack("<fff", struct.pack("<III", next_word(), next_word(), next_word()))
        kind = next_word()
        points = next_word()
        if points < MIN_POINTS or points > len(words) // POINT_WORDS:
            raise SystemExit("bad stroke point count")
        pts = []
        for _ in range(points):
            x, y = struct.unpack("<ff", struct.pack("<II", next_word(), next_word()))
            pts.append((x, y))
        strokes.append((start, end, min(width, MAX_WIDTH), pts))
    return strokes


def lengths(points):
    out = [0.0]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        out.append(out[-1] + ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5)
    return out


def main():
    manifest, strokes_path, out_path = sys.argv[1:4]
    meta = json.load(open(manifest))
    width = int(meta["timing_width"])
    height = int(meta["timing_height"])
    strokes = decode(strokes_path)

    # Latest strokes first, latest segment first, so earlier times overwrite
    # at overlaps. That leaves the first time a pixel is covered, matching the
    # renderer's coverage texture.
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    for start, end, pen, points in sorted(strokes, key=lambda s: s[0], reverse=True):
        span = end - start
        total = lengths(points)
        run = total[-1] or 1.0
        segments = len(points) - 1
        for index in range(segments - 1, -1, -1):
            fraction = ((total[index] + total[index + 1]) * 0.5) / run
            value = max(0, min(255, int(round((start + span * fraction) * 255))))
            draw.line([points[index], points[index + 1]], fill=value, width=max(1, int(round(pen))))
    image.save(out_path)


if __name__ == "__main__":
    main()
