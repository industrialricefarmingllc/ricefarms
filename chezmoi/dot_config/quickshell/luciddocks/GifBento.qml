import QtQuick
import Quickshell
import Quickshell.Io
import qs

// Favourite GIFs in the wallpaper picker's bento: the selected GIF is the
// leftmost column, and the following cards fill the fixed columns to its
// right. The shared slot layout animates every card into its new place; the
// selection never drifts because no previous column is reserved.
BentoLayout {
    id: bento

    clip: true
    gifMode: true
    // The selection is always the leftmost column. The following cards are
    // grouped into as many aspect-sized columns as it takes to fill the rest
    // of the row; steps wrap around the collection.
    showPrev: false
    wrapSteps: true
    wheelAccumulate: true
    coalesceDrag: true
    visibleReach: 8
    emptyTitle: Tr.t("No favourite GIFs yet")
    emptyHint: Tr.t("Star GIFs in Discord's GIF picker and they show up here.")

    // Ctrl+R history, mirroring the wallpaper picker.
    property var randomPicks: []
    property int randomPos: -1

    signal activated(string url, string image, string label, string key)

    // The GIF view is a { count, get() } object rather than a QML model, so the
    // shared stage cannot read named roles from it directly. Mirror a wide
    // window into a ListModel: enough that ordinary scrolling never rebuilds
    // it, small enough that opening the tab does not construct 500 delegates.
    // The cached first-frame jpgs and paused playback keep the actual scroll
    // path cheap; a 200-row window shifts only every ~75 steps.
    readonly property int windowSize: 140
    readonly property int windowMargin: 16
    property int windowStart: 0
    slotModel: gifRows
    slotIndexOffset: bento.windowStart
    // The launcher shell is on screen. When it is closed (false) a model that
    // arrives may prewarm here; while the head is revealing (true) the build
    // waits for contentReady so it can never stall the entrance.
    property bool shellVisible: false
    // The window is built once, but never on the opening path. A cold direct
    // GIF hotkey releases it after the panel reveal; the after-close prewarm
    // (shell hidden) may build it while hidden, like the wallpaper picker.
    property bool contentReady: true
    property bool rowsDirty: true

    ListModel {
        id: gifRows
    }

    onModelChanged: {
        bento.rowsDirty = true;
        if (bento.contentReady || !bento.shellVisible)
            bento.rebuildAll(bento.currentIndex >= 0 ? bento.currentIndex : 0);
    }
    onContentReadyChanged: {
        if (!bento.contentReady)
            return;
        if (bento.rowsDirty)
            bento.rebuildAll(bento.currentIndex >= 0 ? bento.currentIndex : 0);
        else if (bento.active)
            bento.ensureWindow(bento.currentIndex >= 0 ? bento.currentIndex : 0);
    }
    onActiveChanged: {
        if (!bento.active)
            return;
        if (bento.contentReady && bento.rowsDirty) {
            bento.rebuildAll(bento.currentIndex >= 0 ? bento.currentIndex : 0);
        } else if (bento.contentReady) {
            if (!bento.ensureWindow(bento.currentIndex >= 0 ? bento.currentIndex : 0))
                bento.updateLayout();
        }
        bento.playbackSettled = false;
        playbackSettle.restart();
    }
    onCurrentIndexChanged: {
        if (!bento.active || !bento.contentReady)
            return;
        if (!bento.ensureWindow(bento.currentIndex))
            bento.updateLayout();
        bento.playbackSettled = false;
        playbackSettle.restart();
    }

    Timer {
        id: playbackSettle
        interval: 120
        onTriggered: bento.playbackSettled = true
    }
    Component.onCompleted: {
        if (bento.contentReady || !bento.shellVisible)
            bento.rebuildAll(bento.currentIndex >= 0 ? bento.currentIndex : 0);
        bento.runThumbs();
    }

    // The same cached-first-frame mechanism the wallpaper picker uses. The
    // script returns at once and cuts any missing jpgs detached and niced.
    readonly property string gifDir: Quickshell.env("HOME") + "/.cache/lucid-social/gifs"
    readonly property string gifThumbDir: Quickshell.env("HOME") + "/.cache/lucid-social/gif-thumbs"
    readonly property string thumbScript: Qt.resolvedUrl("gif-thumbs.sh").toString().replace("file://", "")

    function runThumbs() {
        if (gifThumbProc.running)
            return;
        gifThumbProc.running = true;
    }

    Process {
        id: gifThumbProc
        running: false
        command: ["nice", "-n", "19", bento.thumbScript, bento.gifDir, bento.gifThumbDir]
    }

    function rebuildAll(center) {
        bento.rowsDirty = false;
        if (bento.count <= 0) {
            gifRows.clear();
            bento.windowStart = 0;
            bento.currentIndex = -1;
            bento.updateLayout();
            return;
        }

        var size = Math.min(bento.windowSize, bento.count);
        var start = Math.max(0, Math.min(bento.count - size, center - Math.floor(size / 2)));
        gifRows.clear();
        bento.windowStart = start;
        for (var i = start; i < start + size; i++)
            bento.appendGif(i);

        if (bento.currentIndex < 0 || bento.currentIndex >= bento.count)
            bento.currentIndex = Math.min(bento.count - 1, Math.max(0, bento.currentIndex));
        bento.updateLayout();
    }

    // Returns true when the window was rebuilt (and the caller should not run
    // the layout solver a second time).
    function ensureWindow(center) {
        if (bento.count <= 0)
            return false;
        var size = Math.min(bento.windowSize, bento.count);
        var start = bento.windowStart;
        var shown = gifRows.count;
        if (shown === 0) {
            bento.rebuildAll(center);
            return true;
        }
        if (center >= start + bento.windowMargin && center < start + shown - bento.windowMargin)
            return false;
        var ideal = Math.max(0, Math.min(bento.count - size, center - Math.floor(size / 2)));
        if (ideal === start)
            return false;
        bento.rebuildAll(center);
        return true;
    }

    function gifThumbFor(image) {
        var s = String(image || "");
        var marker = "/gifs/";
        var at = s.lastIndexOf(marker);
        if (at < 0)
            return "";
        var name = s.substring(at + marker.length);
        var dot = name.lastIndexOf(".");
        if (dot <= 0)
            return "";
        return s.substring(0, at) + "/gif-thumbs/" + name.substring(0, dot) + ".jpg";
    }

    function appendGif(index) {
        var gif = bento.model ? bento.model.get(index) : null;
        if (!gif)
            return;

        // The card rows carry the static first-frame jpg cut by gif-thumbs.sh
        // as their thumb, so scrolling reads small cached images just like the
        // wallpaper picker. The animated file is only touched after settling.
        gifRows.append({
            "path": "",
            "name": String(gif.title || ""),
            "thumb": bento.gifThumbFor(gif.image),
            "preview": "",
            "kind": "gif"
        });
    }

    // The launcher's arrows and page keys drive the same one-step walk the
    // wallpaper slots use; the bento has a single horizontal axis.
    // ---- aspect-sized columns --------------------------------------------
    // The hero and every following card keep their source aspect. The
    // following cards are partitioned into consecutive columns; each column
    // gets the width that makes its stack exactly stage-height tall. All
    // partitions are scored, so the row is filled by a varying number of
    // columns instead of two arbitrary stacks.
    readonly property int layoutReach: 8
    readonly property real layoutGap: 8
    property var layoutRects: ({})

    function aspectAt(offset) {
        var index = bento.currentIndex + offset;
        var item = bento.model && index >= 0 && index < bento.count ? bento.model.get(index) : null;
        var w = item ? Number(item.width || 0) : 0;
        var h = item ? Number(item.height || 0) : 0;
        return w > 0 && h > 0 ? Math.max(0.1, w / h) : 1;
    }

    function columnWidth(offsets) {
        if (!offsets || offsets.length === 0)
            return 0;
        var inv = 0;
        for (var i = 0; i < offsets.length; i++)
            inv += 1 / bento.aspectAt(offsets[i]);
        return inv > 0 ? (bento.stageH - (offsets.length - 1) * bento.layoutGap) / inv : 0;
    }

    function makeRect(x, y, w, h, o) {
        return {
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "r": bento.corner,
            "o": o
        };
    }

    function updateLayout() {
        if (bento.count <= 0 || bento.width <= 1 || bento.stageH <= 1) {
            bento.layoutRects = ({});
            return;
        }

        var W = bento.width;
        var H = bento.stageH;
        var gap = bento.layoutGap;
        var a0 = bento.aspectAt(0);
        var w0 = Math.min(W, H * a0);
        var h0 = w0 / a0;

        var out = ({});
        out[0] = bento.makeRect(0, (H - h0) / 2, w0, h0, 1);
        var restW = W - w0 - gap;
        if (restW <= Theme.dp(24)) {
            bento.layoutRects = out;
            return;
        }

        var pool = [];
        for (var d = 1; d <= bento.layoutReach; d++) {
            if (bento.currentIndex + d < bento.count)
                pool.push(d);
        }
        if (pool.length === 0) {
            bento.layoutRects = out;
            return;
        }

        // Read the source ratios once per step, then score every partition
        // from prefix sums. The old version called model.get() for every card
        // in every partition: 1024 model reads per arrow step for eight cards.
        // This version reads eight and does only arithmetic afterwards.
        var inv = [];
        var prefix = [0];
        for (var pi = 0; pi < pool.length; pi++) {
            var a = bento.aspectAt(pool[pi]);
            inv.push(a > 0 ? 1 / a : 1);
            prefix.push(prefix[pi] + inv[pi]);
        }

        var n = pool.length;
        var cuts = 1 << Math.max(0, n - 1);
        var bestMask = 0;
        var bestErr = 1e9;
        var bestGroups = 0;
        for (var mask = 0; mask < cuts; mask++) {
            var start = 0;
            var totalW = 0;
            var groups = 0;
            for (var i = 0; i < n; i++) {
                if (i === n - 1 || (mask & (1 << i)) !== 0) {
                    var len = i - start + 1;
                    var sumInv = prefix[i + 1] - prefix[start];
                    totalW += sumInv > 0 ? (H - (len - 1) * gap) / sumInv : 0;
                    groups++;
                    start = i + 1;
                }
            }
            totalW += (groups - 1) * gap;
            var err = Math.abs(restW - totalW) + groups * 0.01;
            if (err < bestErr) {
                bestErr = err;
                bestMask = mask;
                bestGroups = groups;
            }
        }

        // Rebuild the winning partition once, not one array per candidate.
        var groupsList = [];
        var current = [];
        for (var gi = 0; gi < n; gi++) {
            current.push(pool[gi]);
            if (gi === n - 1 || (bestMask & (1 << gi)) !== 0) {
                groupsList.push(current);
                current = [];
            }
        }

        var c = bestGroups;
        var available = restW - (c - 1) * gap;
        var natural = 0;
        for (var gj = 0; gj < groupsList.length; gj++) {
            var group = groupsList[gj];
            var invSum = 0;
            for (var gk = 0; gk < group.length; gk++)
                invSum += inv[group[gk] - 1];
            natural += (H - (group.length - 1) * gap) / Math.max(0.0001, invSum);
        }
        var scale = natural > 0 ? available / natural : 1;
        var x = w0 + gap;
        for (var gl = 0; gl < groupsList.length; gl++) {
            var grp = groupsList[gl];
            var invS = 0;
            for (var gm = 0; gm < grp.length; gm++)
                invS += inv[grp[gm] - 1];
            var colW = ((H - (grp.length - 1) * gap) / Math.max(0.0001, invS)) * scale;
            var y = 0;
            for (var k = 0; k < grp.length; k++) {
                var offset = grp[k];
                var h = colW * inv[offset - 1];
                out[offset] = bento.makeRect(x, y, colW, h, 0.9);
                y += h + gap;
            }
            x += colW + gap;
        }

        bento.layoutRects = out;
    }

    slotRect: function (offset) {
        var r = bento.layoutRects[offset];
        if (r)
            return r;
        return bento.makeRect(offset > 0 ? bento.width : -100, 0, 100, 50, 0);
    }

    Connections {
        target: bento

        function onWidthChanged() {
            bento.updateLayout();
        }

        function onStableHeightChanged() {
            bento.updateLayout();
        }

        function onCountChanged() {
            bento.updateLayout();
        }
    }

    function stepHorizontal(delta) {
        bento.step(delta);
    }

    function stepVertical(delta) {
        bento.step(delta);
    }

    function pageMove(delta) {
        bento.step(delta * 3);
    }

    function goTo(index) {
        if (bento.count <= 0)
            return;

        bento.userMoved = true;
        bento.currentIndex = ((index % bento.count) + bento.count) % bento.count;
    }

    function resetSelection() {
        bento.currentIndex = bento.count > 0 ? 0 : -1;
        bento.hoveredIndex = -1;
    }

    function jumpRandom() {
        if (bento.count <= 0)
            return;

        var pick = Math.floor(Math.random() * bento.count);
        if (bento.count > 1 && pick === bento.currentIndex)
            pick = (pick + 1) % bento.count;

        var item = bento.model.get(pick);
        var picks = bento.randomPicks.slice(0, bento.randomPos + 1);
        picks.push(item ? String(item.key || "") : "");
        bento.randomPicks = picks;
        bento.randomPos = picks.length - 1;
        bento.goTo(pick);
    }

    function jumpRandomBack() {
        if (bento.randomPos <= 0)
            return;

        var next = bento.randomPos - 1;
        var key = bento.randomPicks[next];
        if (key === undefined || key === "")
            return;

        for (var i = 0; i < bento.count; i++) {
            var item = bento.model.get(i);
            if (item && String(item.key || "") === key) {
                bento.randomPos = next;
                bento.goTo(i);
                return;
            }
        }
    }

    onGifActivated: (url, image, label, key) => bento.activated(url, image, label, key)
}
