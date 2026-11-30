# tsm-time

Bespoke interaction-time tracking for the TSM workstation.  It watches the
focused Hyprland window, identifies the few windows that count, and writes the
day's ranges to a plain text file:

```text
25.07
05:20-06:41 wrote parser
09:44-12:33

27.07
18:03-19:22
```

The service is intentionally split into adapters so adding another target does
not mean touching the timer.  There are no Python dependencies outside the
standard library.

## What counts

| Target | How it is identified | Needs input? |
| --- | --- | --- |
| Zed with `tsm/web` or `tsm/invoicer` | Hyprland class + Zed's workspace DB (`~/.local/share/zed/db/*/db.sqlite`) and the window title | yes |
| kitty showing the remote `dev` tmux window named `tsm` | local mosh/SSH connection identity → remote `tmux list-clients` (session `main`, window 8 at the moment) | yes |
| kitty showing remote `dev` tmux window 0 | same mapping, but the window is **neutral**: it never cancels and never starts time | — |
| Discord 4 | `discord` window + `DISCORD_USER_DATA_DIR=~/.config/discord-alt3` in the process environment | yes |
| Slack PWA | Helium DevTools URL (`app.slack.com`) or the installed PWA class `crx_dahmoc…` | yes |
| Helium on `tradeskillmaster.*` or `tsm.localhost` | Helium DevTools page URL | yes |
| Helium on GitHub signed in as `reoquitous` | GitHub page host + the page's `user-login` metadata queried through Helium DevTools | yes |
| Helium on Google services signed in as `reo@tradeskillmaster.com` | Google page host + Google's `ListAccounts` endpoint queried from the browser profile | yes |
| active opencode session under remote `~/dev/tsm` | opencode session API: busy newer than idle | **no** |

“Input” means a key press/repeat, mouse button, wheel or pointer motion, touch
or tablet event read from `/dev/input/event*`.  Mouse movement is included on
purpose: moving to and reading a page is still interaction.

### Grace and cancellation

* Time starts on the first interaction with an eligible focused window.
* A session is only **eligible** once its interactions span at least **5
  seconds**.  When it passes the gate, the whole span — including those first
  5 seconds — is counted.  A pending session that is cancelled, or whose grace
  runs out, before reaching 5 seconds is discarded.
* After the last interaction the session continues for **5 minutes**.
* Switching between valid sources — tmux to a tracked browser tab, then to Zed,
  for example — keeps the **same session**.  The 5-second gate is not
  retriggered, and already-eligible time stays continuous across the switch.
* Focusing an unrelated window starts a fresh **5-second cancellation
  timeout**.  Returning to a valid or neutral window before it expires cancels
  the timeout; otherwise the session stops at the end of the timeout.  Another
  unrelated window does not reset that timeout.
* Neutral windows — tsm tmux window 0, local kitty windows, and Lucid's own
  `org.quickshell`/`lucid-*` surfaces — do not cancel a session and do not add
  time.  Switching to a local kitty window lets the ordinary 5-minute grace run
  out instead of starting the 5-second cancellation timeout.
* An **active opencode session under the remote `~/dev/tsm` tree**
  (`~/dev/tsm/web`, `~/dev/tsm/invoicer`, or the repo root) keeps the session
  alive in the **background**, even while another window is focused.  This
  uses opencode's own session API: a session is running when `time.busy` is
  newer than `time.idle`; a finished session leaves `idle` at or after `busy`.
  A stale pane title, a leftover TUI process, or an opencode session in a
  different project does not count.  It uses the same 5-second gate, then
  counts continuously until that session finishes.  When it does, normal
  focus/grace rules resume.

## Where the data lives

```text
~/.local/share/tsm-time/time.txt       canonical text ranges + optional progress text
~/.local/share/tsm-time/progress.json  the day's progress list
~/.local/share/tsm-time/sources.log    diagnostic per-source intervals (overlaps allowed)
~/.local/share/tsm-time/status.json    session total, overwritten every few seconds
~/.local/share/tsm-time/state.json     minimal crash-recovery state, overwritten
~/.config/tsm-time/config.json         rules/thresholds
```

`sources.log` is diagnostic only.  Each line is one source interval with
start/end timestamps, exact seconds, `foreground`/`background`, target id and
target label.  Background opencode can overlap a foreground source; that is
intentional.  The log is never used when summing time, so overlapping lines do
not double-count anything in `time.txt`.

Only finished sessions are written to `time.txt`.  `status.json` contains only
the date, total, `active` flag, whether a relevant window is open, and
timestamps — no window title, URL, project or target label.  While a session is
live its seconds are included in that total
(and the bar ticks locally between writes); when the session finishes the text
file records it at minute precision.  `state.json` contains only the session
start, last interaction and automatic flag for crash recovery.  On startup a
session left by a crash is finalised at its last interaction plus grace (or now
for automatic sessions), then cleared.

Ranges in `time.txt` are rounded to the nearest minute.  Ranges separated by 60
seconds or less are merged.  A session crossing midnight is split between the
two days.

