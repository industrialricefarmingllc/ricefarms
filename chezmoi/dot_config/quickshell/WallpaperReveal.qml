import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs

// A wallpaper-only iris used to hide a coordinated theme commit.
//
// The shell writes ~/.cache/quickshell/wallpaper-reveal.json:
//   {"id": "...", "path": "/path/to/wall.jpg", "phase": "in"}
//   {"id": "...", "phase": "out"}
//
// The reveal is skwd-wall's drawing transition, started as soon as the new
// picture decodes: the old wallpaper becomes paper, an ink sketch of the new
// one draws itself in, then a liquid pour lands on the photo. It stays up
// while the palette and wallpaper commit underneath and fades back to the
// desktop when the apply finishes. The old iris grow remains only as the
// fallback for a picture that never decoded. The window is click-through and
// sits on the overlay layer, above the bar, dock and all normal windows.
//
// Cost model (what this file is shaped around):
//   * idle: nothing. The layer surface is unmapped, so the compositor does not
//     blend a fullscreen transparent layer over the desktop on every repaint.
//   * one decode per switch, not one per output: all screens ask the pixmap
//     cache for the same bounded size, and the decode happens off the GUI
//     thread. Before this, three synchronous native-size decodes (6666x3527 is
//     ~105 ms and ~90 MB each) ran inside beginReveal on the GUI thread.
//   * one fullscreen shader pass per animated frame, not two: the wallpaper is
//     rendered into the ShaderEffectSource once, after the decode, instead of
//     live:true re-rendering the image into an FBO on every frame.
//   * only visible frames are animated: the grow completes as soon as the
//     circle covers the screen, and the shrink starts where the circle first
//     touches a corner. Both skipped segments draw exactly the same pixels as
//     the frame before, so nothing visible changes; they were ~310 ms + ~380 ms
//     of frames that could not be seen.
PanelWindow {
    id: root

    required property var modelData

    screen: root.modelData
    color: "transparent"
    exclusiveZone: -1
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "lucid-wallpaper-reveal"
    mask: Region {
    }

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    // An unmapped layer surface costs nothing. A mapped one is a fullscreen
    // alpha buffer the compositor blends into every desktop frame, even when
    // the iris is idle and fully transparent.
    visible: root.active

    Component.onCompleted: {
        // The shell script writes this before every palette swap; on a fresh
        // boot create it so Theme's FileView does not warn about a missing file.
        Quickshell.execDetached(["sh", "-c", "d=$HOME/.cache/quickshell; mkdir -p $d; [ -e $d/reveal-active ] || printf 0 > $d/reveal-active"]);
    }

    property string wallpaper: ""
    property string revealSource: ""
    property string lastId: ""
    property bool active: false
    readonly property real sw: screen ? screen.width : 1368
    readonly property real sh: screen ? screen.height : 912
    readonly property real coverRadius: (Math.hypot(sw / 2, sh / 2) + 2) * 1.25 * 1.25
    property bool pendingIn: false
    property bool concealRequested: false
    property bool completing: false
    readonly property string readyPath: Quickshell.env("HOME") + "/.cache/quickshell/reveal-ready"
    readonly property string coveredPath: Quickshell.env("HOME") + "/.cache/quickshell/reveal-covered"
    // The applying script rewrites this every half second while depth, matte,
    // mesh and the wallpaper decode are still running.
    readonly property string heartbeatPath: Quickshell.env("HOME") + "/.cache/quickshell/reveal-heartbeat"
    // the script's own 1/0 flag: 0 means it has sent the close (or given up)
    readonly property string activeFlagPath: Quickshell.env("HOME") + "/.cache/quickshell/reveal-active"
    property double heartbeatAt: 0
    // when this reveal began, for the hard deadline below
    property double begunAt: 0
    // Nothing may hold the screen under the iris forever. A wedged or killed
    // apply script, a heartbeat left writing by an older run, or a lost
    // "conceal" IPC used to leave the circle up with no way back. 90 s is
    // longer than the slowest cold apply (depth + matte + two meshes on a 4K
    // still, while the machine is busy); after that the iris closes whatever
    // the script is doing.
    readonly property int maxRevealMs: 90000

    // The circle travels from beyond the bottom-right corner to the centre.
    readonly property real startX: root.sw * 1.35
    readonly property real startY: root.sh * 1.35
    readonly property real endX: root.sw / 2
    readonly property real endY: root.sh / 2
    readonly property real outX: -root.sw * 0.45
    readonly property real outY: -root.sh * 0.45

    // Grow progress, already in eased space (0 = off-screen, 1 = covered).
    property real cover: 0
    // Fallback shrink time, 0..1; the InCubic easing is applied in `progress`.
    property real outT: 0
    // Drawing transition progress, 0..1, in skwd's own curve.
    property real drawT: 0
    property bool drawing: false
    // Stage fractions of the drawing shader: paper fade, sketch build, pour.
    readonly property real paperEnd: 0.08
    readonly property real buildEnd: 0.64
    // Eight seconds of drawing (25% faster than the original ten). The order
    // map is re-timed in the sketch shader so the dense subject band does not
    // burst in the first second and the background/hatching keeps arriving
    // through the second half.
    readonly property int drawMs: 8000
    // The apply can report ready mid-sketch. Freeze the sketch at its current
    // phase and pour over it; the shader draws the partial sketch under the
    // pour. Fast-forwarding the remaining strokes into a few hundred ms was
    // the choppy part of the transition.
    readonly property int pourMs: 800
    property real buildPhase: 0
    property bool pouring: false
    property bool pourDone: false
    property double pourStartAt: 0
    // The stroke-order bake is done while the paper iris is still growing, so
    // the first drawn frame does not wait on a full-screen shader pass. The
    // covered marker is held for a moment after the drawing starts: the apply
    // script then begins its palette/depth work only once the opening strokes
    // are already on screen.
    property bool sketchWarm: false
    readonly property int coveredHoldMs: 350
    // The picture on screen when the apply started (the previous target), so
    // the drawing opens on it instead of cutting to the new wallpaper.
    property string lastWallpaper: ""
    property string fromRevealSource: ""
    property bool useFrom: false
    property bool sketchReady: false
    // skwd's prepared drawing artifact for the current picture.
    property string artDir: ""
    property real artW: 0
    property real artH: 0
    property bool useArtifact: false
    readonly property string drawingsCurrent: Quickshell.env("HOME") + "/.cache/liquid-shell/drawings/current.json"
    readonly property string drawingPrep: Quickshell.env("HOME") + "/.config/quickshell/luciddocks/drawing-prep.sh"
    // One reveal instance writes the shared markers and starts the preparation;
    // the others only read the published files. Compare by name: the Screen
    // objects are not guaranteed to be the same QML object across the model.
    readonly property bool firstOutput: {
        if (!root.screen || Quickshell.screens.length === 0)
            return true;
        return root.screen.name === Quickshell.screens[0].name;
    }
    // Fill-crop rect that maps the full artwork to this surface.
    readonly property vector4d inkRect: {
        if (!root.useArtifact || root.artW <= 0 || root.artH <= 0)
            return Qt.vector4d(0, 0, 1, 1);
        var sa = root.artW / root.artH;
        var da = root.sw / Math.max(1, root.sh);
        if (sa > da) {
            var w = da / sa;
            return Qt.vector4d((1 - w) / 2, 0, w, 1);
        }
        var h = sa / da;
        return Qt.vector4d(0, (1 - h) / 2, 1, h);
    }
    // Only the output the user is looking at runs the animated shader. The
    // others hold a still cover; that is what keeps three 4K layers from
    // stalling the machine while the apply is working.
    property bool animateHere: true
    // Set when the apply has finished under the drawing; the pour is then
    // allowed to finish before the overlay fades out.
    property bool closeRequested: false
    property real closeFade: 0
    property bool leaving: false
    // Dark wallpapers invert the e-ink page: dark paper, cream ink.
    property bool dark: false
    // Space the spatial mesh occupies: its imageZoom default is 1.16. The
    // reveal's flat drawing must use the same centre zoom to avoid a snap when
    // the pour lands on the spatial wallpaper. Side outputs have no mesh.
    property real requestedZoom: 1.0
    readonly property bool mainOutput: !Monitors.mainScreen || !root.screen
        || root.screen.name === Monitors.mainScreen.name
    readonly property real drawingZoom: root.mainOutput ? root.requestedZoom : 1.0
    readonly property vector4d paperColor: root.dark
        ? Qt.vector4d(0.10, 0.10, 0.12, 1.0)
        : Qt.vector4d(0.743922, 0.723922, 0.663922, 1.0)
    readonly property vector4d inkColor: root.dark
        ? Qt.vector4d(0.743922, 0.723922, 0.663922, 1.0)
        : Qt.vector4d(0.10, 0.10, 0.12, 1.0)

    // One animator instead of three: the same single progress drives centre and
    // radius, so a frame writes one property and one uniform set.
    readonly property real progress: root.leaving ? root.outT * root.outT * root.outT : root.cover
    readonly property real cx: root.leaving ? root.endX + (root.outX - root.endX) * root.progress : root.startX + (root.endX - root.startX) * root.progress
    readonly property real cy: root.leaving ? root.endY + (root.outY - root.endY) * root.progress : root.startY + (root.endY - root.startY) * root.progress
    readonly property real radius: root.coverRadius * (root.leaving ? 1 - root.progress : root.progress)

    // The point in the shrink where the circle first stops covering a corner.
    // Everything before it is invisible, so the out animation starts here. The
    // solve is monotonic: the radius falls while the centre moves away from the
    // far corner.
    readonly property real tLeave: {
        var lo = 0;
        var hi = 1;
        for (var i = 0; i < 24; i++) {
            var s = (lo + hi) / 2;
            var x = root.endX + (root.outX - root.endX) * s;
            var y = root.endY + (root.outY - root.endY) * s;
            var r = root.coverRadius * (1 - s);
            var d = Math.max(Math.hypot(x, y), Math.hypot(root.sw - x, y), Math.hypot(x, root.sh - y), Math.hypot(root.sw - x, root.sh - y));
            if (r >= d + 2)
                lo = s;
            else
                hi = s;
        }
        return Math.pow(lo, 1 / 3);
    }

    // One decode size for every output. The pixmap cache is keyed by source and
    // sourceSize, so a shared size means one decode for three windows instead
    // of three decodes, and it bounds the texture at the physical screen size
    // instead of the wallpaper's native 6666x3527.
    readonly property size decodeSize: {
        var w = 0;
        var h = 0;
        for (var i = 0; i < Quickshell.screens.length; i++) {
            var s = Quickshell.screens[i];
            w = Math.max(w, Math.round(s.width * s.devicePixelRatio));
            h = Math.max(h, Math.round(s.height * s.devicePixelRatio));
        }
        // The iris is a transient cover; decoding a 4K wallpaper at full
        // physical size costs over a second before the circle can even start.
        // Cap the long side and let the GPU scale it during the animation.
        const cap = 2560;
        if (w > cap) {
            h = Math.round(h * cap / Math.max(1, w));
            w = cap;
        }
        return Qt.size(w || 1920, h || 1080);
    }

    function covered() {
        var d = Math.max(Math.hypot(root.cx, root.cy), Math.hypot(root.sw - root.cx, root.cy), Math.hypot(root.cx, root.sh - root.cy), Math.hypot(root.sw - root.cx, root.sh - root.cy));
        return root.radius >= d + 2;
    }

    function beginReveal(id, path, mode, zoom) {
        // A duplicate IPC delivery for the same selection must not reset the
        // animation halfway through.
        if (root.active && root.lastId === id)
            return;
        // The apply script passes the wallpaper's measured/requested mode.
        // If it has not measured one yet, use the current session mode.
        root.dark = (mode === "dark")
            || (mode !== "light" && currentModeFile.text().trim() === "dark");
        root.requestedZoom = Math.max(1.0, Number(zoom) || 1.0);
        // Stop the previous run's animators before reusing them.
        inAnim.stop();
        outAnim.stop();
        drawTicker.stop();
        closeTicker.stop();
        startDelayTimer.stop();
        coveredMarkTimer.stop();
        prewarmTimer.stop();

        root.lastWallpaper = path || "";
        // The shell maps a single reveal surface (see shell.qml: three
        // fullscreen Vulkan layers crashed the NVIDIA driver), so it is
        // always the one running the drawing. The old per-focus check meant
        // that applying from another monitor ran no animation at all and
        // never announced ready/covered.
        root.animateHere = true;

        root.lastId = id;
        root.wallpaper = path || "";
        root.active = true;
        root.pendingIn = true;
        root.concealRequested = false;
        root.closeRequested = false;
        root.closeFade = 0;
        root.heartbeatAt = Date.now();
        root.begunAt = Date.now();
        root.leaving = false;
        root.cover = 0;
        root.outT = 0;
        root.drawing = false;
        root.drawT = 0;
        root.buildPhase = 0;
        root.drawStartAt = 0;
        root.sketchReady = false;
        root.useFrom = false;
        root.fromRevealSource = "";
        root.pouring = false;
        root.pourDone = false;
        root.pourStartAt = 0;
        root.sketchWarm = false;

        // Publish an already-prepared artifact if one exists. This only hashes
        // the file and points current.json at its cache; it never runs the
        // model. The idle warm sweep owns preparing wallpapers that are not
        // cached yet.
        if (root.firstOutput)
            Quickshell.execDetached(["/bin/sh", "-c",
                "SKWD_DRAW_CACHE_ONLY=1 exec \"$0\" \"$1\"",
                root.drawingPrep, root.wallpaper]);
        // Force the Image through Null/Loading so a Ready status from the
        // previous wallpaper cannot start the new animation early. The decode
        // is asynchronous; the grow starts from the status handler once the
        // texture exists.
        root.revealSource = "";
        root.revealSource = "file://" + encodeURI(root.wallpaper);
        root.useArtifact = false;
        root.artDir = "";
        inkImage.source = "";
        orderImage.source = "";
        // The warm sweep may already have published this wallpaper while
        // root.wallpaper was empty; re-read the same file now that it matches.
        drawingsView.reload();
        if (image.status === Image.Ready)
            Qt.callLater(root.imageReady);
    }

    function imageReady() {
        if (image.status !== Image.Ready)
            return;
        // Render the wallpaper into its FBO once; it is static for the whole
        // reveal, so there is no reason to re-render it every frame.
        // Only the animated output samples this texture; the still covers on
        // the other outputs would otherwise pay for a full-screen grab each.
        if (root.animateHere) {
            wallpaperSource.scheduleUpdate();
            // Bake the sketch into its FBO while the paper iris is growing.
            // The result is not visible yet, so any shader compile or
            // full-screen pass is hidden by the entry instead of landing on
            // the first drawn frames.
            prewarmTimer.restart();
        }
        if (!root.pendingIn)
            return;
        root.startGrow();
    }

    // Only hand the artifact to the sketch once both textures exist; an empty
    // shader source would bake a blank page.
    function maybeArtifact() {
        if (root.artDir !== "" && inkImage.status === Image.Ready
                && orderImage.status === Image.Ready) {
            root.useArtifact = true;
            if (root.active) {
                sketchSource.scheduleUpdate();
                root.sketchWarm = true;
            }
        }
    }

    // Entry: the original iris. It grows from the bottom-right until it
    // covers the screen, and the apply runs underneath it.
    function startGrow() {
        if (!root.pendingIn)
            return;
        root.pendingIn = false;
        root.drawing = false;
        root.cover = 0;
        // FileView.setText did not reliably recreate a marker that the shell
        // had removed, which made the apply wait out both ten-second marker
        // timeouts. A single touch on the first output is cheap and reliable.
        if (root.firstOutput)
            Quickshell.execDetached(["/usr/bin/touch", root.readyPath]);
        inAnim.restart();
    }

    function markCovered() {
        coveredMarkTimer.stop();
        if (root.firstOutput)
            Quickshell.execDetached(["/usr/bin/touch", root.coveredPath]);
    }

    // Drawing: starts as soon as the iris has covered the screen with paper,
    // not when the apply finishes. The apply keeps loading underneath while
    // the sketch progresses, so the transition is never a blank hold.
    function startDrawing() {
        if (root.leaving || !root.active || root.drawing
                || image.status !== Image.Ready)
            return;
        root.pendingIn = false;
        root.drawing = true;
        // The covered iris is blank paper, so the drawing opens on paper and
        // skips the old picture -> paper fade entirely.
        root.drawT = root.paperEnd;
        root.buildPhase = 0;
        root.useFrom = false;
        root.pouring = false;
        root.pourDone = false;
        root.drawStartAt = 0;
        // Re-bake with whatever artifact/source is current now. The paper
        // frame is still on screen, so the 120 ms start delay hides the pass;
        // an artifact that landed during the grow must not leave a stale bake.
        sketchSource.scheduleUpdate();
        root.sketchWarm = true;
        root.sketchReady = true;
        // Give the opening strokes a short head start before the apply's
        // palette, depth and mesh work competes for the machine. This is a
        // few hundred milliseconds, not a fixed wait for the animation. If
        // the apply is already ready, do not hold it at all.
        if (root.closeRequested || root.concealRequested)
            root.markCovered();
        else
            coveredMarkTimer.restart();
        startDelayTimer.restart();
    }

    // Begin the pour, which is the last fifth of the shader's timeline.
    function beginPour(now) {
        if (root.pouring)
            return;
        root.pouring = true;
        root.pourDone = false;
        root.pourStartAt = now;
        root.drawT = root.buildEnd;
    }

    // The apply reports ready. Freeze the sketch at its current phase and
    // pour over it; do not fast-forward the remaining strokes.
    function startOut() {
        if (root.leaving || !root.active)
            return;
        if (root.drawing) {
            root.closeRequested = true;
            root.markCovered();
            // The eight-second cover already poured to the photo and is holding
            // it: the apply's readiness is now the only thing left to wait for.
            if (root.pourDone) {
                root.startClose();
                return;
            }
            // The paper bake may still be holding the ticker; it starts the
            // clock itself, and will see closeRequested on its first tick.
            if (!drawTicker.running && !startDelayTimer.running)
                drawTicker.start();
            return;
        }
        if (root.cover >= 1 && image.status === Image.Ready) {
            root.startDrawing();
            root.closeRequested = true;
            root.markCovered();
            return;
        }
        // The picture never decoded; retreat the iris instead of drawing.
        root.leaving = true;
        root.outT = root.tLeave;
        outAnim.restart();
    }

    // Crossfade the finished drawing back to the live desktop. For a still
    // that is the same picture; for a scene it blends the preview frame into
    // the running scene instead of cutting.
    function startClose() {
        if (root.leaving)
            return;
        root.leaving = true;
        root.closeStartAt = Date.now();
        root.closeFade = 0;
        closeTicker.start();
    }

    // The last word: drop the overlay without waiting for any animation. Used
    // by the deadline when the normal close never arrived, so a broken
    // animation cannot keep the screen covered either.
    function forceClose() {
        inAnim.stop();
        outAnim.stop();
        drawTicker.stop();
        closeTicker.stop();
        startDelayTimer.stop();
        coveredMarkTimer.stop();
        prewarmTimer.stop();
        root.pendingIn = false;
        root.concealRequested = false;
        root.closeRequested = false;
        root.completing = false;
        root.leaving = false;
        root.drawing = false;
        root.sketchReady = false;
        root.sketchWarm = false;
        root.buildPhase = 0;
        root.pouring = false;
        root.pourDone = false;
        root.drawT = 0;
        root.closeFade = 0;
        root.cover = 0;
        root.outT = 0;
        root.wallpaper = "";
        root.fromRevealSource = "";
        root.useFrom = false;
        root.revealSource = "";
        root.active = false;
    }

    function endReveal(id) {
        if (id !== root.lastId || !root.active)
            return;
        // A conceal that arrives before the iris has covered the screen is
        // deferred; the paint must not open halfway through the grow.
        if (root.pendingIn || inAnim.running) {
            root.concealRequested = true;
            return;
        }
        // The apply is ready: pour now, even if the sketch is mid-way.
        root.startOut();
    }

    NumberAnimation {
        id: inAnim

        target: root
        property: "cover"
        from: 0
        to: 1
        duration: 700
        easing.type: Easing.OutCubic

        // The moment the last corner is covered the remaining easing only moves
        // the edge further off-screen. Jump to the end, mark the screen covered
        // (so the apply can start its palette/depth work) and draw immediately.
        // If the apply already finished, pour as soon as the paper frame is up.
        onFinished: {
            if (image.status !== Image.Ready) {
                // The picture never decoded; retreat the paper iris instead
                // of drawing a blank page.
                root.startOut();
                return ;
            }
            root.startDrawing();
            if (root.concealRequested) {
                root.concealRequested = false;
                root.closeRequested = true;
            }
        }
    }

    onCoverChanged: {
        if (!root.leaving && !root.completing && inAnim.running && root.covered()) {
            root.completing = true;
            inAnim.complete();
            root.completing = false;
        }
    }

    NumberAnimation {
        id: outAnim

        target: root
        property: "outT"
        from: root.tLeave
        to: 1
        // The tail of the original 700 ms InCubic, so the edge moves at exactly
        // the same speed; the invisible lead-in is simply not animated.
        duration: Math.max(1, (1 - root.tLeave) * 700)
        easing.type: Easing.Linear
        onFinished: root.forceClose()
    }

    // skwd-wall's drawing transition. It runs on the compositor's frame clock
    // instead of a timer, so a 33 ms timer cannot beat against the display and
    // make the opening strokes choppy. Updates are capped at ~120/s on a
    // 165 Hz output (and follow a 60 Hz one): the reveal is the only thing the
    // user can see, but 165 updates of a fullscreen shader on three outputs buy
    // little over that. Progress is read from the clock, so a late frame never
    // stretches the animation.
    property double drawStartAt: 0

    FrameAnimation {
        id: drawTicker

        property double last: 0
        running: false
        onTriggered: {
            var now = Date.now();
            if (now - last < 8)
                return ;
            last = now;
            if (root.pouring) {
                var pour = Math.min(1, (now - root.pourStartAt) / root.pourMs);
                root.drawT = root.buildEnd + (1 - root.buildEnd) * pour;
                if (pour < 1)
                    return ;
                root.pourDone = true;
                drawTicker.stop();
                // The pour is the end of the visible transition. If the apply
                // is ready, fade now; otherwise hold the new photo until its
                // conceal arrives.
                if (root.closeRequested)
                    root.startClose();
                return ;
            }
            var elapsed = now - root.drawStartAt;
            var phase = Math.min(1, elapsed / root.drawMs);
            root.buildPhase = phase;
            root.drawT = root.paperEnd + (root.buildEnd - root.paperEnd) * phase;
            if (root.closeRequested || elapsed >= root.drawMs) {
                // Freeze the sketch where it is (the shader draws that partial
                // phase under the pour) instead of fast-forwarding the rest.
                root.beginPour(now);
            }
        }
    }

    // The sketch grab, and on the first apply of a shell session the shader
    // pipelines and FBOs, are created here. Holding the paper frame for a few
    // frames keeps that cost out of the first visible strokes.
    Timer {
        id: startDelayTimer

        interval: 120
        repeat: false
        onTriggered: {
            if (!root.drawing || root.leaving)
                return ;
            root.drawStartAt = Date.now();
            drawTicker.last = Date.now();
            drawTicker.start();
        }
    }

    // The apply script waits on this marker before it starts palette, depth
    // and mesh work. A short hold keeps those competing jobs off the opening
    // strokes; it is not tied to the drawing's eight-second cover.
    Timer {
        id: coveredMarkTimer

        interval: root.coveredHoldMs
        repeat: false
        onTriggered: {
            if (root.active && root.drawing)
                root.markCovered();
        }
    }

    // Bake the sketch during the paper grow, not on the first drawn frame.
    Timer {
        id: prewarmTimer

        interval: 60
        repeat: false
        onTriggered: {
            if (!root.active || root.drawing)
                return ;
            sketchSource.scheduleUpdate();
            root.sketchWarm = true;
        }
    }

    // The only way the drawing leaves the screen: a short crossfade, never a
    // cut, because the last frame is the new wallpaper. Frame-driven so the
    // fade follows the display rather than a 30 Hz grid.
    readonly property int closeMs: 180
    property double closeStartAt: 0

    FrameAnimation {
        id: closeTicker

        running: false
        onTriggered: {
            var p = Math.min(1, (Date.now() - root.closeStartAt) / root.closeMs);
            root.closeFade = p;
            if (p < 1)
                return ;
            closeTicker.stop();
            root.forceClose();
        }
    }

    // A watchdog so a lost "out" event cannot leave the screen covered. It
    // only fires once the applying script has gone quiet: a cold wallpaper
    // spends several seconds in depth/matte/mesh and decode, and closing the
    // iris on a fixed timeout made the picture land after the circle had gone.
    Timer {
        interval: 1000
        repeat: true
        running: root.active && !root.leaving
        onTriggered: {
            if (!root.active || root.leaving)
                return ;
            if (root.heartbeatAt > 0 && Date.now() - root.heartbeatAt < 2500)
                return ;
            // The apply has already reported completion; the drawing is
            // finishing on its own. Only a silent apply is force-closed.
            if (root.closeRequested)
                return ;
            console.log("REVEAL watchdog: no heartbeat, closing");
            root.startOut();
        }
    }

    FileView {
        path: root.heartbeatPath
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.heartbeatAt = Date.now()
    }

    // The script sets its flag to 0 as it sends "out". If that IPC was lost or
    // overtaken, this is the same news: close now, instead of waiting for the
    // watchdog. Only once its heartbeat has stopped, so an older apply
    // finishing under a newer reveal cannot close the newer circle.
    FileView {
        path: root.activeFlagPath
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            if (root.active && !root.leaving && !root.closeRequested
                    && text().trim() === "0" && Date.now() - root.heartbeatAt > 1500)
                root.startOut();
        }
    }

    // Hard deadline: see maxRevealMs. Independent of the heartbeat, so a
    // writer that never stops cannot hold the screen under the iris forever.
    Timer {
        interval: 1000
        repeat: true
        running: root.active
        onTriggered: {
            if (!root.active || Date.now() - root.begunAt < root.maxRevealMs)
                return ;
            console.warn("REVEAL deadline: closing after " + root.maxRevealMs + " ms");
            root.forceClose();
        }
    }

    Image {
        id: image

        x: 0
        y: 0
        width: root.sw
        height: root.sh
        source: root.revealSource
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        sourceSize: root.decodeSize
        visible: false
        onStatusChanged: {
            if (status === Image.Ready)
                root.imageReady();
            else if (status === Image.Error && root.pendingIn)
                root.startGrow();
        }
    }

    ShaderEffectSource {
        id: wallpaperSource

        sourceItem: image
        hideSource: true
        live: false
        recursive: false
    }

    // The previous picture, kept as the drawing's paper source. A second Image
    // is needed: the main one is reused for the new picture, and the
    // ShaderEffectSource only refreshes when told to.
    Image {
        id: fromImage

        x: 0
        y: 0
        width: root.sw
        height: root.sh
        source: root.fromRevealSource !== "" ? root.fromRevealSource : root.revealSource
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        sourceSize: root.decodeSize
        // On the animated output this is hidden and sampled as a texture; on
        // the others it is the still cover that holds the old picture.
        visible: root.active && !root.animateHere
        opacity: 1 - root.closeFade
        onStatusChanged: {
            if (status === Image.Ready)
                fromSource.scheduleUpdate();
        }
    }

    ShaderEffectSource {
        id: fromSource

        sourceItem: fromImage
        hideSource: root.animateHere
        live: false
        recursive: false
    }

    // The sketch is baked once per apply: the animated pass then only samples
    // it instead of re-running the line extraction and e-ink paper work on
    // every frame. It is baked 1:1 with the screen: the XDoG lines are already
    // soft-edged, and a smaller bake only made the drawing look lower
    // resolution than the wallpaper it sits on.
    ShaderEffect {
        id: inkSketch

        x: 0
        y: 0
        width: root.sw
        height: root.sh
        visible: true
        property variant wallpaperTex: wallpaperSource
        property variant inkTex: inkSource
        property variant orderTex: orderSource
        property vector2d itemSize: Qt.vector2d(width, height)
        property vector2d screenSize: Qt.vector2d(root.sw, root.sh)
        property vector4d inkRect: root.inkRect
        property real useArtifact: root.useArtifact ? 1 : 0
        fragmentShader: Qt.resolvedUrl("wallpaper_sketch.frag.qsb")
    }

    ShaderEffectSource {
        id: sketchSource

        sourceItem: inkSketch
        hideSource: true
        live: false
        recursive: false
    }

    // skwd's prepared ink map and per-pixel stroke order. They are only
    // loaded when drawing-prep.sh has an artifact for the wallpaper being
    // shown; otherwise the XDoG fallback in the sketch shader is used.
    Image {
        id: inkImage

        visible: false
        asynchronous: true
        cache: true
        onStatusChanged: {
            if (status === Image.Ready) {
                inkSource.scheduleUpdate();
                root.maybeArtifact();
            }
        }
    }

    ShaderEffectSource {
        id: inkSource

        sourceItem: inkImage
        hideSource: true
        live: false
        recursive: false
    }

    Image {
        id: orderImage

        visible: false
        asynchronous: true
        cache: true
        onStatusChanged: {
            if (status === Image.Ready) {
                orderSource.scheduleUpdate();
                root.maybeArtifact();
            }
        }
    }

    ShaderEffectSource {
        id: orderSource

        sourceItem: orderImage
        hideSource: true
        live: false
        recursive: false
    }

    // Fallback when the apply has not measured/passed a mode yet.
    FileView {
        id: currentModeFile

        path: Quickshell.env("HOME") + "/.cache/current_mode"
        blockLoading: false
        printErrors: false
    }

    FileView {
        id: drawingsView

        path: root.drawingsCurrent
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                const d = JSON.parse(text());
                if (d && d.source === root.wallpaper && d.dir) {
                    root.artW = Number(d.width) || 0;
                    root.artH = Number(d.height) || 0;
                    root.artDir = String(d.dir);
                    root.useArtifact = false;
                    inkImage.source = "file://" + root.artDir + "/drawing.png";
                    orderImage.source = "file://" + root.artDir + "/order.png";
                    root.maybeArtifact();
                }
            } catch (e) {
            }
        }
    }

    // Compile the drawing program while the paper iris is still growing. The
    // real effect is kept near-transparent until the drawing starts; a 1x1
    // visible instance guarantees the pipeline is built even if the renderer
    // culls the near-transparent one.
    ShaderEffect {
        x: 0
        y: 0
        width: 1
        height: 1
        visible: root.active
        property variant wallpaperTex: wallpaperSource
        property variant fromTex: wallpaperSource
        property variant sketchTex: sketchSource
        property vector2d itemSize: Qt.vector2d(root.sw, root.sh)
        property vector2d drawFocus: Qt.vector2d(0.5, 0.5)
        property real stage: 0
        property real buildPhase: 0
        property real zoom: root.drawingZoom
        property vector4d paper: root.paperColor
        property vector4d ink: root.inkColor
        fragmentShader: Qt.resolvedUrl("wallpaper_drawing.frag.qsb")
    }

    ShaderEffect {
        x: 0
        y: 0
        width: root.sw
        height: root.sh
        visible: root.active && !root.drawing
        property variant wallpaperTex: wallpaperSource
        property vector2d itemSize: Qt.vector2d(root.sw, root.sh)
        property vector2d center: Qt.vector2d(root.cx, root.cy)
        property real radius: root.radius
        property vector4d paperColor: root.paperColor
        fragmentShader: Qt.resolvedUrl("wallpaper_circle.frag.qsb")
    }

    // The reveal itself. It opens on the picture that was on screen, turns it
    // into paper, draws the ink sketch of the new one, then pours the photo.
    // It stays in the scene at 1 % opacity during the grow so its shader
    // pipeline and texture bindings are compiled before the first stroke,
    // instead of hitching exactly when the drawing becomes visible.
    ShaderEffect {
        x: 0
        y: 0
        width: root.sw
        height: root.sh
        visible: root.active
        opacity: root.drawing ? 1 - root.closeFade : 0.01
        property variant wallpaperTex: wallpaperSource
        property variant fromTex: root.useFrom ? fromSource : wallpaperSource
        property variant sketchTex: sketchSource
        property vector2d itemSize: Qt.vector2d(root.sw, root.sh)
        property vector2d drawFocus: Qt.vector2d(0.5, 0.5)
        property real stage: root.drawT
        property real buildPhase: root.buildPhase
        property real zoom: root.drawingZoom
        // The e-ink palette from reading_mode.glsl.
        property vector4d paper: root.paperColor
        property vector4d ink: root.inkColor
        fragmentShader: Qt.resolvedUrl("wallpaper_drawing.frag.qsb")
    }

}
