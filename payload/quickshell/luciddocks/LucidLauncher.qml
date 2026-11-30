import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland
import Quickshell.Io
import qs
import qs.lucidui
import qs.lucidprefs as LP
import "../squircle"
import "../lucidbar" as LucidBar

// Raycast-like top-centre launcher. It reuses the dock's LauncherFace and its
// models, but owns the surface: top anchored, collapsed to the head row until a
// tab is picked or typing begins, revealed through a growing circle.
PanelWindow {
    id: root

    property var dock: null
    property var toast: null
    property bool bodyOpen: false
    // Contents are released only after the panel has been drawn/revealed. The
    // head and panel surface must never wait for a model, picker or GIF cache.
    property bool contentReady: false
    // A direct-tab hotkey wants its body, but the body waits until the head has
    // been drawn and revealed. This is what makes the launcher visible on the
    // first frame regardless of which tab was requested.
    property bool pendingBodyOpen: false
    // One hidden startup pass compiles/allocates the launcher's surface, head
    // and iris layers, so the first real Super press is not paying that cost.
    property bool prewarming: false
    // The plugin shape is published only after the panel and contents have
    // settled. While false, the QML fill/rim carry the launcher; no glass file
    // write or plugin capture is allowed on the opening path.
    property bool glassAllowed: false
    // One empty publish after close clears the plugin shape; without it the
    // last body pill stays drawn after the launcher is gone.
    property bool glassClear: false
    property bool closing: false
    property bool panelVisible: false
    property bool maskActive: false
    property real revealRadius: 0
    // 0 = the QML fill/rim; 1 = the compositor glass/rim. The reveal runs on
    // the QML side, then these crossfade once the settled shape is published.
    // glassMix drives the panel fill; rimMix drives the QML hairline and is
    // used even when the glass master switch is off (plugin rim-only mode).
    property real glassMix: 0
    property real rimMix: 0
    // true between finishOpen and the glass-shape write completing
    property bool waitingForGlass: false
    // Toggle the layer's keyboard focus once after the wallpaper iris closes;
    // mapping an overlay above this surface can leave it drawn but unfocused.
    property bool focusKick: false
    // SUPER arms the launcher on press (before the tap is recognised on
    // release). Take the keyboard at that instant and buffer what is typed, so
    // characters pressed while the panel is still laying out are handed to the
    // search field instead of falling into the window underneath.
    property bool inputArmed: false
    property string queuedInput: ""


    property bool launcherGlassReady: false
    // True when the compositor plugin exists at all, independent of whether
    // full glass is enabled. Rim-only mode keeps drawing the edge light when
    // the master glass switch is off, but it still needs this shape file.
    property bool pluginPresent: false
    readonly property bool glassOn: root.launcherGlassReady && Prefs.liquidGlassEnabled
    // The iris reveal used to publish a new glass mask radius every frame.
    // That is 20-35 file writes per open on a fast output, and a single slow
    // FileView write can block long enough to freeze the launcher while the
    // rest of the shell looks idle. Keep the QML iris, but let the panel use
    // its own fill until it is fully open; glass then appears in one publish.
    // Probe cadence. A compositor without the plugin used to be asked twice a
    // second for the whole session (~2 process spawns/s). Back off to one ask
    // per 5 s, still fast enough to notice a plugin option being enabled.
    property int probeDelay: 500

    function noteProbe(ok) {
        if (!ok)
            root.probeDelay = Math.min(5000, root.probeDelay * 2);
    }

    Process {
        id: pluginProbe

        command: ["hyprctl", "plugin", "list"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                root.pluginPresent = text.indexOf("liquid-glass-hypr") !== -1;
                if (!root.pluginPresent)
                    root.noteProbe(false);
            }
        }
    }

    Timer {
        interval: root.probeDelay
        repeat: true
        running: !root.pluginPresent
        onTriggered: pluginProbe.running = true
    }

    Process {
        id: glassProbe

        command: ["hyprctl", "getoption", "plugin:liquidglass:launcher_glass"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                root.launcherGlassReady = text.indexOf("int: 1") !== -1;
                root.noteProbe(root.launcherGlassReady);
            }
        }
    }

    Timer {
        interval: root.probeDelay
        repeat: true
        running: !root.launcherGlassReady && Prefs.liquidGlassEnabled
        onTriggered: glassProbe.running = true
    }

    screen: dock ? (dock.launcherScreen || dock.screen) : null
    // Keep the layer surface mapped from startup: mapping it on Super was the
    // remaining ~100 ms first-frame cost. Closed means transparent + no input.
    visible: root.dock !== null
    color: "transparent"
    exclusiveZone: -1
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: (root.inputArmed || (root.panelVisible && !root.closing && !root.focusKick && !root.prewarming))
        ? WlrKeyboardFocus.Exclusive
        : WlrKeyboardFocus.None
    WlrLayershell.namespace: "lucid-launcher"
    mask: Region { item: (root.panelVisible && !root.prewarming) ? face : null }

    anchors {
        top: true
        left: true
        right: true
    }

    readonly property real topHalf: root.screen ? root.screen.height / 2 : Theme.dp(456)
    readonly property real collapsedPanelH: root.collapsedContentH * root.scaleFactor + root.padV * 2 + root.ring * 2
    readonly property real panelHeight: root.contentH * root.scaleFactor + root.padV * 2 + root.ring * 2
    // The opening transition rises into the final position; 7 px is enough to
    // read as motion without moving the settled launcher.
    readonly property real launcherLift: 0
    readonly property real collapsedTop: Math.max(0, root.topHalf * 0.618 - root.launcherLift)
    // the space the launcher is allowed to use starts under the top bar
    readonly property real barBottom: Prefs.barEnabled ? Prefs.effectiveBarTopMargin + Prefs.barHeight + Prefs.shellGap : 0
    // the collapsed head stays at the golden mark; the open panel centres
    // itself in the space below the bar instead of keeping a top bias. Read
    // the final open height, not the animated one: otherwise the settled top
    // would chase the height while the body grows.
    readonly property real openTop: Math.max(0, Math.round(root.barBottom + Math.max(0, root.screen.height - root.barBottom - root.openPanelH) / 2 - root.launcherLift))
    // The layer itself never moves any more. It sits at the open-panel top for
    // the session, and the collapsed head is positioned inside it by a QML
    // offset. A compositor layer move is asynchronous (the first buffer can
    // still be at the old top), which made a direct-tab open look like it
    // started at the collapsed/apps position and jumped into place later.
    readonly property real contentOffset: (root.bodyOpen || root.pendingBodyOpen) ? 0 : Math.max(0, Math.round(root.collapsedTop - root.openTop))
    property real panelTop: root.openTop
    // The 150 ms entry rises from slightly below while the whole panel fades
    // in. Both are pure QML: the layer is already at its fixed size, so this
    // never resizes or moves the compositor surface.
    property real openRise: 0
    property real openRevealOpacity: 1
    // The whole panel entry: a small QML-only rise plus a fade. This must be
    // on the canvas, never on margins.top (a compositor surface move), so a
    // direct-tab open gets exactly the same entrance as a bare Super tap.
    property real entryY: 0
    property real entryOpacity: 1
    margins.top: Math.round(root.panelTop + root.openRise)
    implicitWidth: dock ? dock.menuWidth : Theme.dp(760)
    // The layer surface stays at the widest face the launcher can open to, so
    // expanding a tab only changes the visible face inside it. Resizing the
    // layer itself made the compositor grow it from its left anchor for a frame
    // before the new centred margins arrived, which read as the panel sticking
    // to the left while it resized.
    // Keep the compositor surface at the widest face the launcher can open to.
    // A runtime layer resize is not reliable here (Quickshell keeps the layer
    // at the size it committed first), so the body expands inside this fixed
    // surface; the glass shape write is covered by the solid fill below.
    readonly property real shellWidth: root.screen ? Math.min(root.screen.width, Math.ceil(root.openFaceWidth * root.scaleFactor + root.padH * 2 + root.ring * 2 + Theme.dp(2))) : Theme.dp(760)
    readonly property real shellMargin: root.screen ? Math.max(0, Math.round((root.screen.width - root.shellWidth) / 2)) : 0
    margins.left: root.shellMargin
    margins.right: root.shellMargin

    readonly property real scaleFactor: 1.35
    readonly property real padH: 6
    readonly property real padV: 8
    // The face every tab shares. Collapsed, it starts at 1.125x the old
    // 0.75-of-menu face (25% narrower than the first expanded head width),
    // taken from the configured launcher width rather than dock.menuWidth so
    // the picker styles cannot make the panel jump wider when they are opened,
    // and widens to 3x as soon as the body (a tab, or typing) opens.
    // Clamp in face units: the surface is drawn at scaleFactor, so clamping to
    // the screen width directly let a wide face overrun the output.
    readonly property real maxFaceWidth: root.screen ? (root.screen.width - Theme.dp(80) - root.padH * 2 - root.ring * 2) / root.scaleFactor : 10000
    readonly property real oldFaceWidth: Math.min(root.maxFaceWidth, Math.round((root.dock ? Prefs.launcherPanelWidth : Theme.dp(760)) * 0.75))
    readonly property real collapsedFaceWidth: Math.min(root.maxFaceWidth, Math.round(root.oldFaceWidth * 1.125))
    readonly property real openFaceWidth: Math.min(root.maxFaceWidth, Math.round(root.oldFaceWidth * 3))
    readonly property real faceWidth: root.bodyOpen ? root.openFaceWidth : root.collapsedFaceWidth

    // fixed open height: reading dock.menuHeight made the surface resize while
    // the app/list rows and picker populated, which is itself a visible jitter.
    // It reads barBottom rather than margins.top, which now depends on the
    // panel height this feeds.
    readonly property real openContentH: Math.min(Theme.dp(430), (root.screen.height - root.barBottom - Theme.dp(40) - root.ring * 2) / root.scaleFactor - root.padV * 2)
    readonly property real collapsedContentH: face ? face.headHeight : Prefs.launcherHeadH
    readonly property real contentH: root.bodyOpen ? root.openContentH : root.collapsedContentH
    readonly property int panelPad: dock ? dock.panelPadding : Theme.dp(36)
    readonly property real revealCenterY: root.ring + root.padV + root.collapsedContentH * root.scaleFactor * 0.5
    // Use the panel height that is actually being revealed, not the largest
    // possible body: a collapsed open shows a 64 px head, and sizing the circle
    // to the expanded body crossed that head at t ~ 0.15 (two frames), which
    // read as "no mask". panelHeight is a binding, not a laid-out height, so a
    // direct-tab open still gets the full body on the first frame.
    readonly property real revealMax: Math.hypot(face.width * root.scaleFactor / 2 + root.padH + root.ring, Math.max(root.revealCenterY, root.panelHeight - root.revealCenterY)) + 8
    // The fully open body, and the circle that covers it. Both are derived from
    // openContentH instead of panelHeight/revealMax on purpose: onBodyOpenChanged
    // runs in the same notification turn as bodyOpen, and reading revealMax there
    // still yields the collapsed size (panelHeight's binding has not re-evaluated
    // yet). That stale target was the bug behind "typing freezes the reveal": the
    // circle retargeted to the 64 px head's radius, never covered the 604 px body,
    // and the mask was cut off mid-way.
    readonly property real openPanelH: root.openContentH * root.scaleFactor + root.padV * 2 + root.ring * 2
    readonly property real bodyRevealMax: Math.hypot(Math.max(face.width, root.openFaceWidth) * root.scaleFactor / 2 + root.padH + root.ring, Math.max(root.revealCenterY, root.openPanelH - root.revealCenterY)) + 8
    readonly property real ring: Theme.dp(4)
    // Collapsed, the launcher is a search pill: a true stadium (radius half
    // the surface height, no smoothing). Opened, it uses the same squircle
    // geometry as the compositor's windows, so the panel and the apps it
    // launches read as one shape family.
    readonly property real collapsedRadius: Theme.pill(root.collapsedPanelH)
    readonly property real expandedRadius: Theme.windowRadius
    readonly property real surfaceRadius: root.bodyOpen ? root.expandedRadius : root.collapsedRadius
    readonly property real surfaceSmoothing: root.bodyOpen ? Prefs.squircleF : 0
    readonly property var activeBorderColours: HyprConfig.coloursOf(HyprConfig.value("general.col.active_border"))
    readonly property color activeBorderColour: root.activeBorderColours.length > 0 ? root.activeBorderColours[0] : Theme.accent
    readonly property real activeBorderWidth: Math.max(1, HyprConfig.num("general.border_size", 1))
    // one rung up the matugen surface ladder, keeping the panel's translucency
    readonly property color panelFill: Theme.withBlur(Theme.bgTile)
    // the window border lifted the same rung, so it still reads against the fill
    readonly property color panelBorder: Theme.atTone(root.activeBorderColour, Theme.toneOf(root.activeBorderColour) + (Theme.isLight ? -5 : 5))
    // The layer is kept at the open body's height for the whole session. A tab
    // opening then changes only the face/surface inside it, never the compositor
    // surface size, so the old collapsed buffer can never be stretched over a
    // full-height body for a frame. The empty part of the layer is transparent
    // and excluded by the input mask.
    readonly property real shellHeight: Math.ceil(root.openPanelH)
    implicitHeight: root.shellHeight

    // Typing during the grow used to switch the mask off outright, which popped
    // the body in. If the body arrives mid-reveal the window gets taller, so
    // grow the circle from where it is to a target that covers the *open* body
    // instead of cutting it. bodyRevealMax, not revealMax: see above.
    onBodyOpenChanged: {
        // A tab expanding changes the visible panel from a pill to the whole
        // layer. The plugin needs a shape write for that, and the QML fill is
        // normally fully transparent by now. Put the solid fill back over the
        // expanded panel immediately, then let it dissolve once the full shape
        // has been written. This is the intended solid -> glass beat; there is
        // no interval where the new area has neither glass nor fill.
        if (root.bodyOpen && root.panelVisible && !root.closing && root.glassAllowed) {
            root.glassMix = 0;
            root.rimMix = 0;
            root.waitingForGlass = root.pluginPresent;
        }
        if (!root.bodyOpen || root.closing || !root.maskActive)
            return;
        const from = root.revealRadius;
        const to = root.bodyRevealMax;
        if (to <= from + 1) {
            // the circle already covers the body; release the layer rather
            // than run a retarget that cannot grow
            root.finishOpen();
            return;
        }
        openAnim.stop();
        retargetAnim.from = from;
        retargetAnim.to = to;
        retargetAnim.restart();
    }

    // (launcherAnimating was removed from Dock; nothing reads it.)

    // Freeze the idle 3D wallpaper drift while the launcher is up. It is
    // invisible behind the panel and its 30 Hz fullscreen repaint on every
    // output is the largest source of render-thread contention during the
    // reveal. SpatialShake parks its timer rather than resetting the pose.
    // Keep the 3D drift running while the panel is opening: pausing it here
    // synchronously stalls the render thread for hundreds of ms on this box.
    onPanelVisibleChanged: {
        if (!root.panelVisible)
            SpatialWall.launcherOpen = false;
    }

    // If the plugin probe or the glass switch settles after the panel is
    // already open, still run the crossfade instead of leaving the QML fill
    // sitting over the new glass.
    onPluginPresentChanged: {
        if (!root.panelVisible || root.maskActive)
            return;
        if (root.pluginPresent) {
            root.glassAllowed = true;
            root.waitingForGlass = true;
        }
        else {
            fillFade.stop();
            rimFade.stop();
            root.glassMix = 0;
            root.rimMix = 0;
        }
    }

    onGlassOnChanged: {
        if (!root.panelVisible || root.maskActive)
            return;
        if (root.glassOn) {
            root.glassAllowed = true;
            root.waitingForGlass = true;
        }
        else {
            fillFade.stop();
            root.glassMix = 0;
        }
    }

    Connections {
        target: face

        function onModeChanged() {
            // A tab selected through the head while the launcher is already up
            // opens the body. A preselected hotkey mode must not lay the body
            // out while the panel is still closed: onMenuOpenChanged sets the
            // target size before the surface becomes visible.
            if (face.mode !== "apps" && root.panelVisible && !root.closing)
                root.requestBody();
        }
    }

    Connections {
        target: root.dock

        function onMenuOpenChanged() {
            if (!root.dock)
                return ;

            if (root.dock.menuOpen) {
                // An open that came through IPC (the tmux Super path, older
                // keybinds) never reaches toggleLauncher(). Any characters
                // buffered while SUPER was held stay in queuedInput; the
                // input catcher keeps the keyboard until the focus grab takes
                // over, then hands the whole buffer to the search field.
                closeHide.stop();
                root.prewarming = false;
                root.contentReady = false;
                // A direct tab (Super+W/G/T, the emoji/GIF binds, or a typed
                // query) is the widget's initial state, so it opens expanded on
                // the first frame. The old head-first pass made it start as the
                // collapsed apps launcher, expand on the next frame, and only
                // then reveal the target tab, which read as an apps -> target
                // jump. A plain Super tap still starts as the collapsed head.
                const directBody = root.dock
                    ? (root.dock.pinnedMode !== "apps" || (face && face.searchText !== ""))
                    : false;
                root.pendingBodyOpen = false;
                root.bodyOpen = directBody;
                // A direct tab IS the initial state: its contents are released
                // with the panel, not after the head-first 16/16 ms gates.
                root.contentReady = directBody;
                root.panelVisible = true;
                root.startOpen();
                // Opening over an existing toplevel: re-request the exclusive
                // layer keyboard after the surface's focus flag settles. This
                // is the second half of the launcher-only/stale-focus fix.
                if (!root.inputArmed)
                    Qt.callLater(() => root.restorePickerFocus());
            } else {
                // Closing cancels any armed entry; nothing can be delivered.
                root.inputArmed = false;
                root.queuedInput = "";
                openEntry.stop();
                openContentTimer.stop();
                openBodyContentTimer.stop();
                glassClearEnd.stop();
                fillFade.stop();
                rimFade.stop();
                glassFadeDelay.stop();
                glassFadeFallback.stop();
                root.waitingForGlass = false;
                root.glassAllowed = false;
                root.glassClear = false;
                // Do not reset glassMix/rimMix here. The plugin glass stays
                // published during the close and is clipped by the same circle
                // as the QML content (see the mask below), so the surface
                // shrinks away with the mask instead of sitting still over it.
                root.openRise = 0;
                root.openRevealOpacity = 1;
                root.entryY = 0;
                root.entryOpacity = 1;
                root.prewarming = false;
                // Keep the panel and its contents up while the circle mask
                // retracts; both the QML canvas and the plugin glass are
                // clipped to that circle.
                root.panelVisible = true;
                // Set the radius before enabling the mask: closing=true makes
                // the mask (and the close animation's start) live, and the
                // reveal radius is still 0 from the open. One frame at r=0
                // would clip the whole panel/glass away before the circle
                // starts.
                root.revealRadius = root.revealMax;
                root.closing = true;
                root.maskActive = true;
                // Publish the first close frame immediately. Otherwise the
                // unmasked pill from the open state survives until the first
                // coalesced mask write, which reads as glass ignoring the
                // circle for a few frames.
                Qt.callLater(() => glassBridge.sync(true));
                closeAnim.restart();
                closeHide.restart();
            }
        }
    }

    NumberAnimation {
        id: openAnim

        target: root
        property: "revealRadius"
        // A few pixels, not zero: the first visible frame is the dot. startOpen
        // sets 2 before restart; the animation used to override it with 0.
        from: 2
        to: root.revealMax
        duration: Theme.ms(280)
        easing.type: Easing.OutCubic
        onFinished: root.finishOpen()
    }

    // If the reveal loses a frame callback or the animation clock stalls, do
    // not leave the launcher clipped to a tiny circle for seconds. One second
    // is still far longer than the 315 ms nominal reveal, so this only fires
    // when something is genuinely wrong.
    Timer {
        id: openWatchdog

        interval: Theme.ms(1000)
        running: root.maskActive && !root.closing && !root.prewarming
        onTriggered: if (root.maskActive && !root.closing)
            root.finishOpen()
    }

    // A body that arrives mid-reveal (typing, a tab) grows the window. Continue
    // from the current radius to the new revealMax for a short beat instead of
    // either cutting the mask or jumping the radius to the new target.
    NumberAnimation {
        id: retargetAnim

        target: root
        property: "revealRadius"
        duration: Theme.ms(200)
        easing.type: Easing.OutCubic
        onFinished: root.finishOpen()
    }

    NumberAnimation {
        id: fillFade

        target: root
        property: "glassMix"
        // A quick crossfade from the QML fill into the compositor glass. The
        // glass is already published under it; this is the intended solid ->
        // glass beat, not the moment the glass appears.
        duration: Theme.ms(140)
        easing.type: Easing.OutCubic
    }

    NumberAnimation {
        id: rimFade

        target: root
        property: "rimMix"
        // Match the fill crossfade: the QML hairline gives way to the plugin
        // rim over the same short beat.
        duration: Theme.ms(140)
        easing.type: Easing.OutCubic
    }

    function beginGlassFade() {
        root.waitingForGlass = false;
        if (root.maskActive || !root.panelVisible)
            return;
        if (root.pluginPresent) {
            rimFade.stop();
            rimFade.from = root.rimMix;
            rimFade.to = 1;
            rimFade.restart();
        }
        if (root.glassOn) {
            fillFade.stop();
            fillFade.from = root.glassMix;
            fillFade.to = 1;
            fillFade.restart();
        }
    }

    // The shape write completing is the real "glass has loaded" signal; this
    // one-frame settle lets the compositor read the file before the fill
    // dissolves. It was 80 ms, which added most of a second to the first
    // visible glass frame once the publish timer was counted as well.
    Timer {
        id: glassFadeDelay

        interval: Theme.ms(16)
        onTriggered: root.beginGlassFade()
    }

    Timer {
        id: glassClearEnd

        interval: 1500
        onTriggered: root.glassClear = false
    }

    // If the shape write never completes, do not leave the QML fill on top of
    // the plugin glass forever; fall back after a quarter second.
    Timer {
        id: glassFadeFallback

        interval: Theme.ms(250)
        onTriggered: if (root.waitingForGlass)
            root.beginGlassFade()
    }

    Connections {
        target: glassBridge

        function onSaveGenerationChanged() {
            if (!root.waitingForGlass || root.maskActive)
                return;
            root.waitingForGlass = false;
            glassFadeDelay.restart();
        }
    }

    function requestBody() {
        if (root.maskActive)
            root.pendingBodyOpen = true;
        else {
            root.pendingBodyOpen = false;
            root.bodyOpen = true;
        }
    }

    function applyPendingBody() {
        if (!root.pendingBodyOpen)
            return;
        root.pendingBodyOpen = false;
        root.bodyOpen = true;
    }

    // One hidden pass at startup compiles and allocates the launcher surface,
    // head and iris layers. The first real open then has no cold shader/FBO
    // work; it is guarded so it can never steal focus or input.
    function prewarmReveal() {
        if (root.prewarming || root.panelVisible || !root.dock || root.dock.menuOpen)
            return;
        root.prewarming = true;
        // Build the wall too, not just the panel: this is where the 48 cells,
        // their icon layers and the two shader programs are allocated. The
        // face sees prewarming, so the wall fills at rest without an entrance.
        root.contentReady = true;
        root.pendingBodyOpen = false;
        root.bodyOpen = true;
        root.maskActive = true;
        root.revealRadius = root.revealMax;
        root.glassAllowed = false;
        // Clear any shape left by the previous session while nothing is
        // visible; also warms the iris layer used by the close circle.
        root.glassClear = true;
        prewarmEnd.restart();
    }

    Timer {
        id: startupPrewarm
        // Late enough that the app scan has filled the wall, early enough that
        // a first Super press is not paying for it.
        interval: 2000
        running: true
        onTriggered: root.prewarmReveal()
    }

    Timer {
        id: prewarmEnd
        // Long enough for the first page's icons to decode and the wall to
        // settle at rest before it is hidden.
        interval: 900
        onTriggered: {
            if (root.dock && root.dock.menuOpen) {
                root.prewarming = false;
                return;
            }
            root.panelVisible = false;
            root.maskActive = false;
            root.bodyOpen = false;
            root.revealRadius = 0;
            root.contentReady = false;
            root.glassClear = false;
            root.prewarming = false;
        }
    }

    function finishOpen() {
        const wasMasked = root.maskActive;
        // release the whole surface once the circle covers it
        root.revealRadius = Math.max(root.width, root.height) * 2;
        if (wasMasked && root.pluginPresent)
            root.waitingForGlass = true;
        root.maskActive = false;
        root.applyPendingBody();
        root.contentReady = true;
        if (!wasMasked)
            return;
        // The settled shape is now published. Start the fallback now; the
        // normal path starts the fade when the shape write actually completes.
        if (root.pluginPresent)
            glassFadeFallback.restart();
    }

    Timer {
        id: closeHide

        interval: Theme.ms(180)
        onTriggered: root.finishClose()
    }

    NumberAnimation {
        id: closeAnim

        target: root
        property: "revealRadius"
        to: 0
        duration: Theme.ms(140)
        easing.type: Easing.OutCubic
        onFinished: root.finishClose()
    }

    // everything is layered so the window can be revealed through a circle
    Item {
        id: canvas
        anchors.fill: parent
        anchors.topMargin: root.contentOffset
        visible: root.panelVisible || root.closing || root.prewarming
        // The entry fade/rise lives on the face (below), not the canvas: the
        // plugin glass sits behind the canvas and cannot be faded by QML. If
        // the canvas faded, the glass would flash first, then the solid fill
        // would fade in over it. Keeping the surface opaque from frame one and
        // animating only the contents gives one clean solid -> glass handoff.
        opacity: root.prewarming ? 0.001 : 1
        layer.enabled: root.maskActive
        layer.effect: ShaderEffect {
            property vector2d center: Qt.vector2d(0.5, (root.revealCenterY - root.contentOffset) / Math.max(1, root.height - root.contentOffset))
            property real radius: root.revealRadius / Math.max(1, root.width)
            property real aspect: (root.height - root.contentOffset) / Math.max(1, root.width)
            // The circular mask is a pure reveal. It must not draw an edge of
            // its own: the close circle used to carry a rim here, which read
            // as a border around the shrinking mask.
            property color rimColor: "transparent"
            property real rimStrength: 0.0
            property real rimWidth: Math.max(0.0015, 1.75 / Math.max(1, root.width))
            // Below the head's midline, reveal the tab body as one full-width
            // rectangle immediately; only the top half is still an iris.
            property real rectBottom: 0
            fragmentShader: "LauncherIris.qsb"
        }

        Rectangle {
        id: surface

        anchors.horizontalCenter: parent.horizontalCenter
        y: 0
        width: face.width * root.scaleFactor + root.padH * 2 + root.ring * 2
        height: face.height * root.scaleFactor + root.padV * 2 + root.ring * 2
        // The temporary QML fill is a cheap Rectangle, not a ShaderEffect: a
        // squircle shader here allocates a full-size FBO on every body resize,
        // which was the 200-300 ms body-open stall. The plugin draws the real
        // squircle once the file is published.
        color: Theme.alpha(root.panelFill, 1 - root.glassMix)
        border.color: Theme.alpha(root.panelBorder, root.panelBorder.a * (1 - root.rimMix))
        border.width: root.activeBorderWidth
        radius: root.surfaceRadius
        z: -1
    }

    LucidBar.GlassLayout {
        id: glassBridge
        name: "launcher"
        surfaceNamespace: "lucid-launcher"
        targetScreen: root.screen
        surfaceW: root.width
        surfaceH: root.height
        // The plugin shape follows the visible panel. While settled it is a
        // pill; while the close circle runs it stays published and carries the
        // same circle as a mask, so the plugin glass is clipped by the mask
        // instead of sitting whole above it. The plugin's rim pass skips
        // masked surfaces, so the shrinking circle has no border.
        //
        // Expanded, the panel is the whole fixed layer, so use the plugin's
        // live full-surface descriptor. Collapsed, it is narrower than the
        // layer and uses an explicit pill. On a tab expansion the full shape
        // write is covered by the solid QML fill until it lands (see
        // onBodyOpenChanged); the glass is never exposed over an empty area.
        coalesceMs: 8
        full: root.bodyOpen && !root.glassClear && (root.closing || (root.glassAllowed && root.panelVisible))
        publish: root.glassClear || root.closing || (root.glassAllowed && root.panelVisible)
        pills: root.glassClear ? [] : (((root.closing || (root.glassAllowed && root.panelVisible))
                && root.pluginPresent) ? [{
            x: surface.x,
            y: surface.y + root.contentOffset,
            w: surface.width,
            h: surface.height,
            r: [root.surfaceRadius, root.surfaceRadius,
                root.surfaceRadius, root.surfaceRadius],
            sq: root.surfaceSmoothing
        }] : [])
        mask: (root.closing && root.panelVisible && root.pluginPresent) ? {
            x: Math.round(root.width / 2),
            y: root.revealCenterY + root.contentOffset,
            r: Math.max(0, root.revealRadius)
        } : null
        // Explicit pills are cached by the plugin with absolute screen
        // coordinates. Bump this when the layer moves, so a moved surface is
        // republished even though the pill rect itself is unchanged.
        geometryEpoch: Math.round(root.margins.top) * 100000 + Math.round(root.margins.left)
    }

    // The plugin caches explicit pill rects with the surface position they
    // were parsed at. A write can land before the compositor commits a layer
    // move, leaving the glass at the previous offset until the next write.
    // Republish once the move has settled so the plugin re-derives the origin.
    // Expanded panels use the live full-surface descriptor and do not need
    // this; the collapsed head still publishes an explicit pill.
    readonly property int layerTop: Math.round(root.margins.top)
    onLayerTopChanged: glassReturnTimer.restart()
    Timer {
        id: glassReturnTimer
        interval: 60
        onTriggered: {
            if (root.glassAllowed && root.panelVisible && !root.closing)
                glassBridge.sync(true);
        }
    }


    LauncherFace {
        id: face
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        width: root.faceWidth
        height: root.contentH
        anchors.topMargin: root.ring + root.padV
        scale: root.scaleFactor
        transformOrigin: Item.Top
        hostScreen: root.screen
        windowX: root.margins.left
        windowY: root.margins.top
        headOnly: !root.bodyOpen
        contentReady: root.contentReady
        prewarming: root.prewarming
        shellVisible: root.panelVisible
        // Same entry for a bare Super tap and a direct-tab hotkey. The surface
        // behind this stays opaque, which covers the plugin glass until the
        // normal solid -> glass handoff begins.
        opacity: root.entryOpacity
        transform: Translate {
            y: root.entryY
        }
        targetWidth: root.faceWidth - root.panelPad
        targetHeight: root.bodyOpen ? root.contentH : root.collapsedContentH
        mode: root.dock ? root.dock.mode : "apps"
        model: root.dock ? root.dock.launcherResultsModel : null
        appsModel: root.dock ? root.dock.launcherAppsModel : null
        emojiModel: root.dock ? root.dock.launcherEmojiModel : null
        gifModel: root.dock ? root.dock.launcherGifModel : null
        resultCount: root.dock ? root.dock.resultCount : 0
        wallpaperModel: root.dock ? root.dock.launcherPickerModel : null
        wallpaperLocalCount: root.dock ? root.dock.pickerLocalCount : 0
        kindRailWidth: root.dock ? root.dock.wallKindRailWidth : 0
        wallHeroW: root.dock ? root.dock.wallHeroW : 0
        wallHeroH: root.dock ? root.dock.wallHeroH : 0
        wallMidW: root.dock ? root.dock.wallMidW : 0
        wallMidH: root.dock ? root.dock.wallMidH : 0
        wallSmallW: root.dock ? root.dock.wallSmallW : 0
        wallSmallH: root.dock ? root.dock.wallSmallH : 0
        wallTinyW: root.dock ? root.dock.wallTinyW : 0
        wallTinyH: root.dock ? root.dock.wallTinyH : 0
        wallCardGap: root.dock ? root.dock.wallCardGap : 0
        appliedWallpaper: root.dock ? root.dock.appliedWallpaper : ""
        highlightQuery: root.dock ? root.dock.filterQuery : ""
        pickerFlush: () => {
            if (root.dock)
                root.dock.flushPickerFilter();
        }
        showPowerChips: Prefs.launcherPowerChips
        powerButtons: String(Prefs.launcherPowerButtons).split(",")
        armedPower: root.dock ? root.dock.armedPower : ""
        onPowerChipTapped: (id) => root.dock && root.dock.requestPower(id)
        onActivated: (index, newInstance) => root.dock && root.dock.activateResult(index, newInstance)
        onAppActivated: (index, newInstance) => root.dock && root.dock.activateApp(index, newInstance)
        onWidgetAdded: (name) => {
            if (root.toast)
                root.toast.popup("widgets", name + " added", false);
        }
        onEmojiCopied: (emoji, image, label, animated, key) => {
            if (root.dock)
                root.dock.recordEmojiUse(key);
            Quickshell.execDetached(["wl-copy", "--", emoji]);
            if (root.toast)
                root.toast.present({
                    "image": image,
                    "animated": animated,
                    "icon": image === "" ? "copy" : "",
                    "label": (label || emoji) + " copied!"
                });
            if (root.dock)
                root.dock.menuOpen = false;
        }
        onGifCopied: (url, image, label, key) => {
            if (root.dock)
                root.dock.recordGifUse(key);
            Quickshell.execDetached(["wl-copy", "--", url]);
            if (root.toast)
                root.toast.present({
                    "image": image,
                    "animated": true,
                    "icon": image === "" ? "copy" : "",
                    "label": (label || Tr.t("GIF")) + " copied!"
                });
            if (root.dock)
                root.dock.menuOpen = false;
        }
        onCloseRequested: if (root.dock) root.dock.menuOpen = false
        onBackRequested: if (root.dock) root.dock.setSearchText(root.dock.mode === "commands" ? "" : ">")
        onTranslateSubmitted: (text) => {
            face.submitTranslate(text);
            if (root.dock) root.dock.setSearchText("");
        }
        onModeRequested: (m) => {
            if (!root.dock) return;
            root.bodyOpen = true;
            if (m === "power") { root.dock.menuOpen = false; root.dock.openSession(); return; }
            root.dock.selectMode(m);
        }
        onDeleteRequested: (index) => root.dock && root.dock.deleteResult(index)
        onHideRequested: (index) => root.dock && root.dock.hideResult(index)
        onClearRequested: Clip.wipe()
        onWallpaperChosen: (path) => {
            if (!root.dock) return;
            // A local pick closes immediately. A remote result must stay up
            // while it downloads/subscribes; the dock closes it when
            // RemoteWall.downloadFinished reports success.
            const remote = path.indexOf("wh:") === 0
                || (path.indexOf("skwd:we:") === 0 && !SkwdWall.entryForPath(path));
            var picker = face.wallStrip;
            root.dock.applyWallpaper(path, picker ? Qt.point(picker.originX, picker.originY) : Qt.point(-1, -1));
            if (!remote)
                root.dock.menuOpen = false;
        }
        onWallpaperDeleteRequested: (path) => {
            if (root.dock)
                root.dock.deleteWallpaper(path);
        }
        onWallpaperUndoRequested: {
            if (root.dock)
                root.dock.undoDeleteWallpaper();
        }
        onSearchTextChanged: if (face.searchText !== "") {
            root.requestBody();
        }
    }
    }

    Component.onCompleted: if (root.dock) root.dock.externalFace = face
    Component.onDestruction: if (root.dock) root.dock.externalFace = null

    // A transparent focus holder, outside the visual reveal. It exists only
    // while SUPER is down so the compositor already has a place to send keys
    // before the face is shown; every character is queued here and handed to
    // the search field when the tap opens the launcher.
    Item {
        id: inputCatcher

        anchors.fill: parent
        visible: root.inputArmed
        enabled: root.inputArmed
        focus: root.inputArmed
        z: 1000

        Keys.onPressed: (event) => {
            if (!root.inputArmed)
                return ;
            // A chord, not typing: let its bind act. The launcher is disarmed
            // by the same key in Hyprland, which also clears this buffer.
            if ((event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) !== 0)
                return ;
            if (event.key === Qt.Key_Backspace) {
                root.queuedInput = root.queuedInput.slice(0, Math.max(0, root.queuedInput.length - 1));
                event.accepted = true;
                return ;
            }
            if (event.text !== "" && event.text.charCodeAt(0) >= 32) {
                root.queuedInput += event.text;
                event.accepted = true;
            }
        }
    }

    // Tab walks the launcher tabs until the language rail is engaged; then the
    // rail's own keys cycle languages without the window shortcut intercepting.
    Shortcut {
        sequence: "Tab"
        enabled: root.visible && !(face && (face.tabsFocused || (face.displayMode === "translate" && face.translateLanguageEngaged)))
        onActivated: root.cycleTab(1)
    }
    Shortcut {
        sequence: "Shift+Tab"
        enabled: root.visible && !(face && (face.tabsFocused || (face.displayMode === "translate" && face.translateLanguageEngaged)))
        onActivated: root.cycleTab(-1)
    }
    // Arrow Down is the deliberate way into the language rail. The search
    // field has the same handler for the dock-embedded launcher, which has no
    // window-level shortcuts. It never changes the choice: the current chip
    // pulses instead.
    Shortcut {
        sequence: "Down"
        enabled: root.visible && face && face.displayMode === "translate" && !face.tabsFocused
        onActivated: if (face) face.activateTranslateLanguage()
    }
    Shortcut {
        sequence: "Escape"
        enabled: root.visible
        onActivated: root.closeLauncher()
    }
    function cycleTab(dir) {
        if (!face || !face.modes || face.modes.length === 0)
            return;
        root.bodyOpen = true;
        face.cycleMode(dir);
    }
    function restorePickerFocus() {
        if (!root.panelVisible || root.closing || !face)
            return ;
        root.focusKick = true;
        refocusTimer.restart();
    }

    Timer {
        id: refocusTimer

        interval: 60
        repeat: false
        onTriggered: {
            root.focusKick = false;
            if (face)
                face.focusSearch();
        }
    }

    Connections {
        target: Theme

        function onRevealActiveChanged() {
            if (!Theme.revealActive)
                root.restorePickerFocus();
        }
    }

    function startOpen() {
        root.closing = false;
        // A startup prewarm can still be scheduled if the first real open
        // arrives while the shell is cold. Its completion half a frame later
        // would hide the panel and collapse the body under the open, so the
        // open owns the state from here on.
        prewarmEnd.stop();
        root.focusKick = false;
        refocusTimer.stop();
        // No iris layer: the panel itself is on screen on the first frame.
        // The QML fill is opaque until the glass shape has been published, so
        // the plugin cannot flash a full-surface pane before the face exists.
        root.maskActive = false;
        root.revealRadius = 0;
        root.glassAllowed = false;
        root.glassClear = false;
        glassClearEnd.stop();
        fillFade.stop();
        rimFade.stop();
        glassFadeDelay.stop();
        glassFadeFallback.stop();
        root.waitingForGlass = false;
        root.glassMix = 0;
        root.rimMix = 0;
        closeHide.stop();
        closeAnim.stop();
        openAnim.stop();
        retargetAnim.stop();
        root.panelVisible = true;
        // Every open, including a direct tab, gets the same 7 px QML rise and
        // fade on the face. It is an item transform, not a margins.top change,
        // so it never asks the compositor to move the layer or lag a frame.
        openEntry.stop();
        root.openRise = 0;
        root.openRevealOpacity = 1;
        root.entryY = 7;
        root.entryOpacity = 0;
        openEntry.start();
        // Contents and any body expansion are released one frame later. The
        // head has already been drawn at this point.
        openBodyContentTimer.stop();
        openContentTimer.restart();
        // Do not force a layout pass before the first frame is committed.
        Qt.callLater(function () {
            if (!face || !root.panelVisible || root.closing)
                return;
            // The armed path keeps the input catcher focused so it can keep
            // buffering until the focus grab's 80 ms handover (see grabArm).
            if (!root.inputArmed)
                face.focusSearch();
        });
    }

    // Called when the launcher's focus grab takes over. Everything typed
    // between the SUPER press and this moment is still in queuedInput; the
    // field is focused first, then the buffer is applied in one go.
    function handOverQueuedInput() {
        if (!face)
            return;
        face.focusSearch();
        if (!root.inputArmed)
            return;
        root.drainQueuedInput();
    }

    // Anything already typed directly into the field is later than the queued
    // prefix, so prepend the buffer instead of replacing the field.
    function drainQueuedInput() {
        if (!root.inputArmed)
            return;
        if (root.dock) {
            const queued = root.queuedInput;
            const current = root.dock.rawQuery;
            if (queued !== "" || current !== "")
                root.dock.setSearchText(queued + current);
        }
        root.inputArmed = false;
        root.queuedInput = "";
    }

    Timer {
        id: openContentTimer
        interval: 16
        onTriggered: {
            if (!root.panelVisible || root.closing)
                return;
            root.applyPendingBody();
            // Publish the settled body shape on the first body frame. The
            // QML fill is still opaque here, so the solid -> glass crossfade
            // starts as soon as the file write lands; the glass is present
            // under the solid from this frame instead of arriving 200 ms
            // later. This is one write, not a write per frame.
            if (root.pluginPresent) {
                root.glassAllowed = true;
                root.waitingForGlass = true;
            }
            // Let the head/panel frame commit before the wall is released.
            // With the wall laid out at the open size and prewarmed, this is
            // the difference between one 40 ms first-content frame and two
            // comfortable ones; it is still only one extra frame.
            openBodyContentTimer.restart();
        }
    }

    ParallelAnimation {
        id: openEntry

        NumberAnimation {
            target: root
            property: "entryY"
            from: 7
            to: 0
            duration: Theme.ms(150)
            easing.type: Easing.OutCubic
        }

        NumberAnimation {
            target: root
            property: "entryOpacity"
            from: 0
            to: 1
            duration: Theme.ms(150)
            easing.type: Easing.OutCubic
        }
    }

    Timer {
        id: openBodyContentTimer
        interval: 16
        onTriggered: {
            if (!root.panelVisible || root.closing)
                return;
            root.contentReady = true;
        }
    }
    function finishClose() {
        // closeHide can land after closeAnim already finished (or after a new
        // open cancelled the close): only the first pass owns the reset.
        if (!root.closing)
            return;
        root.closing = false;
        // The reveal radius is at zero here. Reset the tab and the body while
        // the canvas is still considered visible, so QML re-lays the face out
        // now; hiding it first can leave the old expanded layout to be polished
        // on the next open, which reads as the body animating back in.
        root.bodyOpen = false;
        root.contentReady = false;
        // Put the dock's mode, query and selection back to the first frame only
        // after the surface is no longer drawn. The window stays mapped while
        // closed, so resetting here lets Hyprland settle the surface's new
        // width and margins before the next reveal instead of moving the panel
        // sideways while it opens.
        if (root.dock)
            root.dock.resetLauncherState();
        // Resetting the tab must not leave the body open behind it: the next
        // open is the collapsed head unless it explicitly asks for a tab.
        root.bodyOpen = false;
        root.pendingBodyOpen = false;
        root.maskActive = false;
        root.revealRadius = 0;
        root.panelVisible = false;
        // The circle is gone; now clear the plugin shape while nothing is
        // visible, so the last glass pill cannot remain on the desktop.
        root.glassClear = true;
        glassClearEnd.restart();
    }
    function closeLauncher() {
        if (root.dock)
            root.dock.menuOpen = false;
    }
    // Called the moment SUPER goes down, not when the tap is recognised. The
    // keyboard is taken immediately; anything typed before or during the open
    // stays in queuedInput and is handed to the search field by grabArm.
    function armLauncher() {
        if (!root.dock || root.dock.menuOpen || root.inputArmed)
            return ;
        root.queuedInput = "";
        root.inputArmed = true;
        inputCatcher.forceActiveFocus();
    }
    // A SUPER chord won: give the keyboard straight back and drop whatever was
    // buffered, because no launcher will open from this press.
    function disarmLauncher() {
        if (!root.inputArmed)
            return ;
        root.inputArmed = false;
        root.queuedInput = "";
    }
    function toggleLauncher() {
        const d = root.dock;
        if (!d)
            return ;
        const opening = !d.menuOpen;
        if (opening) {
            d.pinnedMode = "apps";
            // The field starts empty; the focus grab hands the buffered
            // characters over once it takes the keyboard. Applying them here
            // and then again later could overwrite anything typed meanwhile.
            d.setSearchText("");
        } else {
            root.inputArmed = false;
            root.queuedInput = "";
        }
        d.aimLauncher();
        d.menuOpen = !d.menuOpen;
        if (!d.menuOpen) {
            root.inputArmed = false;
            root.queuedInput = "";
        }
    }

    // Direct-tab entry from a compositor global. No `qs ipc call` process, so
    // the chord cannot race the Super release or leave the tap armed.
    function openEmoji() {
        const d = root.dock;
        if (!d)
            return ;
        root.inputArmed = false;
        root.queuedInput = "";
        d.selectMode("emoji");
        d.aimLauncher();
        d.menuOpen = true;
    }

    function openGifs() {
        const d = root.dock;
        if (!d)
            return ;
        root.inputArmed = false;
        root.queuedInput = "";
        d.selectMode("gifs");
        d.aimLauncher();
        d.menuOpen = true;
    }

    function openWallpaper() {
        const d = root.dock;
        if (!d)
            return ;
        root.inputArmed = false;
        root.queuedInput = "";
        d.openLauncherMode("wallpaper");
    }

    function openTranslate() {
        const d = root.dock;
        if (!d)
            return ;
        root.inputArmed = false;
        root.queuedInput = "";
        d.openTranslate(false);
    }

    // If a release or a disarm is ever lost, never leave the launcher holding
    // exclusive keyboard focus invisibly.
    Timer {
        interval: 6000
        running: root.inputArmed
        onTriggered: root.disarmLauncher()
    }

    // Hyprland calls this directly as `global, quickshell:launcher`; it avoids
    // spawning `qs ipc call` (a ~450 ms process start) on the Super keybind.
    GlobalShortcut {
        name: "launcher"
        description: Tr.t("Toggle the Lucid application launcher")
        onPressed: root.toggleLauncher()
    }

    GlobalShortcut {
        name: "launcherEmoji"
        description: Tr.t("Open the Lucid launcher on the Emoji tab")
        onPressed: root.openEmoji()
    }

    GlobalShortcut {
        name: "launcherGifs"
        description: Tr.t("Open the Lucid launcher on the favourite GIFs tab")
        onPressed: root.openGifs()
    }

    GlobalShortcut {
        name: "launcherWallpaper"
        description: Tr.t("Open the Lucid launcher on the Wallpapers tab")
        onPressed: root.openWallpaper()
    }

    GlobalShortcut {
        name: "launcherTranslate"
        description: Tr.t("Open the Lucid launcher on the Translate tab")
        onPressed: root.openTranslate()
    }

    // SUPER press/release arrive separately: arm on the press while the tap is
    // still ambiguous, disarm if the press turns out to be a chord.
    GlobalShortcut {
        name: "launcherArm"
        description: Tr.t("Lucid: hold the keyboard for a pending launcher tap")
        onPressed: root.armLauncher()
    }

    GlobalShortcut {
        name: "launcherDisarm"
        description: Tr.t("Lucid: release the keyboard after a launcher chord")
        onPressed: root.disarmLauncher()
    }

    HyprlandFocusGrab {
        id: launcherGrab

        windows: [root]
        active: root.visible && grabArm.armed && root.dock && root.dock.menuOpen
        onCleared: {
            if (grabArm.armed)
                root.closeLauncher();
        }
    }

    Timer {
        id: grabArm

        property bool armed: false

        interval: 80
        running: root.visible && root.dock && root.dock.menuOpen
        onTriggered: {
            // Hand the buffered SUPER-time characters over before the grab
            // arms; keeping the catcher armed past this point made the focus
            // grab clear and closed the launcher.
            if (root.inputArmed)
                root.handOverQueuedInput();
            grabArm.armed = true;
            // Do not steal focus back from a language row the user has just
            // engaged while the focus grab was arming.
            if (face && !face.translateLanguageEngaged)
                face.focusSearch();
        }
        onRunningChanged: {
            if (!grabArm.running)
                grabArm.armed = false;
        }
    }

}