### Privacy

There is no general application log.  The systemd unit sends stdout and stderr
to `/dev/null`, and the daemon is silent unless run manually with `-v` for a
debugging session.  The explicitly requested `sources.log` keeps source labels
and intervals only — no URLs, window titles or account names.  It is
diagnostic, never summed into the time totals, and can be deleted at any time.
The canonical history remains the time ranges in `time.txt`.

## Progress notes

The clock's **Today** tab has one Progress card above the reminder bar.  It
shows the day's notes as a vertical list and has a pill-shaped add field.  The
card — and the clock panel — grow as more notes are added.  Add a note there and
it is appended to the latest time range for that day:

```text
28.11
01:13-01:50 fixed the Traefik port conflict
```

Notes are kept in `progress.json` so the UI can list them immediately, and are
mirrored onto the latest range in `time.txt`.  If a session is still live, the
note stays pending until that session closes; several notes on one range are
joined with `; `.  Ranges without a note stay plain.

```sh
tsm-time progress add --date today -- "fixed login redirect"
tsm-time progress list today
```

## Lucid bar

The counter lives in the centre clock pill, in the same chip row as the
recording counter and the date/time.  It is blue, shows `H:MM:SS`, and reads
`status.json`; while a session is live it advances every second.  It is hidden
unless at least one tracked target window is actually open (focused or in the
background), and the row closes up without leaving a gap.  Clicking it is not
required.  The component source is `lucid-shell/lucidbar/TimeTodayChip.qml`
(the live config symlinks to it).

The displayed total is **session-based**: it sums every tracked day since the
current boot.  If the machine stays up over midnight, yesterday and today are
combined; after a reboot it starts from the current day.  `time.txt` itself
remains per-day.  `tsm-time status` shows the session range; `tsm-time today`
and `tsm-time report` stay day-scoped.

## Commands

```sh
tsm-time daemon          # run in the foreground
tsm-time status [--json] # today's total and whether a session is live
tsm-time report 25.07    # one day's ranges + progress text
tsm-time today           # only the total
tsm-time progress add --date today -- "fixed login redirect"
tsm-time progress list today
tsm-time probe --json    # why the focused window does/doesn't count
tsm-time check           # Hyprland socket, input devices, paths
tsm-time edit            # edit the text file in $EDITOR
tsm-time config          # print the effective config
```

`./install.sh` links `bin/tsm-time` into `~/.local/bin`, installs the systemd
user unit, and starts it.  `systemctl --user status tsm-time` for the service.

## Architecture

```text
hyprland.py   focused Hyprland window (hyprctl)
input.py      /dev/input/event* → interaction timestamps
tmux.py       local kitty PID → local tmux client → session/window
remote_tmux.py local mosh/SSH connection → remote tmux client → session/window
zed.py        Zed sqlite workspace paths + title matching
browser.py    Helium /json/list + CDP (title, URL, Google/GitHub account)
rules.py      config-driven target/neutral/cancel classification
engine.py     session + grace state machine
store.py      DD.MM / HH:MM-HH:MM parsing, merging, rendering
daemon.py     polling loop, status/state writes, probe
```

### Adding another target

Add an entry to `targets` in `~/.config/tsm-time/config.json`.  Existing target
types:

* `process` — Hyprland class regex, optionally a process environment marker.
* `zed` — Zed class regex plus project suffixes.
* `tmux` — local tmux session regex and optional window range.
* `remote_tmux` — SSH host, optional session regex, window name and/or window index.
* `browser` — URL regex, GitHub login, Google-service + account, or a PWA class fallback.

Neutral windows are a target with `"neutral": true`, or go in the top-level
`neutral.class_regex` / `neutral.title_regex` lists.

## Caveats / known limits

* Hyprland on Wayland does not expose input or window contents over IPC.  The
  tracker uses raw input plus app-specific content sources.  If a browser is
  not launched with `--remote-debugging-port`, URL/account matching falls back
  to window title (and the Slack PWA class); GitHub/Google account rules cannot
  be verified in that case.
* Helium's main profile already passes `--remote-debugging-port=9222` via
  `~/.config/helium-browser-flags.conf`.  The tracker only talks to it on
  loopback.
* Remote tmux is matched by mapping the local mosh UDP port (or SSH client
  port) to the remote tmux client, then reading that client's current window.
  The remote probe is read-only and runs over the existing `ssh dev`
  connection.  If several SSH sessions share one ControlMaster and their ports
  cannot be distinguished, it falls back only when there is a single matching
  remote client.
* The remote window `tsm` is matched by name, so it survives moving from window
  8 to another index.  Window 0 is neutral by explicit request.
* The opencode rule is tied to the active remote `tsm` tmux window.  It counts
  without typing while that window is focused; it does not count while you are
  looking at a different window.
* Lucid's bar surfaces are neutral so clicking the bar does not cancel a
  session.  Other floating dialogs (e.g. a file picker) do cancel, which is the
  conservative choice.
