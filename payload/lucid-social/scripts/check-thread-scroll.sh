#!/usr/bin/env bash
# Live regression check for a Social widget's thread viewport.
#
# Opens Discord posts from the loaded feed, finds a thread with zero comments
# when possible, scrolls it to the very bottom, then forces thread refreshes
# and asserts the scroll position and comment summary do not move. Run it while
# the card is idle (do not click/scroll the card during the check).
#
# Usage: ./scripts/check-thread-scroll.sh [social-<screen>] [item-id]
set -euo pipefail

TARGET="${1:-social-dp-1}"
REQUESTED_ITEM="${2:-}"
IPC=(qs ipc call -- "$TARGET")
PY=/usr/bin/python3

if ! qs ipc show 2>/dev/null | rg -q "^target $TARGET"; then
    echo "FAIL: no IPC target '$TARGET'" >&2
    exit 2
fi

field() {
    "${IPC[@]}" state | "$PY" -c "import json,sys;d=json.load(sys.stdin);v=d.get('$1');print('' if v is None else v)"
}

wait_feed() {
    local started
    started=$(date +%s)
    while true; do
        local items
        items=$(field items)
        if [ -n "$items" ] && [ "$items" -gt 0 ]; then
            return 0
        fi
        if (( $(date +%s) - started > 120 )); then
            return 1
        fi
        sleep 1
    done
}

wait_thread() {
    local id="$1" started
    started=$(date +%s)
    while true; do
        if [ "$(field id)" = "$id" ] \
            && [ "$(field opening)" = "False" ] \
            && [ "$(field loading)" = "False" ]; then
            return 0
        fi
        if (( $(date +%s) - started > 150 )); then
            return 1
        fi
        sleep 1
    done
}

wait_scrollable() {
    local started
    started=$(date +%s)
    while true; do
        local h v
        h=$(field height)
        v=$(field viewport)
        if [ -n "$h" ] && [ -n "$v" ] && [ "$h" -gt "$v" ]; then
            return 0
        fi
        if (( $(date +%s) - started > 90 )); then
            return 1
        fi
        sleep 1
    done
}

wait_settle() {
    local stable=0 previous=""
    for _ in $(seq 1 40); do
        current="$(field height)/$(field context)/$(field comments)"
        if [ "$current" = "$previous" ]; then
            stable=$((stable + 1))
        else
            stable=0
            previous="$current"
        fi
        [ "$stable" -ge 3 ] && return 0
        sleep 1
    done
    return 1
}

"${IPC[@]}" load >/dev/null

if ! wait_feed; then
    echo "FAIL: feed did not load" >&2
    exit 1
fi

# Try a few zero-comment candidates; the feed's count can be stale.
if [ "$REQUESTED_ITEM" != "" ]; then
    candidates=("$REQUESTED_ITEM")
else
    mapfile -t candidates < <("${IPC[@]}" list | rg '^discord\|.*\|0$' | cut -d'|' -f2 | head -6)
fi
if [ "${#candidates[@]}" -eq 0 ]; then
    echo "SKIP: no zero-comment Discord post in the loaded feed" >&2
    exit 0
fi

item=""
for candidate in "${candidates[@]}"; do
    "${IPC[@]}" open "$candidate" >/dev/null
    if wait_thread "$candidate"; then
        item="$candidate"
        [ "$(field comments)" -eq 0 ] && break
    fi
done

if [ -z "$item" ]; then
    echo "FAIL: could not open a Discord thread" >&2
    exit 1
fi

if ! wait_scrollable; then
    echo "SKIP: thread content is not taller than the viewport" >&2
    exit 0
fi
if ! wait_settle; then
    echo "FAIL: thread content did not settle" >&2
    exit 1
fi

comments=$(field comments)
summary=$(field summary)
echo "opened $item comments=$comments summary='$summary'"

"${IPC[@]}" scrollBy 100000 >/dev/null
sleep 1

baseline_y=$(field y)
baseline_h=$(field height)
viewport=$(field viewport)
bottom=$(field bottom)
echo "baseline y=$baseline_y height=$baseline_h viewport=$viewport bottom=$bottom"

if [ "$viewport" -ge "$baseline_h" ]; then
    echo "SKIP: thread is shorter than the viewport, nothing to scroll" >&2
    exit 0
fi
if [ "$bottom" != "True" ]; then
    echo "FAIL: scrollBy did not reach the bottom (y=$baseline_y height=$baseline_h viewport=$viewport)" >&2
    exit 1
fi

for attempt in 1 2 3 4; do
    "${IPC[@]}" refresh >/dev/null
    sleep 2
    y=$(field y)
    h=$(field height)
    bottom=$(field bottom)
    now_summary=$(field summary)
    if [ "$y" -ne "$baseline_y" ] || [ "$bottom" != "True" ]; then
        echo "FAIL: refresh $attempt moved the bottom: y $baseline_y -> $y (height $baseline_h -> $h, bottom=$bottom)" >&2
        exit 1
    fi
    if [ "$now_summary" != "$summary" ]; then
        echo "FAIL: summary changed after refresh $attempt: '$summary' -> '$now_summary'" >&2
        exit 1
    fi
done

if [ "$comments" -eq 0 ]; then
    case "$summary" in
        0\ *|0) ;;
        *) echo "FAIL: empty thread summary is not a numeric zero: '$summary'" >&2; exit 1 ;;
    esac
fi

last_y="$baseline_y"
for _ in $(seq 1 5); do
    sleep 1
    y=$(field y)
    if [ "$y" -ne "$last_y" ]; then
        echo "FAIL: idle scroll moved: $last_y -> $y" >&2
        exit 1
    fi
    last_y="$y"
done

if [ "$comments" -eq 0 ]; then
    echo "PASS: zero-comment thread stayed at y=$baseline_y across 4 refreshes and 5 idle seconds"
else
    echo "PASS: thread stayed at y=$baseline_y across 4 refreshes and 5 idle seconds (no zero-comment candidate settled)"
fi

# Mid-thread: scrolling away from the bottom must also survive refreshes.
"${IPC[@]}" scrollBy -600 >/dev/null
sleep 1
mid_y=$(field y)
mid_bottom=$(field bottom)
if [ "$mid_bottom" = "False" ] && [ "$mid_y" -ne "$baseline_y" ]; then
    for attempt in 1 2; do
        "${IPC[@]}" refresh >/dev/null
        sleep 2
        y=$(field y)
        if [ "$y" -ne "$mid_y" ]; then
            echo "FAIL: mid-thread refresh $attempt moved: $mid_y -> $y" >&2
            exit 1
        fi
    done
    for _ in $(seq 1 3); do
        sleep 1
        y=$(field y)
        if [ "$y" -ne "$mid_y" ]; then
            echo "FAIL: mid-thread idle moved: $mid_y -> $y" >&2
            exit 1
        fi
        mid_y="$y"
    done
    echo "PASS: mid-thread stayed at y=$mid_y across 2 refreshes and 3 idle seconds"
fi
