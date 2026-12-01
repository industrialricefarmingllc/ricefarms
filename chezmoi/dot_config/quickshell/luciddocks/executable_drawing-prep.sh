#!/usr/bin/env bash
# Prepare skwd's drawing artifacts for one wallpaper, cached by content hash.
#
#   drawing-prep.sh <image>
#
# Writes ~/.cache/liquid-shell/drawings/<sha256>/{drawing.png,strokes.bin,
# manifest.json,order.png} and then points
# ~/.cache/liquid-shell/drawings/current.json at it, so the shell can load the
# real skwd ink map and stroke order for the wallpaper it is revealing.
#
# The pack's native WebGPU provider runs through Vulkan on the NVIDIA GPU and
# takes ~15 s per new wallpaper, with a CPU fallback (~25 s) if the provider is
# unavailable or an operator is unsupported. The cache makes every later apply
# instant. Both the reveal's first-time preparation and the idle warm sweep use
# the GPU; the CPU fallback is only for a failed or unavailable WebGPU device.
set -euo pipefail

SRC="${1:-}"
[ -n "$SRC" ] && [ -f "$SRC" ] || exit 0

BIN="$HOME/.local/bin/skwd-wall-draw"
PACK="$HOME/.local/share/skwd-drawing/pack/pack.json"
ORDER="$HOME/.config/quickshell/luciddocks/drawing-order.py"
ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/liquid-shell/drawings"
CURRENT="$ROOT/current.json"

[ -x "$BIN" ] && [ -f "$PACK" ] || exit 0

SHA=$(sha256sum "$SRC" | cut -d' ' -f1)
DIR="$ROOT/$SHA"
LOCK="$ROOT/$SHA.lock"

mkdir -p "$ROOT"

publish() {
    local width height
    width=$(jq -r '.width // 0' "$DIR/manifest.json" 2>/dev/null || echo 0)
    height=$(jq -r '.height // 0' "$DIR/manifest.json" 2>/dev/null || echo 0)
    [ "$width" -gt 0 ] && [ "$height" -gt 0 ] || return 0
    jq -n --arg source "$SRC" --arg dir "$DIR" --argjson width "$width" --argjson height "$height" \
        '{source:$source,dir:$dir,width:$width,height:$height}' > "$CURRENT.tmp.$$"
    mv -f "$CURRENT.tmp.$$" "$CURRENT"
}

ready() {
    [ -s "$DIR/order.png" ] && [ -s "$DIR/drawing.png" ]
}

if ready; then
    publish
    exit 0
fi

# A reveal only wants to *publish* an already-prepared artifact. Never start
# the multi-second model inside the animation; the idle warm sweep owns that.
if [ "${SKWD_DRAW_CACHE_ONLY:-0}" = "1" ]; then
    exit 0
fi

# One run per wallpaper at a time. Wait for the owner instead of skipping:
# when the warm sweep is preparing this wallpaper as a reveal starts, the
# sweep is stopped and this run then finds the artifact (or prepares it).
exec 9>"$LOCK"
flock 9
# The process we waited for may have just finished the same wallpaper.
if ready; then
    publish
    exit 0
fi

TMP="$DIR.tmp.$$"
DEVICE="${SKWD_DRAW_DEVICE:-webgpu}"
run_pack() {
    rm -rf "$TMP"
    mkdir -p "$TMP"
    "$BIN" --pack "$PACK" --input "$SRC" --output "$TMP" \
        --source-sha256 "$SHA" --device "$1" >/dev/null 2>&1
}
if ! run_pack "$DEVICE"; then
    if [ "$DEVICE" = "cpu" ] || ! run_pack cpu; then
        rm -rf "$TMP"
        exit 1
    fi
fi
if ! /usr/bin/python3 "$ORDER" "$TMP/manifest.json" "$TMP/strokes.bin" "$TMP/order.png" >/dev/null 2>&1; then
    rm -rf "$TMP"
    exit 1
fi
rm -rf "$DIR"
mv -f "$TMP" "$DIR"
publish
