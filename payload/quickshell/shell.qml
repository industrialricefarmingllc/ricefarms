//@ pragma Env QSG_DISTANCEFIELD_ANTIALIASING=gray
//@ pragma EnableQtWebEngineQuick
// qt's default subpixel text splits into colour fringes on translucent surfaces
import "./lucidbar"
import "./lucidcorners"
import "./luciddesktop"
import "./luciddocks"
import "./lucidkeys"
import "./lucidaccent"
import "./lucidlock"
import "./lucidmoji"
import "./lucidnews"
import "./lucidnotif"
import "./lucidosd"
import "./lucidpolkit"
import "./lucidprefs"
import "./lucidsession"
import "./lucidshot"
import "./lucidswitch"
import "./lucidupdate"
import "./lucidwidgets"
import "./squircle"
import "./lucidgate"
import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland

ShellRoot {
    id: root

    // Referenced so the background spatial warmer is instantiated at startup.
    readonly property bool spatialWarmAllowed: SpatialWarm.allowed

    // Startup policy: the launcher must be responsive before decorative,
    // multi-second work (the spatial desktop's mesh builds) starts. Wait until
    // the first launcher has been shown and dismissed, or 15 s of idle.
    property bool launcherSeen: false
    property bool desktopReady: false
    property double desktopGateAt: Date.now()
    property double launcherLastVisibleAt: 0

    Timer {
        interval: 100
        repeat: true
        running: !root.desktopReady
        onTriggered: {
            if (launcher && launcher.panelVisible) {
                root.launcherSeen = true;
                root.launcherLastVisibleAt = Date.now();
                return;
            }
            if (root.launcherSeen) {
                // Give the user a few idle seconds after closing before the
                // desktop starts its own multi-second mesh work.
                if (root.launcherLastVisibleAt > 0 && Date.now() - root.launcherLastVisibleAt > 3000)
                    root.desktopReady = true;
                return;
            }
            if (Date.now() - root.desktopGateAt > 15000)
                root.desktopReady = true;
        }
    }


    // Same policy for the generated surface pattern; see PatternWarm.qml.
    readonly property bool patternWarmAllowed: PatternWarm.allowed

    // Referenced so the per-wallpaper soundtrack is alive before a card is
    // placed (and keeps following wallpaper changes if the card is removed).
    readonly property bool ambienceReady: Ambience.loaded

    // True once the running liquid-glass-hypr plugin understands the
    // two-shape `u` union geometry. 0.8.32 is the first build with it; until
    // the compositor is restarted with that build the bar keeps publishing
    // ordinary one-shape pills (no shader-over-glass artifacts).
    property bool glassUnion: false

    Timer {
        interval: 150
        running: true
        repeat: false
        onTriggered: {
            for (const s of Quickshell.screens)
                console.log("DPRPROBE", s.name, "dpr=" + s.devicePixelRatio, "logical=" + s.width + "x" + s.height);
        }
    }

    // A quickshell that exits or is killed leaves the `pactl subscribe` monitor
    // from Audio.qml orphaned to init, where nothing collects it. Enough of those
    // fill pipewire-pulse's client table and then every pactl call fails with
    // "too many client application connections" - the volume keys with it. Clear
    // what earlier instances left behind: only orphans (ppid 1), only ones older
    // than a minute, so this shell's own monitor is never in the way.
    Process {
        id: reapAudioSubscribers

        command: ["sh", "-c", "ps -eo pid=,ppid=,etimes=,args= | " +
            "awk '$2 == 1 && $3 > 60 && /[p]actl subscribe/ { print $1 }' | " +
            "xargs -r kill 2>/dev/null"]
    }

    Process {
        id: glassCaps

        command: ["hyprctl", "plugin", "list"]
        running: true
        stdout: StdioCollector {
            onStreamFinished: {
                const m = /liquid-glass-hypr[\s\S]*?Version:\s*(\d+)\.(\d+)\.(\d+)/.exec(this.text);
                if (m)
                    root.glassUnion = Number(m[1]) > 0 || Number(m[2]) > 8 || (Number(m[2]) === 8 && Number(m[3]) >= 32);
            }
        }
    }

    // The shell can start before the compositor has finished loading plugins.
    // Keep checking for a little while so a boot-order race does not disable
    // the glass union for the whole session.
    property int glassCapsTries: 0

    Timer {
        interval: 1500
        repeat: true
        running: !root.glassUnion && root.glassCapsTries < 12
        onTriggered: {
            root.glassCapsTries++;
            glassCaps.running = true;
        }
    }

    // singletons are made lazily, and these have to be up before anything
    // asks: the KDE Connect bridge and its ipc target, the bluez extras, the
    // idle daemon, which owns hypridle.conf, the environment, which owns
    // the gtk and qt appearance files, and the special workspaces, which own
    // lucid-specials.lua, the glass mirror, which owns kitty's opacity file,
    // the displays, which own lucid-monitors.lua, the bluetooth file
    // receiver, which has to be listening before anyone sends something, the
    // pairing agent, which bluez asks before letting a device in, the
    // Hyprland options, which own lucid-settings.lua and follow the palette
    // in border colours,
    // the update check, which runs whether or not the settings app is
    // ever opened, the clipboard, which owns the wl-paste watchers and so
    // has to be up long before the launcher is first opened, and night
    // light, whose schedule runs whether or not the System pill is shown,
    // the sounds, so their ipc target answers before anything has played, and
    // storage, which warns when space runs low and empties old trash
    Component.onCompleted: {
        reapAudioSubscribers.running = true;
        void KdeConnect.installed;
        void Bt.present;
        void BtReceive.status;
        void BtAgent.status;
        void Net.connectivity;
        void Idle.probed;
        void Env.probed;
        void Specials.moduleProbed;
        void Glass.probed;
        void Monitors.probed;
        void HyprConfig.moduleProbed;
        void Startup.moduleProbed;
        void Updates.current;
        void Notifs.count;
        void Clip.probed;
        void Users.probed;
        void Polkit.registered;
        void Chrono.now;
        void Agenda.tick;
        void Zones.offsets;
        void Capture.state;
        void NightLight.active;
        void LiveWall.wanted;
        void Sounds.dir;
        void Storage.watching;
        void WallTransitions.active;
        // the combined output is remade at login by the service that keeps it
        if (Prefs.audioCombine !== "")
            void Audio.sink;

    }

    // the bar that speaks for the shell, of however many there are
    function mainBar() {
        const list = bars.instances;
        for (let i = 0; i < list.length; i++) {
            if (list[i].primary)
                return list[i];

        }
        return list.length > 0 ? list[0] : null;
    }

    // the modules' own ipc targets, here rather than in each bar, which would
    // claim them once per display: each reaches the main bar
    IpcHandler {
        target: "clock"

        // qs ipc call clock open timer
        function open(page: string): void {
            const b = root.mainBar();
            if (b)
                b.clockModule.openTab(page === "" ? "today" : page);

        }

        function toggle(): void {
            const b = root.mainBar();
            if (b)
                b.clockModule.expanded = !b.clockModule.expanded;

        }

        function close(): void {
            const b = root.mainBar();
            if (b)
                b.clockModule.expanded = false;

        }

    }

    IpcHandler {
        target: "media"

        function toggle(): void {
            const b = root.mainBar();
            if (!b)
                return ;

            if (b.mprisModule.expanded)
                b.mprisModule.expanded = false;
            else
                b.mprisModule.openPanel("player");
        }

        function open(): void {
            const b = root.mainBar();
            if (b)
                b.mprisModule.openPanel("player");

        }

        function close(): void {
            const b = root.mainBar();
            if (b)
                b.mprisModule.expanded = false;

        }

        function identify(): void {
            const b = root.mainBar();
            if (!b)
                return ;

            b.mprisModule.openPanel("shazam");
            b.mprisModule.startListening();
        }

        function playPause(): void {
            const b = root.mainBar();
            if (b)
                b.mprisModule.togglePlay();

        }

        function next(): void {
            const b = root.mainBar();
            if (b)
                b.mprisModule.skip(1);

        }

        function previous(): void {
            const b = root.mainBar();
            if (b)
                b.mprisModule.skip(-1);

        }

    }

    IpcHandler {
        target: "workspaces"

        function toggle(): void {
            const b = root.mainBar();
            if (b)
                b.workspacesModule.expanded = !b.workspacesModule.expanded;

        }

        function open(): void {
            const b = root.mainBar();
            if (b)
                b.workspacesModule.expanded = true;

        }

        function close(): void {
            const b = root.mainBar();
            if (b)
                b.workspacesModule.expanded = false;

        }

    }

    // Screen-aligned soft-light wallpaper, masked to the visible windows so
    // the real wallpaper stays sharp in the gaps. Created before the bar (and
    // so below it in the Top layer, above every window) so the wash never
    // paints over the shell's own surfaces. See WallpaperOverlay.qml.
    // Disabled while the per-window soft-light wash is in use.
    // Variants {
    //     model: Quickshell.screens
    //
    //     WallpaperOverlay {
    //     }
    //
    // }

    // one bar, or one on every display when Settings > Displays asks for it
    Variants {
        id: bars

        model: Monitors.barEverywhere ? Quickshell.screens : [""]

        PanelWindow {
            id: bar

            // a display from Quickshell.screens with a bar on every one, or "" for the one bar
            required property var modelData
            // the bar that speaks for the shell: it alone turns into notification
            // popups, raises the privacy toast and answers the modules' ipc
            readonly property bool primary: !Monitors.barEverywhere || bar.screen === Monitors.popupScreen
            // never draw the bar on a virtual capture output
            readonly property bool captureScreen: String(bar.screen && bar.screen.name || "").indexOf("HEADLESS") === 0
            // Two-shape glass union support (see root.glassUnion).
            readonly property bool glassUnion: root.glassUnion
            // Notch mode: the left/right groups draw as one continuous shape.
            // With glass off that shape is the QML body; with glass on the
            // compositor fills it and the same shape carries only the window
            // hairline (NotchGroupBg.borderOnly), so the members' own bodies
            // step aside either way.
            readonly property bool notchGroupBg: Prefs.barNotch
            // what the shell's ipc targets reach on the main bar
            readonly property var clockModule: clockMod
            readonly property var mprisModule: mprisMod
            readonly property var workspacesModule: workspacesMod

            PaletteFade {
                active: bar.visible
            }

            // the display Settings > Displays picks, or this one's own. gated,
            // because unset must leave the choice to hyprland, which null would not
            Binding {
                target: bar
                property: "screen"
                value: bar.modelData !== "" ? bar.modelData : Monitors.barPlacement
                when: bar.modelData !== "" || Monitors.barPlacement !== null
            }

            visible: Prefs.loaded && Prefs.barEnabled && Monitors.surfacesUp && !bar.fullScreenOpen && !bar.captureScreen
            property bool laidOut: false
            readonly property bool anyModuleShown: bar.leftGroupWidth + bar.centreGroupWidth + bar.rightGroupWidth > 0.5
            readonly property bool anyOpen: bar.modules.some((m) => {
                return m && m.anyOpen === true;
            })
            WlrLayershell.keyboardFocus: bar.anyOpen ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

            // arrow/tab navigation between the bar's expanded items
            function navigateModules(from, dir) {
                const mods = bar.modules.filter((m) => {
                    return m && m.shown !== false && m.width > 0.5;
                }).sort((a, b) => {
                    return a.x - b.x;
                });
                if (mods.length === 0)
                    return ;
                let i = mods.indexOf(from);
                if (i < 0)
                    i = 0;
                else
                    i = (i + dir + mods.length) % mods.length;
                for (const m of bar.modules) {
                    if (m && "expanded" in m)
                        m.expanded = false;
                }
                const target = mods[i];
                if (target && "expanded" in target) {
                    target.expanded = true;
                    if (target.forceActiveFocus)
                        target.forceActiveFocus();
                }
            }
            // keys, when given, lets modules joined to the next one sit flush against it
            function placeGroup(widths, originX, keys) {
                const gap = Theme.dp(Prefs.barSpacing);
                const out = [];
                let x = originX;
                let any = false;
                let trailing = 0;
                for (let i = 0; i < widths.length; i++) {
                    out.push(x);
                    const w = widths[i];
                    if (w > 0.5) {
                        trailing = keys && bar.joinedAfter(keys, widths, i) ? 0 : (gap > 0 ? gap * Math.min(1, w / gap) : 0);
                        x += w + trailing;
                        any = true;
                    }
                }
                out.push(any ? Math.max(originX, x - trailing) : originX);
                return out;
            }

            // whether the module at i is joined to the one right after it. both
            // have to be in the bar this moment: one that has emptied out (a tray
            // with no icons, workspaces off in the overview) parts its group there
            function joinedAfter(keys, widths, i) {
                return i + 1 < keys.length && widths[i] > 0.5 && widths[i + 1] > 0.5 && Prefs.barJoinedNow(keys[i], keys[i + 1]);
            }

            // what a module's pill reads to square off the corners it shares
            function joinedLeftOf(key) {
                const at = bar.placeMap[key];
                if (!at || at.at === 0)
                    return false;

                const keys = bar.zoneKeys(at.zone);
                return bar.widthOf(key) > 0.5 && bar.widthOf(keys[at.at - 1]) > 0.5 && Prefs.barJoinedNow(keys[at.at - 1], key);
            }

            function joinedRightOf(key) {
                const at = bar.placeMap[key];
                if (!at)
                    return false;

                const keys = bar.zoneKeys(at.zone);
                return at.at + 1 < keys.length && bar.widthOf(key) > 0.5 && bar.widthOf(keys[at.at + 1]) > 0.5 && Prefs.barJoinedNow(key, keys[at.at + 1]);
            }

            // ── ricefarms: external liquid-glass publishing ─────────────
            // Hyprland composites Top-layer surfaces above fullscreen windows,
            // so hide the bar while any toplevel on this screen is fullscreen.
            // Otherwise the pills/glass keep drawing over fullscreen content.
            readonly property bool fullScreenOpen: {
                var mon = bar.screen ? Hyprland.monitorFor(bar.screen) : null;
                if (!bar.screen || !mon)
                    return false;
                var tls = Hyprland.toplevels ? Hyprland.toplevels.values : [];
                for (var i = 0; i < tls.length; i++) {
                    var t = tls[i];
                    if (!t || !t.wayland || t.wayland.fullscreen !== true)
                        continue;
                    if (t.monitor && t.monitor.id === mon.id)
                        return true;
                }
                return false;
            }

            function zoneMods(zone) {
                return bar.zoneKeys(zone).map((k) => bar.pillFor[k]).filter((m) => m !== undefined && m !== null);
            }
            readonly property var leftMods: bar.zoneMods("left")
            readonly property var centreMods: bar.zoneMods("centre")
            readonly property var rightMods: bar.zoneMods("right")

            function sameNotchGroup(a, b) {
                if (!Prefs.barNotch || !a || !b || a === b)
                    return false;
                for (var z = 0; z < Prefs.barZones.length; z++) {
                    var zone = Prefs.barZones[z];
                    if (zone === "centre")
                        continue;
                    var mods = bar.zoneMods(zone);
                    if (mods.indexOf(a) >= 0 && mods.indexOf(b) >= 0)
                        return true;
                }
                return false;
            }

            // Members of the left/right notch groups let the one group
            // background carry their body when liquid glass is off.
            function groupBackgroundFor(m) {
                if (!bar.notchGroupBg || !m)
                    return false;
                return bar.leftMods.indexOf(m) >= 0 || bar.rightMods.indexOf(m) >= 0;
            }

            // In group-background mode only the group's inner edge keeps its
            // shoulder; returns -1 for a module outside the side groups so the
            // ordinary per-module flare math applies.
            function notchGroupEdgeFlare(m, toTheLeft) {
                if (!bar.notchGroupBg || !m)
                    return -1;
                var zone = bar.leftMods.indexOf(m) >= 0 ? "left" : (bar.rightMods.indexOf(m) >= 0 ? "right" : "");
                if (zone === "")
                    return -1;
                var b = bar.notchGroupBounds(bar.zoneMods(zone));
                if (!b)
                    return 0;
                if (zone === "left")
                    return (!toTheLeft && m === b.last) ? bar.notchFlare(m, false) : 0;
                return (toTheLeft && m === b.first) ? bar.notchFlare(m, true) : 0;
            }

            // Geometry quantization: sub-half-pixel float noise from per-frame
            // interpolation would otherwise change the JSON signature (and
            // trigger a file write + plugin re-render) for no visible change.
            function glassQ(v) {
                return Math.round(v * 2) / 2;
            }

            // One union pill for the liquid morph. The plugin draws the two
            // sub-shapes as one glass body, with uUnionK as the smooth-min
            // neck, so the glass itself stretches instead of a QML overlay
            // being painted over it.
            function liquidGlassPill(m) {
                const cx = m.x + m.liquidCompactX;
                const cy = m.y + m.liquidCompactY;
                const cw = m.liquidCompactW;
                const ch = m.liquidCompactH;
                const px = m.x + m.liquidPanelX;
                const py = m.y + m.liquidPanelY;
                const pw = m.liquidPanelW;
                const ph = m.liquidPanelH;
                const x0 = Math.min(cx, px);
                const y0 = Math.min(cy, py);
                const x1 = Math.max(cx + cw, px + pw);
                const y1 = Math.max(cy + ch, py + ph);
                const cr = m.liquidCompactRadii;
                const pr = m.liquidPanelRadii;
                return {
                    "x": bar.glassQ(x0),
                    "y": bar.glassQ(y0),
                    "w": Math.max(1, bar.glassQ(x1 - x0)),
                    "h": Math.max(1, bar.glassQ(y1 - y0)),
                    "r": [0, 0, 0, 0],
                    "fl": [0, 0],
                    "u": [
                        cx - x0, cy - y0, cw, ch, cr.x, cr.y, cr.z, cr.w,
                        px - x0, py - y0, pw, ph, pr.x, pr.y, pr.z, pr.w,
                        m.liquidGoo
                    ]
                };
            }

            function glassPillFor(m) {
                if (!m || m.visible === false || m.shown === false || m.width <= 0.5)
                    return null;
                if (m.liquidActive === true && root.glassUnion && !Prefs.barNotch && m.transformActive !== true)
                    return [bar.liquidGlassPill(m)];
                var isBarPill = m.surfaceX !== undefined;
                var bx = bar.glassQ(isBarPill ? m.x + m.surfaceX : m.x);
                var by = bar.glassQ(isBarPill ? m.y + m.surfaceY : m.y);
                var bw = bar.glassQ(isBarPill ? m.surfaceWidth : m.width);
                var bh = bar.glassQ(isBarPill ? m.surfaceHeight : m.height);
                // Notch bar: the glass shape is lifted by notchTopInset and
                // extended upward. Its top rim is clipped off-screen while
                // the bottom edge stays in place; the QML content keeps a
                // matching 2px top inset (BarPill.compactFace).
                var barClip = bar.notchTopInset;
                // Transform morph: the laid-out bar box stays compact, so the
                // bridge only needs the compact pill while the QML shader
                // animates, and one final full-size pill at the offset where
                // the overflow panel landed. Two geometry states per edge.
                if (m.transformActive === true) {
                    if (m.anyOpen === true && m.glassMorphActive !== true) {
                        var topT = m.topRadius !== undefined ? m.topRadius : 0;
                        var corT = m.cornerRadius !== undefined ? m.cornerRadius : (Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius);
                        return [{
                            "x": bar.glassQ((isBarPill ? m.x + m.surfaceX : m.x) + m.transformOffsetX),
                            "y": by - barClip,
                            "w": bar.glassQ(m.transformWidth),
                            "h": bar.glassQ(m.transformHeight) + barClip,
                            "r": [topT, topT, corT, corT]
                        }];
                    }
                    var topC = m.pillTopRadius !== undefined ? m.pillTopRadius : (Prefs.barNotch ? 0 : Prefs.barPillRadius);
                    var corC = m.closedRadius !== undefined ? m.closedRadius : (Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius);
                    return [{
                        "x": bx,
                        "y": by - barClip,
                        "w": bw,
                        "h": bh + barClip,
                        "r": [topC, topC, corC, corC]
                    }];
                }
                var top = m.topRadius !== undefined ? m.topRadius : Prefs.barPillRadius;
                var cor = m.cornerRadius !== undefined ? m.cornerRadius : (Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius);
                var out = [];
                if (m.popupMode === true) {
                    var pillTop = m.pillTopRadius !== undefined ? m.pillTopRadius : top;
                    out.push({
                        "x": bx,
                        "y": by - barClip,
                        "w": bw,
                        "h": bh + barClip,
                        "r": [pillTop, pillTop, Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius, Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius]
                    });
                    if (m.anyOpen === true)
                        out.push({
                            "x": bar.glassQ(m.x + m.popupX),
                            "y": bar.glassQ(m.y + m.compactHeight + Theme.dp(Prefs.barPopupGap)),
                            "w": bar.glassQ(m.popupWidth),
                            "h": bar.glassQ(m.popupHeight),
                            "r": [top, top, cor, cor]
                        });
                } else {
                    out.push({
                        "x": bx,
                        "y": by - barClip,
                        "w": bw,
                        "h": bh + barClip,
                        "r": [top, top, cor, cor]
                    });
                }
                return out;
            }

            // Notch flare size for one module edge (mirrors the BarFlare
            // delegate math so the glass wedges match the QML flares they
            // replace under external glass).
            function notchFlare(m, toTheLeft) {
                if (!m || m.visible === false || m.width <= 0.5)
                    return 0;
                var edge = toTheLeft ? m.x : m.x + m.width;
                var toEdge = toTheLeft ? edge : bar.width - edge;
                var toNeighbour = 100000;
                var mods = bar.modules;
                for (var i = 0; i < mods.length; i++) {
                    var o = mods[i];
                    if (!o || o === m || o.width <= 0.5 || !o.visible)
                        continue;
                    if (bar.sameNotchGroup(m, o))
                        continue;
                    var d = toTheLeft ? edge - (o.x + o.width) : o.x - edge;
                    if (d >= 0)
                        toNeighbour = Math.min(toNeighbour, d);
                }
                return Math.max(0, Math.min(Theme.dp(Prefs.barNotchFlare), Math.floor(toNeighbour / 2), Math.floor(toEdge)));
            }

            // Notch mode: union of a side group's live surface rects. Shared by
            // the compositor glass and the QML group background used when
            // liquid glass is off.
            function notchGroupBounds(mods) {
                var x0 = 1000000, x1 = -1000000, hMax = 0, any = false, anyOpen = false;
                var first = null, last = null;
                var cor = Prefs.barNotch ? Prefs.barNotchRadius : Prefs.barPillRadius;
                for (var i = 0; i < mods.length; i++) {
                    var m = mods[i];
                    if (!m || m.visible === false || m.shown === false || m.width <= 0.5)
                        continue;
                    var isBarPill = m.surfaceX !== undefined;
                    var bx = isBarPill ? m.x + m.surfaceX : m.x;
                    var bw = isBarPill ? m.surfaceWidth : m.width;
                    var bh = isBarPill ? m.surfaceHeight : m.height;
                    if (bx < x0)
                        x0 = bx;
                    if (bx + bw > x1)
                        x1 = bx + bw;
                    if (bh > hMax)
                        hMax = bh;
                    any = true;
                    if (!first)
                        first = m;
                    last = m;
                    if (m.anyOpen === true)
                        anyOpen = true;
                    var c = m.cornerRadius !== undefined ? m.cornerRadius : Prefs.barPillRadius;
                    if (c < cor)
                        cor = c;
                }
                if (!any)
                    return null;
                if (anyOpen)
                    cor = Math.max(cor, Theme.radiusLg);
                return {
                    "x": x0,
                    "w": x1 - x0,
                    "h": hMax,
                    "r": cor,
                    "first": first,
                    "last": last
                };
            }

            // Notch mode: one continuous background per side group, hugging
            // the screen edge.
            function glassGroupFor(mods, side) {
                var out = [];
                var b = bar.notchGroupBounds(mods);
                if (!b)
                    return out;
                var fl = b.first ? bar.notchFlare(b.first, true) : 0;
                var fr = b.last ? bar.notchFlare(b.last, false) : 0;
                out.push({
                    "x": bar.glassQ(b.x),
                    "y": -bar.notchTopInset,
                    "w": Math.max(1, bar.glassQ(b.w)),
                    "h": bar.glassQ(b.h + bar.notchTopInset),
                    "r": side === "left" ? [0, 0, b.r, 0] : (side === "right" ? [0, 0, 0, b.r] : [0, 0, b.r, b.r]),
                    "fl": [fl, fr]
                });
                if (Prefs.barPopupMode) {
                    for (var k = 0; k < mods.length; k++) {
                        var p = bar.glassPillFor(mods[k]);
                        if (p)
                            for (var j = 1; j < p.length; j++) out.push(p[j]);
                    }
                } else {
                    // A transform-mode panel overflows its compact group box;
                    // publish its landed rect once, after the QML body has
                    // handed off. During the morph the group pill is enough.
                    for (var kt = 0; kt < mods.length; kt++) {
                        var mt = mods[kt];
                        if (!mt || mt.transformActive !== true || mt.anyOpen !== true || mt.glassMorphActive === true)
                            continue;
                        var pt = bar.glassPillFor(mt);
                        if (pt)
                            for (var jt = 0; jt < pt.length; jt++) out.push(pt[jt]);
                    }
                }
                return out;
            }

            // Notch solo: when exactly one member of a multi-member group is
            // open, that member stretches across the full previous group span
            // so its content uses all available horizontal space; siblings
            // collapse via BarPill.soloCollapse (pure width slide).
            function notchSoloMod(mods) {
                if (!Prefs.barNotch || Prefs.barPopupMode)
                    return null;
                var present = [];
                for (var i = 0; i < mods.length; i++) {
                    var m = mods[i];
                    if (m && m.shown === true)
                        present.push(m);
                }
                if (present.length < 2)
                    return null;
                var open = null, n = 0;
                for (var k = 0; k < present.length; k++) {
                    if (present[k].expanded === true) {
                        open = present[k];
                        n++;
                    }
                }
                return n === 1 ? open : null;
            }

            function soloCollapseFor(m, mods) {
                var s = bar.notchSoloMod(mods);
                return s !== null && s !== m;
            }

            // Stable group span from compact widths (live while collapsed).
            // Frozen at expansion time so live compact jitter can't retarget
            // the width animation mid-flight.
            function spanFor(mods) {
                var span = 0, n = 0;
                for (var i = 0; i < mods.length; i++) {
                    var o = mods[i];
                    if (o && o.shown === true) {
                        span += (o.compactWidth || 0);
                        n++;
                    }
                }
                if (n > 1)
                    span += Theme.dp(Prefs.barSpacing) * (n - 1);
                return Math.round(span);
            }
            readonly property var leftSolo: bar.notchSoloMod(bar.leftMods)
            readonly property var rightSolo: bar.notchSoloMod(bar.rightMods)
            readonly property var centreSolo: bar.notchSoloMod(bar.centreMods)
            readonly property int leftCurrentSpan: bar.spanFor(bar.leftMods)
            readonly property int rightCurrentSpan: bar.spanFor(bar.rightMods)
            readonly property int centreCurrentSpan: bar.spanFor(bar.centreMods)
            property int leftFrozenSpan: 0
            property int rightFrozenSpan: 0
            property int centreFrozenSpan: 0
            onLeftCurrentSpanChanged: {
                if (!bar.leftSolo)
                    bar.leftFrozenSpan = bar.leftCurrentSpan;
            }
            onRightCurrentSpanChanged: {
                if (!bar.rightSolo)
                    bar.rightFrozenSpan = bar.rightCurrentSpan;
            }
            onCentreCurrentSpanChanged: {
                if (!bar.centreSolo)
                    bar.centreFrozenSpan = bar.centreCurrentSpan;
            }
            onLeftSoloChanged: {
                if (!bar.leftSolo)
                    bar.leftFrozenSpan = bar.leftCurrentSpan;
            }
            onRightSoloChanged: {
                if (!bar.rightSolo)
                    bar.rightFrozenSpan = bar.rightCurrentSpan;
            }
            onCentreSoloChanged: {
                if (!bar.centreSolo)
                    bar.centreFrozenSpan = bar.centreCurrentSpan;
            }

            function notchSoloPanel(m, mods, defWidth) {
                var s = bar.notchSoloMod(mods);
                if (s !== m)
                    return defWidth;
                var frozen = 0;
                if (mods === bar.leftMods || bar.leftMods.indexOf(m) >= 0)
                    frozen = bar.leftFrozenSpan;
                else if (mods === bar.rightMods || bar.rightMods.indexOf(m) >= 0)
                    frozen = bar.rightFrozenSpan;
                else if (mods === bar.centreMods || bar.centreMods.indexOf(m) >= 0)
                    frozen = bar.centreFrozenSpan;
                if (frozen <= 0)
                    frozen = bar.spanFor(mods);
                return Math.max(defWidth, frozen);
            }

            // The per-module default the solo override falls back to. Kept as
            // a switch so assigning panelWidth never reads itself.
            function basePanelWidth(mod) {
                const sw = bar.screen ? bar.screen.width : 1600;
                const d = Theme.dp;
                if (mod === clockMod)
                    return Math.min(d(720), sw - d(34));
                if (mod === mprisMod)
                    return Math.min(mod.miniPanel ? d(320) : d(400), sw - d(34));
                if (mod === sysTrayMod)
                    return Math.min(d(300), sw - d(34));
                if (mod === notifMod)
                    return Math.min(d(380), sw - d(34));
                if (mod === systemMod)
                    return Math.min(d(400), sw - d(34));
                if (mod === privacyMod)
                    return d(320);
                if (mod === powerMod)
                    return mod.gridPanel ? d(300) : d(260);
                if (mod === windowMod)
                    return d(400);
                return d(400);
            }

            function glassNotchSolo(m) {
                var out = [];
                var p = bar.glassPillFor(m);
                if (!p)
                    return out;
                var cm = p[0];
                cm.fl = [bar.notchFlare(m, true), bar.notchFlare(m, false)];
                out.push(cm);
                for (var j = 1; j < p.length; j++) out.push(p[j]);
                return out;
            }

            // True while the bar should publish glass at all. Hoisted out of
            // the per-group bindings so each group caches independently.
            readonly property bool glassLive: bar.visible && !(Prefs.barAutoHide && !bar.barRevealed)

            // Split by mode/group: opening the centre clock must not rebuild
            // the left/right notch groups, and a group that did not move must
            // not allocate a new array. glassPills itself only concatenates
            // the cached arrays.
            readonly property var glassFull: {
                if (!bar.glassLive || !Prefs.barFull)
                    return [];

                var fb = Theme.dp(Prefs.barFullCorner);
                return [{
                    "x": 0,
                    "y": 0,
                    "w": bar.glassQ(bar.width),
                    "h": bar.glassQ(Theme.dp(Prefs.barHeight)),
                    "r": [0, 0, fb, fb]
                }];
            }
            readonly property var glassNotchLeft: (bar.glassLive && Prefs.barNotch) ? bar.glassGroupFor(bar.leftMods, "left") : []
            readonly property var glassNotchRight: (bar.glassLive && Prefs.barNotch) ? bar.glassGroupFor(bar.rightMods, "right") : []
            readonly property var glassNotchCentre: {
                if (!bar.glassLive || !Prefs.barNotch)
                    return [];

                var out = [];
                for (var c = 0; c < bar.centreMods.length; c++)
                    out = out.concat(bar.glassNotchSolo(bar.centreMods[c]));
                return out;
            }
            readonly property var glassIslands: {
                if (!bar.glassLive || Prefs.barFull || Prefs.barNotch)
                    return [];

                var out = [];
                for (var i = 0; i < bar.modules.length; i++) {
                    var p = bar.glassPillFor(bar.modules[i]);
                    if (p)
                        out = out.concat(p);
                }
                return out;
            }
            readonly property var glassPills: {
                if (!bar.glassLive)
                    return [];
                if (Prefs.barFull)
                    return bar.glassFull;
                if (Prefs.barNotch)
                    return bar.glassNotchLeft.concat(bar.glassNotchRight, bar.glassNotchCentre).filter((p) => p);
                return bar.glassIslands;
            }

            function groupForModule(m) {
                for (var z = 0; z < Prefs.barZones.length; z++) {
                    var mods = bar.zoneMods(Prefs.barZones[z]);
                    if (mods.indexOf(m) >= 0)
                        return mods;
                }
                return [m];
            }
            function soloFor(m) {
                return bar.soloCollapseFor(m, bar.groupForModule(m));
            }
            function soloPanel(m) {
                return bar.notchSoloPanel(m, bar.groupForModule(m), bar.basePanelWidth(m));
            }

            // per module key, radius caps where a hanging panel meets the islands: {corners, tops, sides, fillets}
            readonly property var hangPlan: bar.planHangs()

            function surfaceSpan(mod) {
                const l = mod.x + (mod.surfaceX !== undefined ? mod.surfaceX : 0);
                return [l, l + (mod.surfaceWidth !== undefined ? mod.surfaceWidth : mod.width)];
            }

            function planHangs() {
                const plan = ({
                    "corners": ({}),
                    "tops": ({}),
                    "sides": ({}),
                    "fillets": []
                });
                const popups = Prefs.barPopupMode;
                if (popups && !Prefs.barPopupNotched)
                    return plan;

                const most = Theme.dp(Prefs.barNotchFlare);
                const bite = 0.5;
                const cap = (key, corner, v) => {
                    const c = plan.corners[key] || (plan.corners[key] = ({}));
                    c[corner] = Math.min(c[corner] === undefined ? 1e6 : c[corner], Math.max(0, v));
                };
                const fillet = (x, y, size, mirrored, flipped) => {
                    if (size >= 1)
                        plan.fillets.push({ "x": x, "y": y, "size": size, "mirrored": mirrored, "flipped": flipped });

                };
                // islands: runs of joined modules as they stand
                const islands = [];
                const shelves = [];
                for (const zone of Prefs.barZones) {
                    const keys = bar.zoneKeys(zone);
                    let run = null;
                    for (let i = 0; i < keys.length; i++) {
                        const mod = bar.pillFor[keys[i]];
                        if (!mod || bar.widthOf(keys[i]) <= 0.5) {
                            run = null;
                            continue;
                        }
                        if (run && Prefs.barJoinedNow(keys[i - 1], keys[i])) {
                            run.keys.push(keys[i]);
                            run.r = bar.surfaceSpan(mod)[1];
                        } else {
                            run = ({ "keys": [keys[i]], "l": bar.surfaceSpan(mod)[0], "r": bar.surfaceSpan(mod)[1], "top": mod.y, "bottom": mod.y + mod.compactHeight });
                            islands.push(run);
                        }
                    }
                }
                // what hangs: a notched pop-up, or a joined module opened in place
                for (const isle of islands) {
                    for (let j = 0; j < isle.keys.length; j++) {
                        const m = bar.pillFor[isle.keys[j]];
                        if (popups) {
                            const pop = m.notchedPopup === true && m.popupOpen ? m.popupItem : null;
                            if (pop && pop.height > 0.5)
                                shelves.push({ "key": isle.keys[j], "l": m.x + pop.x, "r": m.x + pop.x + pop.width, "y": m.y + pop.y, "depth": pop.height });

                        } else if (isle.keys.length > 1 && m !== workspacesMod && m.height - m.compactHeight > 0.5) {
                            const depth = m.height - m.compactHeight;
                            const side = ({});
                            if (j > 0) {
                                const run = m.x - isle.l;
                                const f = Math.floor(Math.min(most, run / 2, depth / 2));
                                fillet(m.x - f + bite, isle.bottom - bite, f, false, false);
                                cap(isle.keys[0], "bl", run - f);
                                side.bl = depth - f;
                            }
                            if (j < isle.keys.length - 1) {
                                const run = isle.r - (m.x + m.width);
                                const f = Math.floor(Math.min(most, run / 2, depth / 2));
                                fillet(m.x + m.width - bite, isle.bottom - bite, f, true, false);
                                cap(isle.keys[isle.keys.length - 1], "br", run - f);
                                side.br = depth - f;
                            }
                            plan.sides[isle.keys[j]] = side;
                        }
                    }
                }
                // a pop-up's top is the screen edge upside down: islands stand on it or it hangs from them
                for (const shelf of shelves) {
                    const over = islands.filter((isle) => {
                        return isle.l < shelf.r - 0.5 && isle.r > shelf.l + 0.5 && Math.abs(isle.bottom - shelf.y) < 1;
                    });
                    const top = ({});
                    plan.tops[shelf.key] = top;
                    if (over.length === 0)
                        continue;

                    for (let k = 0; k < over.length; k++) {
                        const isle = over[k];
                        const first = isle.keys[0];
                        const last = isle.keys[isle.keys.length - 1];
                        const tall = isle.bottom - isle.top;
                        const dl = isle.l - shelf.l;
                        if (k > 0) {
                            const f = Math.floor(Math.min(most, (isle.l - over[k - 1].r) / 2, tall));
                            fillet(isle.l - f + bite, shelf.y - f + bite, f, false, true);
                            cap(first, "bl", 0);
                        } else if (dl > 0.5) {
                            const f = Math.floor(Math.min(most, dl / 2, tall));
                            fillet(isle.l - f + bite, shelf.y - f + bite, f, false, true);
                            cap(first, "bl", 0);
                            top.tl = dl - f;
                        } else if (dl < -0.5) {
                            const f = Math.floor(Math.min(most, -dl / 2, shelf.depth / 2));
                            fillet(shelf.l - f + bite, shelf.y - bite, f, false, false);
                            cap(first, "bl", -dl - f);
                            top.tl = 0;
                        } else {
                            cap(first, "bl", 0);
                            top.tl = 0;
                        }
                        const dr = shelf.r - isle.r;
                        if (k < over.length - 1) {
                            const f = Math.floor(Math.min(most, (over[k + 1].l - isle.r) / 2, tall));
                            fillet(isle.r - bite, shelf.y - f + bite, f, true, true);
                            cap(last, "br", 0);
                        } else if (dr > 0.5) {
                            const f = Math.floor(Math.min(most, dr / 2, tall));
                            fillet(isle.r - bite, shelf.y - f + bite, f, true, true);
                            cap(last, "br", 0);
                            top.tr = dr - f;
                        } else if (dr < -0.5) {
                            const f = Math.floor(Math.min(most, -dr / 2, shelf.depth / 2));
                            fillet(shelf.r - bite, shelf.y - bite, f, true, false);
                            cap(last, "br", -dr - f);
                            top.tr = 0;
                        } else {
                            cap(last, "br", 0);
                            top.tr = 0;
                        }
                    }
                }
                return plan;
            }

            property real wsCollapse: (workspacesMod.expanded && !Prefs.barPopupMode) ? 0 : 1

            // the modules are addressed by their id in Prefs.barModules; the
            // groups in Prefs.barLayout decide which slot each one lands in
            readonly property var pillFor: ({
                "workspaces": workspacesMod,
                "media": mprisMod,
                "tray": sysTrayMod,
                "clock": clockMod,
                "notifications": notifMod,
                "system": systemMod,
                "privacy": privacyMod,
                "power": powerMod,
                "window": windowMod,
                "start": startMod
            })
            // what BarPill looks itself up in, for a right click to its card
            readonly property var moduleById: bar.pillFor
            readonly property var modules: [workspacesMod, mprisMod, sysTrayMod, clockMod, notifMod, systemMod, privacyMod, powerMod, windowMod, startMod]

            // which modules switched on have left the bar for now, for the Bar
            // page's arrangement
            Binding {
                target: Prefs
                property: "barModulesAway"
                when: bar.primary
                value: Prefs.barModules.filter((m) => {
                    const mod = bar.pillFor[m.id];
                    return Prefs[m.key] === true && mod && !mod.shown;
                }).map((m) => {
                    return m.id;
                })
            }

            // a module on its way out of the bar keeps the slot it had until its
            // pill has finished emptying, so its neighbours close the gap at the
            // rate it shrinks rather than dropping into it
            function zoneKeys(zone) {
                const live = Prefs.barKeysOf(zone);
                const r = Prefs.barRetiring;
                if (!r || r.zone !== zone || Prefs.barHas(r.key))
                    return live;

                const out = live.slice();
                out.splice(Math.min(r.at, out.length), 0, r.key);
                return out;
            }

            readonly property var retiring: Prefs.barRetiring

            onRetiringChanged: {
                if (bar.retiring)
                    retireTimer.restart();

            }

            Timer {
                id: retireTimer

                interval: Theme.barMs(560)
                onTriggered: Prefs.barClearRetiring()
            }

            // key -> which zone it sits in and how far along
            readonly property var placeMap: {
                const out = ({});
                for (var z = 0; z < Prefs.barZones.length; z++) {
                    const zone = Prefs.barZones[z];
                    const keys = bar.zoneKeys(zone);
                    for (var i = 0; i < keys.length; i++) out[keys[i]] = ({ "zone": zone, "at": i })
                }
                return out;
            }

            // workspaces empties its slot as it flies to the screen centre, so the
            // rest of its zone closes up behind it
            function widthOf(key) {
                const it = bar.pillFor[key];
                if (!it)
                    return 0;

                return it === workspacesMod ? it.width * bar.wsCollapse : it.width;
            }

            function widthsOf(zone) {
                return bar.zoneKeys(zone).map(bar.widthOf);
            }

            function placesOf(zone) {
                return zone === "left" ? bar.leftPlaces : (zone === "centre" ? bar.centrePlaces : bar.rightPlaces);
            }

            function alignFor(zone) {
                return zone === "centre" ? "center" : (zone === "right" ? "right" : "left");
            }

            function placeFor(key) {
                const at = bar.placeMap[key];
                if (!at)
                    return 0;

                const places = bar.placesOf(at.zone);
                return at.at < places.length ? places[at.at] : 0;
            }

            function alignOf(key) {
                const at = bar.placeMap[key];
                return bar.alignFor(at ? at.zone : "left");
            }

            readonly property var leftWidths: bar.widthsOf("left")
            readonly property var centreWidths: bar.widthsOf("centre")
            readonly property var rightWidths: bar.widthsOf("right")
            readonly property real leftGroupWidth: bar.placeGroup(bar.leftWidths, 0, bar.zoneKeys("left"))[bar.leftWidths.length]
            readonly property real centreGroupWidth: bar.placeGroup(bar.centreWidths, 0, bar.zoneKeys("centre"))[bar.centreWidths.length]
            readonly property real rightGroupWidth: bar.placeGroup(bar.rightWidths, 0, bar.zoneKeys("right"))[bar.rightWidths.length]
            readonly property int zoneGap: Theme.dp(Prefs.barZoneGap)

            // pills ease to their new slots only while the arrangement is changing.
            // a Behavior left on all the time would sit on top of the width
            // animations a panel opening or a tray icon arriving already drive, and
            // one that restarts every frame never arrives
            readonly property int reorderTick: Prefs.barReorderTick
            property bool shuffling: false

            onReorderTickChanged: {
                bar.shuffling = true;
                shuffleTimer.restart();
            }

            Timer {
                id: shuffleTimer

                interval: Theme.barMs(520)
                onTriggered: bar.shuffling = false
            }

            readonly property real leftOriginX: Prefs.barFlush ? -2 : bar.sideMargin
            readonly property real rightOriginX: bar.width - bar.rightGroupWidth - (Prefs.barFlush ? -2 : bar.sideMargin)
            readonly property real centreOriginX: Math.min(Math.max((bar.width - bar.centreGroupWidth) / 2, bar.leftOriginX + bar.leftGroupWidth + bar.zoneGap), bar.rightOriginX - bar.centreGroupWidth - bar.zoneGap)
            readonly property var leftPlaces: bar.placeGroup(bar.leftWidths, bar.leftOriginX, bar.zoneKeys("left"))
            readonly property var centrePlaces: bar.placeGroup(bar.centreWidths, bar.centreOriginX, bar.zoneKeys("centre"))
            readonly property var rightPlaces: bar.placeGroup(bar.rightWidths, bar.rightOriginX, bar.zoneKeys("right"))

            Behavior on wsCollapse {
                NumberAnimation {
                    duration: Theme.barMs(380)
                    easing.type: Easing.OutCubic
                }

            }
            readonly property real sideMargin: Theme.dp(Prefs.barSideMargin)
            // Notch bar: lift the glass shape 2px above the screen edge and
            // give the content a 2px top margin. The top rim is clipped away;
            // the content keeps its distance from the visible glass edge.
            readonly property real notchTopInset: (Prefs.barNotch && Prefs.liquidGlassEnabled) ? Theme.dp(2) : 0

            // busy: a panel is open somewhere on the bar, so it stays out
            // regardless of the pointer. held: the pointer is on the reveal
            // strip or already on a module - either keeps it from hiding
            readonly property bool barBusy: bar.modules.some((m) => {
                return m.expanded === true || m.anyOpen === true;
            })
            property bool slidingAway: false
            readonly property bool heldByPointer: revealArea.containsMouse || (!bar.slidingAway && bar.modules.some((m) => {
                return m.visible && (m.surfaceHovered === true || m.compactHovered === true);
            }))
            readonly property bool barRevealed: !Prefs.barAutoHide || bar.barBusy || bar.heldByPointer
            // how far the compact content sits above its resting y=0 while
            // hidden - past the window's own top edge, so it clips away for free
            property real hiddenOffset: bar.barRevealed ? 0 : -(Theme.dp(Prefs.barHeight) + Prefs.effectiveBarTopMargin + Theme.dp(4))

            Behavior on hiddenOffset {
                NumberAnimation {
                    duration: Theme.durLong
                    easing.type: Easing.Bezier
                    easing.bezierCurve: Theme.easeEmphasizedDecel
                }

            }

            onBarRevealedChanged: {
                if (bar.barRevealed) {
                    bar.slidingAway = false;
                    slideAwayTimer.stop();
                } else {
                    bar.slidingAway = true;
                    slideAwayTimer.restart();
                }
            }

            Timer {
                id: slideAwayTimer

                interval: Theme.durLong
                onTriggered: bar.slidingAway = false
            }

            Component.onCompleted: {
                laidOutTimer.start();
                bar.leftFrozenSpan = bar.spanFor(bar.leftMods);
                bar.rightFrozenSpan = bar.spanFor(bar.rightMods);
                bar.centreFrozenSpan = bar.spanFor(bar.centreMods);
            }

            Timer {
                id: laidOutTimer

                interval: 120
                onTriggered: bar.laidOut = true
            }

            color: "transparent"
            implicitHeight: bar.screen ? bar.screen.height - Prefs.effectiveBarTopMargin : Theme.dp(800)
            exclusiveZone: (!bar.fullScreenOpen && Prefs.barEnabled && bar.anyModuleShown && !Prefs.barAutoHide) ? Theme.dp(Prefs.barHeight) + Prefs.shellGap : 0

            anchors {
                top: true
                bottom: false
                left: true
                right: true
            }

            margins {
                top: Prefs.effectiveBarTopMargin
            }

            // full bar: one strip across the whole top edge, under every module
            Rectangle {
                id: fullStrip

                visible: Prefs.barFull && bar.anyModuleShown && !Prefs.liquidGlassEnabled
                x: 0
                y: bar.hiddenOffset
                z: -2
                width: bar.width
                height: Theme.dp(Prefs.barHeight)
                color: Theme.bg

                Behavior on color {
                    enabled: bar.laidOut

                    ColorAnimation {
                        duration: Theme.barMs(260)
                        easing.type: Easing.OutCubic
                    }

                }

            }

            // full bar under liquid glass: the compositor plugin fills the
            // strip and draws the rim; no QML hairline on top of it.

            // rounded corners hanging off the strip where it meets the screen sides
            BarFlare {
                visible: fullStrip.visible && size > 0
                mirrored: true
                size: Theme.dp(Prefs.barFullCorner)
                x: 0
                y: Theme.dp(Prefs.barHeight) + bar.hiddenOffset
                z: -2
            }

            BarFlare {
                visible: fullStrip.visible && size > 0
                size: Theme.dp(Prefs.barFullCorner)
                x: bar.width - width
                y: Theme.dp(Prefs.barHeight) + bar.hiddenOffset
                z: -2
            }

            // full bar: an open panel hangs off the strip, so round the two concave
            // corners where its sides meet the strip's lower edge. They grow with
            // the panel's height, so a folding panel takes them with it
            Repeater {
                model: (Prefs.barFull && !Prefs.barPopupMode && !Prefs.liquidGlassEnabled) ? bar.modules.filter((m) => {
                    return m !== workspacesMod;
                }) : []

                Item {
                    id: panelFlares

                    required property var modelData

                    // surfaceOpen, not the height alone: a pill that is only
                    // resizing its compact face is see-through on the full bar
                    readonly property real reach: (panelFlares.modelData.visible && panelFlares.modelData.surfaceOpen === true) ? panelFlares.modelData.height - Theme.dp(Prefs.barHeight) : 0

                    // never past the screen edge, and never into the screen corner
                    // that already rounds that side
                    function sizeFor(toTheLeft) {
                        var m = panelFlares.modelData;
                        var corner = Theme.dp(Prefs.barFullCorner);
                        var toEdge = toTheLeft ? m.x : bar.width - m.x - m.width;
                        var room = toEdge - (toEdge < corner * 2 ? corner : 0);
                        return Math.max(0, Math.floor(Math.min(corner, panelFlares.reach, room)));
                    }

                    anchors.fill: parent
                    z: -1

                    BarFlare {
                        size: panelFlares.sizeFor(true)
                        x: panelFlares.modelData.x - width + 0.5
                        y: Theme.dp(Prefs.barHeight)
                    }

                    BarFlare {
                        mirrored: true
                        size: panelFlares.sizeFor(false)
                        x: panelFlares.modelData.x + panelFlares.modelData.width - 0.5
                        y: Theme.dp(Prefs.barHeight)
                    }

                }

            }

            // Notch mode, liquid glass off: left/right read as one shape each,
            // the same silhouette the compositor plugin draws when glass is on.
            Repeater {
                // The side travels with the model: comparing the delegate's
                // modelData back to bar.leftMods can miss (the zone arrays are
                // rebuilt), which mirrored the inward corner onto the screen
                // edge and left the hard corner facing the centre.
                model: bar.notchGroupBg ? [{
                    "mods": bar.leftMods,
                    "side": "left"
                }, {
                    "mods": bar.rightMods,
                    "side": "right"
                }] : []

                NotchGroupBg {
                    id: notchGroup

                    required property var modelData

                    readonly property var groupBounds: bar.notchGroupBounds(modelData.mods)

                    bounds: notchGroup.groupBounds
                    shown: bar.anyModuleShown
                    hiddenOffset: bar.hiddenOffset
                    side: modelData.side
                    // under the glass plugin this item traces the same shape
                    // over the compositor-drawn body
                    borderOnly: Prefs.liquidGlassEnabled
                    // only the inner edge carries a shoulder flare; the side
                    // border stops where that flare's arc takes over
                    borderLeftGap: (modelData.side === "right" && notchGroup.groupBounds && notchGroup.groupBounds.first) ? bar.notchFlare(notchGroup.groupBounds.first, true) : 0
                    borderRightGap: (modelData.side === "left" && notchGroup.groupBounds && notchGroup.groupBounds.last) ? bar.notchFlare(notchGroup.groupBounds.last, false) : 0
                }

            }

            Mpris {
                id: mprisMod

                popupAlign: bar.alignOf("media")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(mprisMod)
                soloCollapse: bar.soloFor(mprisMod)
                panelWidth: bar.soloPanel(mprisMod)
                x: bar.placeFor("media")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            SysTray {
                id: sysTrayMod

                popupAlign: bar.alignOf("tray")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(sysTrayMod)
                soloCollapse: bar.soloFor(sysTrayMod)
                panelWidth: bar.soloPanel(sysTrayMod)
                x: bar.placeFor("tray")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            Clock {
                id: clockMod

                popupAlign: bar.alignOf("clock")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(clockMod)
                soloCollapse: bar.soloFor(clockMod)
                panelWidth: bar.soloPanel(clockMod)
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset
                x: bar.placeFor("clock")

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            Notifications {
                id: notifMod

                showsPopups: bar.primary
                popupAlign: bar.alignOf("notifications")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(notifMod)
                soloCollapse: bar.soloFor(notifMod)
                panelWidth: bar.soloPanel(notifMod)
                Component.onCompleted: if (bar.primary) Notifs.ui = notifMod
                x: bar.placeFor("notifications")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            Privacy {
                id: privacyMod

                popupAlign: bar.alignOf("privacy")
                recorder: snapMod
                toast: bar.primary ? toastMod : null

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(privacyMod)
                soloCollapse: bar.soloFor(privacyMod)
                panelWidth: bar.soloPanel(privacyMod)
                x: bar.placeFor("privacy")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            SessionMenu {
                id: powerMod

                popupAlign: bar.alignOf("power")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(powerMod)
                soloCollapse: bar.soloFor(powerMod)
                panelWidth: bar.soloPanel(powerMod)
                x: bar.placeFor("power")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            StartButton {
                id: startMod

                popupAlign: bar.alignOf("start")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(startMod)
                soloCollapse: bar.soloFor(startMod)
                dockMod: dock
                x: bar.placeFor("start")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            ActiveWindow {
                id: windowMod

                popupAlign: bar.alignOf("window")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(windowMod)
                soloCollapse: bar.soloFor(windowMod)
                panelWidth: bar.soloPanel(windowMod)
                x: bar.placeFor("window")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            System {
                id: systemMod

                popupAlign: bar.alignOf("system")

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(systemMod)
                soloCollapse: bar.soloFor(systemMod)
                panelWidth: bar.soloPanel(systemMod)
                mprisMod: mprisMod
                x: bar.placeFor("system")
                anchors.top: parent.top
                anchors.topMargin: bar.hiddenOffset

                Behavior on x {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            // Pill geometry for the liquid-glass-hypr plugin (see
            // ~/src/liquid-glass-hypr). One writer for the whole bar; the
            // plugin routes by surface size, so no per-module files.
            GlassLayout {
                name: "bar"
                // disambiguate same-size surfaces (pibble launcher is 900px
                // vs this bar's 896) by the publishing namespace
                surfaceNamespace: "quickshell"
                targetScreen: bar.screen
                surfaceW: bar.width
                surfaceH: bar.height
                // A bar transition is not direct manipulation: 8 ms (120 Hz)
                // is one frame of lag at 165 Hz and cuts bridge writes,
                // compositor parses and glass passes by ~27 %. Dragged or
                // resized surfaces keep the 4 ms default.
                coalesceMs: 8
                // Always publish: with glass off the compositor draws the
                // rim-only overlay from the same geometry.
                pills: bar.glassPills
            }

            Repeater {
                model: Prefs.barNotch ? bar.modules : []

                Item {
                    id: flares

                    required property var modelData

                    readonly property bool present: flares.modelData && flares.modelData.width > 0.5 && flares.modelData.visible
                    readonly property bool modHovered: flares.modelData ? (flares.modelData.compactHovered === true && flares.modelData !== workspacesMod) : false
                    // under external glass the plugin draws the wedge; the QML
                    // flare keeps only its arc hairline (transparent fill)
                    readonly property bool glassed: flares.modelData ? flares.modelData.externalGlass === true : false

                    function flareFor(toTheLeft) {
                        if (!flares.present)
                            return 0;

                        // one group background: only its inner edge gets a
                        // shoulder, not every member inside it
                        var groupFlare = bar.notchGroupEdgeFlare(flares.modelData, toTheLeft);
                        if (groupFlare >= 0)
                            return groupFlare;

                        var mods = bar.modules;
                        var edge = toTheLeft ? flares.modelData.x : flares.modelData.x + flares.modelData.width;
                        var toEdge = toTheLeft ? edge : bar.width - edge;
                        var toNeighbour = 100000;
                        for (var i = 0; i < mods.length; i++) {
                            var o = mods[i];
                            if (!o || o === flares.modelData || o.width <= 0.5 || !o.visible)
                                continue;
                            // Notch groups share one background: no flares
                            // between members of the same side group.
                            if (bar.sameNotchGroup(flares.modelData, o))
                                continue;

                            var d = toTheLeft ? edge - (o.x + o.width) : o.x - edge;
                            if (d >= 0)
                                toNeighbour = Math.min(toNeighbour, d);

                        }
                        return Math.max(0, Math.min(Theme.dp(Prefs.barNotchFlare), Math.floor(toNeighbour / 2), Math.floor(toEdge)));
                    }

                    anchors.fill: parent
                    z: -1
                    // Flat wedges are the non-external fill; under external
                    // glass only the border is left to draw over the plugin's
                    // own flare silhouette.
                    visible: Prefs.barNotch && flares.present

                    readonly property real bite: 0.5

                    BarFlare {
                        hovered: flares.modHovered
                        fillColor: flares.glassed ? "transparent" : Theme.bg
                        borderColor: WindowBorder.colour
                        // Under external glass the plugin rim is the edge;
                        // don't trace the QML hairline over the wedge.
                        borderWidth: flares.glassed ? 0 : WindowBorder.size
                        // shoulder, not a rounded corner: a superellipse turned
                        // inside out hugs the tab side and reads as a straight
                        // seam. The circular sweep stays curved over its whole
                        // height (see BarFlare.smoothing).
                        smoothing: 0
                        size: flares.flareFor(true)
                        x: flares.modelData ? flares.modelData.x - width + flares.bite : 0
                        y: bar.hiddenOffset
                    }

                    BarFlare {
                        hovered: flares.modHovered
                        mirrored: true
                        fillColor: flares.glassed ? "transparent" : Theme.bg
                        borderColor: WindowBorder.colour
                        // Under external glass the plugin rim is the edge;
                        // don't trace the QML hairline over the wedge.
                        borderWidth: flares.glassed ? 0 : WindowBorder.size
                        smoothing: 0
                        size: flares.flareFor(false)
                        x: flares.modelData ? flares.modelData.x + flares.modelData.width - flares.bite : 0
                        y: bar.hiddenOffset
                    }

                }

            }

            // fillets where a hanging panel meets the islands above it
            Repeater {
                model: 16

                BarFlare {
                    required property int index
                    readonly property var spec: bar.hangPlan.fillets.length > index ? bar.hangPlan.fillets[index] : null

                    visible: !Prefs.liquidGlassEnabled
                    z: 0
                    borderColor: WindowBorder.colour
                    borderWidth: WindowBorder.size
                    size: spec ? spec.size : 0
                    mirrored: spec ? spec.mirrored : false
                    flipped: spec ? spec.flipped : false
                    x: spec ? spec.x : 0
                    y: spec ? spec.y : 0
                }

            }

            Workspaces {
                id: workspacesMod

                hostWindow: bar
                externalGlass: Prefs.liquidGlassEnabled
                groupBackground: bar.groupBackgroundFor(workspacesMod)
                soloCollapse: bar.soloFor(workspacesMod)
                dockMod: dock
                restX: bar.placeFor("workspaces")
                restY: bar.hiddenOffset

                Behavior on restX {
                    enabled: bar.laidOut && bar.shuffling

                    NumberAnimation {
                        duration: Theme.barDurEnter
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.easeEmphasizedDecel
                    }

                }

            }

            mask: Region {

                ModuleRegion {
                    mod: workspacesMod
                }

                ModuleRegion {
                    mod: mprisMod
                }

                ModuleRegion {
                    mod: sysTrayMod
                }

                ModuleRegion {
                    mod: clockMod
                }

                ModuleRegion {
                    mod: notifMod
                }

                ModuleRegion {
                    mod: systemMod
                }

                ModuleRegion {
                    mod: privacyMod
                }

                ModuleRegion {
                    mod: powerMod
                }

                ModuleRegion {
                    mod: windowMod
                }

                ModuleRegion {
                    mod: startMod
                }

                Region {
                    item: Prefs.barAutoHide ? revealArea : null
                }

            }

            // touching this strip reveals the bar
            MouseArea {
                id: revealArea

                x: 0
                y: 0
                width: bar.width
                height: Theme.dp(4)
                hoverEnabled: true
                acceptedButtons: Qt.NoButton
                enabled: Prefs.barAutoHide
                visible: Prefs.barAutoHide
            }

            // the overview and the dock menu shut each other
            Connections {
                function onExpandedChanged() {
                    if (workspacesMod.expanded)
                        dock.menuOpen = false;

                }

                target: workspacesMod
            }

            Connections {
                function onMenuOpenChanged() {
                    if (dock.menuOpen)
                        workspacesMod.expanded = false;

                }

                target: dock
            }

            BackgroundEffect.blurRegion: (Theme.blurAmount > 0 && bar.laidOut) ? barBlurRegion : null

            Region {
                id: barBlurRegion

                Region {
                    x: 0
                    y: fullStrip.visible ? bar.hiddenOffset : 0
                    width: fullStrip.visible ? Math.round(bar.width) : 0
                    height: fullStrip.visible ? Theme.dp(Prefs.barHeight) : 0
                }

                ModuleRegion {
                    blur: true
                    mod: workspacesMod
                }

                ModuleRegion {
                    blur: true
                    mod: mprisMod
                }

                ModuleRegion {
                    blur: true
                    mod: sysTrayMod
                }

                ModuleRegion {
                    blur: true
                    mod: clockMod
                }

                ModuleRegion {
                    blur: true
                    mod: notifMod
                }

                ModuleRegion {
                    blur: true
                    mod: systemMod
                }

                ModuleRegion {
                    blur: true
                    mod: privacyMod
                }

                ModuleRegion {
                    blur: true
                    mod: powerMod
                }

                ModuleRegion {
                    blur: true
                    mod: windowMod
                }

                ModuleRegion {
                    blur: true
                    mod: startMod
                }

            }

        }

    }

    LucidLauncher {
        id: launcher

        dock: dock
        toast: toastMod
    }

    // Full-screen click-away while the launcher is open. The launcher itself
    // only owns the panel-shaped surface, so a click beside it used to reach
    // the window underneath. This layer sits below the launcher (Top vs
    // Overlay) and only catches what the panel does not.
    PanelWindow {
        id: launcherAway

        visible: launcher.panelVisible
        screen: launcher.screen
        color: "transparent"
        exclusiveZone: -1
        WlrLayershell.layer: WlrLayer.Top
        WlrLayershell.namespace: "lucid-launcher-away"
        mask: Region { item: launcherAwayCatcher }
        anchors {
            top: true
            left: true
            right: true
            bottom: true
        }

        Item {
            id: launcherAwayCatcher

            anchors.fill: parent

            TapHandler {
                onTapped: launcher.closeLauncher()
            }

        }

    }

    Dock {
        id: dock
    }

    Screenshot {
        id: screenshotMod

        shotPreview: shotPreviewMod
        onCaptured: snapMod.open = false
        onSaved: (file, kind) => {
            return shotPreviewMod.show(file, kind, screenshotMod.screen);
        }
        onTextResult: (status) => {
            snapMod.finishTextRead();
            if (status === "copied")
                toastMod.popup("copy", Tr.t("Text copied"), false);
            else if (status === "notool")
                toastMod.popup("alert", Tr.t("Install tesseract to copy text"), true);
            else
                toastMod.popup("alert", Tr.t("No text found"), true);
        }
        onColorResult: (value, hex, status) => {
            if (status === "notool") {
                toastMod.popup("alert", Tr.t("Install hyprpicker to pick colours"), true);
            } else if (status === "ok") {
                snapMod.open = false;
                if (hex === "")
                    toastMod.popup("copy", value, false);
                else
                    toastMod.popupSwatch(hex, value);
            }
        }
    }

    SnapOverlay {
        id: snapMod

        shotPreview: shotPreviewMod
        onFullscreenRequested: screenshotMod.captureFull(false, snapMod.freezePath)
        onRegionRequested: (x, y, w, h) => {
            return screenshotMod.captureRegion(x, y, w, h, false, snapMod.freezePath, snapMod.freezeScale);
        }
        onTextRequested: (x, y, w, h) => {
            return screenshotMod.copyText(x, y, w, h, snapMod.freezePath, snapMod.freezeScale);
        }
        onColorPickRequested: (format) => screenshotMod.pickColor(format)
        onRecordingSaved: (file) => {
            return screenshotMod.announce(file, "video");
        }
        onFreezeFailed: (why) => toastMod.popup("alert", Tr.t("Couldn't capture the screen"), true)
    }

    ShotPreview {
        id: shotPreviewMod
    }


    // depth-parallax wallpaper sits on the Background layer, below the
    // Bottom-layer widget board and its glass
    SpatialWindows {
    }

    SpatialWidgetWindows {
    }

    WidgetLayer {
        id: widgetLayer
    }

    WidgetIpc {
    }

    MonitorIpc {
    }

    // The desktop's spatial wallpaper builds meshes for several seconds on the
    // GUI thread. Keep it off the first launcher open; the real wallpaper
    // stays visible until this loads.
    LazyLoader {
        active: root.desktopReady

        Desktop {
        }
    }

    // the desktop icons' overlays: the rename field, the undo snackbar and the
    // confirm dialog, built only while the icons are on
    LazyLoader {
        active: DesktopIcons.live

        Scope {
            IconRename {
            }

            DeskSnackbar {
            }

            DeskDialog {
            }

        }

    }

    Osd {
        id: osdMod
    }

    // long-press alternate spellings. one transparent, always-mapped overlay
    // per output so taking keyboard focus is immediate; see Accent.qml.
    Variants {
        model: Quickshell.screens

        AccentPicker {
        }

    }

    // Fake rounded screen corners on every monitor (black inverted corners,
    // Overlay layer so they mask windows like a physical rounded bezel). Above
    // the wash, which is clipped to the windows and would otherwise leave the
    // wallpaper's own corners square.
    ScreenCorners {
        id: cornersMod
    }

    // The wallpaper drawing reveal lives in its own Quickshell process
    // (reveal-shell.qml, lucid-reveal.service) so this shell's palette and
    // widget work cannot stall its animation.

    // Launches that start outside the shell write a request and raise this
    // shortcut; scripts can also use `qs ipc call launch run ...`. Both end at
    // the same LaunchGhost the launcher uses.
    GlobalShortcut {
        name: "launch"
        description: Tr.t("Lucid: launch an application with a placeholder")
        onPressed: Launch.pollRequests()
    }

    // Hyprland's key-repeat watcher raises this when a letter has been held
    // long enough. The request itself is read from the runtime directory.
    GlobalShortcut {
        name: "accent"
        description: Tr.t("Lucid: alternate spellings for a long-pressed letter")
        onPressed: Accent.pollRequest()
    }

    IpcHandler {
        target: "launchghost"

        function trace(on: bool): string {
            Launch.setTrace(on);
            return "trace " + on;
        }

        function status(): string {
            return Launch.status();
        }

    }

    IpcHandler {
        target: "launch"

        // qs ipc call launch open 'foot'
        function open(command: string): string {
            if (command === "")
                return "usage: open <command>";
            return Launch.launch(command, {}) ? "ok" : "rejected";
        }

        // qs ipc call launch openurl 'https://example.com'
        function openurl(url: string): string {
            if (url === "")
                return "usage: openurl <url>";
            return Launch.openUrl(url) ? "ok" : "rejected";
        }

        // qs ipc call launch run <command> <title> <icon> <wmClass> <base> <workspace>
        function run(command: string, title: string, icon: string, wmClass: string, base: string, workspace: string): string {
            if (command === "")
                return "usage: run <command> [title] [icon] [wmClass] [base] [workspace]";
            return Launch.launch(command, {
                "title": title,
                "icon": icon,
                "wmClass": wmClass,
                "base": base,
                "workspace": workspace
            }) ? "ok" : "rejected";
        }

    }


    PinnedWindows {
    }

    UrgentWindows {
    }

    Toast {
        id: toastMod
    }

    ToastEvents {
        toast: toastMod
    }

    Lock {
        id: lockMod
    }

    Moji {
        id: mojiMod
    }

    Keyboard {
        id: keyboardMod
    }

    KeybindSheet {
        id: keybindSheetMod
    }

    WhatsNew {
        id: whatsNewMod
    }

    // the update pop-up: warning, password, progress, restart
    UpdateSheet {
        id: updateSheetMod
    }

    SettingsHost {
        id: settingsMod
    }

    // the numbers the Displays page puts on every screen
    DisplayIdentify {
    }

    // "keep these display settings?" on every screen while a change is on trial
    DisplayTrial {
    }

    // the map on the Displays page marks the displays these sit on
    Binding {
        target: Monitors
        property: "barWindows"
        value: bars.instances
    }

    Auth {
        id: polkitMod
    }

    Session {
        id: sessionMod
    }

    Switcher {
        id: switcherMod

        dockMod: dock
    }

    Connections {
        function onSettingsRequested() {
            settingsMod.show("notifications");
        }

        target: Notifs
    }

    PanelWindow {
        id: clickCatcher

        visible: dock.menuOpen && Monitors.surfacesUp
        color: "transparent"
        exclusiveZone: 0
        WlrLayershell.layer: WlrLayer.Top

        anchors {
            top: true
            bottom: true
            left: true
            right: true
        }

        MouseArea {
            anchors.fill: parent
            onClicked: dock.menuOpen = false
        }

    }

    // every surface there is one of, on the display Settings > Displays picks —
    // the dock can be sent to one of its own (the bar places itself), the rest
    // follow the shell. gated, because unset must leave the choice to hyprland,
    // which null would not. emoji and screenshot act on the window you are in,
    // so they follow the focus, and so does the launcher while the dock is off
    // (Dock.launcherPlacement)
    Instantiator {
        model: [dock, clickCatcher]

        Binding {
            required property var modelData

            target: modelData
            property: "screen"
            value: dock.launcherPlacement || Monitors.dockPlacement
            when: (dock.launcherPlacement || Monitors.dockPlacement) !== null
        }

    }

    Instantiator {
        model: [toastMod, keyboardMod, polkitMod, keybindSheetMod, whatsNewMod]

        Binding {
            required property var modelData

            target: modelData
            property: "screen"
            value: Monitors.shellPlacement
            when: Monitors.shellPlacement !== null
        }

    }

    // the osd follows the shell too, unless no display is picked for it: then
    // it shows on the one being worked on, as the launcher does (Osd.placement)
    Binding {
        target: osdMod
        property: "screen"
        value: osdMod.placement || Monitors.shellPlacement
        when: (osdMod.placement || Monitors.shellPlacement) !== null
    }

    Connections {
        function onKeyboardRequested() {
            keyboardMod.show();
        }

        target: Prefs
    }

    Connections {
        function onDesktopActionRequested(action) {
            if (action === "wallpaper")
                dock.openLauncherMode("wallpaper");
            else if (action === "theme")
                dock.openLauncherMode("theme");
            else if (action === "screenshot")
                snapMod.beginOpen();

        }

        target: Prefs
    }


    // >>> lucid-gate (managed by ~/src/lucid-gate/install.sh)
    // The foreground half: a layer-shell gate over the window that asked, and a
    // corner pill while a task is running.  State lives in GateCore.
    GateOverlay {
        id: gateOverlay
    }
    // <<< lucid-gate

}
