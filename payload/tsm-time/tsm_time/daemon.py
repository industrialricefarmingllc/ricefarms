from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
import time
from typing import Any

from .browser import BrowserInspector, is_github_url, is_google_url
from .config import load_config
from .engine import TrackerEngine
from .hyprland import Hyprland
from .input import InputMonitor
from .rules import Classifier
from .store import IntervalStore
from .util import atomic_write, iso, local_dt

LOG = logging.getLogger("tsm_time")


def setup_logging(config: dict[str, Any], verbose: bool = False) -> None:
    # Quiet by default.  -v is for an interactive debugging session only and
    # writes to stderr; the systemd unit discards both streams.  Nothing is
    # ever written to a log file.
    level = logging.DEBUG if verbose else logging.WARNING
    root = logging.getLogger()
    root.setLevel(level)
    if root.handlers:
        return
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(formatter)
    root.addHandler(stream)


class TrackerDaemon:
    def __init__(self, config: dict[str, Any], verbose: bool = False) -> None:
        self.config = config
        setup_logging(config, verbose)
        os.makedirs(str(config["data_dir"]), exist_ok=True)
        self.store = IntervalStore(
            str(config["time_file"]),
            merge_gap_seconds=int(config.get("merge_gap_seconds", 60)),
            min_session_seconds=int(config.get("min_session_seconds", 5)),
        )
        self.engine = TrackerEngine(config, self.store)
        self.hypr = Hyprland()
        self.classifier = Classifier(config)
        self.input = InputMonitor()
        self.status_path = str(config["status_file"])
        self.poll = max(0.2, float(config.get("poll_seconds", 1.0)))
        self.status_every = max(0.5, float(config.get("status_seconds", 2.0)))
        self.presence_every = max(1.0, float(config.get("presence_seconds", 5.0)))
        self.flush_every = max(1.0, float(config.get("flush_seconds", 15.0)))
        self.stop_event = threading.Event()
        self._last_store_text = ""
        self._last_class_key = None
        self._relevant_open = False
        self._presence_at = 0.0

    def _compute_relevant_open(self) -> bool:
        """True while any tracked target window exists, focused or not."""
        try:
            windows = self.hypr.clients()
        except Exception:
            return False
        for window in windows:
            if not window.mapped:
                continue
            try:
                classification = self.classifier.classify(window)
            except Exception:
                continue
            if classification.kind == "target":
                return True
            # A neutral target can still opt in to keeping the counter visible
            # (the remote tsm window 0 is the main example).
            if classification.evidence.get("presence") is True:
                return True
        return False

    def request_stop(self, *_args: Any) -> None:
        self.stop_event.set()

    def write_status(self, now: float) -> None:
        status = self.engine.status(now)
        # The bar chip is only shown while a tracked window exists.  This is a
        # presence flag, not the focused window: a background TSM/Zed/tmux
        # window still counts as "open".
        status["relevant_open"] = bool(self._relevant_open)
        try:
            atomic_write(self.status_path, json.dumps(status, ensure_ascii=False) + "\n")
        except OSError as exc:
            LOG.warning("could not write status: %s", exc)

    def _flush(self, now: float, force_store: bool = False) -> None:
        self.engine.save_state(now)
        # Only finished ranges go into time.txt.  The live session is exposed
        # through status.json (and recovered from state.json on a crash).
        self.store.refresh_notes()
        text = self.store.render()
        if force_store or text != self._last_store_text:
            try:
                self.store.save()
                self._last_store_text = text
            except OSError as exc:
                LOG.warning("could not write time file: %s", exc)

    def _log_classification(self, classification) -> None:
        key = (classification.kind, classification.target_id, classification.label, classification.detail)
        if key == self._last_class_key:
            return
        self._last_class_key = key
        if classification.kind == "target":
            LOG.info("active target: %s · %s", classification.label, classification.detail)
        elif classification.kind == "neutral":
            LOG.debug("neutral window: %s · %s", classification.label, classification.detail)
        else:
            LOG.debug("untracked window: %s", classification.detail)

    def run(self) -> int:
        LOG.info("tsm-time daemon starting (data=%s)", self.config["data_dir"])
        if not self.hypr.ensure_instance():
            LOG.warning("Hyprland socket not found yet; will keep trying")
        self.engine.recover()
        self.store.load()
        self.engine.attach_pending_progress()
        self._last_store_text = self.store.render()

        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

        last_status = 0.0
        last_flush = 0.0
        while not self.stop_event.is_set():
            started = time.time()
            background = False
            try:
                window = self.hypr.active_window()
                classification = self.classifier.classify(window)
                background = self.classifier.background_opencode()
                batch = self.input.poll()

                count = batch.count
                first = batch.first
                last = batch.last
                if not self.input.available and self.config.get("fallbacks", {}).get("focus_is_interaction"):
                    if classification.kind == "target":
                        count, first, last = 1, started, started

                self.engine.tick(started, classification, first, last, count, background=background)
                self._log_classification(classification)
            except Exception as exc:
                LOG.exception("tracking tick failed: %s", exc)

            now = time.time()
            if now - self._presence_at >= self.presence_every:
                self._relevant_open = self._compute_relevant_open() or background
                self._presence_at = now
            if now - last_status >= self.status_every:
                self.write_status(now)
                last_status = now
            if now - last_flush >= self.flush_every:
                self._flush(now)
                last_flush = now

            remaining = self.poll - (time.time() - started)
            if remaining > 0:
                self.stop_event.wait(remaining)

        now = time.time()
        LOG.info("tsm-time daemon stopping")
        try:
            self.engine.force_close(now)
            self._flush(now, force_store=True)
            self.write_status(now)
        finally:
            self.input.close()
        return 0


