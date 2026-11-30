"""Image helpers.

This Qt build has no WebP image plugin. Several CDNs (Nexus Mods'
``staticdelivery`` in particular) answer with WebP regardless of the requested
extension, so the widget's ``Image``/``AnimatedImage`` fail even though the file
is valid. Download the asset once, convert it to a format Qt decodes, and point
the item at the cached local file.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import http

_WEBP = (b"RIFF", b"WEBP")


def _tool() -> list[str]:
    for name in ("magick", "convert"):
        path = shutil.which(name)
        if path:
            return [path]
    path = shutil.which("ffmpeg")
    return [path] if path else []


def _is_webp(raw: bytes) -> bool:
    return len(raw) >= 12 and raw[:4] == _WEBP[0] and raw[8:12] == _WEBP[1]


def _magick_tool() -> list[str]:
    for name in ("magick", "convert"):
        path = shutil.which(name)
        if path:
            return [path]
    return []


def mean_luminance(config, url: str) -> float | None:
    """Mean grey level (0..1) of a local image, cached beside it.

    Nexus covers sit behind the card text, so the widget needs to know whether
    to paint that text light or dark. Only local files are measured; a remote
    URL returns None and the QML keeps its default ink.
    """
    value = str(url or "")
    if not value.startswith("file://"):
        return None
    try:
        path = Path(unquote(urlsplit(value).path))
    except Exception:
        return None
    if not path.is_file():
        return None
    folder = config.paths.cache / "images"
    key = hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()[:20]
    target = folder / f"luma-{key}.txt"
    try:
        if target.is_file() and target.stat().st_mtime >= path.stat().st_mtime:
            number = float(target.read_text(encoding="utf-8").strip())
            return number if 0.0 <= number <= 1.0 else None
    except Exception:
        pass
    tool = _magick_tool()
    if not tool:
        return None
    try:
        output = subprocess.check_output(
            tool + [str(path), "-colorspace", "Gray", "-format", "%[fx:mean]", "info:"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        number = float(output.decode("ascii", "ignore").strip())
    except Exception:
        return None
    if not (0.0 <= number <= 1.0):
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{number:.4f}\n", encoding="utf-8")
    except OSError:
        pass
    return number


def decodable(config, url: str, *, animated: bool = False, max_width: int = 0) -> str:
    """Return a Qt-readable URL for ``url``.

    A cached conversion is reused. Anything that is not WebP, or that cannot be
    converted, is returned unchanged so the caller keeps the original media.
    ``max_width`` bounds animated conversions (the launcher's GIF wall only
    needs thumbnails, not a multi-megabyte full-size GIF).
    """
    value = str(url or "")
    if not value:
        return ""
    folder = config.paths.cache / "images"
    key = hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()[:20]
    suffix = ".gif" if animated else ".jpg"
    size_tag = f"-w{max_width}" if max_width else ""
    target = folder / f"webp-{key}{size_tag}{suffix}"
    if target.is_file() and target.stat().st_size > 0:
        return target.as_uri()

    tool = _tool()
    if not tool:
        return value
    try:
        raw = http.get_bytes(value, timeout=25.0, retries=0)
    except Exception:
        return value
    if not _is_webp(raw):
        return value

    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return value
    # Per-process names keep concurrent feed/thread processes from deleting or
    # overwriting each other's intermediate file; the final replace is atomic.
    source = folder / f"webp-{key}.{os.getpid()}.webp"
    temporary = folder / f"webp-{key}.{os.getpid()}{suffix}"
    try:
        source.write_bytes(raw)
        if tool[0].endswith("ffmpeg"):
            args = tool + ["-y", "-loglevel", "error", "-i", str(source)]
            if animated:
                args += ["-loop", "0"]
            args.append(str(temporary))
        elif animated:
            # The card never needs the full CDN width; shrinking first keeps a
            # long WebP animation from turning into a multi-megabyte GIF.
            bound = f"{max_width}x{max_width}>" if max_width else "640x>"
            args = tool + [str(source), "-resize", bound, "-layers", "Optimize", str(temporary)]
        else:
            args = tool + [str(source), "-resize", "1600x>", "-quality", "88", str(temporary)]
        subprocess.run(args, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if temporary.is_file() and temporary.stat().st_size > 0:
            os.replace(temporary, target)
    except (OSError, subprocess.SubprocessError):
        return value
    finally:
        for path in (source, temporary):
            try:
                path.unlink()
            except OSError:
                pass
    if target.is_file() and target.stat().st_size > 0:
        return target.as_uri()
    return value


def resizer_format(url: str) -> str:
    """Force a decodable format from a WordPress-style image resizer.

    Photon (``?resize=…``) and similar endpoints negotiate WebP from the
    request headers, which QML cannot influence. ``format=jpg`` is their
    documented escape hatch; leave URLs that already pick a format alone.
    """
    value = str(url or "")
    parts = urlsplit(value)
    path = parts.path.lower()
    if not path.endswith((".jpg", ".jpeg", ".png")):
        return value
    query = parts.query.lower()
    if "format=" in query or not any(key in query for key in ("resize=", "fit=", "w=", "h=")):
        return value
    separator = "&" if parts.query else ""
    return f"{value}{separator}format=jpg"
