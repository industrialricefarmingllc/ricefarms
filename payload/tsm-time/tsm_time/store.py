from __future__ import annotations

import datetime as dt
import os
import re
from collections import defaultdict

from .util import atomic_write, local_dt, now_ts

_HEADER = re.compile(r"^(\d{1,2})\.(\d{1,2})$")
_RANGE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})(?:\s+(.*))?$")


class IntervalStore:
    """The canonical, human-readable time file.

    Only closed sessions are written here.  The live session lives in memory
    and in state.json, so a restart can never double-count a range.
    """

    def __init__(
        self,
        path: str,
        merge_gap_seconds: int = 60,
        min_session_seconds: int = 5,
    ) -> None:
        self.path = path
        self.merge_gap = dt.timedelta(seconds=max(0, merge_gap_seconds))
        self.min_session = max(0, min_session_seconds)
        self.sections: dict[dt.date, list[tuple[dt.datetime, dt.datetime]]] = defaultdict(list)
        # (range start, range end, text); multiple notes may attach to one range.
        self.notes: dict[dt.date, list[tuple[dt.datetime, dt.datetime, str]]] = defaultdict(list)
        self.load()

    # -- parsing / rendering ----------------------------------------------

    def load(self) -> None:
        self.sections = defaultdict(list)
        self.notes = defaultdict(list)
        try:
            with open(self.path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            return
        today = local_dt().date()
        current: dt.date | None = None
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                current = None
                continue
            header = _HEADER.fullmatch(line)
            if header:
                day, month = int(header.group(1)), int(header.group(2))
                year = today.year
                try:
                    candidate = dt.date(year, month, day)
                    if candidate > today + dt.timedelta(days=180):
                        candidate = dt.date(year - 1, month, day)
                    current = candidate
                except ValueError:
                    current = None
                continue
            match = _RANGE.fullmatch(line)
            if not match or current is None:
                continue
            groups = match.groups()
            h1, m1, h2, m2 = (int(x) for x in groups[:4])
            note = (groups[4] or "").strip()
            try:
                start = dt.datetime.combine(current, dt.time(h1, m1))
                end = dt.datetime.combine(current, dt.time(h2, m2))
            except ValueError:
                continue
            if end <= start:
                # tolerate an external 23:50-00:10 style range
                end += dt.timedelta(days=1)
            self.sections[current].append((start, end))
            if note:
                for part in note.split("; "):
                    part = part.strip()
                    if part:
                        self.notes[current].append((start, end, part))

        for day in list(self.sections):
            self.sections[day] = self._merge(self.sections[day])

    def _copy(self) -> "IntervalStore":
        temp = IntervalStore.__new__(IntervalStore)
        temp.path = self.path
        temp.merge_gap = self.merge_gap
        temp.min_session = self.min_session
        temp.sections = defaultdict(list, {key: list(value) for key, value in self.sections.items()})
        temp.notes = defaultdict(list, {key: list(value) for key, value in self.notes.items()})
        return temp

    def render(self, live: tuple[float, float] | None = None) -> str:
        source = self
        if live:
            source = self._copy()
            source.add_interval(live[0], live[1])
        chunks: list[str] = []
        for day in sorted(source.sections):
            ranges = source._merge(source.sections[day])
            if not ranges:
                continue
            lines = [f"{day.day:02d}.{day.month:02d}"]
            for start, end in ranges:
                texts: list[str] = []
                for note_start, note_end, text in source.notes.get(day, []):
                    if note_start < end and note_end > start and text not in texts:
                        texts.append(text)
                line = f"{start:%H:%M}-{end:%H:%M}"
                if texts:
                    line += " " + "; ".join(texts)
                lines.append(line)
            chunks.append("\n".join(lines))
        return "\n\n".join(chunks) + ("\n" if chunks else "")

    def save(self, live: tuple[float, float] | None = None) -> None:
        atomic_write(self.path, self.render(live))
        try:
            os.chmod(self.path, 0o644)
        except OSError:
            pass

    # -- interval maths ----------------------------------------------------

    @staticmethod
    def _round_minute(moment: dt.datetime) -> dt.datetime:
        base = moment.replace(second=0, microsecond=0)
        if moment.second + moment.microsecond / 1_000_000.0 >= 30:
            base += dt.timedelta(minutes=1)
        return base

    def _merge(
        self,
        ranges: list[tuple[dt.datetime, dt.datetime]],
    ) -> list[tuple[dt.datetime, dt.datetime]]:
        clean = sorted((start, end) for start, end in ranges if end > start)
        if not clean:
            return []
        merged: list[list[dt.datetime]] = [[clean[0][0], clean[0][1]]]
        for start, end in clean[1:]:
            last = merged[-1]
            if start <= last[1] + self.merge_gap:
                if end > last[1]:
                    last[1] = end
            else:
                merged.append([start, end])
        return [(start, end) for start, end in merged]

    def _add_to_day(self, day: dt.date, start: dt.datetime, end: dt.datetime) -> None:
        if end <= start:
            return
        if (end - start).total_seconds() < self.min_session:
            return
        rounded_start = self._round_minute(start)
        rounded_end = self._round_minute(end)
        if rounded_end <= rounded_start:
            rounded_end = rounded_start + dt.timedelta(minutes=1)
        self.sections[day].append((rounded_start, rounded_end))
        self.sections[day] = self._merge(self.sections[day])

    def add_interval(self, start_ts: float, end_ts: float) -> None:
        if end_ts <= start_ts:
            return
        start = local_dt(start_ts).replace(tzinfo=None)
        end = local_dt(end_ts).replace(tzinfo=None)
        cursor = start
        while cursor < end:
            day = cursor.date()
            next_midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min)
            segment_end = min(end, next_midnight)
            if segment_end == next_midnight and cursor < next_midnight:
                # keep the file readable as a same-day range
                self._add_to_day(day, cursor, next_midnight - dt.timedelta(minutes=1))
                cursor = next_midnight
                continue
            self._add_to_day(day, cursor, segment_end)
            cursor = segment_end

    def add_note(
        self,
        day: dt.date,
        start: dt.datetime,
        end: dt.datetime,
        text: str,
    ) -> bool:
        text = " ".join((text or "").split())
        if not text or end <= start:
            return False
        self.notes[day].append((start, end, text))
        return True

    def notes_for(self, day: dt.date) -> list[tuple[dt.datetime, dt.datetime, str]]:
        return list(self.notes.get(day, []))

    def refresh_notes(self) -> None:
        """Merge notes written by another process (the progress CLI)."""
        try:
            disk = IntervalStore(
                self.path,
                merge_gap_seconds=int(self.merge_gap.total_seconds()),
                min_session_seconds=self.min_session,
            )
        except OSError:
            return
        for day, notes in disk.notes.items():
            existing = self.notes.setdefault(day, [])
            for note in notes:
                if note not in existing:
                    existing.append(note)

    def intervals_for(self, day: dt.date) -> list[tuple[dt.datetime, dt.datetime]]:
        return list(self.sections.get(day, []))

    def total_seconds(self, day: dt.date) -> int:
        return int(sum((end - start).total_seconds() for start, end in self.sections.get(day, [])))

    def preview_total(self, day: dt.date, start_ts: float, end_ts: float) -> int:
        temp = IntervalStore.__new__(IntervalStore)
        temp.path = self.path
        temp.merge_gap = self.merge_gap
        temp.min_session = self.min_session
        temp.sections = defaultdict(list, {key: list(value) for key, value in self.sections.items()})
        temp.add_interval(start_ts, end_ts)
        return temp.total_seconds(day)
