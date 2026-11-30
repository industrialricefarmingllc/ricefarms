from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
from typing import Any

from .model import Classification, Session
from .progress import ProgressStore
from .store import IntervalStore
from .util import atomic_write, boot_date, iso, local_dt, parse_iso

LOG = logging.getLogger(__name__)


class TrackerEngine:
    def __init__(self, config: dict[str, Any], store: IntervalStore) -> None:
        self.config = config
        self.store = store
        self.grace = float(config.get("grace_seconds", 300))
        self.eligibility = max(0.0, float(config.get("eligibility_seconds", 5)))
        self.cancel_timeout = max(0.0, float(config.get("cancel_timeout_seconds", 5)))
        self._boot_date = boot_date()
        self.state_path = str(config.get("state_file", ""))
        self.source_log_path = str(config.get("source_log_file", ""))
        self.progress = ProgressStore(config)
        self.session: Session | None = None
        self.classification = Classification(kind="cancel", label="Starting")
        self._last_close_at = 0.0
        self._cancel_since: float | None = None
        self._cancel_deadline: float | None = None
        # Diagnostic attribution only.  These intervals are never summed into
        # the canonical time; background sources may overlap foreground ones.
        self._source_pending: list[dict[str, Any]] = []
        self._source_current: dict[str, Any] | None = None
        self._background_source: dict[str, Any] | None = None
        # Finished ranges loaded from time.txt are minute-granular.  Keep that
        # as the base and add exact seconds for sessions finished while this
        # daemon is running, so the live counter never jumps back on stop.
        self._exact_base = {
            day: store.total_seconds(day) for day in getattr(store, "sections", {})
        }
        self._exact_closed: dict[dt.date, int] = {}

    def _session_eligible(self, session: Session | None = None) -> bool:
        """The gate: first and last interaction must span at least N seconds.

        Automatic sessions update last_interaction while their window is
        active, so they pass after the same amount of active time.
        """
        session = session or self.session
        if not session:
            return False
        return (session.last_interaction - session.start) >= self.eligibility

    @staticmethod
    def _seconds_by_day(start: float, end: float) -> dict[dt.date, int]:
        if end <= start:
            return {}
        start_dt = local_dt(start).replace(tzinfo=None)
        end_dt = local_dt(end).replace(tzinfo=None)
        out: dict[dt.date, int] = {}
        cursor = start_dt
        while cursor < end_dt:
            day = cursor.date()
            midnight = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min)
            segment_end = min(end_dt, midnight)
            out[day] = out.get(day, 0) + max(0, int((segment_end - cursor).total_seconds()))
            cursor = segment_end
        return out

    # -- persistence -------------------------------------------------------

    def load_state(self) -> None:
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        session = data.get("session")
        if not isinstance(session, dict):
            return
        start = parse_iso(session.get("start"))
        last = parse_iso(session.get("last_interaction")) or start
        if not start or not last:
            return
        self.session = Session(
            target_id=str(session.get("target_id", "")),
            label=str(session.get("label", "")),
            start=float(start),
            last_interaction=float(last),
            auto=bool(session.get("auto", False)),
        )

    def recover(self) -> None:
        """Finalise a session left behind by a crash, then clear it.

        Because the canonical text file contains only closed ranges, adding the
        recovered range is safe: the store merges overlaps instead of creating
        a duplicate.
        """
        self.load_state()
        if not self.session:
            return
        now = time.time()
        end = self.session.end(now, self.grace)
        if self._session_eligible(self.session) and end > self.session.start:
            days = self._seconds_by_day(self.session.start, end)
            for day, seconds in days.items():
                self._exact_closed[day] = self._exact_closed.get(day, 0) + seconds
            self.store.add_interval(self.session.start, end)
            self.progress.attach_pending(self.store, only_dates=set(days))
            self.store.save()
            record = self._source_record(
                self.session.target_id or "recovered",
                self.session.label or "recovered session",
                self.session.start,
                end,
                "recovered",
            )
            if record:
                self._append_source_records([record])
            LOG.info(
                "recovered session %s %.0fs (%s)",
                self.session.label,
                end - self.session.start,
                iso(self.session.start),
            )
        self.session = None
        self.save_state(now, force=True)

    def save_state(self, now: float, force: bool = False) -> None:
        if not self.state_path:
            return
        data: dict[str, Any] = {"version": 1, "updated": iso(now)}
        if self.session:
            # Only what crash recovery needs.  Deliberately no window title,
            # URL, project name or target label.
            data["session"] = {
                "start": iso(self.session.start),
                "last_interaction": iso(self.session.last_interaction),
                "auto": self.session.auto,
            }
        try:
            atomic_write(self.state_path, json.dumps(data, ensure_ascii=False) + "\n")
        except OSError as exc:
            LOG.warning("could not write state: %s", exc)

    # -- diagnostic source attribution ------------------------------------

    @staticmethod
    def _source_record(
        target_id: str,
        label: str,
        start: float,
        end: float,
        kind: str,
    ) -> dict[str, Any] | None:
        if end <= start:
            return None
        return {
            "target_id": target_id or "",
            "label": (label or "").replace("\t", " ").replace("\n", " "),
            "start": float(start),
            "end": float(end),
            "kind": kind,
        }

    def _append_source_records(self, records: list[dict[str, Any]]) -> None:
        if not records or not self.source_log_path:
            return
        try:
            parent = os.path.dirname(self.source_log_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self.source_log_path, "a", encoding="utf-8") as fh:
                for record in records:
                    fh.write(
                        f"{iso(record['start'])}\t{iso(record['end'])}\t"
                        f"{int(record['end'] - record['start'])}\t{record['kind']}\t"
                        f"{record['target_id']}\t{record['label']}\n"
                    )
        except OSError:
            pass

    def _flush_sources(self) -> None:
        if not self._source_pending:
            return
        self._append_source_records(self._source_pending)
        self._source_pending.clear()

    def _maybe_flush_sources(self) -> None:
        if self.session and self._session_eligible():
            self._flush_sources()

    def _start_source(self, classification: Classification, at: float) -> None:
        if classification.kind != "target":
            return
        if self._source_current and self._source_current["target_id"] == classification.target_id:
            return
        self._close_source(at)
        self._source_current = {
            "target_id": classification.target_id,
            "label": (classification.label or "").replace("\t", " ").replace("\n", " "),
            "start": float(at),
            "kind": "foreground",
        }

    def _switch_source(self, classification: Classification, at: float) -> None:
        self._start_source(classification, at)

    def _close_source(self, at: float) -> None:
        if not self._source_current:
            return
        record = self._source_record(
            self._source_current["target_id"],
            self._source_current["label"],
            self._source_current["start"],
            at,
            "foreground",
        )
        self._source_current = None
        if record:
            self._source_pending.append(record)
        self._maybe_flush_sources()

    def _start_background_source(self, at: float) -> None:
        if self._background_source:
            return
        self._background_source = {
            "target_id": "background-opencode",
            "label": "opencode · tsm/web",
            "start": float(at),
            "kind": "background",
        }

    def _close_background_source(self, at: float) -> None:
        if not self._background_source:
            return
        source = self._background_source
        self._background_source = None
        record = self._source_record(
            source["target_id"],
            source["label"],
            source["start"],
            at,
            "background",
        )
        if record:
            self._source_pending.append(record)
        self._maybe_flush_sources()

    def _reset_sources(self) -> None:
        self._source_pending.clear()
        self._source_current = None
        self._background_source = None

    def _finalize_sources(self, end: float, eligible: bool) -> None:
        self._close_source(end)
        self._close_background_source(end)
        if eligible:
            self._flush_sources()
        self._reset_sources()

    # -- session lifecycle -------------------------------------------------

    def _close(self, end: float, reason: str) -> None:
        if not self.session:
            return
        session = self.session
        end = max(session.start, end)
        eligible = self._session_eligible(session)
        if eligible and end > session.start:
            days = self._seconds_by_day(session.start, end)
            for day, seconds in days.items():
                self._exact_closed[day] = self._exact_closed.get(day, 0) + seconds
            self.store.add_interval(session.start, end)
            self.progress.attach_pending(self.store, only_dates=set(days))
            refresh = getattr(self.store, "refresh_notes", None)
            if refresh:
                refresh()
            self.store.save()
        self._finalize_sources(end, eligible)
        self._last_close_at = time.time()
        self._cancel_since = None
        self._cancel_deadline = None
        LOG.info(
            "session end: %s · %s · %.0fs",
            session.label,
            reason,
            max(0.0, end - session.start),
        )
        self.session = None

    def _start(
        self,
        now: float,
        classification: Classification,
        first_event: float | None,
        auto: bool,
        start_source: bool = True,
    ) -> None:
        start = now if auto else (first_event if first_event is not None else now)
        last = now if auto else (first_event if first_event is not None else now)
        self.session = Session(
            target_id=classification.target_id,
            label=classification.label,
            start=start,
            last_interaction=last,
            auto=auto,
        )
        self._cancel_since = None
        self._cancel_deadline = None
        self._reset_sources()
        if start_source:
            self._start_source(classification, start)
        LOG.info("session start: %s (%s)", classification.label, "auto" if auto else "interaction")

    # -- tick --------------------------------------------------------------

    def tick(
        self,
        now: float,
        classification: Classification,
        input_first: float | None = None,
        input_last: float | None = None,
        input_count: int = 0,
        background: bool = False,
    ) -> None:
        self.classification = classification
        interacted = bool(input_count)
        event_last = input_last if interacted else None
        event_first = input_first if interacted else None
        self._maybe_flush_sources()

        # A running opencode session in the remote tsm window keeps the timer
        # alive even while a different window (valid or not) has the focus.
        if background:
            if not self.session:
                if classification.kind == "target":
                    self._start(now, classification, event_first, auto=True)
                else:
                    auto = Classification(
                        kind="target",
                        target_id="background-opencode",
                        label="opencode · tsm/web",
                        detail="background opencode",
                        auto=True,
                    )
                    self._start(now, auto, None, auto=True, start_source=False)
                self._start_background_source(self.session.start if self.session else now)
                return
            self._cancel_since = None
            self._cancel_deadline = None
            session = self.session
            if classification.kind == "target":
                session.target_id = classification.target_id
                session.label = classification.label
                self._switch_source(classification, now)
            else:
                self._close_source(now)
            self._start_background_source(now)
            session.auto = True
            session.last_interaction = max(session.last_interaction, now)
            return

        if self.session:
            session = self.session
            self._close_background_source(now)

            if classification.kind == "neutral":
                # Neutral windows (tsm window 0, the shell itself) never cancel
                # an in-progress session.  The ordinary grace deadline still
                # applies.  Do not refresh last_interaction here: an automatic
                # session must not renew itself forever from a window that is
                # no longer the one it belongs to.
                self._cancel_since = None
                self._cancel_deadline = None
                self._close_source(now)
                if now > session.last_interaction + self.grace:
                    self._close(session.last_interaction + self.grace, "grace expired on neutral window")
                return

            if classification.kind == "target":
                # Moving between valid sources keeps the same session, so the
                # 5-second gate is carried across tmux → browser → editor, and
                # the time is continuous rather than restarting per window.
                self._cancel_since = None
                self._cancel_deadline = None
                self._switch_source(classification, now)
                if classification.target_id != session.target_id:
                    session.target_id = classification.target_id
                    session.label = classification.label

                if classification.auto:
                    if not session.auto:
                        LOG.info("session upgraded to automatic: %s", session.label)
                    session.auto = True
                    session.last_interaction = now
                else:
                    if session.auto:
                        LOG.info("automatic session ended: %s", session.label)
                    session.auto = False
                    if interacted and event_last:
                        session.last_interaction = max(session.last_interaction, event_last)
                    if now > session.last_interaction + self.grace:
                        self._close(session.last_interaction + self.grace, "grace expired")
                return

            # An unrelated window starts a fresh cancellation timeout.  The
            # session keeps running until it expires; returning to a valid or
            # neutral window cancels the timeout without resetting the gate.
            self._close_source(now)
            if now > session.last_interaction + self.grace:
                self._close(session.last_interaction + self.grace, "grace expired on unrelated window")
                return
            if self._cancel_deadline is None:
                self._cancel_since = now
                self._cancel_deadline = min(now + self.cancel_timeout, session.last_interaction + self.grace)
            if now >= self._cancel_deadline:
                # The timeout was a debounce.  It did not count: truncate the
                # session back to the moment the unrelated window took focus.
                self._close(
                    self._cancel_since if self._cancel_since is not None else now,
                    "unrelated window timeout: " + (classification.label or "untracked"),
                )
            return

        if classification.kind == "target":
            if classification.auto:
                self._start(now, classification, None, auto=True)
            elif interacted:
                self._start(now, classification, event_first, auto=False)

    def live_range(self, now: float) -> tuple[float, float] | None:
        """The still-open range, for keeping the text file current."""
        if not self.session or not self._session_eligible():
            return None
        end = self.session.end(now, self.grace)
        if end <= self.session.start:
            return None
        return (self.session.start, end)

    def attach_pending_progress(self) -> None:
        if self.progress.attach_pending(self.store):
            refresh = getattr(self.store, "refresh_notes", None)
            if refresh:
                refresh()
            self.store.save()

    def force_close(self, now: float) -> None:
        if self.session:
            self._close(self.session.end(now, self.grace), "daemon stopped")

    # -- reporting ---------------------------------------------------------

    def status(self, now: float) -> dict[str, Any]:
        today = local_dt(now).date()
        # The bar total is session-based: everything since the current boot.
        # If the machine stayed up over midnight that naturally means the
        # previous day plus today; after a reboot it is only the current day.
        start = self._boot_date if self._boot_date <= today else today
        eligible = self._session_eligible()
        total = 0
        day = start
        while day <= today:
            total += self._exact_base.get(day, 0) + self._exact_closed.get(day, 0)
            day += dt.timedelta(days=1)
        today_total = self._exact_base.get(today, 0) + self._exact_closed.get(today, 0)
        cancel_pending = bool(
            self.session
            and self._cancel_since is not None
            and self._cancel_deadline is not None
            and now < self._cancel_deadline
        )
        if self.session and eligible:
            end = self.session.end(now, self.grace)
            if self._cancel_since is not None:
                # Freeze during the cancellation debounce; if it expires the
                # session is truncated back to this point.
                end = min(end, self._cancel_since)
            range_start = dt.datetime.combine(start, dt.time.min).timestamp()
            live_start = max(self.session.start, range_start)
            if end > live_start:
                total += max(0, int(end - live_start))
            today_midnight = dt.datetime.combine(today, dt.time.min).timestamp()
            live_today = max(self.session.start, today_midnight)
            if end > live_today:
                today_total += max(0, int(end - live_today))

        # Deliberately minimal: no window title, URL, project, target label or
        # session timestamps are persisted.  The bar only needs the total and
        # whether a session is currently live.
        return {
            "version": 1,
            "date": f"{today.day:02d}.{today.month:02d}",
            "date_iso": today.isoformat(),
            "range_start": f"{start.day:02d}.{start.month:02d}",
            "total_seconds": int(total),
            "today_seconds": int(today_total),
            "total": _hms(total),
            "total_hms": _hms(total),
            "active": bool(self.session and eligible),
            "cancel_pending": cancel_pending,
            "cancel_until_epoch": float(self._cancel_deadline or 0),
            "updated": iso(now),
            # Numeric companion so the bar can tick without parsing a date.
            "updated_epoch": float(now),
        }


def _hms(seconds: float | int) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"
