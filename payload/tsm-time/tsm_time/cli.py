from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from typing import Any

from .config import default_config_path, load_config, write_default_config
from .daemon import TrackerDaemon, probe, status_snapshot
from .progress import ProgressStore
from .store import IntervalStore
from .util import expand_path, local_dt, parse_iso, pretty_duration


def _config(args: argparse.Namespace) -> dict[str, Any]:
    return load_config(getattr(args, "config", None))


def cmd_daemon(args: argparse.Namespace) -> int:
    config = _config(args)
    return TrackerDaemon(config, verbose=args.verbose).run()


def cmd_probe(args: argparse.Namespace) -> int:
    config = _config(args)
    data = probe(config)
    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    window = data["window"]
    classification = data["classification"]
    print(f"now:            {data['now']}")
    if window:
        print(f"window:         {window['class']} · {window['title']!r}")
        print(f"pid/workspace:  {window['pid']} / {window['workspace']}")
        print(f"geometry:       {window['at']} {window['size']}")
    else:
        print("window:         (none)")
    print(f"classification: {classification['kind']} · {classification['label']}")
    print(f"detail:         {classification['detail']}")
    if classification["auto"]:
        print("automatic:      yes (no input required)")
    if data["browser_pages"]:
        print("browser pages:")
        for page in data["browser_pages"]:
            print(f"  - {page['title']!r}  {page['url']}")
            if page.get("google_emails") is not None:
                print(f"    google accounts: {', '.join(page['google_emails']) or '(none)'}")
    if data["tmux_clients"]:
        print("local tmux clients:")
        for client in data["tmux_clients"]:
            print(
                f"  - pid={client['pid']} tty={client['tty']} "
                f"{client['session']}:{client['window']} {client['name']!r}"
            )
    for host, clients in data.get("remote_tmux", {}).items():
        print(f"remote tmux clients on {host}:")
        for client in clients:
            print(
                f"  - pid={client['pid']} tty={client['tty']} "
                f"{client['session']}:{client['window']} {client['window_name']!r} "
                f"mosh={client['mosh_port']} ssh={client['ssh_client_port']} "
                f"opencode={client['opencode']}"
            )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config = _config(args)
    path = str(config["status_file"])
    data: dict[str, Any] | None = None
    try:
        if time.time() - os.path.getmtime(path) < 15:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
    except (OSError, ValueError):
        data = None
    if data is None:
        data = status_snapshot(config)

    if args.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    today = data.get("date", "")
    start = data.get("range_start", "")
    span = f"{start}–{today}" if start and start != today else today
    print(f"{span}  {data.get('total', '0:00')}")
    print("active: yes" if data.get("active") else "active: no")
    print(f"updated: {data.get('updated', '')}")
    return 0


