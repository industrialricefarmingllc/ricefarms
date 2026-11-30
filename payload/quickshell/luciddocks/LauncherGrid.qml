import QtQuick
import QtQuick.Window
import Qt5Compat.GraphicalEffects
import Quickshell
import Quickshell.Widgets
import qs
import qs.lucidui
import "../squircle"

// Pibble's apps page, wearing the launcher's own metrics: a paged wall of app
// tiles (twelve columns at the widest launcher, eight at the mid width, four in
// the narrow dock face) that springs in as a staggered cascade and marks the
// keyboard selection with the accent-container tint. Paging and the arrow walk
// are pibble's too (see LauncherState.vMove / pageJump there), so the grid
// moves the way the grid it came from does.
Item {
    id: root

    property var model: null
    // emoji rows use the same wall and paging, with a glyph instead of an icon
    property bool emojiMode: false
    property string emptyLabel: ""
    property int currentIndex: 0
    // true only while the wall is actually on screen (the panel body is open
    // and the Apps view is showing). Cells fill silently while it is false, so
    // the one visible cascade is the entrance below rather than a wave that
    // already played behind a closed panel.
    property bool active: false
    // bumped by the face whenever the dock rewrites its rows. These cells are
    // not a view's delegates, so model.get() needs a dependency to re-evaluate
    // when rows are replaced in place (same key, new title/icon).
    property int revision: 0
    // Layout box for the open panel. The collapsed head is narrower than the
    // open body; reading the live width here made cols 8 -> 12 and pageSize
    // 32 -> 48 on every open, creating 16 delegates and resizing every icon
    // layer. The face passes the settled open size, so the wall is built once,
    // while the head is still folded, and opening never relayouts it.
    property real layoutWidth: width
    property real layoutHeight: height

    // pibble's grid, with four rows so the wall fills the launcher body.
    // The widest expanded launcher adds a third tier: the panel's extra 50%
    // buys four more columns instead of just larger tiles, so the wall actually
    // uses the room while the icons stay at their 1.5x size. A narrow dock
    // launcher keeps the four it had.
    readonly property int cols: root.layoutWidth >= Theme.dp(860) ? 12 : (root.layoutWidth >= Theme.dp(520) ? 8 : 4)
    readonly property int rows: 4
    readonly property int pageSize: cols * rows
    readonly property int count: model ? model.count : 0
    readonly property int pageCount: pageSize > 0 ? Math.ceil(count / pageSize) : 0
    readonly property int page: pageSize > 0 ? Math.floor(Math.max(0, currentIndex) / pageSize) : 0
    readonly property int pageStart: page * pageSize

    // pibble's drawer geometry, narrowed to the launcher's content width. The
    // tile centres the icon at 44% of its width, lifted to 66% so application
    // icons and emoji glyphs read 1.5x larger in the same wall.
    readonly property real cs: Prefs.launcherScale
    // Device pixels the icon is actually painted at: the face is scaled 1.35x
    // and the output has a fractional dpr. A flat 3x was 1.66x the needed
    // pixels on this 1.333x output; keep 3x only where a 4K output needs it.
    readonly property real iconTexScale: Math.max(2, Math.min(3, Screen.devicePixelRatio * 1.35))
    // item contents are sized against the four-column tile by this factor;
    // the caption keeps its own (unscaled) size
    readonly property real itemScale: 1.0
    readonly property real iconShare: 0.44 * 1.5
    readonly property real padX: Theme.dp(8)
    readonly property real gap: Theme.dp(18)
    // the fourth row gets the vertical room; gaps stay generous rather than
    // stretching the tiles to fill every pixel
    readonly property real padY: Theme.dp(8)
    readonly property real rowGap: Theme.dp(12)
    readonly property real tileW: {
        // rows stay fixed; on a short panel shrink the tiles rather than
        // clipping the last row (a large scale or the external launcher's
        // golden-ratio top margin can both leave less height than the grid's
        // natural one)
        var byWidth = Math.max(1, (root.layoutWidth - 2 * root.padX - (root.cols - 1) * root.gap) / root.cols);
        var avail = root.layoutHeight - 2 * root.padY - (root.rows - 1) * root.rowGap;
        if (avail <= 0)
            return byWidth;

        var byHeight = (avail / root.rows - root.fixedH) / (root.iconShare * root.itemScale);
        return Math.max(1, Math.min(byWidth, byHeight));
    }
    readonly property real iconBox: Math.round(tileW * root.iconShare * itemScale)
    readonly property real iconSize: Math.round(iconBox * 0.58)
    readonly property int captionSize: Math.max(9, Math.round(Theme.typeSize("bodyMedium") * cs))
    readonly property real captionH: Math.max(Math.round(13 * cs * itemScale), Math.round(captionSize * 1.25))
    readonly property real fixedH: Math.round(8 * cs * itemScale) + captionH
    readonly property real tileH: iconBox + fixedH
    readonly property real gridH: rows * tileH + (rows - 1) * rowGap
    // what the dock sizes the panel to while this is the whole content, from
    // the width alone so it can't feed back into the height it is measuring
    readonly property real naturalHeight: rows * (Math.round(Math.max(1, (root.layoutWidth - 2 * padX - (cols - 1) * gap) / cols) * root.iconShare * itemScale) + fixedH) + (rows - 1) * rowGap + 2 * padY
    // the height the drawer actually takes once the panel has had its say
    readonly property real laidOutHeight: gridH + 2 * padY

    // newInstance is true when Shift or Ctrl was held: the caller must not
    // focus an existing window for this activation
    signal activated(int index, bool newInstance)

    implicitHeight: naturalHeight

    // pibble walks the grid with the wheel, one row at a time (see its
    // backdrop wheel handler), so pages come round at the same point the
    // keyboard's Down does.
    WheelHandler {
        property real acc: 0

        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: (event) => {
            event.accepted = true;
            acc += event.angleDelta.y;
            while (acc >= 120) {
                root.stepVertical(-1);
                acc -= 120;
            }
            while (acc <= -120) {
                root.stepVertical(1);
                acc += 120;
            }
        }
    }

    onCountChanged: {
        if (currentIndex >= count)
            currentIndex = Math.max(0, count - 1);
    }
    onActiveChanged: {
        if (active)
            playEntrance();
    }
    Component.onCompleted: {
        if (active)
            playEntrance();
    }

    function playEntrance() {
        if (!root.active || entranceGuard.running)
            return ;

        // one entrance per time the wall becomes the visible content; the
        // guard folds together the active/head-only notifications that arrive
        // in the same frame. The drawer is the only entrance: the wall is
        // already built and filled, and replaying a spring on every cell was
        // 144 animators per open for content that had not moved.
        entranceGuard.restart();
        drawerEnter.restart();
    }

    Timer {
        id: entranceGuard

        interval: 80
    }

    function resetSelection() {
        currentIndex = 0;
    }

    function stepHorizontal(dir) {
        if (count === 0)
            return ;
        currentIndex = ((currentIndex + dir) % count + count) % count;
    }

    function stepVertical(dir) {
        if (count === 0)
            return ;
        currentIndex = root.vMove(currentIndex, count, cols, rows, dir);
    }

    // pibble's walk: down a column through every page, then to the top of the
    // next column; up mirrors it.
    function vMove(sel, total, cols, rows, dir) {
        if (!total)
            return 0;

        const page = cols * rows;
        const p = Math.floor(sel / page);
        const w = sel % page;
        const r = Math.floor(w / cols);
        const c = w % cols;
        const pages = Math.ceil(total / page);
        if (dir > 0) {
            const idx = r < rows - 1 ? sel + cols : (p + 1) * page + c;
            if (idx < total)
                return idx;

            const nc = c + 1;
            return (nc < cols && nc < total) ? nc : 0;
        } else {
            if (r > 0)
                return sel - cols;

            if (p > 0)
                return (p - 1) * page + (rows - 1) * cols + c;

            const nc = c > 0 ? c - 1 : cols - 1;
            for (let pp = pages - 1; pp >= 0; pp--) {
                for (let rr = rows - 1; rr >= 0; rr--) {
                    const idx = pp * page + rr * cols + nc;
                    if (idx < total)
                        return idx;
                }
            }
            return total - 1;
        }
    }

    function pageMove(dir) {
        if (!count || pageSize <= 0)
            return ;

        const pages = Math.ceil(count / pageSize);
        if (pages <= 1)
            return ;

        const w = currentIndex % pageSize;
        const cur = Math.floor(currentIndex / pageSize);
        const next = ((cur + dir) % pages + pages) % pages;
        currentIndex = Math.min(count - 1, next * pageSize + w);
    }

    function activateCurrent(newInstance) {
        if (currentIndex >= 0 && currentIndex < count)
            activated(currentIndex, newInstance === true);

    }

    // the icon a launch should grow from. zoomed cells are not delegates, so
    // the walk is over the wall's own children; an off-page index has none
    function iconItemFor(index) {
        for (var i = 0; i < tileGrid.children.length; i++) {
            var cell = tileGrid.children[i];
            if (cell && cell.appIndex === index && cell.filled && cell.iconItem)
                return cell.iconItem;
        }
        return null;
    }

    Item {
        id: drawer

        anchors.centerIn: parent
        width: root.layoutWidth
        height: root.laidOutHeight
        transformOrigin: Item.Center
        // Opacity is deliberately not animated here: it would make the whole
        // drawer an offscreen group, and the wall is already at full opacity
        // when it is revealed. Transform-only motion stays on the GPU.
        transform: Translate {
            id: drawerShift
        }

        // pibble's pane entrance: the drawer settles up into place from just
        // below, springing over its final few pixels
        ParallelAnimation {
            id: drawerEnter

            NumberAnimation {
                target: drawer
                property: "scale"
                from: 0.9
                to: 1
                duration: Theme.ms(220)
                easing.type: Easing.OutBack
                easing.overshoot: 1.8
            }

            NumberAnimation {
                target: drawerShift
                property: "y"
                from: 40
                to: 0
                duration: Theme.ms(220)
                easing.type: Easing.OutBack
                easing.overshoot: 1.8
            }

        }

        Grid {
            id: tileGrid

            anchors.horizontalCenter: parent.horizontalCenter
            anchors.verticalCenter: parent.verticalCenter
            columns: root.cols
            columnSpacing: root.gap
            rowSpacing: root.rowGap

            Repeater {
                id: gridRepeater

                model: root.pageSize

                Item {
                    id: cell

                    required property int index
                    readonly property int appIndex: root.pageStart + cell.index
                    property var entry: {
                        root.revision;
                        root.page;
                        if (!root.model || cell.appIndex >= root.model.count)
                            return null;

                        return root.model.get(cell.appIndex);
                    }
                    property var shownEntry: null
                    property bool filled: false
                    // the tile's icon, for the launch animation's origin
                    property Item iconItem: iconBox
                    readonly property bool isSelected: cell.filled && root.currentIndex === cell.appIndex

                    width: root.tileW
                    height: root.tileH

                    function restState() {
                        springIn.stop();
                        springOut.stop();
                        wrap.opacity = 1;
                        wrap.scale = 1;
                        wrapShift.y = 0;
                    }
                    // pibble's slot rebinding: a page turn hands a filled slot a
                    // different app and the tile stays put. Only a genuinely new
                    // app springs in. Reopening the launcher, or a model refresh
                    // that leaves the same app in this slot, is put straight to
                    // rest: animating unchanged content was most of the open cost.
                    onEntryChanged: {
                        if (entry) {
                            const wasFilled = filled;
                            const isNew = !shownEntry || shownEntry.key !== entry.key;
                            shownEntry = entry;
                            filled = true;
                            if (isNew) {
                                springIn.stop();
                                springOut.stop();
                                if (wasFilled || !root.active)
                                    cell.restState();
                                else
                                    springIn.restart();
                            } else {
                                cell.restState();
                            }
                        } else if (filled) {
                            filled = false;
                            springIn.stop();
                            springOut.stop();
                            if (root.active) {
                                springOut.restart();
                            } else {
                                wrap.opacity = 0;
                                wrap.scale = 1;
                                wrapShift.y = 0;
                            }
                        }
                    }

                    Column {
                        id: wrap

                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.verticalCenter: parent.verticalCenter
                        width: root.tileW
                        spacing: Math.round(8 * root.cs * root.itemScale)
                        opacity: 0
                        // A transform, not an anchor offset: animating an anchor
                        // re-ran item geometry every frame for all 48 tiles.
                        transform: Translate {
                            id: wrapShift
                        }

                        Item {
                            id: iconBox

                            anchors.horizontalCenter: parent.horizontalCenter
                            width: root.iconBox
                            height: root.iconBox

                            // The plate is full-size; the icon is drawn at
                            // 100% and cropped to that circle.
                            SquircleRect {
                                anchors.fill: parent
                                anchors.margins: -Theme.dp(3)
                                fillColor: "transparent"
                                borderColor: Theme.accent
                                borderWidth: cell.isSelected ? Theme.dp(2) : 0
                                radius: width / 2
                                smoothing: Prefs.squircleF
                                visible: cell.isSelected
                            }

                            SquircleRect {
                                id: iconPlate

                                anchors.fill: parent
                                radius: width / 2
                                fillColor: Theme.isLightMode ? "#ffffff" : "#000000"
                                borderColor: Theme.isLightMode ? "#ffffff" : "#000000"
                                borderWidth: Theme.dp(2)
                                smoothing: Prefs.squircleF
                            }

                            Image {
                                id: appIcon

                                anchors.fill: parent
                                // 10px breathing room inside the plate, so the
                                // artwork itself sits a little smaller than
                                // the antialiased circle it is masked to
                                anchors.margins: Theme.dp(10)
                                asynchronous: true
                                cache: true
                                // Decode above the drawn size so the surface's
                                // 1.35x reveal scale (and any HiDPI factor)
                                // never upsamples a tiny pixmap. 3x covers
                                // 1.35 x 2 dpr with a little headroom; 4x was
                                // 78% more decoded/texture pixels for no
                                // visible gain at this tile size.
                                sourceSize.width: Math.max(64, Math.ceil(width * root.iconTexScale))
                                sourceSize.height: Math.max(64, Math.ceil(height * root.iconTexScale))
                                // Smooth/downsample rather than nearest-neighbour.
                                smooth: true
                                mipmap: true
                                fillMode: Image.PreserveAspectCrop
                                source: {
                                    IconTheme.generation;
                                    if (root.emojiMode || !cell.shownEntry || cell.shownEntry.iconName === "")
                                        return "";

                                    const hit = IconTheme.pathFor(cell.shownEntry.iconName);
                                    return hit !== "" ? hit : Quickshell.iconPath(cell.shownEntry.iconName, true);
                                }
                                visible: status === Image.Ready
                                layer.enabled: visible
                                // Mask in a supersampled layer, otherwise the
                                // mask is baked at 1x and the face scale blurs
                                // the icon back down again.
                                layer.textureSize: Qt.size(Math.ceil(width * root.iconTexScale), Math.ceil(height * root.iconTexScale))
                                layer.smooth: true
                                layer.mipmap: true
                                layer.effect: ShaderEffect {
                                    property vector2d center: Qt.vector2d(0.5, 0.5)
                                    property real radius: 0.5
                                    property real aspect: 1
                                    fragmentShader: "LauncherMask.qsb"
                                }
                            }

                            // The emoji is clipped to the same squircle family as
                            // the plate: half-width radius, shared smoothing.
                            SquircleClip {
                                id: emojiClip

                                anchors.centerIn: parent
                                width: Math.round(root.iconBox * 0.79)
                                height: width
                                radius: width / 2
                                smoothing: Prefs.squircleF
                                visible: root.emojiMode && cell.filled

                                Twemoji {
                                    anchors.fill: parent
                                    emoji: cell.shownEntry ? cell.shownEntry.emoji : ""
                                    imageSource: cell.shownEntry ? (cell.shownEntry.image || "") : ""
                                    animated: cell.shownEntry ? (cell.shownEntry.animated === true) : false
                                    playing: root.active
                                    size: emojiClip.width
                                    fallbackColor: Theme.text
                                }

                            }

                            LText {
                                anchors.centerIn: parent
                                visible: !root.emojiMode && appIcon.status !== Image.Ready
                                text: cell.shownEntry ? cell.shownEntry.title.slice(0, 2).toUpperCase() : ""
                                color: Theme.isLightMode ? "#000000" : "#ffffff"
                                role: "labelLarge"
                                size: Math.round(root.iconSize * 0.52)
                                horizontalAlignment: Text.AlignHCenter
                            }

                            TapHandler {
                                enabled: cell.filled
                                onTapped: (point) => {
                                    root.currentIndex = cell.appIndex;
                                    root.activated(cell.appIndex, (point.modifiers & (Qt.ShiftModifier | Qt.ControlModifier)) !== 0);
                                }
                            }

                        }

                        LText {
                            width: parent.width
                            text: cell.shownEntry ? cell.shownEntry.title : ""
                            elide: Text.ElideRight
                            horizontalAlignment: Text.AlignHCenter
                            color: Theme.text
                            role: "bodyMedium"
                            size: root.captionSize
                        }

                    }

                    // bloom: stagger the cascade, spring each tile out of a
                    // smaller, lower state, and let the overshoot carry it.
                    // Opacity is set once (no fade): a per-tile opacity animation
                    // made every one of the 48 tiles its own offscreen group.
                    SequentialAnimation {
                        id: springIn

                        PropertyAction {
                            target: wrap
                            property: "opacity"
                            value: 1
                        }

                        PropertyAction {
                            target: wrap
                            property: "scale"
                            value: 0.4
                        }

                        PropertyAction {
                            target: wrapShift
                            property: "y"
                            value: 14
                        }

                        PauseAnimation {
                            duration: cell.index * 11
                        }

                        ParallelAnimation {
                            NumberAnimation {
                                target: wrap
                                property: "scale"
                                to: 1
                                duration: Theme.ms(220)
                                easing.type: Easing.OutBack
                                easing.overshoot: 2.2
                            }

                            NumberAnimation {
                                target: wrapShift
                                property: "y"
                                to: 0
                                duration: Theme.ms(220)
                                easing.type: Easing.OutBack
                                easing.overshoot: 2.2
                            }

                        }

                    }

                    // and the exit mirrors it: a short outward bounce, then back
                    // toward the same state it entered from. The tile is hidden
                    // once by the completion, not faded frame by frame.
                    SequentialAnimation {
                        id: springOut

                        onFinished: wrap.opacity = 0

                        ParallelAnimation {
                            NumberAnimation {
                                target: wrap
                                property: "scale"
                                to: 1.08
                                duration: Theme.ms(80)
                                easing.type: Easing.OutQuad
                            }

                        }

                        ParallelAnimation {
                            NumberAnimation {
                                target: wrap
                                property: "scale"
                                to: 0.4
                                duration: Theme.ms(200)
                                easing.type: Easing.InQuad
                            }

                        }

                    }

                }

            }

        }

    }

    LText {
        anchors.centerIn: parent
        visible: root.count === 0
        text: root.emptyLabel !== "" ? root.emptyLabel : Tr.t("No apps found")
        role: "bodyMedium"
        color: Theme.subtext
    }

}