def probe(config: dict[str, Any]) -> dict[str, Any]:
    """One-shot inspection used by ``tsm-time probe`` and by tests."""
    hypr = Hyprland()
    classifier = Classifier(config)
    window = hypr.active_window()
    classification = classifier.classify(window)
    browser = BrowserInspector(
        fallback_title=bool((config.get("fallbacks") or {}).get("browser_title", True))
    )
    pages = browser.pages_for_window(window) if window else []
    page_data = []
    for page in pages:
        item = {"title": page.title, "url": page.url, "id": page.id, "port": page.port}
        if is_google_url(page.url):
            item["google_emails"] = browser.google_emails(page)
        if is_github_url(page.url):
            item["github_login"] = browser.github_login(page)
        page_data.append(item)
    tmux_clients = []
    for client in classifier.tmux.clients():
        tmux_clients.append(
            {
                "pid": client.pid,
                "tty": client.tty,
                "session": client.session,
                "window": client.window_index,
                "name": client.window_name,
            }
        )
    remote_tmux = {}
    for host, inspector in classifier.remote_tmux.items():
        remote_tmux[host] = [client.as_dict() for client in inspector.snapshot()]
    return {
        "window": None
        if window is None
        else {
            "address": window.address,
            "class": window.class_name,
            "title": window.title,
            "pid": window.pid,
            "workspace": window.workspace,
            "at": list(window.at),
            "size": list(window.size),
        },
        "classification": {
            "kind": classification.kind,
            "target_id": classification.target_id,
            "label": classification.label,
            "detail": classification.detail,
            "auto": classification.auto,
            "evidence": classification.evidence,
        },
        "browser_pages": page_data,
        "tmux_clients": tmux_clients,
        "remote_tmux": remote_tmux,
        "background_opencode": classifier.background_opencode(),
        "now": iso(),
        "date": local_dt().strftime("%d.%m"),
    }


def status_snapshot(config: dict[str, Any]) -> dict[str, Any]:
    store = IntervalStore(
        str(config["time_file"]),
        merge_gap_seconds=int(config.get("merge_gap_seconds", 60)),
        min_session_seconds=int(config.get("min_session_seconds", 5)),
    )
    engine = TrackerEngine(config, store)
    engine.load_state()
    return engine.status(time.time())
