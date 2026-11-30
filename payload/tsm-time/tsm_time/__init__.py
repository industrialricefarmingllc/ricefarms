"""Bespoke interaction-time tracking for the TSM workstation.

The package is deliberately split into small adapters:

* hyprland  -- what window is focused
* input     -- raw /dev/input activity (keystrokes, clicks, wheel, touch)
* tmux      -- which tmux client/window a kitty window is showing
* zed       -- which Zed projects are open (Zed's sqlite workspace db)
* browser   -- Helium page URL/title/account via the DevTools protocol
* rules     -- turns those observations into target/neutral/cancel decisions
* engine    -- session/grace state machine
* store     -- the human-readable DD.MM / HH:MM-HH:MM text file

There are no third-party dependencies.  Everything is standard-library Python
plus the tools already on this machine (hyprctl, tmux, sqlite3).
"""

__version__ = "0.1.0"
