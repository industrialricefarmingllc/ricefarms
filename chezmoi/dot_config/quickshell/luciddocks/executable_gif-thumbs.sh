#!/usr/bin/env bash
# gif-thumbs.sh [gif-dir] [thumb-dir]
#
# Cut a static first-frame jpg for every favourite GIF, the way
# wallpaper-thumbs.sh cuts thumbnails for the wallpaper picker. The GIF picker
# can then scroll over small cached jpgs and only load the animated files for
# the cards that settle into view.
#
# Returns immediately; missing cuts are made detached, niced and one at a time.
set -uo pipefail

DIR="${1:-$HOME/.cache/lucid-social/gifs}"
OUT="${2:-$HOME/.cache/lucid-social/gif-thumbs}"

[[ -d "$DIR" ]] || exit 0
mkdir -p "$OUT"

MISSING=()
while IFS= read -r -d '' src; do
    base="${src##*/}"
    base="${base%.*}"
    thumb="$OUT/$base.jpg"
    [[ -s "$thumb" && "$thumb" -nt "$src" ]] && continue
    MISSING+=("$src" "$thumb")
done < <(find "$DIR" -maxdepth 1 -type f -iname '*.gif' -print0)

(( ${#MISSING[@]} > 0 )) || exit 0

LOW=(nice -n 19)
command -v ionice &>/dev/null && LOW+=(ionice -c 3)

(
    exec 9>"$OUT/.lock"
    flock -n 9 || exit 0
    set -- "${MISSING[@]}"
    while (( $# >= 2 )); do
        src="$1"
        thumb="$2"
        shift 2
        [[ -s "$thumb" && "$thumb" -nt "$src" ]] && continue
        tmp="$thumb.$$.tmp.jpg"
        if command -v magick &>/dev/null; then
            # [0] is the first GIF frame; thumbnail keeps the aspect ratio
            if "${LOW[@]}" env MAGICK_THREAD_LIMIT=1 magick "$src[0]" -auto-orient \
                    -thumbnail 640x640 -background '#000000' -alpha remove -alpha off \
                    -strip -quality 82 "$tmp" 2>/dev/null; then
                mv -f "$tmp" "$thumb"
            else
                rm -f "$tmp"
            fi
        elif command -v ffmpeg &>/dev/null; then
            if "${LOW[@]}" ffmpeg -v error -y -threads 1 -i "$src" -frames:v 1 \
                    -vf "scale='min(640,iw)':-2" -q:v 4 "$tmp" </dev/null; then
                mv -f "$tmp" "$thumb"
            else
                rm -f "$tmp"
            fi
        fi
    done
    find "$OUT" -type f -name '*.jpg' -mtime +120 -delete 2>/dev/null
) </dev/null &>/dev/null &

exit 0
