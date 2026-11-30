import QtQuick
import qs

// The bento both pickers share: the selected card large in the middle of the
// left, the next cards in tiles of different sizes to its right and the ones
// before it stacked at the edge. The wallpaper picker and the GIF tab only
// differ in what each slot paints and what activating it does.
//
// The columns are dynamic: near the start or end of the model the cards that
// do not exist are not reserved. The remaining columns share the full width,
// so there is never an empty column-sized gap. A single previous/next card
// fills its column instead of leaving half of it blank.
WallpaperSlots {
    id: root

    // the bento's cards are real rounded shapes, so they take the shell's
    // squircle curve rather than a plain circular corner
    squircle: true
    // same corner as the other wallpaper previews (Settings tiles and the
    // strip), so the bento does not invent a second card radius
    readonly property int corner: Theme.radiusSm
    // offsets -2..3 are the only cards the bento can draw; the extra slot in
    // the base reach was another picture decoded for no visible pixel
    visibleReach: 3

    // Settings -> Theme -> Bento: how large the main card is, and whether the
    // cards before it are shown at all (without them the main one starts at
    // the edge)
    property bool showPrev: Prefs.wallpaperBentoPrev !== false
    readonly property real heroShare: Prefs.wallpaperBentoHero === "small" ? 0.28 : (Prefs.wallpaperBentoHero === "large" ? 0.45 : 0.34)
    readonly property real gap: 8
    readonly property int here: Math.max(0, root.currentIndex)
    // cards that actually exist on either side of the selection
    readonly property int prevCount: root.showPrev ? Math.min(2, root.here) : 0
    readonly property int nextCount: Math.max(0, Math.min(3, root.count - 1 - root.here))
    readonly property bool hasPrev: root.prevCount > 0
    readonly property bool hasA: root.nextCount >= 1
    readonly property bool hasB: root.nextCount >= 2
    readonly property bool hasB2: root.nextCount >= 3
    readonly property int columns: 1 + (root.hasPrev ? 1 : 0) + (root.hasA ? 1 : 0) + (root.hasB ? 1 : 0)
    readonly property real avail: Math.max(1, root.width - Math.max(0, root.columns - 1) * root.gap)

    // The shares the old fixed bento used, normalised over the columns that
    // are present. With every column shown this is the same 11 / hero / rest
    // split as before; with a missing column the others take its width.
    readonly property real prevWeight: root.hasPrev ? 11 : 0
    readonly property real mainWeight: root.heroShare * 100
    readonly property real restWeight: Math.max(0, 100 - root.prevWeight - root.mainWeight)
    readonly property real aWeight: root.hasA ? (root.hasB ? root.restWeight * 0.56 : root.restWeight) : 0
    readonly property real bWeight: (root.hasA && root.hasB) ? root.restWeight * 0.44 : 0
    readonly property real totalWeight: root.prevWeight + root.mainWeight + root.aWeight + root.bWeight
    readonly property real unit: root.totalWeight > 0 ? root.avail / root.totalWeight : 0
    readonly property real prevW: root.hasPrev ? root.unit * root.prevWeight : 0
    readonly property real mainW: root.unit * root.mainWeight
    readonly property real aW: root.hasA ? root.unit * root.aWeight : 0
    readonly property real bW: (root.hasA && root.hasB) ? root.unit * root.bWeight : 0
    readonly property real xMain: root.hasPrev ? root.prevW + root.gap : 0
    readonly property real xA: root.hasA ? root.xMain + root.mainW + root.gap : 0
    readonly property real xB: root.hasB ? root.xA + root.aW + root.gap : 0
    readonly property real half: (root.stageH - root.gap) / 2
    readonly property real tall: Math.round((root.stageH - root.gap) * 0.58)
    readonly property real short: (root.stageH - root.gap) - root.tall

    slotRect: function (offset) {
        switch (offset) {
        case 0:
            return root.cell(root.xMain, 0, root.mainW, root.stageH, root.corner, 1);
        case 1:
            if (root.hasA)
                return root.cell(root.xA, 0, root.aW, root.stageH, root.corner, 0.95);

            break;
        case 2:
            if (root.hasB)
                return root.cell(root.xB, 0, root.bW, root.hasB2 ? root.tall : root.stageH, root.corner, 0.9);

            break;
        case 3:
            if (root.hasB2)
                return root.cell(root.xB, root.tall + root.gap, root.bW, root.short, root.corner, 0.9);

            break;
        case -1:
            if (root.hasPrev)
                return root.cell(0, 0, root.prevW, root.prevCount >= 2 ? root.half : root.stageH, root.corner, 0.8);

            break;
        case -2:
            if (root.prevCount >= 2)
                return root.cell(0, root.half + root.gap, root.prevW, root.half, root.corner, 0.7);

            break;
        }
        // out of the picture: parked past the edge it left by
        return root.cell(offset > 0 ? root.width : -root.mainW, 0, root.bW, root.half, root.corner, 0);
    }

    function cell(x, y, w, h, r, o) {
        return {
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "r": r,
            "o": o
        };
    }
}
