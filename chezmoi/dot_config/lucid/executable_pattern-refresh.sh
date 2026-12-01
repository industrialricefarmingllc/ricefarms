#!/usr/bin/env bash
# pattern-refresh.sh - rebuild the Lucid surface tile from the active palette.
#
# Reads ~/.config/lucid/pattern.json for policy, ~/.cache/quickshell/matugen.json
# for colours, and writes ~/.cache/quickshell/pattern.json for Quickshell.
# Never touches the wallpaper or the palette itself.
set -euo pipefail

HOME="${HOME:-/home/nicerice}"
CONFIG="$HOME/.config/lucid/pattern.json"
PALETTE="$HOME/.cache/quickshell/matugen.json"
CACHE="$HOME/.cache/lucid/patterns"
LIVE="$HOME/.cache/quickshell/pattern.json"
DEFAULT="$HOME/.config/lucid/patterns/default.svg"
LEGACY_DEFAULT="$HOME/.config/quickshell/assets/patterns/default.svg"
TINT="$HOME/.config/lucid/pattern-tint.py"
PYTHON="${LUCID_PYTHON:-/usr/bin/python3}"

mkdir -p "$CACHE" "$(dirname "$LIVE")"

# One rebuild at a time; a wallpaper burst only needs the last palette.
exec 9>"$CACHE/refresh.lock" 2>/dev/null || true
if command -v flock >/dev/null 2>&1; then
    flock -n 9 || exit 0
fi

get() { # key, default
    if [ -s "$CONFIG" ] && command -v jq >/dev/null 2>&1; then
        jq -r --arg k "$1" --arg d "$2" 'if has($k) then .[$k] else $d end' "$CONFIG" 2>/dev/null || printf '%s' "$2"
    else
        printf '%s' "$2"
    fi
}

ENABLED="$(get enabled false)"
PROVIDER="$(get provider default)"
SOURCE="$(get source "")"
INTENSITY="$(get intensity 1)"
SCALE="$(get scale 128)"
OPACITY="$(get opacity 0.10)"
COLOUR_ROLE="$(get colour primary)"
SEAM="$(get seam none)"
ASPECT="$(get aspect 1)"

# A pattern stored with the current wallpaper wins over the global policy.
# The widget writes this map through pattern-set.py; switching back to the
# wallpaper restores its choice here.
LAST_APPLIED="$HOME/.cache/skwd-wall-v2/last-applied.json"
WALLPAPERS="$HOME/.config/lucid/patterns/wallpapers.json"
if [ -s "$LAST_APPLIED" ] && [ -s "$WALLPAPERS" ] && command -v jq >/dev/null 2>&1; then
    WALL_KEY="$(jq -r '(.any // .landscape // .portrait // empty) | if (.type // "") == "we" and ((.we_id // "") != "") then "we:\(.we_id)" elif ((.path // "") != "") then "file:\(.path)" else "" end' "$LAST_APPLIED" 2>/dev/null || true)"
    if [ -n "$WALL_KEY" ]; then
        SEL="$(jq -c --arg k "$WALL_KEY" '.[$k] // empty' "$WALLPAPERS" 2>/dev/null || true)"
        if [ -n "$SEL" ]; then
            PID="$(printf '%s' "$SEL" | jq -r '.id // empty')"
            SRC="$HOME/.local/share/lucid/patterns/library/$PID/pattern.svg"
            if [ "$PID" = "none" ]; then
                ENABLED=false
            elif [ -n "$PID" ] && [ -f "$SRC" ]; then
                ENABLED=true
                SOURCE="$SRC"
                PROVIDER="library"
                SEAM="none"
                ASPECT="$(printf '%s' "$SEL" | jq -r '.aspect // empty')"
                [ -n "$ASPECT" ] || ASPECT=1
                OPACITY="$(printf '%s' "$SEL" | jq -r '.opacity // empty')"
                [ -n "$OPACITY" ] || OPACITY=0.2
            fi
        fi
    fi
fi

write_live() { # enabled tile rev ink source spec
    local tmp
    tmp="$(mktemp "$LIVE.XXXXXX")"
    jq -n \
        --argjson enabled "$1" \
        --arg tile "$2" \
        --arg rev "$3" \
        --arg ink "$4" \
        --arg source "$5" \
        --arg spec "${6:-}" \
        --arg provider "$PROVIDER" \
        --arg colour "$COLOUR_ROLE" \
        --arg seam "$SEAM" \
        --argjson tilePx 512 \
        --argjson scale "$SCALE" \
        --argjson opacity "$OPACITY" \
        --argjson intensity "$INTENSITY" \
        --argjson aspect "$ASPECT" \
        '{enabled:$enabled,tile:$tile,tilePx:$tilePx,scale:$scale,opacity:$opacity,intensity:$intensity,rev:$rev,ink:$ink,source:$source,spec:$spec,provider:$provider,colour:$colour,seam:$seam,aspect:$aspect}' \
        >"$tmp"
    mv -f "$tmp" "$LIVE"
}

if [ "$ENABLED" != "true" ]; then
    write_live false "" "" "" ""
    exit 0
fi

MOTIF="$SOURCE"
if [ -z "$MOTIF" ] || [ ! -f "$MOTIF" ]; then
    MOTIF="$DEFAULT"
    [ -f "$MOTIF" ] || MOTIF="$LEGACY_DEFAULT"
fi
if [ ! -f "$MOTIF" ]; then
    echo "pattern-refresh: no motif at $MOTIF" >&2
    write_live false "" "" "" ""
    exit 0
fi

KEY=$(printf '%s|%s|%s|%s|%s|%s|%s|%s|%s' \
    "$MOTIF" "$(stat -c '%s:%Y' "$MOTIF" 2>/dev/null || echo 0)" \
    "$(stat -c '%s:%Y' "$PALETTE" 2>/dev/null || echo 0)" \
    "$(stat -c '%s:%Y' "$TINT" 2>/dev/null || echo 0)" \
    "$SCALE" "$OPACITY" "$COLOUR_ROLE" "$SEAM" "$ASPECT" | sha1sum | cut -d' ' -f1)
DIR="$CACHE/$KEY"
INK="$(jq -r --arg role "$COLOUR_ROLE" '.[$role] // .primary // .source_color // "#ffb1c0"' "$PALETTE" 2>/dev/null || echo '#ffb1c0')"

if [ ! -s "$DIR/tile.png" ]; then
    mkdir -p "$DIR"
    "$PYTHON" "$TINT" --motif "$MOTIF" --palette "$PALETTE" --out "$DIR" --color "$INK" --seam "$SEAM" --aspect "$ASPECT" >/dev/null
fi

write_live true "$DIR/tile.png" "$KEY" "$INK" "$MOTIF" "$DIR/spec.png"

# Keep the last two weeks of palettes; the cache is small (one PNG per key).
find "$CACHE" -mindepth 1 -maxdepth 1 -type d -mtime +14 -exec rm -rf {} + 2>/dev/null || true