def _parse_day(value: str | None) -> dt.date:
    if not value or value in ("today", "now"):
        return local_dt().date()
    if value == "yesterday":
        return local_dt().date() - dt.timedelta(days=1)
    for fmt in ("%d.%m", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            parsed = dt.datetime.strptime(value, fmt)
            if fmt == "%d.%m":
                today = local_dt().date()
                candidate = dt.date(today.year, parsed.month, parsed.day)
                if candidate > today + dt.timedelta(days=180):
                    candidate = dt.date(today.year - 1, parsed.month, parsed.day)
                return candidate
            return parsed.date()
        except ValueError:
            continue
    raise SystemExit(f"tsm-time: cannot parse date {value!r} (use DD.MM)")


def cmd_report(args: argparse.Namespace) -> int:
    config = _config(args)
    store = IntervalStore(
        str(config["time_file"]),
        merge_gap_seconds=int(config.get("merge_gap_seconds", 60)),
        min_session_seconds=int(config.get("min_session_seconds", 5)),
    )
    day = _parse_day(args.date)
    ranges = store.intervals_for(day)
    notes = store.notes_for(day)

    def progress_for(start: dt.datetime, end: dt.datetime) -> list[str]:
        texts: list[str] = []
        for note_start, note_end, text in notes:
            if note_start < end and note_end > start and text not in texts:
                texts.append(text)
        return texts

    total = store.total_seconds(day)
    # `today` should include a session that is still running; the text file
    # deliberately contains only closed ranges.
    if day == local_dt().date():
        try:
            total = int(status_snapshot(config).get("today_seconds", total))
        except Exception:
            pass
    if args.json:
        print(
            json.dumps(
                {
                    "date": f"{day.day:02d}.{day.month:02d}",
                    "date_iso": day.isoformat(),
                    "total_seconds": total,
                    "total": pretty_duration(total),
                    "ranges": [
                        {
                            "start": f"{start:%H:%M}",
                            "end": f"{end:%H:%M}",
                            "progress": progress_for(start, end),
                        }
                        for start, end in ranges
                    ],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    if args.total:
        print(pretty_duration(total))
        return 0
    print(f"{day.day:02d}.{day.month:02d}  {pretty_duration(total)}")
    for start, end in ranges:
        line = f"{start:%H:%M}-{end:%H:%M}"
        texts = progress_for(start, end)
        if texts:
            line += " " + "; ".join(texts)
        print(line)
    return 0


def _live_dates(config: dict[str, Any]) -> set[dt.date]:
    """Dates covered by a currently live session, so notes stay pending."""
    try:
        with open(str(config["state_file"]), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    session = data.get("session")
    if not isinstance(session, dict):
        return set()
    start = parse_iso(session.get("start"))
    last = parse_iso(session.get("last_interaction")) or start
    if not start or not last:
        return set()
    if not bool(session.get("auto")) and time.time() > last + float(config.get("grace_seconds", 300)):
        return set()
    first = local_dt(start).date()
    today = local_dt().date()
    dates: set[dt.date] = set()
    day = first
    while day <= today:
        dates.add(day)
        day += dt.timedelta(days=1)
    return dates


def cmd_progress_add(args: argparse.Namespace) -> int:
    config = _config(args)
    day = _parse_day(args.date)
    text = " ".join(args.text).strip()
    progress = ProgressStore(config)
    entry = progress.add(day, text)
    if not entry:
        print("tsm-time: empty progress text", file=sys.stderr)
        return 1
    store = IntervalStore(
        str(config["time_file"]),
        merge_gap_seconds=int(config.get("merge_gap_seconds", 60)),
        min_session_seconds=int(config.get("min_session_seconds", 5)),
    )
    # While a session is live there is no final range line yet; the daemon
    # attaches the note when that session closes.
    if progress.attach_pending(store, skip_dates=_live_dates(config)):
        store.save()
    if args.json:
        print(json.dumps(entry, indent=2, ensure_ascii=False))
    else:
        print(entry["text"])
    return 0


def cmd_progress_list(args: argparse.Namespace) -> int:
    config = _config(args)
    day = _parse_day(args.date)
    entries = ProgressStore(config).for_day(day)
    if args.json:
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return 0
    for entry in entries:
        print(entry.get("text", ""))
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    config = _config(args)
    path = str(config["time_file"])
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        open(path, "a", encoding="utf-8").close()
    return subprocess.call([editor, path])


def cmd_config(args: argparse.Namespace) -> int:
    config = _config(args)
    if args.reset:
        path = write_default_config(getattr(args, "config", None) or default_config_path())
        print(path)
        return 0
    print(json.dumps(config, indent=2, ensure_ascii=False))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    config = _config(args)
    problems: list[str] = []
    from .hyprland import Hyprland
    from .input import InputMonitor

    notes: list[str] = []
    hypr = Hyprland()
    if not hypr.ensure_instance():
        problems.append("Hyprland socket not found")
    else:
        window = hypr.active_window()
        if not window:
            notes.append("Hyprland reports no active window (normal on an empty workspace)")
    monitor = InputMonitor()
    if not monitor.available:
        problems.append("no readable /dev/input/event* devices (check the input group)")
    monitor.close()
    for key in ("data_dir", "time_file", "status_file", "state_file", "progress_file", "source_log_file"):
        print(f"{key:12s} {config.get(key)}")
    for note in notes:
        print(f"note: {note}")
    if problems:
        for problem in problems:
            print(f"problem: {problem}", file=sys.stderr)
        return 1
    print("ok")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tsm-time",
        description="Track interaction time for the TSM windows and write DD.MM / HH:MM-HH:MM ranges.",
    )
    parser.add_argument("--config", help="config file (default ~/.config/tsm-time/config.json)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")

    daemon = sub.add_parser("daemon", help="run the tracker (default)")
    daemon.add_argument("-v", "--verbose", action="store_true")
    daemon.set_defaults(func=cmd_daemon)

    probe_p = sub.add_parser("probe", help="show what the focused window classifies as")
    probe_p.add_argument("--json", action="store_true")
    probe_p.set_defaults(func=cmd_probe)

    status_p = sub.add_parser("status", help="show today's total and current session")
    status_p.add_argument("--json", action="store_true")
    status_p.set_defaults(func=cmd_status)

    report_p = sub.add_parser("report", help="show one day's ranges")
    report_p.add_argument("date", nargs="?", help="today, yesterday, DD.MM or YYYY-MM-DD")
    report_p.add_argument("--json", action="store_true")
    report_p.add_argument("--total", action="store_true", help="print only the total")
    report_p.set_defaults(func=cmd_report)

    today_p = sub.add_parser("today", help="print today's total")
    today_p.add_argument("--json", action="store_true")
    today_p.set_defaults(func=cmd_report, total=True, date="today")

    progress_p = sub.add_parser("progress", help="add or list progress notes for a day")
    progress_sub = progress_p.add_subparsers(dest="progress_command", required=True)
    progress_add = progress_sub.add_parser("add", help="add a progress note to the latest time range")
    progress_add.add_argument("--date", default="today", help="today, yesterday, DD.MM or YYYY-MM-DD")
    progress_add.add_argument("--json", action="store_true")
    progress_add.add_argument("text", nargs="+", help="progress text")
    progress_add.set_defaults(func=cmd_progress_add)
    progress_list = progress_sub.add_parser("list", help="list progress notes for a day")
    progress_list.add_argument("date", nargs="?", default="today", help="today, yesterday, DD.MM or YYYY-MM-DD")
    progress_list.add_argument("--json", action="store_true")
    progress_list.set_defaults(func=cmd_progress_list)

    edit_p = sub.add_parser("edit", help="open the time file in $EDITOR")
    edit_p.set_defaults(func=cmd_edit)

    config_p = sub.add_parser("config", help="print the effective config")
    config_p.add_argument("--reset", action="store_true", help="write the default config back")
    config_p.set_defaults(func=cmd_config)

    check_p = sub.add_parser("check", help="check Hyprland, input devices and paths")
    check_p.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args.command = "daemon"
        args.func = cmd_daemon
        if not hasattr(args, "verbose"):
            args.verbose = False
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
