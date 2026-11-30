#!/bin/sh
# Keep the service and the Lucid shell widget on the same contract.
# Run from anywhere: ./scripts/check-widget.sh
set -eu

REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SHELL_DIR=${LUCID_SHELL:-"$HOME/src/lucid-shell"}
WIDGET="$SHELL_DIR/lucidwidgets/SocialWidget.qml"
CATALOGUE="$SHELL_DIR/Widgets.qml"

fail() { printf 'check-widget: %s\n' "$*" >&2; exit 1; }
note() { printf '  %s\n' "$*"; }

[ -d "$SHELL_DIR" ] || fail "Lucid shell not found at $SHELL_DIR (set LUCID_SHELL)"
[ -f "$WIDGET" ] || fail "missing $WIDGET"
[ -f "$CATALOGUE" ] || fail "missing $CATALOGUE"

printf 'lucid-social contract check\n'
note "repo:  $REPO"
note "shell: $SHELL_DIR"

model_version=$(cd "$REPO" && /usr/bin/python3 -c 'from lucid_social import model; print(model.SCHEMA_VERSION)')
widget_version=$(sed -n 's/.*property int schemaVersion: *\([0-9][0-9]*\).*/\1/p' "$WIDGET" | head -1)
[ -n "$widget_version" ] || fail "could not read schemaVersion from $WIDGET"
[ "$model_version" = "$widget_version" ] || fail "schema mismatch: model=$model_version widget=$widget_version"
note "schemaVersion: $model_version (model + widget)"

grep -q '"id": "social"' "$CATALOGUE" || fail "Widgets.qml has no social catalogue entry"
grep -q '"resizeAxis": "vertical"' "$CATALOGUE" || fail "social variant is not vertical-only"
grep -q '"w": 320' "$CATALOGUE" || fail "social variant is not on the 320 px column"
note "catalogue: social/feed, 320 px, vertical-only"

for name in SocialWidget.qml social/SocialPostCard.qml social/SocialMedia.qml \
            social/SocialCommentRow.qml social/SocialComposer.qml \
            social/SocialSourcePicker.qml social/SocialAvatar.qml \
            social/SocialLikeButton.qml social/SocialMediaViewer.qml \
            social/SocialBody.qml social/emoji.js social/MediaActions.qml \
            social/SocialReactions.qml social/ReactionPicker.qml; do
    [ -f "$SHELL_DIR/lucidwidgets/$name" ] || fail "missing widget file: lucidwidgets/$name"
done
note "widget files: present"

if grep -q 'PreserveAspectCrop' "$SHELL_DIR/lucidwidgets/social/SocialMedia.qml"; then
    fail "SocialMedia must not crop media (PreserveAspectCrop found)"
fi
note "media: PreserveAspectFit only"

grep -q 'cdn.discordapp.com/emojis' "$SHELL_DIR/lucidwidgets/social/emoji.js" \
    || fail "emoji.js does not render Discord custom/FakeNitro emoji"
grep -q 'const textOf' "$REPO/lucid_social/adapters/x_browser.py" \
    || fail "x_browser does not preserve emoji alt text"
grep -q 'discover more' "$REPO/lucid_social/adapters/x_browser.py" \
    || fail "x_browser does not stop threads at the Discover more rail"
grep -q 'unicodeEmojiImage' "$SHELL_DIR/lucidwidgets/social/SocialComposer.qml" \
    || fail "composer does not paint Unicode emoji as Twemoji SVGs"
grep -q 'emojiRects' "$SHELL_DIR/lucidwidgets/social/SocialBody.qml" \
    || fail "SocialBody does not overlay live Twemoji on rich-text slots"
grep -q 'emojiLabel' "$SHELL_DIR/lucidwidgets/SocialWidget.qml" \
    || fail "SocialWidget does not render emoji in author names"
grep -q 'MediaActions' "$SHELL_DIR/lucidwidgets/social/SocialMedia.qml" \
    || fail "media cards have no copy/download actions"
grep -q 'reaction' "$SHELL_DIR/lucidwidgets/SocialWidget.qml" \
    || fail "widget has no reaction plumbing"
note "emoji: Twemoji SVG in bodies, names + composer, Discord CDN, X alt text"

# The widget must reject a different wire version and use the canonical schemas.
grep -q 'lucid.social/feed' "$WIDGET" || fail "widget does not check the feed schema id"
grep -q 'lucid.social/thread' "$WIDGET" || fail "widget does not check the thread schema id"
note "envelopes: feed + thread checked"

printf 'all checks passed\n'
