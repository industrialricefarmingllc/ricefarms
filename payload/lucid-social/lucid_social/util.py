"""Shared text helpers for adapters."""

from __future__ import annotations

import html
import re
from typing import Any

_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_RE = re.compile(r"</?(?:p|br|div|li|blockquote|h[1-6])\b[^>]*>", re.IGNORECASE)
_LINK_RE = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def _block_break(match: re.Match[str]) -> str:
    tag = match.group(0).lower()
    if re.match(r"</?br", tag):
        return "\n"
    if re.match(r"</?li", tag):
        return "\n"
    return "\n\n"


def strip_html(value: str) -> str:
    """Turn a source's HTML fragment into readable plain text for the widget."""
    if not value:
        return ""

    def link(match: re.Match[str]) -> str:
        label = html.unescape(_TAG_RE.sub("", match.group(2))).strip()
        href = html.unescape(match.group(1)).strip()
        if not label or label == href:
            return href
        return f"{label} ({href})"

    text = _LINK_RE.sub(link, value)
    text = _BLOCK_RE.sub(_block_break, text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def first_sentence(value: str, limit: int = 180) -> str:
    text = re.sub(r"\s+", " ", strip_html(value)).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(".,;:") + "…"


def int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def pick(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default
