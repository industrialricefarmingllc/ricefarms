from __future__ import annotations

import datetime as dt
import json
import os
import time
import uuid
from typing import Any, Iterable, TYPE_CHECKING

from .util import atomic_write, iso, local_dt

if TYPE_CHECKING:
    from .store import IntervalStore


class ProgressStore:
    """Day progress notes.

    The sidecar keeps the list the UI shows; the same text is attached to the
    latest time range in time.txt by ``attach_pending``.  Entries that arrive
    while a session is still live stay pending until that session closes.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.path = str(config.get("progress_file", ""))
        self.entries: list[dict[str, Any]] = []
        self.load()

    def load(self) -> None:
        self.entries = []
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        entries = data.get("entries") if isinstance(data, dict) else None
        if isinstance(entries, list):
            self.entries = [item for item in entries if isinstance(item, dict)]

    def save(self) -> None:
        if not self.path:
            return
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            atomic_write(
                self.path,
                json.dumps({"version": 1, "entries": self.entries}, ensure_ascii=False) + "\n",
            )
        except OSError:
            pass

    @staticmethod
    def _clean(text: str) -> str:
        return " ".join((text or "").split())

    def add(self, day: dt.date, text: str, now: float | None = None) -> dict[str, Any] | None:
        cleaned = self._clean(text)
        if not cleaned:
            return None
        moment = time.time() if now is None else now
        entry = {
            "id": uuid.uuid4().hex,
            "date": day.isoformat(),
            "text": cleaned,
            "added_at": iso(moment),
            "applied": False,
        }
        self.entries.append(entry)
        self.save()
        return entry

    def for_day(self, day: dt.date) -> list[dict[str, Any]]:
        key = day.isoformat()
        return [entry for entry in self.entries if entry.get("date") == key]

    def attach_pending(
        self,
        store: "IntervalStore",
        only_dates: Iterable[dt.date] | None = None,
        skip_dates: Iterable[dt.date] | None = None,
    ) -> bool:
        """Attach unapplied notes to the latest range for their day."""
        # Pick up notes added by the CLI while the daemon was running.
        self.load()
        only = set(only_dates) if only_dates is not None else None
        skip = set(skip_dates) if skip_dates is not None else None
        store_sections = getattr(store, "sections", None)
        add_note = getattr(store, "add_note", None)
        if store_sections is None or add_note is None:
            return False

        changed = False
        store_changed = False
        for entry in self.entries:
            if entry.get("applied"):
                continue
            try:
                day = dt.date.fromisoformat(str(entry.get("date", "")))
            except ValueError:
                continue
            if only is not None and day not in only:
                continue
            if skip is not None and day in skip:
                continue
            ranges = store_sections.get(day, [])
            if not ranges:
                continue
            start, end = max(ranges, key=lambda item: item[1])
            if add_note(day, start, end, str(entry.get("text", ""))):
                entry["applied"] = True
                entry["range_start"] = iso(start.timestamp())
                entry["range_end"] = iso(end.timestamp())
                changed = True
                store_changed = True
        if changed:
            self.save()
        return store_changed

    def pending_dates(self) -> set[dt.date]:
        dates: set[dt.date] = set()
        for entry in self.entries:
            if entry.get("applied"):
                continue
            try:
                dates.add(dt.date.fromisoformat(str(entry.get("date", ""))))
            except ValueError:
                continue
        return dates
