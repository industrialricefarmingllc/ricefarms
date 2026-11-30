#!/bin/sh
# Install the tracker for the current user.  No root is needed.
set -eu

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BIN_DIR="$HOME/.local/bin"
UNIT_DIR="$HOME/.config/systemd/user"

mkdir -p "$BIN_DIR" "$UNIT_DIR" "$HOME/.config/tsm-time" "$HOME/.local/share/tsm-time"
touch "$HOME/.local/share/tsm-time/time.txt"

chmod +x "$HERE/bin/tsm-time"
ln -sfn "$HERE/bin/tsm-time" "$BIN_DIR/tsm-time"

if [ ! -f "$HOME/.config/tsm-time/config.json" ]; then
    "$BIN_DIR/tsm-time" config --reset >/dev/null
fi

install -m 644 "$HERE/systemd/tsm-time.service" "$UNIT_DIR/tsm-time.service"

systemctl --user daemon-reload
systemctl --user enable tsm-time.service
systemctl --user restart tsm-time.service

printf '%s\n' "Installed tsm-time."
printf '%s\n' "  time file: ~/.local/share/tsm-time/time.txt"
printf '%s\n' "  config:    ~/.config/tsm-time/config.json"
printf '%s\n' "  status:    tsm-time status"
printf '%s\n' "  probe:     tsm-time probe"
printf '%s\n' "  no application logs are kept; only the time ranges are written."
