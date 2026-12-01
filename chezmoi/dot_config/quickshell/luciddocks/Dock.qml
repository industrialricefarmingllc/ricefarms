import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs
import qs.lucidprefs as LP
import "../lucidbar" as LucidBar
import "../squircle"
import "../lucidui"

PanelWindow {
    id: dockWindow

    PaletteFade {
        active: dockWindow.visible
    }

    // The dock's own display until Settings > Displays picks one: this
    // machine's primary DP-1, never a secondary. shell.qml binds screen to
    // Dock.launcherPlacement / Monitors.dockPlacement and takes over the
    // moment either names a live display, so a chosen one still wins.
    readonly property var primaryScreen: {
        for (let i = 0; i < Quickshell.screens.length; i++) {
            const s = Quickshell.screens[i];
            const m = Hyprland.monitorFor(s);
            if (m && m.name === "DP-1")
                return s;
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    screen: dockWindow.primaryScreen

    property bool morphing: false
    property bool closingFromHidden: false
    readonly property bool dockBusy: dockWindow.menuOpen || dockWindow.dragging || (dockWindow.morphing && !dockWindow.launcherFromHidden && !dockWindow.closingFromHidden)
    property bool slidingAway: false
    readonly property bool heldByPointer: revealArea.containsMouse || (shellHover.hovered && !dockWindow.slidingAway)
    // on screen in its own right; a disabled dock never is
    readonly property bool dockShown: Prefs.dockEnabled && (!dockWindow.hides || dockWindow.heldByPointer)
    // dynamic hiding only tucks the dock away while the workspace has windows
    readonly property bool hides: Prefs.dockAutoHide && (!Prefs.dockDynamicHide || dockWindow.dynamicHidden)
    readonly property bool dockRevealed: dockWindow.dockShown || dockWindow.dockBusy
    property bool launcherFromHidden: false
    readonly property bool renderAsNotch: Prefs.dockNotch || dockWindow.launcherFromHidden
    // split: the launcher, the pins and the running apps on islands of their own, which
    // close up into one slab as the launcher grows out of them and part again after
    readonly property int splitPad: Theme.dp(10)
    readonly property int splitGap: Theme.dp(Prefs.dockSplitGap)
    // 1 while the islands stand apart, 0 once they are one slab
    property real seam: 0
    readonly property bool splitWanted: Prefs.dockSplit && !dockWindow.menuOpen && !dockWindow.launcherFromHidden
    readonly property bool splitDrawn: Prefs.dockSplit && dockWindow.seam > 0.001

    onSplitWantedChanged: {
        seamApart.stop();
        seamTogether.stop();
        if (!Prefs.dockSplit) {
            dockWindow.seam = 0;
            return ;
        }
        if (dockWindow.splitWanted) {
            // a launcher on its way home has most of the way to shrink first
            seamWait.duration = shell.height > shell.implicitHeight + 1 ? Theme.ms(300) : 0;
            seamApart.restart();
        } else {
            seamTogether.restart();
        }
    }

    SequentialAnimation {
        id: seamApart

        PauseAnimation {
            id: seamWait
        }

        NumberAnimation {
            target: dockWindow
            property: "seam"
            to: 1
            duration: Theme.durDefaultSpatial
            easing.type: Easing.Bezier
            easing.bezierCurve: Theme.curveDefaultSpatial
        }

    }

    NumberAnimation {
        id: seamTogether

        target: dockWindow
        property: "seam"
        to: 0
        duration: Theme.durShort
        easing.type: Easing.Bezier
        easing.bezierCurve: Theme.easeEmphasizedAccel
    }

    readonly property int placementMargin: dockWindow.launcherFromHidden ? 0 : Prefs.effectiveDockBottomMargin
    readonly property real hiddenOffset: dockWindow.dockRevealed ? 0 : -(shell.implicitHeight + dockWindow.placementMargin - 1)
    // a disabled dock's panel exists only while the launcher is up or shrinking away
    readonly property bool shellShown: Prefs.dockEnabled || (!dockWindow.externalLauncher && (dockWindow.menuOpen || dockWindow.morphing))

    onDockRevealedChanged: {
        if (dockWindow.dockRevealed) {
            dockWindow.slidingAway = false;
            slideAwayTimer.stop();
        } else {
            dockWindow.slidingAway = true;
            slideAwayTimer.restart();
        }
    }

    Timer {
        id: slideAwayTimer

        interval: Theme.durLong
        onTriggered: dockWindow.slidingAway = false
    }

    // the monitor the dock sits on
    readonly property var dockMonitor: Hyprland.monitorFor(dockWindow.screen) || Hyprland.focusedMonitor
    // quickshell never marks a special workspace active, so this comes from the monitor
    readonly property string shownSpecial: {
        const o = dockWindow.dockMonitor ? dockWindow.dockMonitor.lastIpcObject : null;
        return o && o.specialWorkspace && o.specialWorkspace.name ? o.specialWorkspace.name : "";
    }
    // where the dock rests, down to the screen edge, in hyprland's coordinates
    readonly property rect dockFootprint: {
        const s = dockWindow.screen;
        if (!s)
            return Qt.rect(0, 0, 0, 0);

        const h = shell.implicitHeight + Prefs.effectiveDockBottomMargin;
        return Qt.rect(s.x + (s.width - shell.implicitWidth) / 2, s.y + s.height - h, shell.implicitWidth, h);
    }
    // the windows on screen: the monitor's workspace, plus a special one open over it
    readonly property var windowsOnScreen: {
        const out = {
            "inTheWay": false,
            "floating": false
        };
        const spaces = [dockWindow.dockMonitor ? dockWindow.dockMonitor.activeWorkspace : null];
        if (dockWindow.shownSpecial !== "") {
            for (const w of Hyprland.workspaces.values) {
                if (w.name === dockWindow.shownSpecial)
                    spaces.push(w);

            }
        }
        for (const ws of spaces) {
            if (!ws || !ws.toplevels)
                continue;

            for (const t of ws.toplevels.values) {
                const o = t.lastIpcObject;
                // no ipc data until the refresh an open event triggers
                if (!o || !o.at || !o.size || o.hidden)
                    continue;

                if (o.floating && !o.fullscreen)
                    out.floating = true;

                if (dockWindow.inTheWay(o))
                    out.inTheWay = true;

            }
        }
        return out;
    }
    readonly property bool workspaceBusy: dockWindow.windowsOnScreen.inTheWay
    readonly property bool dynamicWanted: Prefs.dockDynamicHide && dockWindow.workspaceBusy

    // a tiled window always counts; a floating one only where it touches the dock
    function inTheWay(o) {
        if (!o.floating || o.fullscreen)
            return true;

        const r = dockWindow.dockFootprint;
        return o.at[0] < r.x + r.width && o.at[0] + o.size[0] > r.x && o.at[1] < r.y + r.height && o.at[1] + o.size[1] > r.y;
    }
    // trails dynamicWanted, so a window flashing by or a quick run through
    // workspaces never moves the dock
    property bool dynamicHidden: false
    readonly property int dynamicHideDelay: 350
    readonly property int dynamicShowDelay: 500

    onDynamicWantedChanged: {
        if (dockWindow.dynamicHidden === dockWindow.dynamicWanted) {
            dynamicDelay.stop();
            return ;
        }
        dynamicDelay.interval = dockWindow.dynamicWanted ? dockWindow.dynamicHideDelay : dockWindow.dynamicShowDelay;
        dynamicDelay.restart();
    }

    Timer {
        id: dynamicDelay

        onTriggered: dockWindow.dynamicHidden = dockWindow.dynamicWanted
    }

    Timer {
        id: monitorRefresh

        interval: 8
        onTriggered: Hyprland.refreshMonitors()
    }

    property int shellResizeMs: Theme.ms(60)
    readonly property var morphCurve: [0.4, 0, 0.2, 1, 1, 1]

    // the one way in from outside the dock — the launcher's modes are its
    // own search prefixes, so callers pass the prefix they want
    function openLauncher(query) {
        dockWindow.pinnedMode = "apps";
        dockWindow.pinnedMode = dockWindow.modeFor(query);
        dockWindow.setSearchText(query);
        dockWindow.aimLauncher();
        dockWindow.menuOpen = true;
    }

    // Open a launcher tab directly, with an empty search field. The parameter
    // forms (">wallpaper", ">theme") used to double as both tab selection and
    // visible text, so the picker opened with the prefix typed into the field.
    function openLauncherMode(mode) {
        dockWindow.selectMode(mode);
        dockWindow.aimLauncher();
        dockWindow.menuOpen = true;
    }

    // Called once the external launcher has finished closing and its surface is
    // hidden but still mapped. The tab owns the window width, so leaving it on
    // the wallpaper picker means the next open changes width (and the layer
    // surface's margins) while the reveal is already running, which reads as
    // the panel sliding in from the left.
    function resetLauncherState() {
        if (dockWindow.menuOpen)
            return;

        dockWindow.selectMode("apps");
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.resetAfterClose();
    }

    function openTranslate(focusLanguage) {
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.resetTranslate();
        // Select the tab directly. The search field stays empty so a leading
        // '>' remains the translator's ask/refine prefix.
        dockWindow.selectMode("translate");
        dockWindow.aimLauncher();
        dockWindow.menuOpen = true;
        if (focusLanguage && dockWindow.launcherItem)
            dockWindow.launcherItem.activateTranslateLanguage();
    }

    // with the dock off the launcher belongs to no display, so it opens on the
    // one being worked on; with the dock on it grows out of the dock and stays
    // there. shell.qml moves the window, so this runs before menuOpen flips
    property var launcherScreen: null
    // A second launch while the launcher is still closing is a double tap,
    // not a second intent: the surface can keep returning the key for a frame
    // or two after the first press, and rebuilding the result list after the
    // launch can even move another app under the cursor. One guarded launch
    // per open is enough; reopening the launcher resets the guard.
    readonly property int activationGuardMs: 600
    property double lastActivationAt: 0

    function acceptActivation(guarded) {
        if (guarded !== true)
            return true;
        const now = Date.now();
        if (dockWindow.lastActivationAt > 0 && now - dockWindow.lastActivationAt < dockWindow.activationGuardMs)
            return false;
        dockWindow.lastActivationAt = now;
        return true;
    }
    // when the standalone top-centre launcher is in use, it registers here
    property bool externalLauncher: true
    property var externalFace: null
    readonly property var launcherItem: externalFace ? externalFace : launcherLoader.item
    readonly property var launcherResultsModel: resultsModel
    // the unfiltered app wall's model, separate from the mixed result stream
    readonly property var launcherAppsModel: appsModel
    readonly property var launcherEmojiModel: emojiView
    readonly property var launcherGifModel: gifView
    readonly property var launcherPickerModel: dockWindow.pickerModel
    // dropped once the dock is back on, or once that display is unplugged:
    // a surface sent to a dead display is never drawn
    readonly property var launcherPlacement: !Prefs.dockEnabled && dockWindow.launcherScreen && Quickshell.screens.indexOf(dockWindow.launcherScreen) >= 0 ? dockWindow.launcherScreen : null

    function aimLauncher() {
        if (dockWindow.menuOpen)
            return ;

        dockWindow.launcherScreen = Prefs.dockEnabled ? null : Monitors.focusedScreen;
    }

    function pulseMorph() {
        dockWindow.shellResizeMs = Theme.ms(276);
        dockWindow.morphing = true;
        morphTimer.restart();
    }

    // Master switch for compositor-drawn glass (liquid-glass-hypr). Follows
    // Prefs.liquidGlassEnabled: false = QML background + shadow, plugin draws
    // nothing. True = QML background transparent, the plugin draws behind it.
    readonly property bool extGlass: Prefs.liquidGlassEnabled

    // what the plugin draws behind the dock: the shell while it is one slab, a
    // pill per island once it splits. Nothing for a hidden shell, or the plugin
    // keeps drawing the last pill as a ghost. Radii are [tl, tr, br, bl].
    readonly property var glassPills: {
        if (!shell.visible || shell.width < 1 || shell.height < 1)
            return [];

        if (dockWindow.splitDrawn) {
            const parts = [islandL, islandP, islandR];
            const out = [];
            for (let i = 0; i < parts.length; i++) {
                const p = parts[i];
                if (!p.visible || p.width < 1 || p.height < 1)
                    continue;

                out.push({
                    "x": shell.x + p.x,
                    "y": shell.y + p.y,
                    "w": p.width,
                    "h": p.height,
                    "r": [p.topLeftRadius, p.topRightRadius, p.bottomRightRadius, p.bottomLeftRadius],
                    "sq": Prefs.squircleF
                });
            }
            return out;
        }
        return [{
            "x": shell.x,
            "y": shell.y,
            "w": shell.width,
            "h": shell.height,
            "r": [shell.radius, shell.radius, shell.bottomRightRadius, shell.bottomLeftRadius],
            "sq": Prefs.squircleF
        }];
    }

    property bool snapPlacement: false
    property int contentFadeDelay: 0
    property bool menuOpen: false
    // Launcher-only shell (gt / game mode): build the models and the external
    // face, but keep this dock surface unmapped and out of the keyboard-focus
    // race. Otherwise its OnDemand layer can steal focus from LucidLauncher
    // when another toplevel is open on the same output.
    property bool launcherOnly: false
    // The tab selects a mode directly. Keeping it out of the search text lets
    // the input show only what the user typed instead of a hidden prefix.
    property string pinnedMode: "apps"
    // the launcher face is ~64mb of delegates and nothing shows it until the
    // menu opens, so it is built on the first open and then kept
    property bool launcherBuilt: false
    // The Emoji wall and the wallpaper picker build their models on first use:
    // a 4.6 MB server inventory to parse and sort, and a slot item for every
    // wallpaper in the folder. The picker still decodes only the cards near the
    // selection; the rest are bare slots. Warm both once the shell has settled
    // (and again after the first open's reveal) and keep them, so the first
    // visit to either tab is a switch rather than a construction.
    property bool launcherTabsWarmed: false
    property bool launcherTabsWarmPending: false

    function warmLauncherTabs() {
        if (dockWindow.launcherTabsWarmed)
            return ;

        // Never warm the heavier tabs while the panel is up: the prewarm is
        // all GUI-thread work and competing with the reveal or the first frames
        // is what made the first open feel sticky.
        if (dockWindow.menuOpen) {
            launcherWarmTimer.interval = Theme.ms(400);
            launcherWarmTimer.restart();
            return ;
        }

        // never build either model while the launcher is resizing
        if (dockWindow.morphing) {
            dockWindow.launcherTabsWarmPending = true;
            return ;
        }
        dockWindow.launcherTabsWarmPending = false;
        dockWindow.launcherTabsWarmed = true;
        // both emoji FileViews read their JSON only while this is on; setting it
        // now parses the cache and builds the full index in the background
        dockWindow.emojiWanted = true;
        // and the favourite GIF cache, which is small beside the emoji index
        dockWindow.gifWanted = true;
        // the picker binds to the filtered copies, which otherwise wait for the
        // first visit to the tab
        dockWindow.syncPickerFilter();
        if (dockWindow.launcherItem && typeof dockWindow.launcherItem.prewarmTabs === "function")
            dockWindow.launcherItem.prewarmTabs();
    }

    Timer {
        id: launcherWarmTimer

        // Late enough not to compete with the shell's own start-up work: the
        // first minute is mesh builds, singleton init and the app/wallpaper
        // scans, and this prewarm parses the full emoji index and constructs
        // the picker (all on the GUI thread). 800 ms landed in the middle of
        // that. An open before it fires restarts it for just after the reveal,
        // so an early launcher still gets its warm tiles.
        interval: 6000
        repeat: false
        onTriggered: dockWindow.warmLauncherTabs()
    }

    onMorphingChanged: {
        if (!dockWindow.morphing && dockWindow.launcherTabsWarmPending)
            Qt.callLater(dockWindow.warmLauncherTabs);
    }

    // every write to the search field goes through here, so the face is built
    // before anything tries to set text on it
    // the wallpaper picker opens on the tab of what is on the desktop: Live for a
    // video. exact is the Pictures / Live switch asking for one tab in particular
    function setSearchText(text, exact) {
        if (text === ">wallpaper" && !exact && Prefs.liveWallpapers && LiveWall.isVideo(dockWindow.appliedWallpaper))
            text = ">live";

        dockWindow.launcherBuilt = true;
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.searchText = text;
    }

    onMenuOpenChanged: {
        if (dockWindow.menuOpen)
            dockWindow.launcherBuilt = true;

        // put the launch overlay on the launcher's display before an icon is
        // picked, so the seed does not wait on a layer-surface move
        if (dockWindow.menuOpen && dockWindow.externalFace && dockWindow.externalFace.hostScreen)
            Launch.prepare(dockWindow.externalFace.hostScreen);

        dockWindow.pulseMorph();
        dockWindow.contentFadeDelay = dockWindow.menuOpen ? 109 : 0;
        powerDisarm.stop();
        dockWindow.armedPower = "";
        // window titles only reach lastIpcObject on a refresh, and search reads them
        if (dockWindow.menuOpen)
            toplevelRefresh.restart();

        if (dockWindow.menuOpen) {
            // a fresh open is a fresh intent; a repeat press from the previous
            // open must not be mistaken for a double tap here
            dockWindow.lastActivationAt = 0;
            // Never warm the heavier tabs while the panel is opening: the first
            // Super press should be just the reveal. The prewarm starts once the
            // launcher has closed again (see below), or on the start-up timer
            // when the launcher is never used.
            if (!dockWindow.launcherTabsWarmed)
                launcherWarmTimer.stop();
            // no dock on screen means it was opened from elsewhere, so it notches
            dockWindow.launcherFromHidden = !dockWindow.dockShown;
            dockWindow.closingFromHidden = false;
            dockWindow.snapPlacement = true;
            snapClear.restart();
        } else {
            if (!dockWindow.launcherTabsWarmed) {
                launcherWarmTimer.interval = Theme.ms(400);
                launcherWarmTimer.restart();
            }
            if (dockWindow.launcherItem) {
                dockWindow.launcherItem.resetTranslate();
                if (typeof dockWindow.launcherItem.cancelTranslateLanguageFocus === "function")
                    dockWindow.launcherItem.cancelTranslateLanguageFocus();
            }

            if (dockWindow.launcherFromHidden) {
                dockWindow.closingFromHidden = true;
                hideAfterClose.restart();
            } else {
                dockWindow.launcherFromHidden = false;
            }
        }
    }

    Timer {
        id: hideAfterClose

        interval: Theme.durLong
        onTriggered: dockWindow.launcherFromHidden = false
    }

    Timer {
        id: snapClear

        interval: 16
        onTriggered: dockWindow.snapPlacement = false
    }

    onMenuWidthChanged: if (dockWindow.menuOpen)
        dockWindow.pulseMorph()
    // Height changes on every keystroke as the result count changes, and
    // retriggering the morph there keeps the panel behind typing and restarts
    // the morph window. Height uses the fast resize instead.
    Timer {
        id: morphTimer

        interval: Theme.ms(299)
        onTriggered: {
            dockWindow.morphing = false;
            dockWindow.shellResizeMs = Theme.ms(60);
            dockWindow.closingFromHidden = false;
        }
    }

    property string fallbackWallpaper: Qt.resolvedUrl("../assets/fallback.jpg").toString().replace("file://", "")
    readonly property string workshopRemoveScript: Quickshell.env("HOME") + "/.config/quickshell/luciddocks/workshop-remove.sh"
    property var scannedApps: []
    readonly property string currentTheme: Prefs.currentTheme
    property string appliedWallpaper: ""
    // LIFO of picker deletions: the row data, its place in each model and the
    // trash URI needed to put it back. Ctrl+Z pops the last one.
    property var wallpaperUndo: []
    // Ctrl+Z pressed while the trash/list process is still finishing
    property bool undoAfterTrash: false
    // what the picker asked set-wallpaper.sh for since the desktop last caught up
    property var requestedWallpapers: ({})
    // bumped whenever the wallpaper lists change, so the filtered copies (and
    // their model rebuild) only run when there is something new
    property int wallpaperRevision: 0
    // path -> jpg cut from wallpaper-thumbs.sh. skwd hands the picker WebP
    // thumbs this Qt cannot decode, so the local jpg cache is merged over them;
    // cards then decode 30 KB instead of the 1-20 MB original.
    property var localThumbPaths: ({})
    // path -> { name, search } from the same scan. The Wallhaven sidecars keep
    // the readable title and tags beside each file; wallpaper-thumbs.sh reads
    // them, and the picker searches them instead of the bare file name.
    property var localWallpaperMeta: ({})
    property string localThumbDir: ""
    property int localThumbItems: -1
    // the last query + list state the picker copies were built for
    property string pickerSyncKey: ""
    // set while syncPickerFilter is rebuilding the picker's rows; a call that
    // lands in that window is queued instead of nesting (see syncPickerFilter)
    property bool pickerSyncing: false
    property bool pickerSyncQueued: false
    // the exact SkwdWall.items array already laid into the two ListModels
    property var appliedSkwdItems: null
    // a pin on its way to the desktop keeps the dock up, or the drag would lose its source
    readonly property bool dragging: pinnedRow.dragging || pinnedRow.sending || runningRow.dragging
    // an in-dock drag takes the whole window for input; a pin in the air to the desktop must
    // not, or the window (most of the screen's lower part) takes the drop instead of the desktop
    readonly property bool maskWhole: (pinnedRow.dragging && !pinnedRow.sending) || runningRow.dragging

    readonly property var clientsData: {
        var out = [];
        var tl = Hyprland.toplevels.values;
        for (var i = 0; i < tl.length; i++) {
            var o = tl[i].lastIpcObject;
            if (o && o.class && !Launch.isGhostWindow(o))
                out.push(o);

        }
        return out;
    }
    readonly property int activeWorkspaceId: Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : -1
    readonly property string focusedAddress: {
        var t = Hyprland.activeToplevel;
        return t && t.lastIpcObject && t.lastIpcObject.address ? t.lastIpcObject.address : "";
    }

    // quickshell only fills lastIpcObject on an explicit refresh, so without
    // this a new window waits out the poll below before it reaches the dock
    Timer {
        id: toplevelRefresh

        interval: 8
        onTriggered: Hyprland.refreshToplevels()
    }

    Connections {
        target: Hyprland

        function onRawEvent(event) {
            switch (event.name) {
            case "openwindow":
            case "closewindow":
            case "movewindow":
            case "movewindowv2":
                toplevelRefresh.restart();
                break;
            case "activespecial":
            case "activespecialv2":
                if (Prefs.dockDynamicHide)
                    monitorRefresh.restart();

                break;
            // fresh floating geometry for dynamic hiding
            case "changefloatingmode":
            case "fullscreen":
            case "workspacev2":
                if (Prefs.dockDynamicHide)
                    toplevelRefresh.restart();

                break;
            }
        }
    }

    // safety net for anything the events above miss
    Timer {
        interval: 4000
        // floating windows move without an event, so dynamic hiding keeps checking
        running: dockWindow.visible && (dockWindow.menuOpen || dockWindow.dockRevealed || (Prefs.dockDynamicHide && dockWindow.windowsOnScreen.floating))
        repeat: true
        onTriggered: Hyprland.refreshToplevels()
    }

    onClientsDataChanged: {
        dockWindow.syncRunningApps();
        dockWindow.syncRunningNames();
        // open windows are search results too
        if (dockWindow.menuOpen && dockWindow.mode === "apps" && dockWindow.filterQuery !== "" && Prefs.launcherWindows)
            dockWindow.rebuildResults();

    }

    // every one of these changes the rows or their measured height, and the
    // height is cached rather than bound
    Connections {
        target: Prefs

        function onLauncherDensityChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherContentScaleChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherFrequentFirstChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherCalculatorChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherSettingsResultsChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherWebRowChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherHiddenAppsChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherWindowsChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherAppActionsChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherAppDescriptionsChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherPowerSearchChanged() {
            dockWindow.rebuildResults();
        }

        function onLauncherAddressFirstChanged() {
            dockWindow.rebuildResults();
        }

        function onWallpaperWorkshopDeleteRequested(id) {
            dockWindow.removeWorkshopItem(id);
        }

    }

    readonly property string rawQuery: dockWindow.launcherItem ? dockWindow.launcherItem.searchText : ""

    function modeFor(raw) {
        // A directly selected tab owns the field. In Translate this keeps a
        // leading '>' available for ask/refine instead of switching modes.
        if (dockWindow.pinnedMode === "translate")
            return "translate";

        var q = raw.toLowerCase();
        if (q.indexOf(">wallpaper") === 0)
            return "wallpaper";

        if (q.indexOf(">theme") === 0)
            return "theme";

        if (q.indexOf(">clip") === 0)
            return "clipboard";

        if (q.indexOf(">gif") === 0)
            return "gifs";

        if (q.indexOf(">live") === 0)
            return "live";

        if (q.indexOf(">") === 0)
            return "commands";

        // single-character prefixes: ? searches the web, $ runs a command, : finds an emoji
        if (q.indexOf("?") === 0)
            return "web";

        if (q.indexOf("$") === 0)
            return "run";

        if (q.indexOf(":") === 0)
            return "emoji";

        return dockWindow.pinnedMode !== "" ? dockWindow.pinnedMode : "apps";
    }

    function prefixFor(mode) {
        if (mode === "wallpaper")
            return ">wallpaper";

        if (mode === "theme")
            return ">theme";

        if (mode === "clipboard")
            return ">clip";

        if (mode === "gifs")
            return ">gif";

        if (mode === "live")
            return ">live";

        if (mode === "widgets")
            return ">widgets";

        if (mode === "commands")
            return ">";

        if (mode === "web")
            return "?";

        if (mode === "run")
            return "$";

        if (mode === "emoji")
            return ":";

        return "";
    }

    function queryFor(raw) {
        const prefix = dockWindow.prefixFor(dockWindow.modeFor(raw));
        if (prefix !== "" && raw.indexOf(prefix) === 0)
            return raw.substring(prefix.length).trim();
        return raw.trim();
    }

    // switch tabs without writing their prefix into the search field
    function selectMode(mode) {
        dockWindow.pinnedMode = mode;
        const hadText = dockWindow.rawQuery !== "";
        dockWindow.setSearchText("");
        if (!hadText)
            dockWindow.rebuildResults();
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.resetSelection();
    }

    readonly property string mode: dockWindow.modeFor(dockWindow.rawQuery)
    // pictures and videos share the picker: one tab each
    readonly property bool pickerMode: dockWindow.mode === "wallpaper" || dockWindow.mode === "live"
    readonly property var pickerModel: dockWindow.pickerModelFor(dockWindow.mode)
    // the local prefix of the picker model; Home/End stop here, before the
    // latest/web results that follow it
    readonly property int pickerLocalCount: filteredWallpapersModel.count + filteredLiveModel.count
    readonly property string filterQuery: dockWindow.queryFor(dockWindow.rawQuery)

    onRawQueryChanged: {
        // a new query never inherits an armed restart
        powerDisarm.stop();
        dockWindow.armedPower = "";
        // A wallpaper query rebuilds the picker's model and decodes the cards
        // that land under the selection. Doing that per keystroke made typing
        // stutter; wait out the burst and filter once. Other tabs are cheap
        // and stay immediate.
        if (dockWindow.pickerMode)
            pickerFilterTimer.restart();
        else
            dockWindow.rebuildResults();

        // the face already reset itself, but against the pre-rebuild rows
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.resetSelection();
    }

    function flushPickerFilter() {
        if (!pickerFilterTimer.running)
            return ;

        pickerFilterTimer.stop();
        dockWindow.rebuildResults();
        if (dockWindow.pickerMode)
            dockWindow.selectPickerForDisplay();
    }

    Timer {
        id: pickerFilterTimer

        interval: 70
        repeat: false
        onTriggered: {
            if (!dockWindow.pickerMode)
                return ;

            // a query typed in the picker should still jump to its first match
            dockWindow.rebuildResults();
            dockWindow.selectPickerForDisplay();
        }
    }
    // onModeChanged reads the mode itself: pickerMode and pickerModel may not
    // have caught up with it yet when the handler runs
    onModeChanged: {
        if (dockWindow.mode === "wallpaper" || dockWindow.mode === "live") {
            // the cards outlive the menu, so the strip is on the current picture
            // from the first frame rather than once the rescan lands; on the
            // other tab (Pictures while a video plays) it starts at the first
            dockWindow.pickerPlacePending = true;
            dockWindow.syncPickerFilter();
            dockWindow.syncStripToCurrent(true);
            // The picker's copies are rebuilt as the mode changes, so the model
            // can still be empty on the line above and the strip would fall
            // back to the first card. Place it once more after the model has
            // arrived, but only if the user has not moved the selection yet.
            dockWindow.pickerPlaceFrom = dockWindow.launcherItem ? dockWindow.launcherItem.pickerIndex : -1;
            dockWindow.pickerPlaceTries = 0;
            pickerPlace.restart();
            // a Wallhaven or Workshop download may have landed since the
            // last scan; the picker should not need a shell restart to see it
            if (SkwdWall.enabled)
                SkwdWall.refresh(true);
            wallpaperScanner.scan();
        } else {
            // leaving the picker hands the copies back whole, so the next open
            // never starts on the last search's matches
            dockWindow.pickerPlacePending = false;
            dockWindow.syncPickerFilter();
        }
        if (dockWindow.mode === "clipboard")
            Clip.refresh();

    }

    // The picker model is rebuilt as the mode changes (and again when the scan
    // lands), so it can still be empty when the strip is first moved to the
    // active wallpaper. Keep re-placing it until the copies have arrived, but
    // stop the moment the index is no longer the one this placed, so a fast
    // arrow key is never undone.
    property int pickerPlaceFrom: -1
    property int pickerPlaceTries: 0
    // True from opening until the picker has been put on the current
    // wallpaper. While it is set, a fresh scan may complete the placement;
    // once it is placed, later downloads leave the selection alone.
    property bool pickerPlacePending: false

    Timer {
        id: pickerPlace

        interval: 200
        repeat: true
        onTriggered: {
            if ((dockWindow.mode !== "wallpaper" && dockWindow.mode !== "live")
                    || !dockWindow.launcherItem) {
                pickerPlace.stop();
                return ;
            }
            if (dockWindow.launcherItem.pickerIndex !== dockWindow.pickerPlaceFrom) {
                pickerPlace.stop();
                return ;
            }
            if (dockWindow.pickerModel.count > 0) {
                dockWindow.syncStripToCurrent(true);
                dockWindow.pickerPlaceFrom = dockWindow.launcherItem.pickerIndex;
                pickerPlace.stop();
                return ;
            }
            if (++dockWindow.pickerPlaceTries >= 20)
                pickerPlace.stop();
        }
    }

    // The picker knows the next wallpaper before it is applied. Warming its
    // depth/matte while the user is still looking turns the 8-9 s first-use
    // generation into a cache hit at click time. 450 ms so sweeping the
    // pointer across the strip does not spawn a run for every card.
    readonly property string pickerHoverPath: {
        const face = dockWindow.launcherItem;
        if (!face || !dockWindow.pickerMode)
            return "";
        const path = face.hoveredWallpaperPath;
        return path === undefined || path === null ? "" : String(path);
    }
    onPickerHoverPathChanged: {
        if (dockWindow.pickerHoverPath !== "")
            pickerWarm.restart();
    }

    Timer {
        id: pickerWarm

        interval: 450
        repeat: false
        onTriggered: {
            if (dockWindow.pickerMode && typeof SpatialWall.prewarm === "function")
                SpatialWall.prewarm(dockWindow.pickerHoverPath);
        }
    }

    readonly property var allCommands: [{
        "id": "wallpaper",
        "name": Tr.t("Choose Wallpaper"),
        "desc": Tr.t("Browse and set a new desktop wallpaper"),
        "glyph": DockIcons.wallpaper
    }, {
        "id": "shuffle",
        "name": Tr.t("Shuffle Wallpaper"),
        "desc": Tr.t("Pick a random wallpaper from this theme's folder"),
        "glyph": DockIcons.shuffle
    }, {
        "id": "theme",
        "name": Tr.t("Switch Theme"),
        "desc": Tr.t("Change the colour scheme"),
        "glyph": DockIcons.palette
    }, {
        "id": "clipboard",
        "name": Tr.t("Clipboard History"),
        "desc": Tr.t("Copy something you copied earlier"),
        "glyph": DockIcons.clipboard
    }, {
        "id": "power",
        "name": Tr.t("Power"),
        "desc": Tr.t("The full-screen way out: lock, sleep, log out, restart"),
        "glyph": DockIcons.power
    }, {
        "id": "widgets",
        "name": Tr.t("Widget Panel"),
        "desc": Tr.t("Drag clocks, meters and notes onto the desktop, or take them off"),
        "glyph": DockIcons.widgets
    }, {
        "id": "keyboard",
        "name": Tr.t("On-Screen Keyboard"),
        "desc": Tr.t("Type with the pointer when there is no keyboard"),
        "glyph": DockIcons.keyboard
    }, {
        "id": "emoji",
        "name": Tr.t("Emoji"),
        "desc": Tr.t("Type : and a word, Return copies it"),
        "glyph": "mood"
    }, {
        "id": "gifs",
        "name": Tr.t("Favourite GIFs"),
        "desc": Tr.t("Type >gif and a word, Return copies the GIF link"),
        "glyph": "gif"
    }, {
        "id": "run",
        "name": Tr.t("Run a Command"),
        "desc": Tr.t("Type $ and a command line"),
        "glyph": "terminal_2"
    }, {
        "id": "web",
        "name": Tr.t("Search the Web"),
        "desc": Tr.t("Type ? and what you are looking for"),
        "glyph": "travel_explore"
    }, {
        "id": "settings",
        "name": Tr.t("Settings"),
        "desc": Tr.t("Open Lucid's settings"),
        "glyph": DockIcons.settings
    }]
    readonly property var searchEngines: ({
        "duckduckgo": {
            "name": "DuckDuckGo",
            "url": "https://duckduckgo.com/?q="
        },
        "google": {
            "name": "Google",
            "url": "https://www.google.com/search?q="
        },
        "brave": {
            "name": "Brave Search",
            "url": "https://search.brave.com/search?q="
        },
        "startpage": {
            "name": "Startpage",
            "url": "https://www.startpage.com/do/search?q="
        },
        "kagi": {
            "name": "Kagi",
            "url": "https://kagi.com/search?q="
        }
    })
    readonly property var engine: dockWindow.searchEngines[Prefs.launcherSearchEngine] || dockWindow.searchEngines.duckduckgo
    // the command rows and headers already on screen follow a live language
    // change; the query itself stays as it was typed
    Connections {
        target: Tr

        function onLanguageChanged() {
            if (dockWindow.menuOpen)
                dockWindow.rebuildResults();
        }

    }

    property var emojiList: []
    property bool emojiWanted: false
    // Server emoji are a separate, cache-backed list: the Unicode JSON stays
    // generated and static, while Discord inventories change under us.
    property var serverEmojiList: []
    property double serverEmojiFetchedAt: 0
    property bool serverEmojiLoading: false
    property double serverEmojiFailedAt: 0
    // The pure-data index behind the picker. `emojiView` is the filtered view
    // the wall binds to; it changes identity on every query so only the visible
    // page is pulled from the index.
    property var emojiEntries: []
    property var emojiView: ({
        "count": 0,
        "get": function (index) {
            return null;
        }
    })
    // the query + index size the emoji wall was last filtered for
    property string emojiSyncKey: ""
    // usage changed since the last build: re-sort on the next open, not while
    // the copy is closing the launcher
    property bool emojiOrderDirty: false
    property bool emojiRebuildPending: false
    // Discord's GIF-picker favourites, read from lucid-social's own cache. The
    // same filter/view split as emoji: `gifView` is what the wall binds to.
    property var gifList: []
    property bool gifWanted: false
    property double gifFetchedAt: 0
    property bool gifLoading: false
    property double gifFailedAt: 0
    property var gifEntries: []
    property var gifView: ({
        "count": 0,
        "get": function (index) {
            return null;
        }
    })
    property string gifSyncKey: ""
    property bool gifOrderDirty: false
    readonly property string socialService: {
        var configured = Quickshell.env("LUCID_SOCIAL_BIN");
        if (configured !== undefined && configured !== null && String(configured) !== "")
            return String(configured);

        return Quickshell.env("HOME") + "/src/lucid-social/bin/lucid-social";
    }
    readonly property string serverEmojiPath: Quickshell.env("HOME") + "/.cache/lucid-social/emojis.json"
    readonly property int serverEmojiTtl: 6 * 60 * 60
    readonly property string gifPath: Quickshell.env("HOME") + "/.cache/lucid-social/gifs.json"
    readonly property int gifTtl: 6 * 60 * 60
    // shared with the settings app, see Prefs.themeCatalogue
    readonly property var allThemes: Prefs.themeCatalogue

    readonly property int iconSlot: Theme.dp(Prefs.dockIconSize)
    readonly property int iconGap: Theme.dp(Prefs.dockSpacing)
    readonly property int slotPitch: dockWindow.iconSlot + dockWindow.iconGap
    readonly property real maxDockWidth: dockWindow.screen ? dockWindow.screen.width : 1920
    property real dragHeadroom: Theme.dp(220)

    readonly property int menuMaxHeight: Theme.dp(610)
    // how much of the panel is chrome, not results
    readonly property int panelPadding: Theme.dp(36)
    readonly property int wallCardCount: 5
    readonly property int wallCardGap: Theme.dp(10)
    readonly property int wallHeroW: Math.max(Theme.dp(280), Math.min(Theme.dp(420), Math.round(dockWindow.maxDockWidth * 0.177)))
    readonly property int wallHeroH: Math.round(dockWindow.wallHeroW * 0.62)
    // Settings -> Theme -> Strip: how fast the neighbours shrink (mid and small as shares of the hero)
    readonly property var wallSteps: ({
        "soft": [0.82, 0.64],
        "normal": [0.70, 0.44],
        "steep": [0.56, 0.30]
    })[Prefs.wallpaperStripSteps] || [0.70, 0.44]
    readonly property int wallMidW: Math.round(dockWindow.wallHeroW * dockWindow.wallSteps[0])
    readonly property int wallMidH: Math.round(dockWindow.wallMidW * 0.62)
    readonly property int wallSmallW: Math.round(dockWindow.wallHeroW * dockWindow.wallSteps[1])
    readonly property int wallSmallH: Math.round(dockWindow.wallSmallW * 0.62)
    // a fourth, tiny tier when the strip shows three neighbours on each side
    readonly property int wallTinyW: Math.round(dockWindow.wallSmallW * 0.68)
    readonly property int wallTinyH: Math.round(dockWindow.wallTinyW * 0.62)
    // the panel's width for the other styles, which lay themselves out in whatever
    // they are given: what the strip takes with its default look, so that a wide
    // strip (soft steps, three neighbours) does not widen the panel for them too
    readonly property int wallBaseWidth: dockWindow.wallHeroW + 2 * (Math.round(dockWindow.wallHeroW * 0.70) + dockWindow.wallCardGap) + 2 * (Math.round(dockWindow.wallHeroW * 0.44) + dockWindow.wallCardGap)
    readonly property int wallStripWidth: {
        // the strip's cards are fixed 1:2 portraits, laid out by rank; ask for
        // enough panel that seven of them fit inside the 0.75-wide face
        var cards = Prefs.wallpaperStripSides === 3 ? 7 : 5;
        var cardW = Math.round(dockWindow.wallHeroW * 0.62);
        var spacing = cardW + dockWindow.wallCardGap;
        var row = (cards - 1) * spacing + cardW;
        return Math.round(row / 0.75) + Theme.dp(24);
    }
    readonly property int wallHoverRoom: Theme.dp(12)
    // Tiles: the panel is cut to its grid. More rows make it taller and fewer
    // wallpapers narrower, instead of the tiles shrinking to fit a fixed panel
    readonly property bool wallIsTiles: Prefs.wallpaperPickerStyle === "tiles"
    readonly property int wallTilesRows: Math.max(2, Math.min(5, Math.round(Prefs.wallpaperTilesRows) || 2))
    readonly property int wallTilesBase: Math.round(dockWindow.wallHeroH * 0.5)
    // what the grid leaves around itself: a margin above, the caption and one below
    readonly property int wallTilesChrome: Theme.dp(56)
    // a grid may stand taller than the other panels (it grows with its rows) but not
    // past this; only then do the tiles shrink, and the width follows the real size
    readonly property real wallTilesContentMax: Math.max(dockWindow.menuContentMax, Math.round((dockWindow.screen ? dockWindow.screen.height : 1080) * 0.62))
    readonly property int wallTilesTile: Math.max(Theme.dp(40), Math.min(dockWindow.wallTilesBase, Math.floor((dockWindow.wallTilesContentMax - dockWindow.wallTilesChrome) / dockWindow.wallTilesRows)))
    readonly property int wallTilesCellW: Prefs.wallpaperTilesAspect === "wide" ? Math.round(dockWindow.wallTilesTile * 16 / 9) : dockWindow.wallTilesTile
    // the Pictures / Live switch beside the picker, and the gap after it; only once
    // the folder holds a video, so a folder of pictures keeps the plain picker
    readonly property bool wallHasVideos: liveModel.count > 0 || LiveWall.isVideo(dockWindow.appliedWallpaper)
    readonly property int wallKindRailWidth: 0
    readonly property int wallTilesWidth: Math.ceil(dockWindow.pickerModel.count / dockWindow.wallTilesRows) * dockWindow.wallTilesCellW + Theme.dp(24)
    // Pills: the row with every wallpaper in it, when that is narrower than the
    // panel, so a short folder doesn't leave the panel wider than its pills
    // (from WallpaperPills.qml's pillW, fullPillMax and openW)
    readonly property int wallPillsWidth: {
        var slims = Math.max(0, dockWindow.pickerModel.count - 1);
        var gap = dockWindow.wallCardGap;
        var row;
        if (Prefs.wallpaperPillsShape === "full")
            row = Math.max(dockWindow.wallHeroW + slims * (64 + gap), Math.ceil(slims * (64 + gap) / 0.6));
        else if (Prefs.wallpaperPillsShape === "wave")
            row = Math.round(dockWindow.wallHeroW * 0.9) + slims * (40 + gap);
        else
            row = dockWindow.wallHeroW + slims * (52 + gap);
        return Math.min(dockWindow.wallBaseWidth + dockWindow.wallHoverRoom, row);
    }

    readonly property real menuWidth: {
        if (dockWindow.pickerMode) {
            if (dockWindow.wallIsTiles)
                return Math.min(Math.max(Prefs.launcherPanelWidth, dockWindow.wallTilesWidth + dockWindow.wallKindRailWidth + dockWindow.panelPadding + dockWindow.wallHoverRoom), dockWindow.maxDockWidth - 48);

            if (Prefs.wallpaperPickerStyle === "pills")
                return Math.min(Math.max(Prefs.launcherPanelWidth, dockWindow.wallPillsWidth + dockWindow.wallKindRailWidth + dockWindow.panelPadding), dockWindow.maxDockWidth - 48);

            return Math.min((Prefs.wallpaperPickerStyle === "strip" ? dockWindow.wallStripWidth : dockWindow.wallBaseWidth) + dockWindow.wallKindRailWidth + dockWindow.panelPadding + dockWindow.wallHoverRoom, dockWindow.maxDockWidth - 48);
        }

        // the list plus its preview pane
        if (dockWindow.mode === "clipboard")
            return Math.min(Math.round(Prefs.launcherPanelWidth * 1.4), dockWindow.maxDockWidth - 48);

        return Math.min(Prefs.launcherPanelWidth, dockWindow.maxDockWidth - 48);
    }
    property real resultsHeight: 0
    property int resultCount: 0
    readonly property real menuContentMax: dockWindow.menuMaxHeight - dockWindow.panelPadding - Prefs.launcherChromeH
    // the app wall sizes the panel itself: three rows of tiles, no list slack
    readonly property bool launcherGridOpen: dockWindow.mode === "apps" && dockWindow.filterQuery === "" && dockWindow.launcherItem !== null && dockWindow.launcherItem.appsHeight > Theme.dp(120)
    // with no rows the panel is as tall as the empty state, not a fixed floor that cut it
    readonly property real menuContentMin: dockWindow.resultsHeight > 0 || !dockWindow.launcherItem ? Theme.dp(70) : Math.max(Theme.dp(70), dockWindow.launcherItem.emptyHeight)
    readonly property real menuHeight: {
        var content;
        if (dockWindow.launcherGridOpen)
            content = dockWindow.launcherItem.appsHeight;
        else if (dockWindow.pickerMode)
            content = dockWindow.wallIsTiles ? dockWindow.wallTilesRows * dockWindow.wallTilesTile + dockWindow.wallTilesChrome : (Prefs.wallpaperPickerStyle === "strip" ? Math.min(dockWindow.menuContentMax, dockWindow.wallHeroW * 2 + Theme.dp(70)) : dockWindow.wallHeroH + Theme.dp(70));
        // fixed, so deleting entries doesn't shrink the preview under the cursor
        else if (dockWindow.mode === "clipboard")
            content = dockWindow.menuContentMax;
        else if (dockWindow.mode === "translate")
            content = Math.min(Theme.dp(430), dockWindow.menuContentMax);
        else
            content = Math.max(dockWindow.menuContentMin, Math.min(dockWindow.resultsHeight, dockWindow.menuContentMax));
        return Math.round(dockWindow.panelPadding + Prefs.launcherChromeH + content);
    }

    readonly property var classIndex: {
        var idx = {};
        for (var i = 0; i < dockWindow.scannedApps.length; i++) {
            var a = dockWindow.scannedApps[i];
            var keys = [];
            if (a.wmClass !== "")
                keys.push(a.wmClass.toLowerCase());

            keys.push(a.base.toLowerCase());
            keys.push(a.name.toLowerCase());
            for (var k = 0; k < keys.length; k++) {
                if (keys[k] !== "" && idx[keys[k]] === undefined)
                    idx[keys[k]] = a;

            }
        }
        return idx;
    }

    readonly property var desktopIndex: {
        var idx = {};
        for (var i = 0; i < dockWindow.scannedApps.length; i++) {
            var a = dockWindow.scannedApps[i];
            if (a.base !== "")
                idx[a.base.toLowerCase()] = a;

        }
        return idx;
    }

    readonly property var pinnedCommands: {
        var cmds = {};
        for (var i = 0; i < appListModel.count; i++) cmds[appListModel.get(i).command] = i;
        return cmds;
    }

    function entryForClass(cls) {
        var key = cls.toLowerCase();
        var hit = dockWindow.classIndex[key];
        if (hit)
            return hit;

        var dot = key.lastIndexOf(".");
        if (dot > 0 && dot < key.length - 1)
            return dockWindow.classIndex[key.substring(dot + 1)] || null;

        return null;
    }

    // the bar's scratchpad stash goes through this so it shows the icons the dock shows
    function iconForClass(cls) {
        if (!cls || cls === "")
            return "";

        var entry = dockWindow.entryForClass(cls);
        return IconTheme.resolve(entry && entry.iconName !== "" ? entry.iconName : cls);
    }

    readonly property var pinnedAppIds: {
        var ids = {};
        for (var i = 0; i < appListModel.count; i++) {
            var appId = appListModel.get(i).appId;
            if (appId !== "")
                ids[appId.toLowerCase()] = true;

        }
        return ids;
    }

    function makeRow(kind, key, title, subtitle, opts) {
        opts = opts || {};
        return {
            "kind": kind,
            "key": key,
            "title": title,
            "subtitle": subtitle,
            "iconName": opts.iconName || "",
            "glyph": opts.glyph || "",
            "emoji": opts.emoji || "",
            "image": opts.image || "",
            "animated": opts.animated === true,
            "swatchBg": opts.swatchBg || "",
            "swatchAccent": opts.swatchAccent || "",
            "trailing": opts.trailing || "",
            "thumb": opts.thumb || "",
            "running": opts.running === true,
            "disabled": opts.disabled === true,
            "selectable": opts.selectable !== false,
            "payload": opts.payload || "",
            "wmClass": opts.wmClass || "",
            "base": opts.base || ""
        };
    }

    function headerRow(title) {
        return dockWindow.makeRow("header", "hdr-" + title, title, "", {
            "selectable": false
        });
    }

    function matchScore(app, q) {
        var n = app.name.toLowerCase();
        if (n.indexOf(q) === 0)
            return 100;

        // a word-boundary hit beats a hit buried mid-word
        if (n.indexOf(" " + q) !== -1)
            return 90;

        if (n.indexOf(q) !== -1)
            return 80;

        if (app.search.indexOf(q) !== -1)
            return 50;

        // initials: "vsc" finds "Visual Studio Code"
        if (app.initials.indexOf(q) === 0)
            return 70;

        var i = 0;
        for (var c = 0; c < n.length && i < q.length; c++) {
            if (n.charAt(c) === q.charAt(i))
                i++;

        }
        return i === q.length ? 20 : -1;
    }

    function appRows(q) {
        var counts = usageAdapter.counts || {};
        var scored = [];
        for (var i = 0; i < dockWindow.scannedApps.length; i++) {
            var app = dockWindow.scannedApps[i];
            if (Prefs.isLauncherHidden(app.base))
                continue;

            var score = q !== "" ? dockWindow.matchScore(app, q) : 0;
            if (q !== "" && score < 0)
                continue;

            scored.push({
                "app": app,
                "score": score,
                "uses": counts[app.name.toLowerCase()] || 0
            });
        }
        scored.sort(function(a, b) {
            if (a.score !== b.score)
                return b.score - a.score;

            if (a.uses !== b.uses)
                return b.uses - a.uses;

            return a.app.name.toLowerCase() < b.app.name.toLowerCase() ? -1 : 1;
        });
        return scored;
    }

    // settings pages whose name or keywords hold every word typed
    function settingRows(q, limit) {
        var words = q.split(/\s+/).filter(function(w) {
            return w !== "";
        });
        if (words.length === 0)
            return [];

        var out = [];
        for (var i = 0; i < Prefs.settingsPages.length && out.length < limit; i++) {
            var pg = Prefs.settingsPages[i];
            var title = Tr.t(pg.title);
            var blurb = Tr.t(pg.blurb);
            var hay = (pg.label + " " + pg.title + " " + (pg.keys || "") + " " + title + " " + blurb).toLowerCase();
            if (!words.every(function(w) {
                return hay.indexOf(w) >= 0;
            }))
                continue;

            out.push(dockWindow.makeRow("setting", "set-" + pg.key, title, blurb, {
                "glyph": pg.icon,
                "payload": pg.key
            }));
        }
        return out;
    }

    // the names of every application with a window open, so a result can carry
    // the dock's own running mark. Kept as a plain property and refreshed only
    // when the set actually changes: a var bound to clientsData made a new
    // object on every Hyprland refresh, which rebuilt the whole result model
    // while the launcher was open even when no window had appeared or closed.
    property var runningAppNames: ({})
    property string runningNamesKey: ""

    function syncRunningNames() {
        var names = [];
        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var entry = dockWindow.entryForClass(dockWindow.clientsData[i].class);
            if (entry && names.indexOf(entry.name) < 0)
                names.push(entry.name);
        }
        names.sort();
        var key = names.join("\n");
        if (key === dockWindow.runningNamesKey)
            return;

        dockWindow.runningNamesKey = key;
        var out = {};
        for (var n = 0; n < names.length; n++)
            out[names[n]] = true;
        dockWindow.runningAppNames = out;
        if (dockWindow.menuOpen)
            dockWindow.rebuildResults();
    }

    function rowForApp(app) {
        return dockWindow.makeRow("app", "app-" + app.name, app.name, Prefs.launcherAppDescriptions ? (app.desc || "") : "", {
            "iconName": app.iconName,
            "payload": app.command,
            "wmClass": app.wmClass,
            "base": app.base,
            "running": dockWindow.runningAppNames[app.name] === true
        });
    }

    function looksUrl(q) {
        return /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/\S*)?$/.test(q) && q.indexOf(" ") === -1;
    }

    function urlRow(q) {
        return dockWindow.makeRow("web", "web-url", Tr.fmt("Open %1", q), Tr.t("In your browser"), {
            "glyph": "open_in_new",
            "payload": /^https?:/.test(q) ? q : "https://" + q
        });
    }

    function webRow(q, searchOnly) {
        if (dockWindow.looksUrl(q) && !searchOnly)
            return dockWindow.makeRow("web", "web-url", Tr.fmt("Open %1", q), Tr.t("In your browser"), {
            "glyph": "open_in_new",
            "payload": /^https?:/.test(q) ? q : "https://" + q
        });

        return dockWindow.makeRow("web", "web-search", Tr.fmt("Search %1 for \u201c%2\u201d", dockWindow.engine.name, q), Tr.t("Opens in your browser"), {
            "glyph": "travel_explore",
            "payload": dockWindow.engine.url + encodeURIComponent(q)
        });
    }

    // found by a typed search, beside the apps. restart, shut down and log out
    // want a second Return, as on the session screen
    readonly property var powerCommands: Power.actions.map((a) => {
        const more = {
            "lock": [Tr.t("Lock the session"), "screen", ""],
            "suspend": [Tr.t("Sleep, keeping the session in memory"), "sleep", ""],
            "logout": [Tr.t("End the session"), "sign out exit", Tr.t("log out")],
            "reboot": [Tr.t("Reboot the computer"), "reboot", Tr.t("restart")],
            "shutdown": [Tr.t("Power the computer off"), "shutdown poweroff power off", Tr.t("shut down")]
        }[a.id] || ["", "", ""];
        return {
            "id": a.id,
            "name": Tr.t(a.label),
            "desc": more[0],
            "keywords": more[1],
            "confirm": more[2],
            "glyph": a.icon
        };
    })

    // 100 at the start, 90 at a word start, 80 anywhere, -1 when absent
    function textScore(text, q) {
        var at = text.indexOf(q);
        if (at === -1)
            return -1;

        if (at === 0)
            return 100;

        return text.indexOf(" " + q) !== -1 ? 90 : 80;
    }

    // every word of the query somewhere in the text, in any order
    function wordsIn(text, q) {
        var words = q.split(/\s+/);
        for (var i = 0; i < words.length; i++) {
            if (words[i] !== "" && text.indexOf(words[i]) === -1)
                return false;

        }
        return true;
    }

    // short queries only match names, or every command turns up for one letter
    function commandScore(cmd, q) {
        if (q.length < 2)
            return -1;

        var s = dockWindow.textScore(cmd.name.toLowerCase(), q);
        if (s === 80 && q.length < 3)
            s = -1;

        if (s >= 0)
            return s;

        if (q.length < 3)
            return -1;

        return dockWindow.wordsIn((cmd.name + " " + cmd.desc + " " + (cmd.keywords || "")).toLowerCase(), q) ? 60 : -1;
    }

    function windowScore(client, app, q) {
        var best = -1;
        if (app) {
            // no loose letter-by-letter hits: a window is there to be switched to on purpose
            var byApp = dockWindow.matchScore(app, q);
            if (byApp >= 50)
                best = byApp;

        } else {
            best = dockWindow.textScore(client.class.toLowerCase(), q);
        }
        var title = (client.title || "").toLowerCase();
        if (q.length >= 2) {
            var byTitle = dockWindow.textScore(title, q);
            // a title hit ranks under the same hit on the app's own name
            if (byTitle >= 0)
                best = Math.max(best, byTitle - 15);
            else if (q.length >= 3 && dockWindow.wordsIn(title, q))
                best = Math.max(best, 55);
        }
        // the window behind the launcher is the one least likely wanted
        if (best >= 0 && client.address === dockWindow.focusedAddress)
            best -= 25;

        return best;
    }

    readonly property var kindRank: ({
        "window": 0,
        "app": 1,
        "command": 2,
        "power": 3,
        "action": 4
    })

    // score, then kind, then each kind's own order (carried in tie, since sort isn't stable)
    function byRank(items) {
        return items.sort(function(x, y) {
            if (x.score !== y.score)
                return y.score - x.score;

            var k = dockWindow.kindRank[x.kind] - dockWindow.kindRank[y.kind];
            return k !== 0 ? k : x.tie - y.tie;
        });
    }

    function rowForWindow(client, app) {
        var name = app ? app.name : client.class;
        var ws = client.workspace ? client.workspace.name : "";
        // special workspaces keep their own name, numbered ones read as words
        if (ws !== "" && client.workspace.id > 0)
            ws = Tr.fmt("Workspace %1", ws);
        else if (ws.indexOf("special:") === 0)
            ws = ws.substring(8);
        return dockWindow.makeRow("window", "win-" + client.address, client.title && client.title !== "" ? client.title : name, ws !== "" ? name + " · " + ws : name, {
            "iconName": app ? app.iconName : client.class,
            "payload": client.address
        });
    }

    // nested rows sit under their app, so they drop the icon and the app name
    function rowForAction(app, action, nested) {
        return dockWindow.makeRow("action", "act-" + app.name + "-" + action.name, action.name, nested ? "" : app.name, {
            "iconName": nested ? "" : app.iconName,
            "glyph": nested ? "chevron_right" : "",
            "wmClass": app.wmClass,
            "base": app.base,
            "payload": JSON.stringify({
                "app": app.name,
                "command": action.command
            })
        });
    }

    // a typed search: windows, apps, commands, the power actions and apps' own
    // actions in one ranking, an address first when nothing matches it better
    function searchRows(text, q, rows, scoredApps) {
        var ranked = [];
        for (var a = 0; a < scoredApps.length; a++) ranked.push({
            "kind": "app",
            "score": scoredApps[a].score,
            "tie": a,
            "app": scoredApps[a].app
        })
        if (Prefs.launcherWindows) {
            var wins = [];
            for (var w = 0; w < dockWindow.clientsData.length; w++) {
                var c = dockWindow.clientsData[w];
                if (!c.address)
                    continue;

                var owner = dockWindow.entryForClass(c.class);
                var ws = dockWindow.windowScore(c, owner, q);
                if (ws >= 0)
                    wins.push({
                    "kind": "window",
                    "score": ws,
                    // most recently focused first
                    "tie": c.focusHistoryID === undefined ? 999 : c.focusHistoryID,
                    "client": c,
                    "app": owner
                });

            }
            ranked = ranked.concat(dockWindow.byRank(wins).slice(0, 6));
        }
        for (var m = 0; m < dockWindow.allCommands.length; m++) {
            var cs = dockWindow.commandScore(dockWindow.allCommands[m], q);
            if (cs >= 0)
                ranked.push({
                "kind": "command",
                "score": cs,
                "tie": m,
                "cmd": dockWindow.allCommands[m]
            });

        }
        // never from two letters: "re" shouldn't put Restart one Return away
        if (Prefs.launcherPowerSearch && q.length >= 3) {
            for (var pw = 0; pw < dockWindow.powerCommands.length; pw++) {
                var ps = dockWindow.commandScore(dockWindow.powerCommands[pw], q);
                if (ps >= 0)
                    ranked.push({
                    "kind": "power",
                    "score": ps,
                    "tie": pw,
                    "cmd": dockWindow.powerCommands[pw]
                });

            }
        }
        ranked = dockWindow.byRank(ranked);
        // the leading app, on a real name hit, lists its actions right under it
        var expanded = null;
        if (Prefs.launcherAppActions) {
            for (var r = 0; r < ranked.length; r++) {
                if (ranked[r].kind !== "app")
                    continue;

                if (ranked[r].score >= 90 && ranked[r].app.actions.length > 0)
                    expanded = ranked[r].app;

                break;
            }
        }
        if (Prefs.launcherAppActions && q.length >= 3) {
            var acts = [];
            for (var p = 0; p < dockWindow.scannedApps.length; p++) {
                var host = dockWindow.scannedApps[p];
                if (host === expanded || Prefs.isLauncherHidden(host.base))
                    continue;

                for (var x = 0; x < host.actions.length; x++) {
                    var act = host.actions[x];
                    var actScore = dockWindow.textScore(act.name.toLowerCase(), q);
                    // "zen private" finds Zen's New Private Window
                    if (actScore < 0 && dockWindow.wordsIn((host.name + " " + act.name).toLowerCase(), q))
                        actScore = 65;

                    // below the apps: "new" is mostly a way to find an app
                    if (actScore >= 0)
                        acts.push({
                        "kind": "action",
                        "score": actScore - 20,
                        "tie": acts.length,
                        "app": host,
                        "action": act
                    });

                }
            }
            ranked = dockWindow.byRank(ranked.concat(dockWindow.byRank(acts).slice(0, 5)));
        }
        // an address beats weak name matches, not a real hit
        if (Prefs.launcherAddressFirst && dockWindow.looksUrl(text) && (ranked.length === 0 || ranked[0].score < 80))
            rows.push(dockWindow.urlRow(text));

        for (var i = 0; i < ranked.length; i++) {
            var it = ranked[i];
            if (it.kind === "window") {
                rows.push(dockWindow.rowForWindow(it.client, it.app));
            } else if (it.kind === "app") {
                rows.push(dockWindow.rowForApp(it.app));
                if (it.app === expanded) {
                    for (var n = 0; n < Math.min(5, expanded.actions.length); n++) rows.push(dockWindow.rowForAction(expanded, expanded.actions[n], true))
                }
            } else if (it.kind === "action") {
                rows.push(dockWindow.rowForAction(it.app, it.action, false));
            } else if (it.kind === "command") {
                rows.push(dockWindow.makeRow("command", "cmd-" + it.cmd.id, it.cmd.name, it.cmd.desc, {
                    "glyph": it.cmd.glyph,
                    "payload": it.cmd.id
                }));
            } else if (it.kind === "power") {
                var armed = dockWindow.armedPower === it.cmd.id;
                rows.push(dockWindow.makeRow("power", "pow-" + it.cmd.id, it.cmd.name, armed ? Tr.fmt("Press Return again to %1", it.cmd.confirm) : it.cmd.desc, {
                    "glyph": it.cmd.glyph,
                    "payload": it.cmd.id
                }));
            }
        }
    }

    // the power action waiting on a second press; one at a time, for rows and buttons alike
    property string armedPower: ""

    onArmedPowerChanged: {
        if (dockWindow.menuOpen && dockWindow.mode === "apps" && dockWindow.filterQuery !== "")
            dockWindow.rebuildResults();

    }

    Timer {
        id: powerDisarm

        interval: 3000
        onTriggered: dockWindow.armedPower = ""
    }

    // restart, shut down and log out lose unsaved work: the first press only arms them
    function requestPower(id) {
        var risky = id === "reboot" || id === "shutdown" || id === "logout";
        if (risky && dockWindow.armedPower !== id) {
            dockWindow.armedPower = id;
            powerDisarm.restart();
            return ;
        }
        powerDisarm.stop();
        dockWindow.armedPower = "";
        dockWindow.menuOpen = false;
        Power.run(id);
    }

    // after the launcher lets go of the keyboard, or its focus grab hands focus back behind us
    Timer {
        id: windowFocus

        property string address: ""

        interval: 60
        onTriggered: Hyprland.dispatch("hl.dsp.focus({ window = \"address:" + windowFocus.address + "\" })")
    }

    function consumeServerEmoji(text) {
        try {
            var value = JSON.parse(text);
            if (value.schema !== "lucid.social/emojis" || value.schema_version !== 2)
                return;

            var stamp = Number(value.generated_at_unix || 0);
            if (stamp > 0 && stamp === dockWindow.serverEmojiFetchedAt && dockWindow.emojiEntries.length > 0)
                return;

            dockWindow.serverEmojiList = value.emojis || [];
            dockWindow.serverEmojiFetchedAt = stamp;
            dockWindow.scheduleEmojiRebuild();
        } catch (error) {
            dockWindow.serverEmojiFailedAt = Date.now();
        }
    }

    function refreshServerEmoji() {
        if (dockWindow.serverEmojiLoading || dockWindow.socialService === "")
            return;

        dockWindow.serverEmojiLoading = true;
        serverEmojiProc.command = [dockWindow.socialService, "emojis"];
        serverEmojiProc.running = true;
    }

    function ensureServerEmoji(force) {
        if (!dockWindow.emojiWanted || dockWindow.serverEmojiLoading)
            return;

        var now = Date.now();
        if (force !== true) {
            if (dockWindow.serverEmojiFetchedAt > 0 && now / 1000 - dockWindow.serverEmojiFetchedAt < dockWindow.serverEmojiTtl)
                return;

            if (dockWindow.serverEmojiFailedAt > 0 && now - dockWindow.serverEmojiFailedAt < 60000)
                return;
        }
        dockWindow.refreshServerEmoji();
    }

    function consumeGifs(text) {
        try {
            var value = JSON.parse(text);
            if (value.schema !== "lucid.social/gifs" || value.schema_version !== 2)
                return;

            dockWindow.gifList = value.gifs || [];
            dockWindow.gifFetchedAt = Number(value.generated_at_unix || 0);
            dockWindow.rebuildGifData();
        } catch (error) {
            dockWindow.gifFailedAt = Date.now();
        }
    }

    function refreshGifs() {
        if (dockWindow.gifLoading || dockWindow.socialService === "")
            return;

        dockWindow.gifLoading = true;
        gifProc.command = [dockWindow.socialService, "gifs"];
        gifProc.running = true;
    }

    function ensureGifs(force) {
        if (!dockWindow.gifWanted || dockWindow.gifLoading)
            return;

        var now = Date.now();
        if (force !== true) {
            if (dockWindow.gifFetchedAt > 0 && now / 1000 - dockWindow.gifFetchedAt < dockWindow.gifTtl)
                return;

            if (dockWindow.gifFailedAt > 0 && now - dockWindow.gifFailedAt < 60000)
                return;
        }
        dockWindow.refreshGifs();
    }

    // Hyphens, underscores and runs of whitespace are the same separator for
    // search. Keeping one canonical form also lets "partyparrot" hit
    // "party_parrot" through the compact copy of the haystack.
    function emojiSearchText(value) {
        return String(value || "").toLowerCase().replace(/[-_\s]+/g, " ").trim();
    }

    // Server emoji come first in usage order; the Unicode set is the fallback
    // tail, unless a query names one of them exactly.
    function sortEmojiEntries(entries) {
        const counts = usageAdapter.emojiCounts || {};
        entries.sort(function (a, b) {
            if (a.fallback !== b.fallback)
                return a.fallback ? 1 : -1;

            const ua = counts[a.key] || 0;
            const ub = counts[b.key] || 0;
            if (ua !== ub)
                return ub - ua;

            const an = String(a.title || "").toLowerCase();
            const bn = String(b.title || "").toLowerCase();
            if (an !== bn)
                return an < bn ? -1 : 1;

            return String(a.key) < String(b.key) ? -1 : (String(a.key) > String(b.key) ? 1 : 0);
        });
    }

    // Build the full picker index once, not once per keystroke. Each row keeps
    // a lowercased haystack beside its display fields, so a query is a plain
    // string scan over 16k values and the wall then renders only the matches.
    // The Unicode file and the server cache usually land in the same event-loop
    // turn. Rebuilding the 16k index for each is the expensive part of the
    // first open, so coalesce them into one build.
    function scheduleEmojiRebuild() {
        if (dockWindow.emojiRebuildPending)
            return ;
        dockWindow.emojiRebuildPending = true;
        Qt.callLater(function () {
            dockWindow.emojiRebuildPending = false;
            dockWindow.rebuildEmojiData();
        });
    }

    function rebuildEmojiData() {
        var out = [];
        var list = dockWindow.emojiList;
        for (var i = 0; i < list.length; i++) {
            var em = list[i];
            var emHay = dockWindow.emojiSearchText(String(em.n || "") + " " + String(em.k || "") + " " + String(em.s || ""));
            out.push({
                "key": "emoji-" + i,
                "title": em.n,
                "nameKey": dockWindow.emojiSearchText(em.n),
                "subtitle": "",
                "emoji": em.e,
                "image": "",
                "copy": "",
                "animated": false,
                "fallback": true,
                "hay": emHay,
                "hayCompact": emHay.replace(/ /g, "")
            });
        }

        // Server emoji follow the Unicode set. Searching the guild name finds
        // the ones from that server; "server" finds all of them.
        var custom = dockWindow.serverEmojiList;
        for (var j = 0; j < custom.length; j++) {
            var se = custom[j];
            var seHay = dockWindow.emojiSearchText(String(se.name || "") + " " + String(se.guild || "") + " server discord custom");
            out.push({
                "key": "server-" + se.id,
                "title": se.name,
                "nameKey": dockWindow.emojiSearchText(se.name),
                "subtitle": se.guild || Tr.t("Server emoji"),
                "emoji": "",
                "image": se.image || "",
                "copy": se.copy || "",
                "animated": se.animated === true,
                "fallback": false,
                "hay": seHay,
                "hayCompact": seHay.replace(/ /g, "")
            });
        }

        dockWindow.sortEmojiEntries(out);
        dockWindow.emojiEntries = out;
        dockWindow.emojiSyncKey = "";
        if (dockWindow.mode === "emoji")
            dockWindow.rebuildResults();
        else if (dockWindow.emojiWanted)
            // the warm-up asked for the index ahead of the tab: build the
            // unfiltered view now so the wall has rows before it is shown
            dockWindow.syncEmojiWall("");
    }

    function syncEmojiWall(q) {
        const entries = dockWindow.emojiEntries;
        if (dockWindow.emojiOrderDirty) {
            dockWindow.sortEmojiEntries(entries);
            dockWindow.emojiOrderDirty = false;
            dockWindow.emojiSyncKey = "";
        }

        const key = q + "|" + entries.length;
        if (key === dockWindow.emojiSyncKey)
            return ;
        dockWindow.emojiSyncKey = key;

        const query = dockWindow.emojiSearchText(q);
        const words = query.split(" ").filter((x) => {
            return x !== "";
        });
        const exactDefaults = [];
        const rest = [];
        for (let i = 0; i < entries.length; i++) {
            const entry = entries[i];
            const hay = entry.hay;
            const compact = entry.hayCompact;
            let hit = true;
            for (let w = 0; w < words.length; w++) {
                if (hay.indexOf(words[w]) === -1 && compact.indexOf(words[w]) === -1) {
                    hit = false;
                    break;
                }
            }
            if (!hit)
                continue;

            if (query !== "" && entry.fallback && entry.nameKey === query)
                exactDefaults.push(i);
            else
                rest.push(i);
        }
        const indices = exactDefaults.concat(rest);
        // A fresh object is the model change signal: QML does not observe a
        // plain JS object's count in place.
        dockWindow.emojiView = {
            "count": indices.length,
            "get": function (index) {
                if (index < 0 || index >= indices.length)
                    return null;

                return entries[indices[index]];
            }
        };
    }

    function emojiRows(q, limit) {
        var out = [];
        var view = dockWindow.emojiView;
        for (var i = 0; i < view.count && out.length < limit; i++) {
            var em = view.get(i);
            out.push(dockWindow.makeRow("emoji", em.key, em.title, em.subtitle, {
                "emoji": em.emoji,
                "image": em.image,
                "animated": em.animated === true,
                "payload": em.copy || em.emoji
            }));
        }
        return out;
    }

    // Favourites keep the order Discord stores in `order`, unless the user has
    // picked one since: those float to the top and then fall back to that order.
    function sortGifEntries(entries) {
        const counts = usageAdapter.gifCounts || {};
        entries.sort(function(a, b) {
            const ua = counts[a.key] || 0;
            const ub = counts[b.key] || 0;
            if (ua !== ub)
                return ub - ua;

            const ao = Number(a.order || 0);
            const bo = Number(b.order || 0);
            if (ao !== bo)
                return ao - bo;

            const ap = String(a.provider || "").toLowerCase();
            const bp = String(b.provider || "").toLowerCase();
            if (ap !== bp)
                return ap < bp ? -1 : 1;

            const at = String(a.title || "").toLowerCase();
            const bt = String(b.title || "").toLowerCase();
            if (at !== bt)
                return at < bt ? -1 : 1;

            return String(a.key) < String(b.key) ? -1 : (String(a.key) > String(b.key) ? 1 : 0);
        });
    }

    function rebuildGifData() {
        var out = [];
        var list = dockWindow.gifList;
        for (var i = 0; i < list.length; i++) {
            var gif = list[i];
            var title = String(gif.title || Tr.t("GIF"));
            var provider = String(gif.provider || "");
            var hay = dockWindow.emojiSearchText(title + " " + provider + " " + String(gif.url || "") + " " + String(gif.src || "") + " gif favourite");
            out.push({
                "key": "gif-" + String(gif.id || i),
                "title": title,
                "nameKey": dockWindow.emojiSearchText(title),
                "subtitle": provider || Tr.t("GIF"),
                "emoji": "",
                "image": gif.image || "",
                "src": gif.src || "",
                "copy": gif.url || gif.src || "",
                "animated": gif.animated === true,
                "unavailable": gif.unavailable === true,
                "order": Number(gif.order || 0),
                "provider": provider,
                "width": Number(gif.width || 0),
                "height": Number(gif.height || 0),
                "fallback": false,
                "hay": hay,
                "hayCompact": hay.replace(/ /g, "")
            });
        }

        dockWindow.sortGifEntries(out);
        dockWindow.gifEntries = out;
        dockWindow.gifSyncKey = "";
        if (dockWindow.mode === "gifs")
            dockWindow.rebuildResults();
        else if (dockWindow.gifWanted)
            dockWindow.syncGifWall("");
    }

    function syncGifWall(q) {
        const entries = dockWindow.gifEntries;
        if (dockWindow.gifOrderDirty) {
            dockWindow.sortGifEntries(entries);
            dockWindow.gifOrderDirty = false;
            dockWindow.gifSyncKey = "";
        }

        const key = q + "|" + entries.length;
        if (key === dockWindow.gifSyncKey)
            return ;

        dockWindow.gifSyncKey = key;
        const query = dockWindow.emojiSearchText(q);
        const words = query.split(" ").filter((x) => {
            return x !== "";
        });
        const indices = [];
        for (let i = 0; i < entries.length; i++) {
            const entry = entries[i];
            let hit = true;
            for (let w = 0; w < words.length; w++) {
                if (entry.hay.indexOf(words[w]) === -1 && entry.hayCompact.indexOf(words[w]) === -1) {
                    hit = false;
                    break;
                }
            }
            if (hit)
                indices.push(i);
        }
        dockWindow.gifView = {
            "count": indices.length,
            "get": function (index) {
                if (index < 0 || index >= indices.length)
                    return null;

                return entries[indices[index]];
            }
        };
    }

    function gifRows(q, limit) {
        var out = [];
        var view = dockWindow.gifView;
        for (var i = 0; i < view.count && out.length < limit; i++) {
            var gif = view.get(i);
            out.push(dockWindow.makeRow("gif", gif.key, gif.title, gif.subtitle, {
                "image": gif.image,
                "animated": gif.animated === true,
                "payload": gif.copy
            }));
        }
        return out;
    }

    function rebuildResults() {
        var raw = dockWindow.rawQuery;
        var mode = dockWindow.modeFor(raw);
        var rows = [];
        var q = dockWindow.queryFor(raw).toLowerCase();
        if (mode === "apps") {
            var calc = Prefs.launcherCalculator ? DockCalc.evaluate(dockWindow.queryFor(raw)) : "";
            if (calc !== "")
                rows.push(dockWindow.makeRow("calc", "calc", calc, dockWindow.queryFor(raw), {
                    "glyph": DockIcons.equals,
                    "payload": calc
                }));

            var scored = dockWindow.appRows(q);
            if (q === "") {
                var rest = scored.slice().sort(function(a, b) {
                    return a.app.name.toLowerCase() < b.app.name.toLowerCase() ? -1 : 1;
                });
                var often = Prefs.launcherFrequentFirst ? scored.filter(function(x) {
                    return x.uses > 0;
                }).sort(function(a, b) {
                    return b.uses - a.uses;
                }).slice(0, 5) : [];
                // one frequent app ahead of a full alphabet is not worth the break
                if (often.length < 2)
                    often = [];

                if (often.length > 0) {
                    rows.push(dockWindow.headerRow(Tr.t("Frequent")));
                    for (var f = 0; f < often.length; f++) rows.push(dockWindow.rowForApp(often[f].app));
                    rows.push(dockWindow.headerRow(Tr.t("All apps")));
                }
                for (var r = 0; r < rest.length; r++) rows.push(dockWindow.rowForApp(rest[r].app));
            } else {
                dockWindow.searchRows(dockWindow.queryFor(raw), q, rows, scored);
                var addressUp = rows.length > 0 && rows[0].key === "web-url";
                var pages = Prefs.launcherSettingsResults ? dockWindow.settingRows(q, 3) : [];
                if (pages.length > 0) {
                    rows.push(dockWindow.headerRow(Tr.t("Settings")));
                    rows = rows.concat(pages);
                }
                if (Prefs.launcherWebRow && calc === "") {
                    rows.push(dockWindow.headerRow(Tr.t("Web")));
                    rows.push(dockWindow.webRow(dockWindow.queryFor(raw), addressUp));
                }
            }
        } else if (mode === "commands") {
            for (var c = 0; c < dockWindow.allCommands.length; c++) {
                var cmd = dockWindow.allCommands[c];
                if (q === "" || cmd.name.toLowerCase().indexOf(q) !== -1)
                    rows.push(dockWindow.makeRow("command", "cmd-" + cmd.id, cmd.name, cmd.desc, {
                        "glyph": cmd.glyph,
                        "payload": cmd.id
                    }));

            }
            if (q !== "") {
                var found = Prefs.launcherSettingsResults ? dockWindow.settingRows(q, 6) : [];
                if (found.length > 0) {
                    rows.push(dockWindow.headerRow(Tr.t("Settings")));
                    rows = rows.concat(found);
                }
            }
        } else if (mode === "web") {
            var wq = dockWindow.queryFor(raw);
            if (wq !== "")
                rows.push(dockWindow.webRow(wq));
            else
                rows.push(dockWindow.headerRow(Tr.fmt("Type what to search %1 for", dockWindow.engine.name)));
        } else if (mode === "run") {
            var line = dockWindow.queryFor(raw);
            if (line !== "") {
                rows.push(dockWindow.makeRow("run", "run-bg", Tr.fmt("Run  %1", line), Tr.t("In the background"), {
                    "glyph": "play_arrow",
                    "payload": line
                }));
                rows.push(dockWindow.makeRow("runterm", "run-term", Tr.t("Run in a terminal"), Tr.t("Keeps the window open to read the output"), {
                    "glyph": "terminal_2",
                    "payload": line
                }));
            } else {
                rows.push(dockWindow.headerRow(Tr.t("Type a command line to run")));
            }
        } else if (mode === "emoji") {
            dockWindow.emojiWanted = true;
            dockWindow.syncEmojiWall(q);
            rows = dockWindow.emojiRows(q, 48);
        } else if (mode === "gifs") {
            dockWindow.gifWanted = true;
            dockWindow.syncGifWall(q);
            rows = dockWindow.gifRows(q, 48);
        } else if (mode === "clipboard") {
            var ents = Clip.entries;
            for (var e = 0; e < ents.length; e++) {
                var ent = ents[e];
                if (q !== "" && ent.preview.toLowerCase().indexOf(q) === -1)
                    continue;

                rows.push(dockWindow.makeRow("clip", "clip-" + ent.id, ent.preview, ent.meta, {
                    "glyph": dockWindow.clipGlyph(ent),
                    "thumb": ent.isImage ? ent.id : "",
                    "swatchBg": ent.kind === "color" ? ent.color : "",
                    "payload": ent.id
                }));
            }
        } else if (mode === "theme") {
            for (var t = 0; t < dockWindow.allThemes.length; t++) {
                var th = dockWindow.allThemes[t];
                if (q !== "" && th.name.toLowerCase().indexOf(q) === -1)
                    continue;

                rows.push(dockWindow.makeRow("theme", "theme-" + th.id, Tr.t(th.name), Tr.t(th.desc), {
                    "swatchBg": th.swatchBg,
                    "swatchAccent": th.swatchAccent,
                    "trailing": th.id === dockWindow.currentTheme ? "check" : "",
                    "payload": th.id
                }));
            }
        } else if (mode === "wallpaper" || mode === "live") {
            // the picker's cards come from the filtered copies rather than from
            // rows, and what is typed narrows them. Rebuilding for something
            // else (the 20s app scan, for one) must not move the strip back to
            // the applied wallpaper under the user's hands.
            dockWindow.syncPickerFilter();
        }
        // The Apps tab is always the wall. A query narrows the wall itself
        // instead of falling through to the result list.
        if (mode === "apps") {
            var wallRows = [];
            for (var wa = 0; wa < scored.length; wa++) wallRows.push(dockWindow.rowForApp(scored[wa].app));
            dockWindow.syncApps(wallRows);
        }
        dockWindow.syncResults(rows);
        if (mode === "apps")
            dockWindow.resultCount = appsModel.count;
        else if (mode === "gifs")
            // the rows above only keep the panel at its tall body height; the
            // carousel itself carries every match, so the head counts them all
            dockWindow.resultCount = dockWindow.gifView.count;
    }

    function syncResults(rows) {
        // a key can repeat: frequent apps show up again in the full list
        var wanted = {};
        for (var j = 0; j < rows.length; j++) wanted[rows[j].key] = (wanted[rows[j].key] || 0) + 1;
        for (var i = resultsModel.count - 1; i >= 0; i--) {
            var key = resultsModel.get(i).key;
            if (!wanted[key])
                resultsModel.remove(i, 1);
            else
                wanted[key]--;
        }
        for (var k = 0; k < rows.length; k++) {
            var existing = -1;
            for (var m = k; m < resultsModel.count; m++) {
                if (resultsModel.get(m).key === rows[k].key) {
                    existing = m;
                    break;
                }
            }
            if (existing === -1) {
                resultsModel.insert(k, rows[k]);
            } else {
                if (existing !== k)
                    resultsModel.move(existing, k, 1);

                resultsModel.set(k, rows[k]);
            }
        }
        if (resultsModel.count > rows.length)
            resultsModel.remove(rows.length, resultsModel.count - rows.length);

        dockWindow.resultsHeight = dockWindow.measure(rows);
        var pickable = 0;
        for (var n = 0; n < rows.length; n++) {
            if (rows[n].selectable)
                pickable++;

        }
        dockWindow.resultCount = pickable;
        if (dockWindow.launcherItem)
            dockWindow.launcherItem.resultsChanged();
    }

    // same reconciliation the result list gets, for the app wall. The face's
    // cells read the model by index rather than through delegates, so the
    // order has to be updated in place without tearing the model down.
    function syncApps(rows) {
        var wanted = {};
        for (var j = 0; j < rows.length; j++) wanted[rows[j].key] = (wanted[rows[j].key] || 0) + 1;
        for (var i = appsModel.count - 1; i >= 0; i--) {
            var key = appsModel.get(i).key;
            if (!wanted[key])
                appsModel.remove(i, 1);
            else
                wanted[key]--;
        }
        for (var k = 0; k < rows.length; k++) {
            var existing = -1;
            for (var m = k; m < appsModel.count; m++) {
                if (appsModel.get(m).key === rows[k].key) {
                    existing = m;
                    break;
                }
            }
            if (existing === -1) {
                appsModel.insert(k, rows[k]);
            } else {
                if (existing !== k)
                    appsModel.move(existing, k, 1);

                appsModel.set(k, rows[k]);
            }
        }
        if (appsModel.count > rows.length)
            appsModel.remove(rows.length, appsModel.count - rows.length);
    }

    // must agree with LauncherList.rowHeight()
    function measure(rows) {
        if (rows.length === 0)
            return 0;

        // the loop adds one gap too many; the pad is the view's bottom margin
        var gap = Prefs.launcherRowGap;
        var h = Prefs.launcherListPad - gap;
        for (var i = 0; i < rows.length; i++) {
            if (rows[i].kind === "header")
                h += Prefs.launcherRowHeader;
            else if (rows[i].kind === "calc")
                h += Prefs.launcherRowCalc;
            else
                h += rows[i].subtitle !== "" ? Prefs.launcherRowTwo : Prefs.launcherRowOne;
            h += gap;
        }
        return h;
    }

    function hideResult(index) {
        var row = resultsModel.get(index);
        if (!row || row.kind !== "app")
            return ;

        var app = null;
        for (var i = 0; i < dockWindow.scannedApps.length; i++) {
            if (dockWindow.scannedApps[i].name === row.title) {
                app = dockWindow.scannedApps[i];
                break;
            }
        }
        if (app)
            Prefs.setLauncherHidden(app.base, true);

    }

    function classesLike(cls, want) {
        if (!cls || !want)
            return false;

        var c = String(cls).toLowerCase();
        var w = String(want).toLowerCase();
        if (w === "")
            return false;
        if (c === w)
            return true;

        var cn = c.replace(/[-_. ]/g, "");
        var wn = w.replace(/[-_. ]/g, "");
        if (cn === wn)
            return true;
        if (c.endsWith("." + w) || w.endsWith("." + c))
            return true;

        var cf = c.split(/[-_.]/)[0];
        var wf = w.split(/[-_.]/)[0];
        return cf.length >= 3 && cf === wf;
    }

    // candidate windows for a launcher entry, best first
    function windowCandidates(wmClass, base) {
        var wants = [];
        if (wmClass)
            wants.push(String(wmClass));
        if (base)
            wants.push(String(base));

        var scored = [];
        if (wants.length === 0)
            return [];

        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var c = dockWindow.clientsData[i];
            var cls = String(c.class || "");
            if (cls === "" || cls === "org.quickshell" || !c.address)
                continue;

            var hit = false;
            for (var j = 0; j < wants.length; j++) {
                if (dockWindow.classesLike(cls, wants[j])) {
                    hit = true;
                    break;
                }
            }
            if (!hit)
                continue;

            // prefer the current workspace, then the focused window, then the
            // most recently used one
            var score = 0;
            if (c.workspace && c.workspace.id === dockWindow.activeWorkspaceId)
                score += 1000;
            if (c.address === dockWindow.focusedAddress)
                score += 500;
            var fh = Number(c.focusHistoryID);
            if (isFinite(fh))
                score += Math.max(0, 200 - fh);
            scored.push({
                "client": c,
                "score": score
            });
        }
        scored.sort((a, b) => b.score - a.score);

        var out = [];
        for (var k = 0; k < scored.length; k++) out.push(scored[k].client);
        return out;
    }

    // `env VAR=value cmd` is how variants of one app are started; the pair is
    // inherited by the process that owns the window
    function appEnvSignature(command) {
        var out = [];
        var re = /(^|\s)([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)/g;
        var m;
        while ((m = re.exec(String(command || ""))) !== null) out.push(m[2] + "=" + m[3]);

        return out;
    }

    // signatures of the other launcher entries for the same app, so the plain
    // entry can tell "no variant env" from the alt instances
    function appVariantSignatures(wmClass, base, command) {
        var out = [];
        var seen = ({});
        for (var i = 0; i < dockWindow.scannedApps.length; i++) {
            var a = dockWindow.scannedApps[i];
            if (!a || !a.command || a.command === command)
                continue;

            var same = false;
            if (wmClass && a.wmClass && dockWindow.classesLike(a.wmClass, wmClass))
                same = true;
            if (!same && base && a.base && String(a.base) === String(base))
                same = true;
            if (!same)
                continue;

            var sigs = dockWindow.appEnvSignature(a.command);
            for (var j = 0; j < sigs.length; j++) {
                if (!seen[sigs[j]]) {
                    seen[sigs[j]] = true;
                    out.push(sigs[j]);
                }
            }
        }
        return out;
    }

    function focusCandidate(c, title) {
        if (!c || !c.address)
            return false;

        dockWindow.menuOpen = false;
        windowFocus.address = c.address;
        windowFocus.restart();
        if (title)
            dockWindow.recordLaunch(title);
        return true;
    }

    // Run a launcher command outside the shell's systemd cgroup. execDetached
    // only detaches the process tree; the app still inherits quickshell's
    // cgroup, so a shell restart (KillMode=control-group) kills every app the
    // launcher started. The helper puts it in its own transient scope.
    readonly property string launchHelper: Qt.resolvedUrl("../scripts/launch-detached.sh").toString().replace("file://", "")

    function launchDetached(command, token) {
        if (!command)
            return;

        Quickshell.execDetached([dockWindow.launchHelper, token || ("lucid-" + Date.now() + "-" + Math.floor(Math.random() * 1e9)), command]);
    }

    function launchJob(job) {
        if (!job)
            return;

        if (!dockWindow.ghostLaunch(job.command, job.title, job.iconName, job.iconRect, job.wmClass, job.base))
            dockWindow.launchDetached(job.command);
        dockWindow.recordLaunch(job.title);
        dockWindow.menuOpen = false;
    }

    function iconRectForView(view) {
        if (!view)
            return null;

        var p = view.mapToItem(null, 0, 0);
        return {
            "x": p.x,
            "y": p.y,
            "width": view.width,
            "height": view.height
        };
    }

    // a dock icon activation goes through the same instance matching as the
    // launcher, so a Discord alt icon does not take over the default window
    function focusOrLaunchDockApp(view, appId, iconName, command, displayName) {
        dockWindow.focusOrLaunchApp({
            "command": command,
            "title": displayName || appId,
            "iconName": iconName,
            "iconRect": dockWindow.iconRectForView(view),
            "wmClass": appId,
            "base": ""
        });
    }

    // choose between focusing an already-open instance and starting a new one
    function focusOrLaunchApp(job) {
        var cands = dockWindow.windowCandidates(job.wmClass, job.base);
        if (cands.length === 0) {
            dockWindow.launchJob(job);
            return;
        }

        var sigs = dockWindow.appEnvSignature(job.command);
        var variants = sigs.length > 0 ? [] : dockWindow.appVariantSignatures(job.wmClass, job.base, job.command);

        // no distinguishing environment on either side: focus the best window
        if (sigs.length === 0 && variants.length === 0) {
            dockWindow.focusCandidate(cands[0], job.title);
            return;
        }

        var pairs = [];
        for (var i = 0; i < cands.length; i++) {
            if (!cands[i].pid)
                continue;
            pairs.push(String(cands[i].pid) + ":" + cands[i].address);
        }
        if (pairs.length === 0) {
            dockWindow.launchJob(job);
            return;
        }

        focusProbe.job = job;
        var args = ["sh", "-c", dockWindow.focusProbeScript, "sh", sigs.length > 0 ? "inc" : "exc", (sigs.length > 0 ? sigs : variants).join(" ")];
        for (var k = 0; k < pairs.length; k++) args.push(pairs[k]);
        focusProbe.command = args;
        focusProbe.running = true;
    }

    readonly property string focusProbeScript: "mode=\"$1\"; shift; sigs=\"$1\"; shift; for pair in \"$@\"; do pid=\"${pair%%:*}\"; addr=\"${pair#*:}\"; [ -r \"/proc/$pid/environ\" ] || continue; ok=1; for s in $sigs; do if [ \"$mode\" = inc ]; then grep -qaF -- \"$s\" \"/proc/$pid/environ\" || { ok=0; break; }; else grep -qaF -- \"$s\" \"/proc/$pid/environ\" && { ok=0; break; }; fi; done; if [ \"$ok\" = \"1\" ]; then printf '%s' \"$addr\"; exit 0; fi; done"

    Process {
        id: focusProbe

        property var job: null

        stdout: StdioCollector {
            id: focusProbeOut
        }

        onExited: (code) => {
            var job = focusProbe.job;
            focusProbe.job = null;
            if (!job)
                return;

            var addr = focusProbeOut.text.trim();
            if (code === 0 && addr !== "")
                dockWindow.focusCandidate({
                    "address": addr
                }, job.title);
            else
                dockWindow.launchJob(job);
        }
    }

    function activateResult(index, newInstance) {
        var row = resultsModel.get(index);
        if (!row || !row.selectable || row.disabled)
            return;

        // debounce only actions that start something. Copying, focusing an
        // existing window or arming power keeps its normal repeat behaviour.
        var startsSomething = row.kind === "app" || row.kind === "action"
            || row.kind === "run" || row.kind === "runterm" || row.kind === "web";
        if (!dockWindow.acceptActivation(startsSomething))
            return;

        if (row.kind === "app") {
            var appJob = {
                "command": row.payload,
                "title": row.title,
                "iconName": row.iconName,
                "iconRect": dockWindow.rowIconRect(index),
                "wmClass": row.wmClass,
                "base": row.base
            };
            if (newInstance === true)
                dockWindow.launchJob(appJob);
            else
                dockWindow.focusOrLaunchApp(appJob);
        } else if (row.kind === "setting") {
            dockWindow.menuOpen = false;
            Prefs.settingsRequested(row.payload);
        } else if (row.kind === "calc") {
            Quickshell.execDetached(["wl-copy", "--", row.payload]);
            dockWindow.menuOpen = false;
        } else if (row.kind === "clip") {
            Clip.copy(row.payload);
            dockWindow.menuOpen = false;
        } else if (row.kind === "theme") {
            dockWindow.switchTheme(row.payload);
        } else if (row.kind === "command") {
            dockWindow.runCommand(row.payload);
        } else if (row.kind === "web") {
            dockWindow.menuOpen = false;
            Qt.openUrlExternally(row.payload);
        } else if (row.kind === "run") {
            dockWindow.menuOpen = false;
            // a typed GUI command is a launch too; shell plumbing (a script,
            // a pactl call, …) keeps its plain exec
            var runOpts = {
                "icon": row.iconName,
                "rect": dockWindow.rowIconRect(index),
                "screen": dockWindow.launcherItem ? dockWindow.launcherItem.hostScreen : null
            };
            if (!(Launch.looksLikeGui(row.payload) && Launch.run(row.payload, runOpts)))
                Quickshell.execDetached(["sh", "-c", row.payload]);
        } else if (row.kind === "runterm") {
            dockWindow.menuOpen = false;
            // the shell stays behind the command so its output can be read
            var termArgs = ["sh", "-c", "exec xdg-terminal-exec sh -c \"$1; echo; printf 'done, press Return'; read _\"", "sh", row.payload];
            if (!Launch.runArgv(termArgs, {
                "title": "Terminal",
                "icon": "utilities-terminal",
                "rect": dockWindow.rowIconRect(index),
                "screen": dockWindow.launcherItem ? dockWindow.launcherItem.hostScreen : null,
                "timeoutMs": 5000
            }))
                Quickshell.execDetached(termArgs);
        } else if (row.kind === "emoji") {
            dockWindow.recordEmojiUse(row.key);
            Quickshell.execDetached(["wl-copy", "--", row.payload]);
            dockWindow.menuOpen = false;
        } else if (row.kind === "gif") {
            dockWindow.recordGifUse(row.key);
            Quickshell.execDetached(["wl-copy", "--", row.payload]);
            dockWindow.menuOpen = false;
        } else if (row.kind === "window") {
            dockWindow.menuOpen = false;
            windowFocus.address = row.payload;
            windowFocus.restart();
        } else if (row.kind === "action") {
            var act = JSON.parse(row.payload);
            var actionJob = {
                "command": act.command,
                "title": act.app,
                "iconName": row.iconName,
                "iconRect": dockWindow.rowIconRect(index),
                "wmClass": row.wmClass,
                "base": row.base
            };
            if (newInstance === true)
                dockWindow.launchJob(actionJob);
            else
                dockWindow.focusOrLaunchApp(actionJob);
        } else if (row.kind === "power") {
            dockWindow.requestPower(row.payload);
        }
    }

    // the app wall activates by its own index; an app row carries the same
    // payload and title the list uses
    function activateApp(index, newInstance) {
        var row = appsModel.get(index);
        if (!row || !row.selectable || row.disabled)
            return ;

        if (!dockWindow.acceptActivation(true))
            return ;

        var job = {
            "command": row.payload,
            "title": row.title,
            "iconName": row.iconName,
            "iconRect": dockWindow.rowIconRect(index),
            "wmClass": row.wmClass,
            "base": row.base
        };
        if (newInstance === true)
            dockWindow.launchJob(job);
        else
            dockWindow.focusOrLaunchApp(job);
    }

    // where the activated row's icon is, in screen coordinates
    function rowIconRect(index) {
        var face = dockWindow.launcherItem;
        if (!face)
            return null;

        var r = face.iconRectFor ? face.iconRectFor(index) : null;
        if (r)
            return r;

        return face.fallbackIconRect ? face.fallbackIconRect() : null;
    }

    // hand an app launch to the placeholder. false means the tile could not be
    // held (still starting up, or a launch is already in flight), and the
    // caller should fall back to the plain detached exec
    function ghostLaunch(command, title, iconName, iconRect, wmClass, base) {
        if (!command || !iconRect)
            return false;

        var source = iconName !== "" ? IconTheme.pathFor(iconName) : "";
        if (source === "" && iconName !== "")
            source = Quickshell.iconPath(iconName, true);
        if (source === "")
            source = Quickshell.iconPath("application-x-executable", true);

        return Launch.launch(command, {
            "title": title,
            "icon": source,
            "rect": iconRect,
            "wmClass": wmClass || "",
            "base": base || "",
            "screen": dockWindow.launcherItem ? dockWindow.launcherItem.hostScreen : null
        });
    }

    function clipGlyph(ent) {
        switch (ent.kind) {
        case "image":
        case "color":
            return "";
        case "url":
            return DockIcons.link;
        case "email":
            return DockIcons.mail;
        case "text":
            return DockIcons.notes;
        }
        return DockIcons.clipboard;
    }

    // clipboard rows are the only removable ones
    function deleteResult(index) {
        var row = resultsModel.get(index);
        if (!row || row.kind !== "clip")
            return;

        Clip.remove(row.payload);
    }

    function runCommand(id) {
        if (id === "wallpaper") {
            dockWindow.openLauncherMode("wallpaper");
        } else if (id === "theme") {
            dockWindow.openLauncherMode("theme");
        } else if (id === "power") {
            dockWindow.menuOpen = false;
            dockWindow.openSession();
        } else if (id === "clipboard") {
            dockWindow.setSearchText(">clip");
        } else if (id === "shuffle") {
            wallpaperShuffle.pick();
            dockWindow.menuOpen = false;
        } else if (id === "keyboard") {
            dockWindow.menuOpen = false;
            Prefs.keyboardRequested();
        } else if (id === "settings") {
            dockWindow.menuOpen = false;
            Prefs.settingsRequested("");
        } else if (id === "widgets") {
            dockWindow.openWidgetPanel();
        } else if (id === "emoji") {
            dockWindow.setSearchText(":");
        } else if (id === "gifs") {
            dockWindow.setSearchText(">gif");
        } else if (id === "run") {
            dockWindow.setSearchText("$");
        } else if (id === "web") {
            dockWindow.setSearchText("?");
        }
    }

    function recordLaunch(name) {
        var counts = usageAdapter.counts || {};
        var key = name.toLowerCase();
        counts[key] = (counts[key] || 0) + 1;
        usageAdapter.counts = counts;
        usageFile.writeAdapter();
        dockWindow.rebuildResults();
    }

    function recordEmojiUse(key) {
        if (!key)
            return;

        // Assign a fresh object: mutating the adapter's own map and writing it
        // back would not notify JsonAdapter, so the file would never update.
        var counts = usageAdapter.emojiCounts || {};
        var next = {};
        for (var k in counts)
            next[k] = counts[k];
        next[key] = (next[key] || 0) + 1;
        usageAdapter.emojiCounts = next;
        usageFile.writeAdapter();
        dockWindow.emojiOrderDirty = true;
        dockWindow.emojiSyncKey = "";
    }

    function recordGifUse(key) {
        if (!key)
            return;

        var counts = usageAdapter.gifCounts || {};
        var next = {};
        for (var k in counts)
            next[k] = counts[k];
        next[key] = (next[key] || 0) + 1;
        usageAdapter.gifCounts = next;
        usageFile.writeAdapter();
        dockWindow.gifOrderDirty = true;
        dockWindow.gifSyncKey = "";
    }

    // A Workshop scene's picker row is skwd:we:<id>, while skwd can report its
    // applied path as a preview.jpg inside the same workshop folder (or its
    // video file). Exact string equality then misses the row even though it is
    // the same wallpaper; compare the Workshop id as a second chance.
    function sameWallpaperPath(a, b) {
        const pa = String(a || "");
        const pb = String(b || "");
        if (pa === pb)
            return pa !== "";
        const ia = SkwdWall.workshopIdFor(pa);
        return ia !== "" && ia === SkwdWall.workshopIdFor(pb);
    }

    // a live wallpaper is the video, not the frame set-wallpaper.sh puts under it
    function currentWallpaperPath() {
        try {
            var p = currentWallFile.text().trim();
            var live = LiveWall.video !== "" ? LiveWall.video : currentLiveFile.text().split("\n")[0].trim();
            if (live.indexOf("skwd:") === 0)
                return live;

            if (p.indexOf("/lucid/live-frames/") === -1)
                return p !== "" ? p : SkwdWall.currentPath;

            return live !== "" ? live : p;
        } catch (e) {
            return SkwdWall.enabled ? SkwdWall.currentPath : "";
        }
    }

    // skwd changed the wallpaper itself (its own picker, helm, a playlist).
    // A path this picker asked for is already on its way through the state
    // files; only an outsider moves the selection.
    function skwdWallpaperChanged() {
        var p = SkwdWall.currentPath;
        if (p === "" || p === dockWindow.appliedWallpaper)
            return ;

        if (dockWindow.requestedWallpapers[p] === true)
            return ;

        dockWindow.requestedWallpapers = {};
        dockWindow.appliedWallpaper = p;
        wallpaperState.current = p;
        if (!dockWindow.menuOpen)
            dockWindow.syncStripToCurrent();
    }

    // a point given as fractions of this window, as fractions of the screen it is on:
    // the window is as wide as the panel, centred, and sits on the bottom edge
    function screenFraction(o) {
        if (!o || o.x < 0 || o.x > 1 || o.y < 0 || o.y > 1 || !dockWindow.screen || dockWindow.screen.width <= 0 || dockWindow.screen.height <= 0)
            return null;

        var sx = ((dockWindow.screen.width - dockWindow.width) / 2 + o.x * dockWindow.width) / dockWindow.screen.width;
        var sy = (dockWindow.screen.height - dockWindow.height + o.y * dockWindow.height) / dockWindow.screen.height;
        if (sx < 0 || sx > 1 || sy < 0 || sy > 1)
            return null;

        return Qt.point(sx, sy);
    }

    // origin: where the picked card sits, as fractions of the window (or nothing);
    // with Settings -> Theme -> Origin on "chosen card" the transition grows from there.
    // WALL_POS counts y from the bottom, set-wallpaper.sh ignores it for other types
    function applyWallpaper(path, origin) {
        if (path === "")
            return;

        // the load-more row is an action, not a wallpaper: keep the picker up
        if (path.indexOf("more:") === 0) {
            RemoteWall.loadMore();
            return ;
        }
        // the fetching placeholder is not selectable as a wallpaper
        if (path.indexOf("status:") === 0)
            return ;

        // a wallhaven result has no local file yet. Download it, then let
        // set-wallpaper.sh do the normal apply/palette pass. A Workshop scene
        // that is not installed opens its Steam page and applies once Steam
        // has finished downloading it.
        if (path.indexOf("wh:") === 0) {
            dockWindow.appliedWallpaper = path;
            wallpaperState.current = path;
            dockWindow.requestedWallpapers[path] = true;
            RemoteWall.applyWallhaven(path.substring(3), Prefs.wallpaperDir);
            return ;
        }
        if (path.indexOf("skwd:we:") === 0 && !SkwdWall.entryForPath(path)) {
            RemoteWall.applySteam(path.substring(8));
            return ;
        }

        dockWindow.appliedWallpaper = path;
        wallpaperState.current = path;
        dockWindow.requestedWallpapers[path] = true;
        var env = [];
        // a scene has no file of its own, and a video's skwd thumbnail is the
        // first frame already cut: hand either to the script as its sampler
        var scene = SkwdWall.entryForPath(path);
        if (scene && scene.thumb !== "" && (SkwdWall.isVirtual(path) || scene.kind === "video"))
            env.push("SKWD_SAMPLE=" + scene.thumb);
        var cmd = [Quickshell.env("HOME") + "/.config/hypr/scripts/wallpaper/set-wallpaper.sh", path];
        var pos = dockWindow.screenFraction(origin);
        if (Prefs.wallTransOrigin === "card" && pos)
            env.push("WALL_POS=" + pos.x.toFixed(3) + "," + (1 - pos.y).toFixed(3));
        if (env.length > 0)
            cmd = ["env"].concat(env).concat(cmd);

        Quickshell.execDetached(cmd);
    }

    function localThumbFor(path) {
        return dockWindow.localThumbPaths[path] || "";
    }

    // The picker's search key: readable name, its word form (so "cat girl"
    // finds "cat-girl") and any tags. Built once when the library is read, not
    // rebuilt from every row on every keystroke.
    function wallpaperSearchKey(name, tags) {
        const n = String(name || "");
        const t = Array.isArray(tags) ? tags.join(" ") : String(tags || "");
        return (n + " " + n.replace(/[-_\s]+/g, " ") + " " + t).toLowerCase().replace(/[-_\s]+/g, " ").trim();
    }

    // wallpaper-thumbs.sh ships the Wallhaven sidecar tags as JSON; skwd ships
    // an array. One reader for both, and a bad sidecar just means no tags.
    function wallpaperTags(value) {
        if (Array.isArray(value))
            return value;
        try {
            const parsed = JSON.parse(String(value || ""));
            return Array.isArray(parsed) ? parsed : [];
        } catch (e) {
            return [];
        }
    }

    // update the two source models in place so the cards keep their delegates
    // and decoded pictures; syncPickerFilter copies the new thumb through
    function applyLocalThumbs() {
        const map = dockWindow.localThumbPaths;
        const meta = dockWindow.localWallpaperMeta;
        const models = [wallpapersModel, liveModel];
        let touched = false;
        for (let m = 0; m < models.length; m++) {
            const model = models[m];
            for (let i = 0; i < model.count; i++) {
                const row = model.get(i);
                const t = map[row.path];
                if (t && row.thumb !== t) {
                    model.setProperty(i, "thumb", t);
                    touched = true;
                }
                const info = meta[row.path];
                if (!info)
                    continue;
                if (info.name !== undefined && info.name !== "" && row.name !== info.name) {
                    model.setProperty(i, "name", info.name);
                    touched = true;
                    row.name = info.name;
                }
                if (info.search !== undefined && row.search !== info.search) {
                    model.setProperty(i, "search", info.search);
                    touched = true;
                }
            }
        }
        if (touched) {
            dockWindow.wallpaperRevision++;
            dockWindow.syncPickerFilter();
        }
    }

    // skwd's library, split the way the picker keeps it: stills in one list,
    // videos and Wallpaper Engine scenes (both moving) in the other.
    function applySkwdLibrary() {
        // the jpg cut for each local file is what the cards should decode;
        // run the folder cutter once per folder/library size
        if (dockWindow.localThumbDir !== Prefs.wallpaperDir || dockWindow.localThumbItems !== SkwdWall.items.length)
            localThumbScan.scan(Prefs.wallpaperDir, SkwdWall.items.length);

        // opening the picker again is not a library change: the 142-row split
        // it would rebuild is already in the two source models
        if (dockWindow.appliedSkwdItems === SkwdWall.items && SkwdWall.items.length > 0) {
            dockWindow.syncPickerFilter();
            return ;
        }
        var pictures = [];
        var videos = [];
        var items = SkwdWall.items || [];
        for (var i = 0; i < items.length; i++) {
            var e = items[i];
            var meta = dockWindow.localWallpaperMeta[e.path] || null;
            var name = meta && meta.name !== undefined && meta.name !== "" ? meta.name : e.name;
            var row = {
                "path": e.path,
                "name": name,
                "thumb": dockWindow.localThumbFor(e.path) || e.thumb,
                "preview": e.preview || "",
                "key": e.key || "",
                "kind": e.kind || "",
                "search": meta && meta.search !== undefined ? meta.search : (e.search || dockWindow.wallpaperSearchKey(name, e.tags))
            };
            if (e.kind === "video" || e.kind === "we")
                videos.push(row);
            else
                pictures.push(row);
        }
        var changed = wallpaperScanner.fill(wallpapersModel, pictures);
        changed = wallpaperScanner.fill(liveModel, videos) || changed;
        dockWindow.appliedSkwdItems = SkwdWall.items;
        dockWindow.syncPickerFilter();
        if (!changed && dockWindow.pickerQuery() === "")
            return ;
        // a download landing must not move the card under the user while the
        // picker is open, but a scan that finishes the opening placement may.
        if (!dockWindow.menuOpen || dockWindow.pickerPlacePending)
            dockWindow.selectPickerForDisplay();
    }

    // the wallpaper on the desktop changed. One the picker asked for earlier can
    // land late (a video's first frame takes ffmpeg a while) while the selection
    // has moved on: that is not news, and following it would pull the selection
    // back. Anything else (a keybind, another tool) moves the picker to it.
    function desktopWallpaperChanged() {
        var p = dockWindow.currentWallpaperPath();
        if (p === "")
            return;

        if (p === dockWindow.appliedWallpaper) {
            dockWindow.requestedWallpapers = {};
            return;
        }
        if (dockWindow.requestedWallpapers[p] === true)
            return;

        dockWindow.requestedWallpapers = {};
        dockWindow.appliedWallpaper = p;
        wallpaperState.current = p;
        if (!dockWindow.menuOpen)
            dockWindow.syncStripToCurrent();
    }

    // the picker's search: a name typed after the prefix narrows the strip, so
    // the copies are what it holds and the source lists stay the scanner's
    function pickerModelFor(mode) {
        // The picker no longer has separate Pictures/Live pages: both kinds
        // share one strip, with videos simply appearing among the pictures.
        return filteredPickerModel;
    }

    // a picture's own name: the last part of its path, without the extension
    function wallpaperName(path) {
        const n = String(path).split("/").pop();
        const dot = n.lastIndexOf(".");
        return dot > 0 ? n.substring(0, dot) : n;
    }

    // only while the picker is up: an app query ("fire") must not leave the
    // strip filtered behind the scenes
    function pickerQuery() {
        // read the raw field through the same functions the mode uses rather
        // than the bound filterQuery: onRawQueryChanged fires before the
        // bindings have caught up, and a stale "" here would skip the web search
        const mode = dockWindow.modeFor(dockWindow.rawQuery);
        if (mode !== "wallpaper" && mode !== "live")
            return "";

        return dockWindow.queryFor(dockWindow.rawQuery).toLowerCase();
    }

    // wallhaven files that are already in the folder should not appear twice:
    // once as the downloaded local picture, once as the web result
    function remoteDownloaded(id) {
        if (id === "")
            return false;

        const needle = "/wallhaven-" + id + ".";
        for (let i = 0; i < wallpapersModel.count; i++) {
            if (wallpapersModel.get(i).path.indexOf(needle) !== -1)
                return true;
        }
        return false;
    }

    // when the selection gets within seven cards of the end, pull the next
    // batch (or the next page if the pool is empty). Cheap guard: loadMore
    // itself no-ops while a request is in flight.
    function maybeLoadMore() {
        if (!dockWindow.pickerMode || !RemoteWall.enabled)
            return ;

        const face = dockWindow.launcherItem;
        if (!face)
            return ;

        const query = dockWindow.pickerQuery();
        const local = dockWindow.pickerLocalCount;

        // No query: latest web results wait until the local list reaches its
        // last card. End/Home and normal stepping both land here.
        if (query === "" && !RemoteWall.latest) {
            if (local > 0 && face.pickerIndex >= local - 1)
                RemoteWall.loadLatest();
            return ;
        }
        if (query !== "" && RemoteWall.query !== query)
            return ;
        if (!RemoteWall.hasMore || RemoteWall.loading)
            return ;

        const count = dockWindow.pickerModel.count;
        if (count > 7 && face.pickerIndex >= count - 8)
            RemoteWall.loadMore();
    }

    // both tabs are kept in step, so the switch beside the picker finds its
    // matches already cut. Moving cards about in place rather than clearing and
    // refilling keeps the delegates (and their thumbnails) for the ones that stay
    function syncPickerFilter() {
        // A row inserted here changes the picker's count, which can move its
        // index, which asks RemoteWall for more, which bumps its revision and
        // calls straight back here - a stack of nested runs, not a filter. Let
        // the run in flight finish and repeat once after it instead.
        if (dockWindow.pickerSyncing) {
            dockWindow.pickerSyncQueued = true;
            return ;
        }
        dockWindow.pickerSyncing = true;
        dockWindow.pickerSyncQueued = false;
        try {
            dockWindow.syncPickerFilterRows();
        } finally {
            dockWindow.pickerSyncing = false;
            if (dockWindow.pickerSyncQueued) {
                dockWindow.pickerSyncQueued = false;
                Qt.callLater(dockWindow.syncPickerFilter);
            }
        }
    }

    // O(n) model refresh. The old in-place reconciliation searched the shown
    // list from k to the end for every wanted row (and did it again for the
    // flat picker model), which is ~n^2 ListModel.get() calls per keystroke.
    // Replacing rows when the length matches and rebuilding otherwise is
    // linear; the ListModel keeps the row delegates alive either way.
    function syncModelRows(model, rows) {
        if (model.count === rows.length) {
            for (let i = 0; i < rows.length; i++)
                model.set(i, rows[i]);
            return ;
        }
        model.clear();
        for (let i = 0; i < rows.length; i++)
            model.append(rows[i]);
    }

    function syncPickerFilterRows() {
        const query = dockWindow.pickerQuery();
        // the picker's own field is the web search too: local matches stay in
        // front, the two web sources are asked in the background and appended
        // below them once they answer
        if (RemoteWall.enabled && query !== "")
            RemoteWall.search(query);
        else if (!(query === "" && RemoteWall.latest))
            RemoteWall.clear();

        const key = query + "|" + wallpapersModel.count + "|" + liveModel.count + "|" + dockWindow.wallpaperRevision + "|" + RemoteWall.revision + "|" + (RemoteWall.loading ? 1 : 0) + "|" + (RemoteWall.latest ? 1 : 0);
        if (key === dockWindow.pickerSyncKey)
            return ;

        dockWindow.pickerSyncKey = key;
        // the query and each row's key use the same word form, so "cat girl"
        // finds "cat-girl" and tags count without touching the file name
        const needle = query.replace(/[-_\s]+/g, " ").trim();
        const tabs = [[wallpapersModel, filteredWallpapersModel], [liveModel, filteredLiveModel]];
        for (let t = 0; t < tabs.length; t++) {
            const source = tabs[t][0];
            const shown = tabs[t][1];
            const wanted = [];
            for (let i = 0; i < source.count; i++) {
                const e = source.get(i);
                const name = e.name !== undefined && e.name !== "" ? e.name : dockWindow.wallpaperName(e.path);
                const hay = e.search !== undefined ? e.search : dockWindow.wallpaperSearchKey(name, e.tags);
                if (needle === "" || hay.indexOf(needle) !== -1)
                    wanted.push({
                    "path": e.path,
                    "name": name,
                    "thumb": e.thumb,
                    "preview": e.preview || "",
                    "key": e.key || "",
                    "kind": e.kind || ""
                });
            }
            dockWindow.syncModelRows(shown, wanted);
        }

        // one flat list for the picker: pictures first, then videos, both
        // narrowed by the same query. syncModelRows replaces rows in place when
        // the length matches, so the common one-character narrowing keeps its
        // cards; a different length is a linear clear+append, never an n^2
        // search through the ListModel.
        const flat = [];
        for (let p = 0; p < filteredWallpapersModel.count; p++) {
            const e = filteredWallpapersModel.get(p);
            flat.push({
                "path": e.path,
                "name": e.name,
                "thumb": e.thumb,
                "preview": e.preview || "",
                "key": e.key || "",
                "kind": e.kind || "",
                "tab": "wallpaper"
            });
        }
        for (let v = 0; v < filteredLiveModel.count; v++) {
            const e = filteredLiveModel.get(v);
            flat.push({
                "path": e.path,
                "name": e.name,
                "thumb": e.thumb,
                "preview": e.preview || "",
                "key": e.key || "",
                "kind": e.kind || "",
                "tab": "live"
            });
        }

        // web results, after the local matches. Their path is virtual and
        // their thumb is a URL; the card media handles both. A downloaded
        // wallhaven image is skipped (it is already in the local list), and a
        // Workshop scene that is already installed is skipped by path.
        const showRemote = (query !== "" && RemoteWall.query === query) || (query === "" && RemoteWall.latest);
        if (showRemote) {
            const seen = {};
            const seenKeys = {};
            for (let s = 0; s < flat.length; s++) {
                const row = flat[s];
                seen[row.path] = true;
                if (row.key !== "")
                    seenKeys[row.key] = true;
            }

            const remote = RemoteWall.items || [];
            for (let r = 0; r < remote.length; r++) {
                const e = remote[r];
                if (e.path === "" || e.thumb === "" || seen[e.path])
                    continue;
                // a video's local path is its file, while the remote item is
                // skwd:we:<id>; the library key is what they share
                if (e.key !== "" && seenKeys[e.key])
                    continue;
                if (e.kind === "wallhaven" && dockWindow.remoteDownloaded(e.key))
                    continue;
                seen[e.path] = true;
                if (e.key !== "")
                    seenKeys[e.key] = true;
                flat.push({
                    "path": e.path,
                    "name": e.name || e.key || "",
                    "thumb": e.thumb,
                    "preview": e.preview || "",
                    "key": e.key || "",
                    "kind": e.kind || "static",
                    "tab": e.kind === "steam" ? "live" : "wallpaper"
                });
            }
            if (RemoteWall.hasMore && !RemoteWall.loading)
                flat.push({
                    "path": "more:remote",
                    "name": Tr.t("Load more results"),
                    "thumb": "",
                    "preview": "",
                    "key": "",
                    "kind": "more",
                    "tab": "wallpaper"
                });
            // the fetching state occupies a card slot, not a floating pill:
            // with no results it is the empty state, with results it is the
            // next preview that is on its way
            if (RemoteWall.loading)
                flat.push({
                    "path": "status:remote",
                    "name": RemoteWall.items.length === 0 ? Tr.t("Searching") : Tr.t("Loading more"),
                    "thumb": "",
                    "preview": "",
                    "key": "",
                    "kind": "status",
                    "tab": "wallpaper"
                });
        }

        dockWindow.syncModelRows(filteredPickerModel, flat);
    }

    // where the strip sits: with a query up the first match, otherwise the
    // picture on the desktop. The strip's model re-attaches as the picker
    // fades in and a ListView starts at its first card again, so this runs
    // once more when it is actually showing.
    function pickerIndexForApplied() {
        const model = dockWindow.pickerModel;
        const wants = [];
        function add(p) {
            if (p && p !== "" && wants.indexOf(p) === -1)
                wants.push(p);
        }
        add(dockWindow.appliedWallpaper);
        add(dockWindow.currentWallpaperPath());
        add(SkwdWall.currentPath);
        add(LiveWall.video);
        for (let w = 0; w < wants.length; w++) {
            for (let i = 0; i < model.count; i++) {
                if (dockWindow.sameWallpaperPath(model.get(i).path, wants[w]))
                    return i;
            }
        }
        return -1;
    }

    function selectPickerForDisplay() {
        if (!dockWindow.pickerMode || !dockWindow.launcherItem)
            return ;

        const model = dockWindow.pickerModel;
        if (model.count === 0)
            return ;

        let idx = 0;
        if (dockWindow.pickerQuery() === "") {
            const at = dockWindow.pickerIndexForApplied();
            idx = at >= 0 ? at : 0;
        }
        const strip = dockWindow.launcherItem.wallStrip;
        dockWindow.pickerPlacePending = false;
        if (strip && strip.currentIndex === idx)
            return ;

        dockWindow.launcherItem.setWallpaperIndex(idx);
    }

    function syncStripToCurrent(orFirst) {
        // wallpaperState.current is the palette sample for a scene/video, so
        // prefer the exact path the picker applied or skwd reports; the helper
        // also tries the Workshop id and skwd's own current path.
        const i = dockWindow.pickerIndexForApplied();
        if (i >= 0) {
            dockWindow.pickerPlacePending = false;
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.setWallpaperIndex(i);

            return;
        }
        // not in this tab: the index left from the other one may not even exist here
        if (orFirst && dockWindow.launcherItem)
            dockWindow.launcherItem.setWallpaperIndex(0);
    }

    function findWorkshopPath(id) {
        const models = [liveModel, wallpapersModel, dockWindow.pickerModel, filteredLiveModel, filteredWallpapersModel, filteredPickerModel];
        for (let m = 0; m < models.length; m++) {
            const model = models[m];
            if (!model)
                continue;
            for (let i = 0; i < model.count; i++) {
                const p = model.get(i).path;
                if (SkwdWall.workshopIdFor(p) === id)
                    return p;
            }
        }
        return "";
    }

    function removeWorkshopItem(id) {
        if (id === "" || workshopRemove.running)
            return ;

        // the card goes as soon as Delete is pressed; the Steam unsubscribe
        // behind it can take seconds and must not hold the picker's UI hostage
        workshopRemove.dropped = true;
        dockWindow.dropWorkshopRow(id);
        workshopRemove.workshopId = id;
        workshopRemove.running = true;
    }

    function dropWorkshopRow(id) {
        const path = dockWindow.findWorkshopPath(id);
        if (path !== "") {
            dockWindow.dropWallpaperRow(path);
            return ;
        }

        const models = [wallpapersModel, filteredWallpapersModel, liveModel, filteredLiveModel, filteredPickerModel];
        for (let m = 0; m < models.length; m++) {
            const model = models[m];
            for (let i = model.count - 1; i >= 0; i--) {
                if (SkwdWall.workshopIdFor(model.get(i).path) === id)
                    model.remove(i, 1);
            }
        }
        dockWindow.wallpaperRevision++;
    }

    // Delete on the picker: drop just that row from the source and filtered
    // models at once, then move the file to the XDG trash in the background.
    // No folder rescan, so the other cards, their thumbnails and the selection
    // stay exactly where they are; if the trash refuses, the row comes back.
    // Ctrl+Z restores the last one from the trash and puts the row back.
    function deleteWallpaper(path) {
        if (path === "" || wallpaperTrash.running || wallpaperTrashList.running || wallpaperRestore.running)
            return ;

        // Delete in the picker is already deliberate. Settings' tile asks
        // first (its action goes straight to removeWorkshopItem), while the
        // picker key must not raise a dialog on a hidden Settings window.
        // A search result that was never downloaded has nothing local to remove.
        const workshopId = SkwdWall.workshopIdFor(path);
        if (workshopId !== "") {
            if (workshopRemove.running || !SkwdWall.entryForPath(path))
                return ;
            dockWindow.removeWorkshopItem(workshopId);
            return ;
        }

        // a web result that has not been downloaded has no local row to remove
        if (SkwdWall.isVirtual(path) || path.indexOf("wh:") === 0 || path.indexOf("more:") === 0 || path.indexOf("status:") === 0)
            return ;

        const tab = LiveWall.isVideo(path) ? "live" : "wallpaper";
        const source = tab === "live" ? liveModel : wallpapersModel;
        const shown = dockWindow.pickerModel;
        let rec = null;
        let sourceIndex = -1;
        let pickerIndex = -1;
        for (let i = 0; i < source.count; i++) {
            if (source.get(i).path === path) {
                const e = source.get(i);
                rec = {
                    "path": e.path,
                    "name": e.name,
                    "thumb": e.thumb,
                    "preview": e.preview || "",
                    "key": e.key || "",
                    "kind": e.kind || "",
                    "tab": tab
                };
                sourceIndex = i;
                break;
            }
        }
        for (let i = 0; i < shown.count; i++) {
            if (shown.get(i).path === path) {
                if (!rec) {
                    const e = shown.get(i);
                    rec = {
                        "path": e.path,
                        "name": e.name,
                        "thumb": e.thumb,
                        "preview": e.preview || "",
                        "key": e.key || "",
                        "kind": e.kind || "",
                        "tab": tab
                    };
                }
                pickerIndex = i;
                break;
            }
        }
        if (!rec)
            return ;

        rec.sourceIndex = sourceIndex;
        rec.pickerIndex = pickerIndex;
        wallpaperTrash.record = rec;
        wallpaperTrash.path = path;
        // the card is gone from the picker now, not when gio answers: a big
        // picture over a slow mount must not leave a deleted card on screen
        dockWindow.dropWallpaperRow(path);
        wallpaperTrash.running = true;
    }

    function dropWallpaperRow(path) {
        const picker = dockWindow.pickerModel;
        const strip = dockWindow.launcherItem ? dockWindow.launcherItem.wallStrip : null;
        const oldIndex = strip ? strip.currentIndex : -1;
        let delIndex = -1;
        for (let i = 0; i < picker.count; i++) {
            if (picker.get(i).path === path) {
                delIndex = i;
                break;
            }
        }

        const models = [wallpapersModel, filteredWallpapersModel, liveModel, filteredLiveModel, filteredPickerModel];
        for (let m = 0; m < models.length; m++) {
            const model = models[m];
            for (let j = model.count - 1; j >= 0; j--) {
                if (model.get(j).path === path)
                    model.remove(j, 1);
            }
        }
        dockWindow.wallpaperRevision++;
        if (strip)
            strip.hoveredIndex = -1;

        if (delIndex < 0 || !strip || picker.count === 0)
            return ;

        // the row after the removed one takes its place; anything before the
        // selection shifts back by one so the same wallpaper stays selected
        let next = oldIndex;
        if (delIndex < oldIndex)
            next = oldIndex - 1;
        else if (delIndex === oldIndex)
            next = Math.min(oldIndex, picker.count - 1);

        dockWindow.launcherItem.setWallpaperIndex(Math.max(0, Math.min(picker.count - 1, next)));
    }

    function insertWallpaperRow(model, at, rec) {
        for (let i = 0; i < model.count; i++) {
            if (model.get(i).path === rec.path)
                return i;
        }
        const index = Math.max(0, Math.min(model.count, at));
        model.insert(index, {
            "path": rec.path,
            "name": rec.name,
            "thumb": rec.thumb,
            "preview": rec.preview || "",
            "key": rec.key || "",
            "kind": rec.kind || ""
        });
        dockWindow.wallpaperRevision++;
        return index;
    }

    function dropUndoRecord(rec) {
        const stack = dockWindow.wallpaperUndo.slice();
        const at = stack.lastIndexOf(rec);
        if (at >= 0)
            stack.splice(at, 1);
        dockWindow.wallpaperUndo = stack;
    }

    function finishWallpaperUndo(rec) {
        const source = rec.tab === "live" ? liveModel : wallpapersModel;
        const shown = rec.tab === "live" ? filteredLiveModel : filteredWallpapersModel;
        dockWindow.insertWallpaperRow(source, rec.sourceIndex, rec);
        dockWindow.insertWallpaperRow(shown, rec.pickerIndex, rec);
        const at = dockWindow.insertWallpaperRow(filteredPickerModel, rec.pickerIndex, rec);
        dockWindow.dropUndoRecord(rec);
        if (dockWindow.launcherItem && dockWindow.pickerMode)
            dockWindow.launcherItem.setWallpaperIndex(at);
    }

    function undoDeleteWallpaper() {
        if (wallpaperTrash.running || wallpaperTrashList.running || wallpaperRestore.running) {
            dockWindow.undoAfterTrash = true;
            return true;
        }
        if (dockWindow.wallpaperUndo.length === 0)
            return false;

        const stack = dockWindow.wallpaperUndo.slice();
        wallpaperRestore.record = stack[stack.length - 1];
        wallpaperRestore.running = true;
        return true;
    }

    function switchTheme(id) {
        // built from one colour rather than from a picture, so the wallpaper
        // stays as it is and there is no folder to look in
        if (id === "colour") {
            Quickshell.execDetached(["sh", "-c", "echo colour > \"$0/.cache/current_theme\" && \"$0/.config/lucid/apply-colour.sh\"", Quickshell.env("HOME")]);
            dockWindow.menuOpen = false;
            return ;
        }
        themeSwitchProbe.pendingId = id;
        themeSwitchProbe.command = ["sh", "-c", "d=\"" + Prefs.wallpaperDirFor(id) + "\"; " + "[ -d \"$d\" ] && find \"$d\" -maxdepth 1 -type f \\( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' \\) | sort | head -n1; true"];
        themeSwitchProbe.running = true;
        dockWindow.menuOpen = false;
    }

    function openWidgetPanel() {
        dockWindow.menuOpen = false;
        Widgets.openPanel(dockWindow.screen ? dockWindow.screen.name : "");
    }

    function openSession() {
        Quickshell.execDetached(["qs", "ipc", "call", "session", "open"]);
    }

    function loadAppsFromDisk() {
        var apps = null;
        try {
            var raw = pinnedFile.text();
            if (raw && raw.trim() !== "") {
                var parsed = JSON.parse(raw);
                apps = parsed.pinnedApps;
            }
        } catch (e) {
            console.warn("pinned.json parse failed, falling back to defaults:", e);
        }
        if (!apps || apps.length === 0)
            apps = pinnedAdapter.pinnedApps;

        appListModel.clear();
        for (var i = 0; i < apps.length; i++) {
            var a = apps[i];
            appListModel.append({
                "appKey": a.appKey,
                "iconName": a.iconName,
                "command": a.command,
                "appId": a.appId,
                "displayName": a.name || a.appId || a.appKey,
                "justAdded": false
            });
        }
    }

    function persistOrder() {
        var arr = [];
        for (var i = 0; i < appListModel.count; i++) {
            var item = appListModel.get(i);
            arr.push({
                "appKey": item.appKey,
                "iconName": item.iconName,
                "command": item.command,
                "appId": item.appId,
                "name": item.displayName
            });
        }
        pinnedAdapter.pinnedApps = arr;
    }

    function removePinnedAt(index) {
        if (index < 0 || index >= appListModel.count)
            return;

        appListModel.remove(index, 1);
        dockWindow.persistOrder();
        dockWindow.syncRunningApps();
    }

    function focusCommand(cls) {
        return "hyprctl eval 'local w=nil for i,win in pairs(hl.get_windows()) do if win.class==\"" + cls + "\" then w=win end end if w then hl.dispatch(hl.dsp.focus({window=w})) end'";
    }

    function pinRunningApp(cls, index) {
        var entry = dockWindow.entryForClass(cls);
        if (entry) {
            dockWindow.addPinned(cls, entry.iconName, entry.command, entry.name, index);
            return;
        }
        pinLookup.pendingClass = cls;
        pinLookup.pendingIndex = index === undefined ? -1 : index;
        pinLookup.command = ["sh", "-c", "dirs=\"$HOME/.local/share/applications /usr/share/applications /var/lib/snapd/desktop/applications /var/lib/flatpak/exports/share/applications\"; " + "f=''; " + "for d in $dirs; do m=$(grep -lis \"StartupWMClass=" + cls + "\" \"$d\"/*.desktop 2>/dev/null | head -n1); [ -n \"$m\" ] && f=\"$m\" && break; done; " + "if [ -z \"$f\" ]; then for d in $dirs; do [ -f \"$d/" + cls + ".desktop\" ] && f=\"$d/" + cls + ".desktop\" && break; done; fi; " + "if [ -f \"$f\" ]; then grep '^Exec=' \"$f\" | head -n1 | cut -d= -f2- | sed 's/ %[a-zA-Z]//g'; fi"];
        pinLookup.running = true;
    }

    function addPinned(cls, iconName, command, name, index) {
        if (command === "")
            return false;

        var dupe = dockWindow.pinnedCommands[command];
        if (dupe !== undefined) {
            dockWindow.bumpPinned(dupe);
            return false;
        }
        var at = (index === undefined || index < 0 || index > appListModel.count) ? appListModel.count : index;
        appListModel.insert(at, {
            "appKey": "pinned-" + cls.toLowerCase() + "-" + Date.now() + "-" + at,
            "iconName": iconName !== "" ? iconName : cls,
            "command": command,
            "appId": cls,
            "displayName": name !== "" ? name : cls,
            "justAdded": true
        });
        dockWindow.persistOrder();
        for (var k = runningAppsModel.count - 1; k >= 0; k--) {
            if (runningAppsModel.get(k).appId === cls) {
                runningAppsModel.remove(k, 1);
                break;
            }
        }
        return true;
    }

    function bumpPinned(index) {
        pinnedRow.bump(index);
    }

    readonly property bool pointerOnDock: shellHover.hovered && !dockWindow.menuOpen

    readonly property int pinDropIndex: {
        if (runningRow.pinDragCenter < 0)
            return -1;

        var lx = pinnedRow.mapFromItem(null, runningRow.pinDragCenter, 0).x;
        return Math.max(0, Math.min(appListModel.count, Math.round(lx / dockWindow.slotPitch)));
    }
    property bool pinArmed: false

    // the slot an armed icon opens counts as pinned row, so opening it can't disarm the icon
    function updatePinArm() {
        if (runningRow.pinDragCenter < 0) {
            dockWindow.pinArmed = false;
            return;
        }
        var lx = pinnedRow.mapFromItem(null, runningRow.pinDragCenter, 0).x;
        var slots = appListModel.count + (dockWindow.pinArmed ? 1 : 0);
        dockWindow.pinArmed = lx < slots * dockWindow.slotPitch;
    }

    function shQuote(v) {
        return "'" + v.split("'").join("'\\''") + "'";
    }

    function localPaths(urls) {
        var out = [];
        for (var i = 0; i < urls.length; i++) {
            var u = urls[i].toString();
            if (u.indexOf("file://") !== 0)
                continue;

            try {
                out.push(decodeURIComponent(u.substring(7)));
            } catch (e) {
                out.push(u.substring(7));
            }
        }
        return out;
    }

    function pinDroppedPaths(paths, index) {
        var unresolved = [];
        var at = index;
        for (var i = 0; i < paths.length; i++) {
            var path = paths[i];
            if (path.length > 8 && path.substring(path.length - 8) === ".desktop") {
                var base = path.substring(path.lastIndexOf("/") + 1, path.length - 8).toLowerCase();
                var entry = dockWindow.desktopIndex[base];
                if (entry) {
                    if (dockWindow.addPinned(entry.wmClass !== "" ? entry.wmClass : entry.base, entry.iconName, entry.command, entry.name, at) && at >= 0)
                        at += 1;

                    continue;
                }
            }
            unresolved.push(path);
        }
        if (unresolved.length === 0)
            return;

        dropResolver.resolve(unresolved, at);
    }

    function unpinApp(appId) {
        for (var i = appListModel.count - 1; i >= 0; i--) {
            if (appListModel.get(i).appId.toLowerCase() === appId.toLowerCase()) {
                dockWindow.removePinnedAt(i);
                return;
            }
        }
    }

    function syncRunningApps() {
        var seen = {};
        var pinned = dockWindow.pinnedAppIds;
        if (!Prefs.dockShowRunning) {
            runningAppsModel.clear();
            return;
        }
        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var cls = dockWindow.clientsData[i].class;
            if (!cls || cls === "")
                continue;

            var key = cls.toLowerCase();
            if (pinned[key] || seen[key])
                continue;

            seen[key] = true;
            var existingIdx = -1;
            for (var j = 0; j < runningAppsModel.count; j++) {
                if (runningAppsModel.get(j).appId.toLowerCase() === key) {
                    existingIdx = j;
                    break;
                }
            }
            if (existingIdx !== -1)
                continue;

            var entry = dockWindow.entryForClass(cls);
            runningAppsModel.append({
                "appKey": "running-" + key,
                "iconName": entry ? entry.iconName : cls,
                "command": entry ? entry.command : dockWindow.focusCommand(cls),
                "appId": cls,
                "displayName": entry ? entry.name : cls,
                "justAdded": true
            });
        }
        for (var k = runningAppsModel.count - 1; k >= 0; k--) {
            if (!seen[runningAppsModel.get(k).appId.toLowerCase()])
                runningAppsModel.remove(k, 1);

        }
    }

    function openStackPopup(item, appId, iconName, launchCommand) {
        if (stackPopup.popupVisible && stackPopup.appId.toLowerCase() === appId.toLowerCase()) {
            stackPopup.popupVisible = false;
            return;
        }
        var localPos = item.mapToItem(null, 0, 0);
        var groups = {};
        var order = [];
        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var c = dockWindow.clientsData[i];
            if (!c.class || c.class.toLowerCase() !== appId.toLowerCase() || !c.workspace)
                continue;

            var ws = c.workspace.id;
            if (!groups[ws]) {
                groups[ws] = [];
                order.push(ws);
            }
            groups[ws].push(c);
        }
        var arr = [];
        for (var o = 0; o < order.length; o++) arr.push({
            "workspaceId": order[o],
            "workspaceName": groups[order[o]][0].workspace.name || "",
            "count": groups[order[o]].length,
            "address": groups[order[o]][0].address
        });
        stackPopup.groups = arr;
        stackPopup.iconName = iconName;
        stackPopup.appId = appId;
        stackPopup.launchCommand = launchCommand;
        stackPopup.anchorLocalX = localPos.x + item.width / 2;
        stackPopup.anchorLocalY = localPos.y;
        stackPopup.popupVisible = true;
    }

    function openContextMenu(item, appId, isPinned, command) {
        var count = 0;
        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var c = dockWindow.clientsData[i];
            if (c.class && c.class.toLowerCase() === appId.toLowerCase())
                count++;

        }
        contextMenu.openFor(item, appId, isPinned, command, count);
    }

    function handleContextAction(id) {
        var appId = contextMenu.appId;
        if (id === "pin")
            dockWindow.pinRunningApp(appId);
        else if (id === "unpin")
            dockWindow.unpinApp(appId);
        else if (id === "newWindow" && contextMenu.command !== "")
            dockWindow.launchDetached(contextMenu.command);
        else if (id === "close")
            dockWindow.closeAppWindows(appId, false);
        else if (id === "closeAll")
            dockWindow.closeAppWindows(appId, true);
    }

    function closeAppWindows(appId, all) {
        var addrs = [];
        for (var i = 0; i < dockWindow.clientsData.length; i++) {
            var c = dockWindow.clientsData[i];
            if (c.class && c.class.toLowerCase() === appId.toLowerCase() && c.address)
                addrs.push(c.address);

        }
        var targets = all ? addrs : addrs.slice(0, 1);
        for (var j = 0; j < targets.length; j++) Hyprland.dispatch("hl.dsp.window.close({window='address:" + targets[j] + "'})");
    }

    // off for a beat when displays change, so a surface torn down with an
    // unplugged one is remapped rather than staying gone until a reload
    visible: Monitors.surfacesUp && !dockWindow.launcherOnly
    margins.bottom: 0
    exclusiveZone: (!Prefs.loaded || dockWindow.launcherOnly || !Prefs.dockEnabled || Prefs.dockAutoHide) ? 0 : (shell.implicitHeight + Prefs.effectiveDockBottomMargin + Prefs.shellGap)
    WlrLayershell.keyboardFocus: (!dockWindow.launcherOnly && dockWindow.menuOpen) ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None
    WlrLayershell.layer: dockWindow.menuOpen ? WlrLayer.Overlay : WlrLayer.Top
    color: "transparent"
    implicitWidth: Math.max(dockWindow.maxDockWidth, dockWindow.menuWidth)
    implicitHeight: dockWindow.menuMaxHeight + dockWindow.dragHeadroom

    anchors {
        bottom: true
    }

    Component.onCompleted: {
        dockWindow.loadAppsFromDisk();
        dockWindow.appliedWallpaper = dockWindow.currentWallpaperPath();
        if (dockWindow.appliedWallpaper === "")
            dockWindow.applyWallpaper(dockWindow.fallbackWallpaper);

        appScanner.running = true;
        dockWindow.syncRunningNames();
        if (Prefs.loaded)
            wallpaperScanner.scan(false);

        launcherWarmTimer.start();
        dockWindow.seam = dockWindow.splitWanted ? 1 : 0;
    }

    Connections {
        function onThemeChangeRequested(id) {
            dockWindow.switchTheme(id);
        }

        function onWallpapersChanged() {
            wallpaperScanner.scan();
        }

        function onWallpaperDirChanged() {
            wallpaperScanner.scan(false);
        }

        // the videos are only listed while live wallpapers are on, and the Live
        // tab goes with them
        function onLiveWallpapersChanged() {
            wallpaperScanner.scan(false);
            if (!Prefs.liveWallpapers && dockWindow.mode === "live")
                dockWindow.setSearchText(">wallpaper", true);

        }

        // switching the engine swaps the library the picker is looking at
        function onSkwdWallChanged() {
            wallpaperScanner.scan(false);
        }

        // the strip's cards and thumbnails are ready before it first opens
        function onLoadedChanged() {
            if (Prefs.loaded)
                wallpaperScanner.scan(false);

        }

        function onDockShowRunningChanged() {
            dockWindow.syncRunningApps();
        }

        function onPinnedResetRequested() {
            appListModel.clear();
            var defaults = pinnedAdapter.pinnedApps;
            for (var i = 0; i < defaults.length; i++) {
                var a = defaults[i];
                appListModel.append({
                    "appKey": a.appKey,
                    "iconName": a.iconName,
                    "command": a.command,
                    "appId": a.appId,
                    "displayName": a.name || a.appId || a.appKey,
                    "justAdded": false
                });
            }
            dockWindow.persistOrder();
            dockWindow.syncRunningApps();
        }

        target: Prefs
    }

    // skwd's library and current scene, once its daemon has answered
    Connections {
        function onItemsChanged() {
            if (!SkwdWall.enabled)
                return ;

            if (SkwdWall.loaded && SkwdWall.items.length === 0)
                wallpaperScanner.scan(false);
            else
                dockWindow.applySkwdLibrary();
        }

        function onListingFailed() {
            if (SkwdWall.enabled)
                wallpaperScanner.scan(false);

        }

        function onProbedChanged() {
            // skwd is not available (or its switch is off): the folder scanner
            // is the backend, and it was waiting for this answer
            if (!SkwdWall.enabled)
                wallpaperScanner.scan(false);

        }

        function onCurrentPathChanged() {
            if (SkwdWall.enabled)
                dockWindow.skwdWallpaperChanged();

        }

        target: SkwdWall
    }

    // web results arrived (or a page was appended): rebuild the picker's flat
    // model with them. Only a picker that was empty is moved; appending a page
    // must not yank the selection back to the first card.
    Connections {
        function onRevisionChanged() {
            if (!dockWindow.pickerMode)
                return ;

            const face = dockWindow.launcherItem;
            // the picker model is cleared and refilled by syncPickerFilter;
            // remember the real card under the selection so a batch/latest
            // arrival does not throw the user back to the first wallpaper
            let keepPath = "";
            if (face && face.pickerIndex >= 0) {
                for (let i = Math.min(face.pickerIndex, dockWindow.pickerModel.count - 1); i >= 0; i--) {
                    const p = dockWindow.pickerModel.get(i).path;
                    if (p !== "" && p.indexOf("status:") !== 0 && p.indexOf("more:") !== 0) {
                        keepPath = p;
                        break;
                    }
                }
            }

            const had = dockWindow.pickerModel.count;
            dockWindow.syncPickerFilter();

            if (keepPath !== "") {
                for (let j = 0; j < dockWindow.pickerModel.count; j++) {
                    if (dockWindow.pickerModel.get(j).path === keepPath) {
                        face.setWallpaperIndex(j);
                        Qt.callLater(dockWindow.maybeLoadMore);
                        return ;
                    }
                }
            }

            if (had === 0 && dockWindow.pickerModel.count > 0)
                dockWindow.selectPickerForDisplay();
            else
                Qt.callLater(dockWindow.maybeLoadMore);
        }

        // A downloaded wallpaper never closes the picker: only activating a
        // local one does. The card keeps its finished/failed state and the
        // user closes the picker when they are ready.

        target: RemoteWall
    }

    // The wallpaper strip takes its model as it is built, and the picker only
    // exists while its tab is up: a selection made before that would be lost
    // when the cards arrive (a ListView starts at its first one). Put it back
    // once the picker is showing.
    Connections {
        target: dockWindow.launcherItem

        function onDisplayModeChanged() {
            if (!dockWindow.launcherItem || !dockWindow.pickerMode)
                return ;

            Qt.callLater(function() {
                dockWindow.selectPickerForDisplay();
            });
        }

        function onPickerIndexChanged() {
            dockWindow.maybeLoadMore();
        }

    }

    IpcHandler {
        target: "launcher"

        function toggle(): void {
            if (!dockWindow.menuOpen) {
                dockWindow.pinnedMode = "apps";
                dockWindow.setSearchText("");
            }

            dockWindow.aimLauncher();
            dockWindow.menuOpen = !dockWindow.menuOpen;
        }

        function open(): void {
            dockWindow.openLauncher("");
        }

        function close(): void {
            dockWindow.menuOpen = false;
        }

        // keyboard-free control for tests: Return on the current selection
        function accept(): string {
            if (!dockWindow.menuOpen || !dockWindow.launcherItem)
                return "closed";

            dockWindow.launcherItem.submit();
            return "accepted";
        }

        // the hidden-applications list, by desktop file id, for scripting the
        // same thing the row's button and the settings page do
        function hide(id: string): string {
            if (id === "")
                return "usage: hide <desktop-file-id>";

            Prefs.setLauncherHidden(id, true);
            return "hidden: " + id;
        }

        function unhide(id: string): string {
            if (id === "")
                return "usage: unhide <desktop-file-id>";

            Prefs.setLauncherHidden(id, false);
            return "shown: " + id;
        }

        function hidden(): string {
            return Prefs.hiddenLauncherApps.join("\n");
        }

        // where the picker currently sits, for scripting a check of the
        // "opens on the active wallpaper" behaviour
        function picker(): string {
            const strip = dockWindow.launcherItem ? dockWindow.launcherItem.wallStrip : null;
            const idx = strip ? strip.currentIndex : -1;
            const model = dockWindow.pickerModel;
            const path = model && idx >= 0 && idx < model.count ? model.get(idx).path : "";
            const found = dockWindow.pickerIndexForApplied();
            return JSON.stringify({
                "found": found,
                "mode": dockWindow.mode,
                "open": dockWindow.menuOpen,
                "index": idx,
                "path": path,
                "applied": dockWindow.appliedWallpaper,
                "programmatic": dockWindow.launcherItem ? dockWindow.launcherItem.pickerIndex : -1
            });
        }

        function wallpaper(): void {
            dockWindow.selectMode("wallpaper");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

        function live(): void {
            dockWindow.selectMode("live");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }


        function theme(): void {
            dockWindow.selectMode("theme");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

        // qs ipc call launcher power: the full-screen session screen
        function power(): void {
            dockWindow.menuOpen = false;
            dockWindow.openSession();
        }

        function emoji(): void {
            dockWindow.selectMode("emoji");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

        function gifs(): void {
            dockWindow.selectMode("gifs");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

        // a second call closes it, so one key both opens and dismisses it
        function clipboard(): void {
            if (dockWindow.menuOpen && dockWindow.mode === "clipboard") {
                dockWindow.menuOpen = false;
            } else {
                dockWindow.selectMode("clipboard");
                dockWindow.aimLauncher();
                dockWindow.menuOpen = true;
            }
        }

        function translate(): void {
            if (dockWindow.menuOpen && dockWindow.mode === "translate")
                dockWindow.menuOpen = false;
            else
                dockWindow.openTranslate(true);
        }

        function translateAsk(text: string): string {
            dockWindow.openTranslate();
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.submitTranslate(text);
            return "sent";
        }

        function translateLanguage(code: string): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.translateLanguage(code);
            return code;
        }

        // keyboard-free control for tests: Arrow Down's effect, then Tab's
        function translateActivate(): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.activateTranslateLanguage();
            return "activated";
        }

        function translateCycle(delta: int): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.cycleTranslateLanguage(delta);
            return "cycled";
        }

        function translateTab(delta: int): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.cycleMode(delta);
            return "tab";
        }

        function translateTabs(): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.focusModeTabs();
            return "tabs";
        }

        function translateType(text: string): string {
            if (dockWindow.launcherItem)
                dockWindow.launcherItem.typeIntoInput(text);
            return "typed";
        }

        function translateStatus(): string {
            return JSON.stringify({
                "open": dockWindow.menuOpen,
                "mode": dockWindow.mode,
                "query": dockWindow.rawQuery,
                "tabsFocused": dockWindow.launcherItem ? dockWindow.launcherItem.tabsFocused : false,
                "pane": dockWindow.launcherItem ? dockWindow.launcherItem.translateStatus() : ""
            });
        }

        function blur(): void {
            dockWindow.menuOpen = false;
            Prefs.settingsRequested("glass");
        }

        function command(): void {
            dockWindow.setSearchText(">");
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

        function shuffle(): void {
            wallpaperShuffle.pick();
        }

        function search(q: string): void {
            dockWindow.setSearchText(q);
            dockWindow.aimLauncher();
            dockWindow.menuOpen = true;
        }

    }

    HyprlandFocusGrab {
        id: launcherGrab

        windows: [dockWindow]
        active: dockWindow.menuOpen && grabArm.armed && !dockWindow.externalLauncher
        onCleared: {
            if (grabArm.armed)
                dockWindow.menuOpen = false;

        }
    }

    Timer {
        id: grabArm

        property bool armed: false

        interval: 250
        running: dockWindow.menuOpen
        onTriggered: grabArm.armed = true
        onRunningChanged: {
            if (!grabArm.running)
                grabArm.armed = false;

        }
    }

    // touching this strip reveals the dock
    MouseArea {
        id: revealArea

        x: shell.x
        width: shell.width
        anchors.bottom: parent.bottom
        height: dockWindow.dockRevealed ? dockWindow.placementMargin + Theme.dp(3) : Theme.dp(3)
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        enabled: Prefs.dockEnabled && Prefs.dockAutoHide
        visible: Prefs.dockEnabled && Prefs.dockAutoHide
    }

    // both dock popups live in one layer window of their own: hyprland frosts
    // layer surfaces, and a popup surface never picked up the blur
    PanelWindow {
        id: dockOverlay

        // the dock's surface is bottom-anchored and centred, so its own local
        // coordinates land here once shifted by this much
        readonly property real dockX: (dockOverlay.width - dockWindow.width) / 2
        readonly property real dockY: dockOverlay.height - dockWindow.height
        readonly property var card: contextMenu.menuVisible ? contextMenu : (stackPopup.popupVisible ? stackPopup : null)
        readonly property real cx: dockOverlay.card ? Math.ceil(dockOverlay.card.cardX - 0.002) : 0
        readonly property real cy: dockOverlay.card ? Math.ceil(dockOverlay.card.cardY - 0.002) : 0
        readonly property real cw: dockOverlay.card ? Math.max(0, Math.floor(dockOverlay.card.cardX + (contextMenu.menuVisible ? contextMenu.cardW : stackPopup.cardW2) + 0.002) - dockOverlay.cx) : 0
        readonly property real ch: dockOverlay.card ? Math.max(0, Math.floor(dockOverlay.card.cardY + (contextMenu.menuVisible ? contextMenu.cardH : stackPopup.cardH2) + 0.002) - dockOverlay.cy) : 0

        screen: dockWindow.screen
        color: "transparent"
        visible: contextMenu.showing || stackPopup.showing
        exclusionMode: ExclusionMode.Ignore
        exclusiveZone: 0
        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
        WlrLayershell.namespace: "lucid-dockmenu"

        anchors {
            top: true
            bottom: true
            left: true
            right: true
        }

        // only the open card takes clicks; everything else falls through
        mask: Region {
            x: dockOverlay.cx
            y: dockOverlay.cy
            width: dockOverlay.cw
            height: dockOverlay.ch
        }

        BackgroundEffect.blurRegion: (Theme.blurAmount > 0 && dockOverlay.card !== null) ? dockBlur : null

        Region {
            id: dockBlur

            x: dockOverlay.cx
            y: dockOverlay.cy
            width: dockOverlay.cw
            height: dockOverlay.ch
            radius: contextMenu.menuVisible ? Theme.radiusMd : Theme.radiusXl
        }

        ContextMenu {
            id: contextMenu

            anchors.fill: parent
            hostWindow: dockWindow
            grabWindow: dockOverlay
            originX: dockOverlay.dockX
            originY: dockOverlay.dockY
            onActionChosen: (id) => dockWindow.handleContextAction(id)
        }

        StackPopup {
            id: stackPopup

            anchors.fill: parent
            hostWindow: dockWindow
            grabWindow: dockOverlay
            originX: dockOverlay.dockX
            originY: dockOverlay.dockY
            activeWorkspaceId: dockWindow.activeWorkspaceId
        }

    }

    ListModel {
        id: appListModel
    }

    ListModel {
        id: runningAppsModel
    }

    ListModel {
        id: resultsModel
    }

    // the pibble-style apps page: every app, launch-frequency order, no
    // headers and no frequent duplicates
    ListModel {
        id: appsModel
    }

    ListModel {
        id: wallpapersModel
    }

    // the videos in the same folder, with Settings -> Theme -> Live wallpapers on
    ListModel {
        id: liveModel
    }

    // what the picker actually holds: the scanner only ever appends to the two
    // lists above, and these copies are narrowed by what is typed after
    // >wallpaper / >live. A tab each, so a query follows the switch beside the
    // picker.
    ListModel {
        id: filteredWallpapersModel
    }

    ListModel {
        id: filteredLiveModel
    }

    // the one model the picker renders: pictures and videos together
    ListModel {
        id: filteredPickerModel
    }

    // the strip rescan rides on wallpaperDir, which follows the theme
    onCurrentThemeChanged: dockWindow.rebuildResults()

    Connections {
        function onEntriesChanged() {
            if (dockWindow.mode === "clipboard")
                dockWindow.rebuildResults();

        }

        target: Clip
    }

    // the emoji picker's own list, read the first time : is typed
    FileView {
        id: emojiFile

        path: dockWindow.emojiWanted ? Qt.resolvedUrl("./emoji.json") : ""
        printErrors: false
        onLoaded: {
            try {
                dockWindow.emojiList = JSON.parse(emojiFile.text()).emoji || [];
            } catch (e) {
                dockWindow.emojiList = [];
            }
            dockWindow.scheduleEmojiRebuild();

        }
    }

    // The service writes this on its own schedule; the launcher treats it as a
    // cache and can always keep showing the previous inventory.
    FileView {
        id: serverEmojiFile

        path: dockWindow.emojiWanted ? dockWindow.serverEmojiPath : ""
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            dockWindow.consumeServerEmoji(serverEmojiFile.text());
            dockWindow.ensureServerEmoji();
        }
        onLoadFailed: dockWindow.ensureServerEmoji(true)
    }

    Process {
        id: serverEmojiProc

        running: false
        command: []

        onExited: (code) => {
            dockWindow.serverEmojiLoading = false;
            if (code === 0) {
                dockWindow.serverEmojiFailedAt = 0;
                serverEmojiFile.reload();
            } else {
                dockWindow.serverEmojiFailedAt = Date.now();
            }
        }
    }

    // Favourite GIF cache, written by `lucid-social gifs`.
    FileView {
        id: gifFile

        path: dockWindow.gifWanted ? dockWindow.gifPath : ""
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            dockWindow.consumeGifs(gifFile.text());
            dockWindow.ensureGifs();
        }
        onLoadFailed: dockWindow.ensureGifs(true)
    }

    Process {
        id: gifProc

        running: false
        command: []

        onExited: (code) => {
            dockWindow.gifLoading = false;
            if (code === 0) {
                dockWindow.gifFailedAt = 0;
                gifFile.reload();
            } else {
                dockWindow.gifFailedAt = Date.now();
            }
        }
    }

    // read once at start, before LiveWall has loaded it
    FileView {
        id: currentLiveFile

        path: Quickshell.env("HOME") + "/.cache/current_live_wallpaper"
        blockLoading: true
        printErrors: false
    }

    // the frame under a video lands in current_wallpaper either side of the video
    // itself, so the video is taken from LiveWall as well
    Connections {
        function onVideoChanged() {
            dockWindow.desktopWallpaperChanged();
        }

        target: LiveWall
    }

    FileView {
        id: currentWallFile

        path: Quickshell.env("HOME") + "/.cache/current_wallpaper"
        blockLoading: true
        watchChanges: !Theme.revealActive
        onFileChanged: reload()
        onLoaded: {
            dockWindow.desktopWallpaperChanged();
        }
    }

    Connections {
        target: Theme

        function onRevealActiveChanged() {
            if (!Theme.revealActive)
                currentWallFile.reload();
        }
    }

    FileView {
        id: usageFile

        path: Qt.resolvedUrl("./usage.json")
        blockLoading: true
        watchChanges: true

        adapter: JsonAdapter {
            id: usageAdapter

            property var counts: ({})
            property var emojiCounts: ({})
            property var gifCounts: ({})
        }

    }

    FileView {
        id: wallpaperStateFile

        path: Qt.resolvedUrl("./wallpaper.json")
        blockLoading: true
        onAdapterUpdated: writeAdapter()

        adapter: JsonAdapter {
            id: wallpaperState

            property string current: ""
        }

    }

    FileView {
        id: pinnedFile

        path: Qt.resolvedUrl("./pinned.json")
        blockLoading: true
        watchChanges: true
        onFileChanged: reload()
        onAdapterUpdated: writeAdapter()

        adapter: JsonAdapter {
            id: pinnedAdapter

            // last-resort fallback only: the installer writes pinned.json from
            // what is actually installed. This is this machine's own set, kept
            // so a missing or reset pinned.json comes back to it.
            property var pinnedApps: [{
                "appKey": "nautilus",
                "iconName": "org.gnome.Nautilus",
                "command": "nautilus --new-window",
                "appId": "org.gnome.Nautilus",
                "name": "Files"
            }, {
                "appKey": "codium",
                "iconName": "vscodium",
                "command": "/usr/bin/codium",
                "appId": "codium",
                "name": "VSCodium"
            }, {
                "appKey": "zen",
                "iconName": "zen-browser",
                "command": "/opt/zen-browser-bin/zen-bin",
                "appId": "zen",
                "name": "Zen Browser"
            }, {
                "appKey": "kitty",
                "iconName": "kitty",
                "command": "kitty",
                "appId": "kitty",
                "name": "Kitty"
            }, {
                "appKey": "spotify",
                "iconName": "spotify-client",
                "command": "spotify",
                "appId": "Spotify",
                "name": "Spotify"
            }]
        }

    }

    Process {
        id: appScanner

        command: ["sh", "-c", "for d in \"$HOME/.local/share/applications\" \"$HOME/.local/share/flatpak/exports/share/applications\" /var/lib/flatpak/exports/share/applications /usr/local/share/applications /usr/share/applications /var/lib/snapd/desktop/applications; do [ -d \"$d\" ] && find \"$d\" -maxdepth 1 -name '*.desktop' -print0; done | awk -v RS='\\0' -F/ '!seen[$NF]++ { printf \"%s%c\", $0, 0 }' | xargs -0 -r awk -v de=\"${XDG_CURRENT_DESKTOP:-Hyprland}\" 'function clean(v) { gsub(/\\|/, \" \", v); gsub(/\\r/, \"\", v); return v } function inde(l,   i, j, n, m, a, b) { n = split(l, a, \";\"); m = split(de, b, \":\"); for (i = 1; i <= n; i++) { if (a[i] == \"\") continue; for (j = 1; j <= m; j++) if (a[i] == b[j]) return 1 } return 0 } function flush(   n, e, ids, na, k, id, ae, al) { n = clean(name); e = clean(ex); if (nodisp || hidden) return; if (type != \"\" && type != \"Application\") return; if (only != \"\" && !inde(only)) return; if (notin != \"\" && inde(notin)) return; if (n == \"\" || e == \"\") return; gsub(/ ?%[a-zA-Z]/, \"\", e); sub(/[ \\t]+$/, \"\", e); if (term == \"true\") e = \"kitty -e \" e; al = \"\"; na = split(actlist, ids, \";\"); for (k = 1; k <= na; k++) { id = ids[k]; if (id == \"\" || !(id in AN) || !(id in AE)) continue; ae = clean(AE[id]); gsub(/ ?%[a-zA-Z]/, \"\", ae); sub(/[ \\t]+$/, \"\", ae); if (ae == \"\") continue; if (term == \"true\") ae = \"kitty -e \" ae; al = al (al == \"\" ? \"\" : \"\\036\") clean(AN[id]) \"\\037\" ae } print n \"|\" clean(icon) \"|\" clean(kw \" \" gen \" \" com \" \" cats) \"|\" e \"|\" clean(wm) \"|\" base \"|\" al \"|\" clean(com != \"\" ? com : gen) } BEGINFILE { name=\"\"; icon=\"\"; ex=\"\"; kw=\"\"; gen=\"\"; com=\"\"; cats=\"\"; wm=\"\"; type=\"\"; term=\"\"; only=\"\"; notin=\"\"; nodisp=0; hidden=0; insec=0; actlist=\"\"; act=\"\"; delete AN; delete AE; base=FILENAME; sub(/.*\\//, \"\", base); sub(/\\.desktop$/, \"\", base) } /^[ \\t]*\\[/ { insec = ($0 ~ /^\\[Desktop Entry\\]/) ? 1 : 0; act = \"\"; if ($0 ~ /^\\[Desktop Action /) { act = $0; sub(/^\\[Desktop Action /, \"\", act); sub(/\\].*$/, \"\", act) } next } act != \"\" && /^Name=/ { if (!(act in AN)) AN[act] = substr($0, 6); next } act != \"\" && /^Exec=/ { if (!(act in AE)) AE[act] = substr($0, 6); next } !insec { next } /^Actions=/ { if (actlist == \"\") actlist = substr($0, 9) } /^Name=/ { if (name == \"\") name = substr($0, 6) } /^Icon=/ { if (icon == \"\") icon = substr($0, 6) } /^Exec=/ { if (ex == \"\") ex = substr($0, 6) } /^Keywords=/ { if (kw == \"\") { kw = substr($0, 10); gsub(/;/, \" \", kw) } } /^GenericName=/ { if (gen == \"\") gen = substr($0, 13) } /^Comment=/ { if (com == \"\") com = substr($0, 9) } /^Categories=/ { if (cats == \"\") { cats = substr($0, 12); gsub(/;/, \" \", cats) } } /^StartupWMClass=/ { if (wm == \"\") wm = substr($0, 16) } /^Type=/ { if (type == \"\") type = substr($0, 6) } /^Terminal=/ { if (term == \"\") term = substr($0, 10) } /^OnlyShowIn=/ { if (only == \"\") only = substr($0, 12) } /^NotShowIn=/ { if (notin == \"\") notin = substr($0, 11) } /^NoDisplay=true/ { nodisp = 1 } /^Hidden=true/ { hidden = 1 } ENDFILE { flush() }'"]

        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.split("\n");
                var seen = {};
                var arr = [];
                for (var i = 0; i < lines.length; i++) {
                    if (lines[i].trim() === "")
                        continue;

                    var p = lines[i].split("|");
                    if (p.length < 6)
                        continue;

                    var name = p[0];
                    var key = name.toLowerCase();
                    if (seen[key])
                        continue;

                    seen[key] = true;
                    // first letter of each word, for acronym matching
                    var initials = name.split(/[\s\-_]+/).map(function(w) {
                        return w.charAt(0);
                    }).join("").toLowerCase();
                    // [Desktop Action] entries: name and command split by US, entries by RS
                    var actions = [];
                    var packed = p.length > 6 && p[6] !== "" ? p[6].split("\u001e") : [];
                    for (var a = 0; a < packed.length; a++) {
                        var pair = packed[a].split("\u001f");
                        if (pair.length === 2 && pair[0] !== "" && pair[1] !== "")
                            actions.push({
                            "name": pair[0],
                            "command": pair[1]
                        });

                    }
                    // Steam shortcuts run the client, not the game; Proton
                    // exposes the game window as steam_app_<appid>. Deriving
                    // that when the .desktop has no StartupWMClass is what lets
                    // focus-or-launch switch to a running game instead of
                    // asking Steam to start a second instance.
                    var wmClass = p[4];
                    if (wmClass === "") {
                        var launchId = String(p[3] || "").match(/steam:\/\/rungameid\/([0-9]+)/);
                        if (!launchId)
                            launchId = String(p[3] || "").match(/(?:^|\s)-applaunch\s+([0-9]+)/);
                        if (launchId)
                            wmClass = "steam_app_" + launchId[1];
                    }
                    arr.push({
                        "name": name,
                        "iconName": p[1],
                        "search": (name + " " + p[2] + " " + p[5]).toLowerCase(),
                        "initials": initials,
                        "command": p[3],
                        "wmClass": wmClass,
                        "base": p[5],
                        "actions": actions,
                        // the Comment, or the GenericName without one; never the name again
                        "desc": p.length > 7 && p[7].toLowerCase() !== key ? p[7] : ""
                    });
                }
                dockWindow.scannedApps = arr;
                var names = {};
                for (var n = 0; n < arr.length; n++) names[arr[n].base] = arr[n].name
                // warm the icon lookup while the launcher is closed: otherwise
                // the first grid/list paint queues every unknown icon at once
                // and reloads each IconImage when the batch lands
                for (var ic = 0; ic < arr.length; ic++)
                    IconTheme.pathFor(arr[ic].iconName)
                Prefs.launcherAppNames = names;
                dockWindow.rebuildResults();
                dockWindow.syncRunningApps();
                dockWindow.syncRunningNames();
            }
        }

    }

    Timer {
        // Installed apps change rarely. A 20 s rescan spawned a find/awk
        // pipeline and rebuilt the whole result model three times a minute,
        // and a scan landing inside an open was a visible stall. Five minutes
        // is plenty for a freshly installed .desktop to appear, and the scan
        // never starts while the panel is up.
        interval: 300000
        running: !dockWindow.menuOpen
        repeat: true
        onTriggered: appScanner.running = true
    }

    // A freshly installed .desktop (a PWA, typically) should not wait for the
    // five minute safety net above. inotify is idle-free, so rescan only when a
    // file actually lands in or leaves the user applications dir.
    Process {
        id: appsWatch

        running: true
        command: ["sh", "-c", "exec inotifywait -m -q -e create -e delete -e moved_to -e moved_from --format '%e %f' \"$HOME/.local/share/applications\""]

        stdout: SplitParser {
            onRead: function(line) {
                if (line.indexOf(".desktop") === -1)
                    return;
                appsWatchDebounce.restart();
            }
        }

        // keep the watcher alive without hammering if it dies
        onExited: appsWatchRestart.start()
    }

    Timer {
        id: appsWatchRestart
        interval: 3000
        onTriggered: appsWatch.running = true
    }

    Timer {
        id: appsWatchDebounce
        interval: 700
        onTriggered: {
            // same rule as the periodic scan: a rescan inside an open panel is
            // a visible stall, so wait until it closes
            if (dockWindow.menuOpen) {
                restart();
                return;
            }
            appScanner.running = true;
        }
    }

    Process {
        id: pinLookup

        property string pendingClass: ""
        property int pendingIndex: -1

        stdout: StdioCollector {
            onStreamFinished: {
                var cmd = text.trim();
                if (cmd === "")
                    return;

                dockWindow.addPinned(pinLookup.pendingClass, "", cmd, "", pinLookup.pendingIndex);
            }
        }

    }

    Process {
        id: wallpaperShuffle

        function pick() {
            wallpaperShuffle.running = false;
            wallpaperShuffle.command = ["sh", "-c", "d=\"" + Prefs.wallpaperDir + "\"; " + "[ -d \"$d\" ] || exit 0; " + "find \"$d\" -maxdepth 1 -type f \\( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' \\) | shuf -n1"];
            wallpaperShuffle.running = true;
        }

        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim();
                if (p !== "" && p !== dockWindow.appliedWallpaper)
                    dockWindow.applyWallpaper(p);

            }
        }

    }

    Process {
        id: themeSwitchProbe

        property string pendingId: ""

        stdout: StdioCollector {
            onStreamFinished: {
                var id = themeSwitchProbe.pendingId;
                var found = text.trim();
                var wallpaper = found;

                // already browsing that folder, so keep the picture and just
                // re-derive the theme. only while the folder still has one:
                // otherwise this re-applies a path that no longer exists,
                // set-wallpaper.sh bails on the missing file, and the fallback
                // below never gets its turn
                if (found !== "" && dockWindow.appliedWallpaper.indexOf(Prefs.wallpaperDirFor(id) + "/") === 0)
                    wallpaper = dockWindow.appliedWallpaper;

                // an empty theme folder is the normal state on a fresh install.
                // last word, so nothing above can override it back to a dead path
                if (wallpaper === "")
                    wallpaper = dockWindow.fallbackWallpaper;

                // the theme is switched before the wallpaper and never gated on
                // it: bailing out here used to leave the palette on the old theme
                var home = Quickshell.env("HOME");
                if (id === "matugen" || id === "pywal") {
                    Quickshell.execDetached(["sh", "-c", "echo " + id + " > " + home + "/.cache/current_theme"]);
                } else {
                    Quickshell.execDetached(["sh", "-c", "echo " + id + " > " + home + "/.cache/current_theme && " + home + "/.config/lucid/apply-theme.sh " + id]);
                }
                dockWindow.applyWallpaper(wallpaper);
            }
        }

    }

    // Workshop delete: unsubscribe through Steam, remove the local copy and
    // its preview caches, then let skwd rescan without the row.
    Process {
        id: workshopRemove

        property string workshopId: ""
        // the row was already taken out when the delete was pressed
        property bool dropped: false

        command: ["bash", dockWindow.workshopRemoveScript, workshopRemove.workshopId]

        stdout: StdioCollector {
            onStreamFinished: {
                if (text.trim() !== "")
                    console.log("workshop-remove:", text.trim());
            }
        }
        stderr: StdioCollector {
            onStreamFinished: {
                if (text.trim() !== "")
                    console.warn("workshop-remove:", text.trim());
            }
        }
        onExited: (code) => {
            const id = workshopRemove.workshopId;
            workshopRemove.workshopId = "";
            if (code !== 0) {
                if (workshopRemove.dropped) {
                    // the unsubscribe failed, so the library still has it:
                    // rebuild the rows from skwd instead of leaving a hole
                    workshopRemove.dropped = false;
                    dockWindow.appliedSkwdItems = null;
                    dockWindow.applySkwdLibrary();
                }
                Quickshell.execDetached(["notify-send", "Wallpaper", "Could not unsubscribe Workshop item " + id]);
                return ;
            }

            if (!workshopRemove.dropped)
                dockWindow.dropWorkshopRow(id);

            workshopRemove.dropped = false;
            SkwdWall.refresh();
            Quickshell.execDetached(["notify-send", "Wallpaper", "Removed Workshop item " + id]);
        }
    }

    Process {
        id: wallpaperTrash

        property string path: ""
        property var record: null

        command: ["gio", "trash", wallpaperTrash.path]

        onExited: (code) => {
            const rec = wallpaperTrash.record;
            if (code === 0) {
                wallpaperTrashList.record = rec;
                wallpaperTrashList.running = true;
            } else {
                // the card left the picker when Delete was pressed; put it
                // back where it was, since the file is still there
                if (rec)
                    dockWindow.finishWallpaperUndo(rec);

                Quickshell.execDetached(["notify-send", "Wallpaper", "Could not move to trash: " + wallpaperTrash.path]);
                dockWindow.undoAfterTrash = false;
            }
            wallpaperTrash.record = null;
            wallpaperTrash.path = "";
        }
    }

    // resolve the trash URI of the newest delete for Ctrl+Z. This only lists the
    // trash; it never rescans or reprocesses the wallpaper folder.
    Process {
        id: wallpaperTrashList

        property var record: null

        command: ["gio", "trash", "--list"]

        stdout: StdioCollector {
            onStreamFinished: {
                const rec = wallpaperTrashList.record;
                if (!rec)
                    return;

                let uri = "";
                const lines = text.split("\n");
                for (let i = 0; i < lines.length; i++) {
                    const cols = lines[i].split("\t");
                    if (cols.length >= 2 && cols[1].trim() === rec.path)
                        uri = cols[0].trim();
                }
                if (uri === "") {
                    Quickshell.execDetached(["notify-send", "Wallpaper", "Could not find the trashed file for undo: " + rec.path]);
                    dockWindow.undoAfterTrash = false;
                } else {
                    rec.trashUri = uri;
                    const stack = dockWindow.wallpaperUndo.slice();
                    stack.push(rec);
                    dockWindow.wallpaperUndo = stack;
                    if (dockWindow.undoAfterTrash) {
                        dockWindow.undoAfterTrash = false;
                        Qt.callLater(dockWindow.undoDeleteWallpaper);
                    }
                }
                wallpaperTrashList.record = null;
            }
        }
    }

    Process {
        id: wallpaperRestore

        property var record: null

        command: ["gio", "trash", "--restore", wallpaperRestore.record ? wallpaperRestore.record.trashUri : ""]

        onExited: (code) => {
            const rec = wallpaperRestore.record;
            if (code === 0 && rec)
                dockWindow.finishWallpaperUndo(rec);
            else if (rec) {
                dockWindow.dropUndoRecord(rec);
                Quickshell.execDetached(["notify-send", "Wallpaper", "Could not restore from trash: " + rec.path]);
            }
            wallpaperRestore.record = null;
            if (dockWindow.undoAfterTrash) {
                dockWindow.undoAfterTrash = false;
                Qt.callLater(dockWindow.undoDeleteWallpaper);
            }
        }
    }

    // The jpg thumbnail index for the folder. When skwd owns the library its
    // rows carry WebP cuts Qt cannot read, so this runs on the same folder to
    // merge a decodable 680x422 jpg over every local path. The script returns
    // in ~0.16 s for 232 files and spawns only the missing cuts in the
    // background; it is started only when the folder or library size changes.
    Process {
        id: localThumbScan

        property string dir: ""
        property int items: -1
        property bool again: false
        readonly property string script: Qt.resolvedUrl("./wallpaper-thumbs.sh").toString().replace("file://", "")

        function scan(folder, itemCount) {
            if (folder === "")
                return ;
            localThumbScan.dir = folder;
            localThumbScan.items = itemCount;
            if (localThumbScan.running) {
                localThumbScan.again = true;
                return ;
            }
            localThumbScan.command = [localThumbScan.script, folder].concat(Prefs.liveWallpapers ? ["live"] : []);
            localThumbScan.running = true;
        }

        stdout: StdioCollector {
            onStreamFinished: {
                var map = {};
                var meta = {};
                var lines = text.split("\n");
                for (var i = 0; i < lines.length; i++) {
                    var cols = lines[i].split("\t");
                    var p = cols.length > 0 ? cols[0].trim() : "";
                    if (p === "")
                        continue;

                    if (cols.length > 1 && cols[1].trim() !== "")
                        map[p] = cols[1].trim();

                    var name = cols.length > 4 ? cols[4].trim() : "";
                    var tags = dockWindow.wallpaperTags(cols.length > 5 ? cols[5].trim() : "");
                    if (name !== "" || tags.length > 0)
                        meta[p] = {
                            "name": name,
                            "tags": tags,
                            "search": dockWindow.wallpaperSearchKey(name !== "" ? name : dockWindow.wallpaperName(p), tags)
                        };
                }
                dockWindow.localThumbPaths = map;
                dockWindow.localWallpaperMeta = meta;
                dockWindow.localThumbDir = localThumbScan.dir;
                dockWindow.localThumbItems = localThumbScan.items;
                dockWindow.applyLocalThumbs();
            }
        }

        onExited: {
            if (!localThumbScan.again)
                return ;
            localThumbScan.again = false;
            localThumbScan.scan(localThumbScan.dir, localThumbScan.items);
        }
    }

    Process {
        id: wallpaperScanner

        // typing a folder that turns up empty shouldn't swap the desktop out
        property bool applyFallbackIfEmpty: true
        readonly property string script: Qt.resolvedUrl("./wallpaper-thumbs.sh").toString().replace("file://", "")

        // a scan asked for while one runs waits for it: stopping one cut its
        // output short, which read as an empty folder and put up the fallback
        property bool again: false

        function scan(applyFallback) {
            wallpaperScanner.applyFallbackIfEmpty = applyFallback !== false;
            // skwd's probe is a few ms at start; running the folder scan before
            // it answers would fill every model twice and cut every thumbnail
            // twice on a skwd machine
            if (Prefs.skwdWall && !SkwdWall.probed)
                return ;
            if (SkwdWall.enabled) {
                if (!SkwdWall.loaded) {
                    if (!SkwdWall.listing)
                        SkwdWall.refresh();

                    return ;
                }
                if (SkwdWall.items.length > 0) {
                    dockWindow.applySkwdLibrary();
                    return ;
                }
                // skwd answered with nothing (its daemon is down, or its
                // library is empty): fall through to the folder scanner
            }
            if (wallpaperScanner.running) {
                wallpaperScanner.again = true;
                return ;
            }
            wallpaperScanner.command = [wallpaperScanner.script, Prefs.wallpaperDir].concat(Prefs.liveWallpapers ? ["live"] : []);
            wallpaperScanner.running = true;
        }

        onExited: {
            if (!wallpaperScanner.again)
                return ;

            wallpaperScanner.again = false;
            wallpaperScanner.scan(wallpaperScanner.applyFallbackIfEmpty);
        }

        // the same files keep their cards, and with them their decoded images:
        // a rebuild decoded every one again on each open
        function fill(model, rows) {
            var same = rows.length === model.count;
            for (var j = 0; same && j < rows.length; j++) {
                same = model.get(j).path === rows[j].path;
            }
            if (same) {
                var touched = false;
                for (var m = 0; m < rows.length; m++) {
                    const row = model.get(m);
                    if (row.thumb !== rows[m].thumb) {
                        model.setProperty(m, "thumb", rows[m].thumb);
                        touched = true;
                    }
                    if ((row.preview || "") !== (rows[m].preview || "")) {
                        model.setProperty(m, "preview", rows[m].preview || "");
                        touched = true;
                    }
                    // a sidecar arriving after the first scan changes the
                    // readable name and what the row can be found by
                    if (rows[m].name !== undefined && rows[m].name !== "" && row.name !== rows[m].name) {
                        model.setProperty(m, "name", rows[m].name);
                        touched = true;
                    }
                    if (rows[m].search !== undefined && row.search !== rows[m].search) {
                        model.setProperty(m, "search", rows[m].search);
                        touched = true;
                    }
                }
                if (touched)
                    dockWindow.wallpaperRevision++;

                return false;
            }
            model.clear();
            for (var r = 0; r < rows.length; r++) {
                var base = rows[r].path.substring(rows[r].path.lastIndexOf("/") + 1);
                var dot = base.lastIndexOf(".");
                var name = rows[r].name !== undefined && rows[r].name !== "" ? rows[r].name : (dot > 0 ? base.substring(0, dot) : base);
                model.append({
                    "path": rows[r].path,
                    "name": name,
                    "thumb": rows[r].thumb,
                    "preview": rows[r].preview || "",
                    "key": rows[r].key || "",
                    "kind": rows[r].kind || "",
                    "search": rows[r].search !== undefined ? rows[r].search : dockWindow.wallpaperSearchKey(name, rows[r].tags)
                });
            }
            dockWindow.wallpaperRevision++;
            return true;
        }

        stdout: StdioCollector {
            onStreamFinished: {
                // path, the small copy the strip decodes ("" until it exists), and
                // "video" for a live wallpaper
                var pictures = [];
                var videos = [];
                var lines = text.split("\n");
                for (var i = 0; i < lines.length; i++) {
                    var cols = lines[i].split("\t");
                    var p = cols[0].trim();
                    if (p === "")
                        continue;

                    var name = cols.length > 4 ? cols[4].trim() : "";
                    if (name === "")
                        name = dockWindow.wallpaperName(p);
                    var tags = dockWindow.wallpaperTags(cols.length > 5 ? cols[5].trim() : "");
                    (cols.length > 2 && cols[2].trim() === "video" ? videos : pictures).push({
                        "path": p,
                        "thumb": cols.length > 1 ? cols[1].trim() : "",
                        "preview": cols.length > 3 ? cols[3].trim() : "",
                        "kind": cols.length > 2 && cols[2].trim() === "video" ? "video" : "static",
                        "name": name,
                        "tags": tags,
                        "search": dockWindow.wallpaperSearchKey(name, tags)
                    });
                }
                var changed = wallpaperScanner.fill(wallpapersModel, pictures);
                changed = wallpaperScanner.fill(liveModel, videos) || changed;
                // the picker holds copies, so they follow the lists
                dockWindow.syncPickerFilter();
                // a picture without its thumbnail shows the original, a video shows
                // nothing: look again while the thumbnails are being cut
                if (videos.some((v) => {
                    return v.thumb === "";
                }) && thumbRetry.tries < 10) {
                    thumbRetry.tries++;
                    thumbRetry.restart();
                } else {
                    thumbRetry.tries = 0;
                }
                if (wallpapersModel.count === 0 && liveModel.count === 0) {
                    if (wallpaperScanner.applyFallbackIfEmpty && dockWindow.appliedWallpaper !== dockWindow.fallbackWallpaper)
                        dockWindow.applyWallpaper(dockWindow.fallbackWallpaper);

                    return;
                }
                // the open already put the strip on the current picture; a
                // rescan while it is open must not move it
                if (!changed && dockWindow.pickerQuery() === "")
                    return ;
                if (!dockWindow.menuOpen || dockWindow.pickerPlacePending)
                    dockWindow.selectPickerForDisplay();
            }
        }

    }

    Timer {
        id: thumbRetry

        property int tries: 0

        interval: 1500
        onTriggered: wallpaperScanner.scan(false)
    }

    Process {
        id: wallpaperWatch

        stdout: StdioCollector {
            onStreamFinished: {
                var out = text.trim();
                var missing = out.indexOf("MISSING") !== -1;
                var first = "";
                var m = out.match(/FIRST:(.*)/);
                if (m)
                    first = m[1].trim();

                var onFallback = dockWindow.appliedWallpaper === "" || dockWindow.appliedWallpaper === dockWindow.fallbackWallpaper;
                if (onFallback) {
                    if (first !== "")
                        dockWindow.applyWallpaper(first);

                } else if (missing) {
                    dockWindow.applyWallpaper(first !== "" ? first : dockWindow.fallbackWallpaper);
                }
            }
        }

    }

    Timer {
        interval: 30000
        // skwd watches its library itself; this folder poll is the fallback
        // backend's safety net and would wake a shell process every 30 s for
        // nothing on a skwd machine
        running: !SkwdWall.enabled
        repeat: true
        onTriggered: {
            if (dockWindow.pickerMode)
                return;

            wallpaperWatch.command = ["sh", "-c", "d=\"" + Prefs.wallpaperDir + "\"; " + "cur=\"$1\"; " + "if [ -n \"$cur\" ] && [ ! -f \"$cur\" ]; then echo MISSING; fi; " + "if [ -d \"$d\" ]; then " + "f=$(find \"$d\" -maxdepth 1 -type f \\( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' \\) | sort | head -n1); " + "if [ -n \"$f\" ]; then echo \"FIRST:$f\"; fi; " + "fi; exit 0", "sh", dockWindow.appliedWallpaper];
            wallpaperWatch.running = true;
        }
    }

    Process {
        id: dropResolver

        property var pendingPaths: []
        property int insertIndex: -1

        readonly property string script: 'for p in "$@"; do ' + 'n=${p##*/}; ' + 'if [ -d "$p" ]; then printf "dir\tfolder\t%s\t\t\t%s\n" "$n" "$p"; ' + 'elif [ "${p%.desktop}" != "$p" ]; then ' + 'nm=$(sed -n "s/^Name=//p" "$p" | head -n1); ' + 'ic=$(sed -n "s/^Icon=//p" "$p" | head -n1); ' + 'ex=$(sed -n "s/^Exec=//p" "$p" | head -n1 | sed "s/ *%[a-zA-Z]//g"); ' + 'wm=$(sed -n "s/^StartupWMClass=//p" "$p" | head -n1); ' + '[ -z "$nm" ] && nm="$n"; ' + 'printf "app\t%s\t%s\t%s\t%s\t%s\n" "$ic" "$nm" "$ex" "$wm" "$p"; ' + 'else ' + 'c=$(gio info -a standard::icon "$p" 2>/dev/null | sed -n "s/.*standard::icon: //p" | tr "," "\n" | sed "s/^ *//;s/ *$//" | grep -v -- "-symbolic$"); ' + 'f=""; ' + 'for i in $c; do ' + 'if [ -n "$(find "$HOME/.local/share/icons" /usr/share/icons -iname "$i.*" 2>/dev/null | head -n1)" ]; then f="$i"; break; fi; ' + 'done; ' + '[ -z "$f" ] && f=text-x-generic; ' + 'printf "file\t%s\t%s\t\t\t%s\n" "$f" "$n" "$p"; ' + 'fi; done'

        function resolve(paths, index) {
            dropResolver.running = false;
            dropResolver.pendingPaths = paths;
            dropResolver.insertIndex = index;
            dropResolver.command = ["sh", "-c", dropResolver.script, "sh"].concat(paths);
            dropResolver.running = true;
        }

        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.split("\n");
                var at = dropResolver.insertIndex;
                for (var i = 0; i < lines.length; i++) {
                    if (lines[i].trim() === "")
                        continue;

                    var f = lines[i].split("\t");
                    if (f.length < 6)
                        continue;

                    var kind = f[0];
                    var icon = f[1];
                    var name = f[2];
                    var exec = f[3];
                    var wm = f[4];
                    var path = f[5];
                    var added = false;
                    if (kind === "app" && exec !== "") {
                        added = dockWindow.addPinned(wm !== "" ? wm : name, icon, exec, name, at);
                    } else {
                        var display = name;
                        if (kind !== "dir") {
                            var dot = name.lastIndexOf(".");
                            if (dot > 0)
                                display = name.substring(0, dot);

                        }
                        added = dockWindow.addPinned(display, icon, "xdg-open " + dockWindow.shQuote(path), display, at);
                    }
                    if (added && at >= 0)
                        at += 1;

                }
            }
        }

    }

    SquircleRect {
        id: shell

        property int pendingDropIndex: -1
        property bool dropActive: false
        property bool shellReady: false

        visible: dockWindow.shellShown && !(dockWindow.menuOpen && dockWindow.externalLauncher)
        clip: dockWindow.menuOpen || dockWindow.morphing
        anchors.bottom: parent.bottom
        anchors.bottomMargin: dockWindow.hiddenOffset + dockWindow.placementMargin
        anchors.horizontalCenter: parent.horizontalCenter
        implicitWidth: dockFace.implicitWidth
        implicitHeight: dockWindow.iconSlot + Theme.dp(20)
        width: dockWindow.menuOpen ? dockWindow.menuWidth : shell.implicitWidth
        height: dockWindow.menuOpen ? dockWindow.menuHeight : shell.implicitHeight
        radius: Math.min(Theme.rad(Prefs.dockRadius), Math.round(Theme.pill(shell.height)))
        // split, the islands below paint it
        fillColor: (dockWindow.splitDrawn || dockWindow.extGlass) ? "transparent" : Theme.bg
        smoothing: Prefs.squircleF

        // corners meeting the screen edge square off in notch mode
        bottomLeftRadius: dockWindow.renderAsNotch ? 0 : shell.radius
        bottomRightRadius: dockWindow.renderAsNotch ? 0 : shell.radius
        // the plugin draws glass and shadow: the offscreen layer and a QML
        // shadow would blob around glyphs on the transparent fill, so both go
        // with it. single source of truth.
        layer.enabled: !dockWindow.extGlass
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowBlur: Theme.hyprShadowBlur
            blurMax: Theme.hyprShadowBlurMax
            shadowColor: Theme.hyprShadow
            shadowHorizontalOffset: Theme.hyprShadowOffsetX
            shadowVerticalOffset: Theme.hyprShadowOffsetY
            shadowScale: Theme.hyprShadowScale
            autoPaddingEnabled: true
        }

        LucidBar.GlassLayout {
            name: "dock"
            surfaceNamespace: "quickshell"
            targetScreen: dockWindow.screen
            surfaceW: dockWindow.width
            surfaceH: dockWindow.height
            pills: dockWindow.glassPills
        }

        Component.onCompleted: readyTimer.start()

        HoverHandler {
            id: shellHover
        }

        Timer {
            id: readyTimer

            interval: 50
            onTriggered: shell.shellReady = true
        }

        Behavior on anchors.bottomMargin {
            enabled: !dockWindow.snapPlacement

            NumberAnimation {
                duration: Theme.durLong
                easing.type: Easing.Bezier
                easing.bezierCurve: Theme.easeEmphasizedDecel
            }

        }

        Behavior on width {
            enabled: shell.shellReady && dockWindow.morphing

            NumberAnimation {
                duration: dockWindow.shellResizeMs
                easing.type: Easing.Bezier
                easing.bezierCurve: dockWindow.morphCurve
            }

        }

        Behavior on height {
            enabled: shell.shellReady

            NumberAnimation {
                duration: dockWindow.shellResizeMs
                easing.type: Easing.Bezier
                easing.bezierCurve: dockWindow.morphCurve
            }

        }

        // The unsplit dock is one surface. Split mode paints separate island
        // bodies, which carry their own overlays later.
        PatternOverlay {
            anchors.fill: parent
            radius: shell.radius
            bottomLeftRadius: shell.bottomLeftRadius
            bottomRightRadius: shell.bottomRightRadius
            smoothing: Prefs.squircleF
            intensity: dockWindow.menuOpen ? 1.0 : 0.6
            surfaceFill: Theme.bg
            allowed: !dockWindow.splitDrawn
        }

        // split: an island per group, each hugging its group at seam 1. towards 0 they
        // spread over the shell between them and their inner corners square off, so
        // they close up into the slab the launcher grows from
        Item {
            id: islands
            readonly property real s: dockWindow.seam
            readonly property real pad: dockWindow.splitPad
            // the face's row, in the shell's coordinates
            readonly property real fx: dockFace.x + iconRow.x
            readonly property real lx0: islands.fx + launcherItem.x - islands.pad
            readonly property real lx1: islands.fx + launcherItem.x + launcherItem.width + islands.pad
            // the rows' own test, not visible: that reads false while the face is faded out
            readonly property bool hasPins: pinnedRow.width > 0.5 || pinnedRow.dragging
            readonly property real px0: islands.fx + pinnedRow.x - islands.pad
            readonly property real px1: islands.fx + pinnedRow.x + pinnedRow.width + islands.pad
            readonly property bool hasRunning: runningGroup.width > 0.5 || runningRow.dragging
            // the running apps' island buds off the one before it as the first arrives
            readonly property real rx0: (islands.hasPins ? islands.px1 : islands.lx1) + dockWindow.splitGap * runningGroup.fill
            readonly property real rx1: islands.fx + runningGroup.x + runningGroup.width + islands.pad * runningGroup.fill
            // where neighbours meet once closed up, leaving the end pieces wide enough
            // for the shell's own corners so nothing pops as the shell takes over
            readonly property real reach: shell.radius * 2
            readonly property real m1: Math.min(Math.max((islands.lx1 + (islands.hasPins ? islands.px0 : islands.rx0)) / 2, islands.reach), shell.width - islands.reach)
            readonly property real m2: Math.max(Math.min((islands.px1 + islands.rx0) / 2, shell.width - islands.reach), islands.m1)
            // the corner an island rounds where it faces a neighbour
            readonly property real inner: Math.min(Theme.rad(Prefs.dockRadius), Math.round(Theme.pill(shell.implicitHeight))) * islands.s

            function mix(closed, apart) {
                return closed + (apart - closed) * islands.s;
            }

            function corner(r, piece) {
                return Math.max(0, Math.min(r, piece.width / 2, piece.height / 2));
            }

            anchors.fill: parent
            visible: dockWindow.splitDrawn

            SquircleRect {
                id: islandL

                readonly property bool joined: islands.hasPins || islands.hasRunning

                x: islands.mix(0, islands.lx0)
                y: islands.mix(0, dockFace.y)
                width: islands.mix(islandL.joined ? islands.m1 : shell.width, islands.lx1) - islandL.x
                height: shell.height - islandL.y
                fillColor: dockWindow.extGlass ? "transparent" : Theme.bg
                smoothing: Prefs.squircleF
                topLeftRadius: islands.corner(shell.radius, islandL)
                bottomLeftRadius: islands.corner(shell.bottomLeftRadius, islandL)
                topRightRadius: islands.corner(islandL.joined ? islands.inner : shell.radius, islandL)
                bottomRightRadius: islands.corner(islandL.joined ? islands.inner : shell.bottomRightRadius, islandL)

                PatternOverlay {
                    anchors.fill: parent
                    radius: islandL.radius
                    topLeftRadius: islandL.topLeftRadius
                    topRightRadius: islandL.topRightRadius
                    bottomLeftRadius: islandL.bottomLeftRadius
                    bottomRightRadius: islandL.bottomRightRadius
                    smoothing: Prefs.squircleF
                    intensity: 0.6
                    surfaceFill: Theme.bg
                }

            }

            SquircleRect {
                id: islandP

                visible: islands.hasPins
                x: islands.mix(islands.m1, islands.px0)
                y: islandL.y
                width: islands.mix(islands.hasRunning ? islands.m2 : shell.width, islands.px1) - islandP.x
                height: islandL.height
                fillColor: dockWindow.extGlass ? "transparent" : Theme.bg
                smoothing: Prefs.squircleF
                topLeftRadius: islands.corner(islands.inner, islandP)
                bottomLeftRadius: islands.corner(islands.inner, islandP)
                topRightRadius: islands.corner(islands.hasRunning ? islands.inner : shell.radius, islandP)
                bottomRightRadius: islands.corner(islands.hasRunning ? islands.inner : shell.bottomRightRadius, islandP)

                PatternOverlay {
                    anchors.fill: parent
                    radius: islandP.radius
                    topLeftRadius: islandP.topLeftRadius
                    topRightRadius: islandP.topRightRadius
                    bottomLeftRadius: islandP.bottomLeftRadius
                    bottomRightRadius: islandP.bottomRightRadius
                    smoothing: Prefs.squircleF
                    intensity: 0.6
                    surfaceFill: Theme.bg
                }

            }

            SquircleRect {
                id: islandR

                visible: islands.hasRunning && islandR.width > 0.5
                x: islands.mix(islands.hasPins ? islands.m2 : islands.m1, islands.rx0)
                y: islandL.y
                width: Math.max(0, islands.mix(shell.width, islands.rx1) - islandR.x)
                height: islandL.height
                fillColor: dockWindow.extGlass ? "transparent" : Theme.bg
                smoothing: Prefs.squircleF
                topLeftRadius: islands.corner(islands.inner, islandR)
                bottomLeftRadius: islands.corner(islands.inner, islandR)
                topRightRadius: islands.corner(shell.radius, islandR)
                bottomRightRadius: islands.corner(shell.bottomRightRadius, islandR)

                PatternOverlay {
                    anchors.fill: parent
                    radius: islandR.radius
                    topLeftRadius: islandR.topLeftRadius
                    topRightRadius: islandR.topRightRadius
                    bottomLeftRadius: islandR.bottomLeftRadius
                    bottomRightRadius: islandR.bottomRightRadius
                    smoothing: Prefs.squircleF
                    intensity: 0.6
                    surfaceFill: Theme.bg
                }

            }

        }

        DropArea {
            anchors.fill: parent
            keys: ["text/uri-list"]
            enabled: !dockWindow.menuOpen && Prefs.dockEnabled

            onEntered: (drag) => {
                if (dockWindow.localPaths(drag.urls).length === 0) {
                    drag.accepted = false;
                    return;
                }
                shell.dropActive = true;
            }
            onExited: {
                shell.dropActive = false;
                shell.pendingDropIndex = -1;
            }
            onPositionChanged: (drag) => {
                var mapped = pinnedRow.mapFromItem(shell, drag.x, drag.y);
                var candidate = Math.round(mapped.x / dockWindow.slotPitch);
                shell.pendingDropIndex = Math.max(0, Math.min(appListModel.count, candidate));
            }
            onDropped: (drop) => {
                var paths = dockWindow.localPaths(drop.urls);
                var at = shell.pendingDropIndex;
                shell.dropActive = false;
                shell.pendingDropIndex = -1;
                if (paths.length > 0)
                    dockWindow.pinDroppedPaths(paths, at);

            }
        }

        Item {
            id: dockFace

            implicitWidth: iconRow.implicitWidth + (Prefs.dockSplit ? dockWindow.splitPad * 2 : Theme.dp(24))
            width: shell.implicitWidth
            height: shell.implicitHeight
            anchors.left: parent.left
            anchors.bottom: parent.bottom
            opacity: (dockWindow.menuOpen || dockWindow.launcherFromHidden) ? 0 : 1
            visible: dockFace.opacity > 0

            Behavior on opacity {
                enabled: !dockWindow.launcherFromHidden

                NumberAnimation {
                    duration: Theme.ms(115)
                }

            }

            Row {
                id: iconRow

                anchors.left: parent.left
                anchors.leftMargin: Prefs.dockSplit ? dockWindow.splitPad : Theme.dp(12)
                anchors.verticalCenter: parent.verticalCenter
                spacing: Theme.dp(10)

                DockItem {
                    id: launcherItem

                    displayName: "Launcher"
                    isToggle: true
                    pointerInside: dockWindow.pointerOnDock
                    toggleActive: dockWindow.menuOpen
                    iconContent: Component {
                        LP.LucidaMark {
                        }

                    }
                    onRequestToggle: {
                        if (!dockWindow.menuOpen)
                            dockWindow.setSearchText("");

                        dockWindow.aimLauncher();
                        dockWindow.menuOpen = !dockWindow.menuOpen;
                    }
                }

                // split, the gap between the launcher's island and the pins'
                Rectangle {
                    width: Prefs.dockSplit ? dockWindow.splitGap : 1
                    height: Math.round(dockWindow.iconSlot * 0.5)
                    color: Prefs.dockSplit ? "transparent" : Theme.outline
                    visible: !Prefs.dockSplit || islands.hasPins
                    anchors.verticalCenter: parent.verticalCenter
                }

                DockRow {
                    id: pinnedRow

                    matchInstance: true
                    dragMode: "reorder"
                    // with desktop icons on, a pin pulled off lands there instead of unpinning
                    desktopDrop: DesktopIcons.live
                    model: appListModel
                    clients: dockWindow.clientsData
                    activeWorkspaceId: dockWindow.activeWorkspaceId
                    focusedAddress: dockWindow.focusedAddress
                    ready: shell.shellReady
                    pointerInside: dockWindow.pointerOnDock
                    dropActive: shell.dropActive || dockWindow.pinArmed
                    reserveSlot: shell.dropActive || dockWindow.pinArmed
                    dropIndex: shell.dropActive ? shell.pendingDropIndex : dockWindow.pinDropIndex
                    onStackPopupRequested: (view, appId, iconName, command) => dockWindow.openStackPopup(view, appId, iconName, command)
                    onContextMenuRequested: (view, appId, command) => dockWindow.openContextMenu(view, appId, true, command)
                    onFocusOrLaunchRequested: (view, appId, iconName, command, displayName) => dockWindow.focusOrLaunchDockApp(view, appId, iconName, command, displayName)
                    onLaunchRecorded: (name) => dockWindow.recordLaunch(name)
                    onOrderChanged: dockWindow.persistOrder()
                    onRemoveRequested: (index) => dockWindow.removePinnedAt(index)
                }

                Item {
                    id: runningGroup

                    readonly property int lead: Prefs.dockSplit ? dockWindow.splitGap + dockWindow.splitPad : Theme.dp(21)
                    readonly property real fill: Math.min(1, runningRow.width / runningGroup.lead)

                    width: runningRow.width > 0.5 ? runningRow.width + runningGroup.lead * runningGroup.fill : 0
                    height: dockWindow.iconSlot
                    visible: runningGroup.width > 0.5 || runningRow.dragging

                    Rectangle {
                        visible: !Prefs.dockSplit
                        width: 1
                        height: Math.round(dockWindow.iconSlot * 0.5)
                        color: Theme.outline
                        opacity: runningGroup.fill
                        x: Math.round(runningGroup.lead / 2)
                        anchors.verticalCenter: parent.verticalCenter
                    }

                    DockRow {
                        id: runningRow

                        x: runningGroup.lead
                        originX: shell.x + runningGroup.x
                        dragMode: "pin"
                        model: runningAppsModel
                        clients: dockWindow.clientsData
                        activeWorkspaceId: dockWindow.activeWorkspaceId
                        focusedAddress: dockWindow.focusedAddress
                        ready: shell.shellReady
                        onStackPopupRequested: (view, appId, iconName, command) => dockWindow.openStackPopup(view, appId, iconName, command)
                        onContextMenuRequested: (view, appId, command) => dockWindow.openContextMenu(view, appId, false, command)
                        onFocusOrLaunchRequested: (view, appId, iconName, command, displayName) => dockWindow.focusOrLaunchDockApp(view, appId, iconName, command, displayName)
                        onLaunchRecorded: (name) => dockWindow.recordLaunch(name)
                        pointerInside: dockWindow.pointerOnDock
                        pinArmed: dockWindow.pinArmed
                        dropIndex: dockWindow.pinDropIndex
                        onPinDragCenterChanged: dockWindow.updatePinArm()
                        onPinRequested: (appId, index, from) => {
                            pinnedRow.landFrom = from;
                            dockWindow.pinRunningApp(appId, index);
                            pinnedRow.landFrom = -1;
                        }
                    }

                }

            }

        }

        // under glass the shell has no fill of its own, so the menu's cards
        // would spill past its rounded corners: cut the face to the same curve.
        // Free while the loader is closed or invisible.
        Item {
            id: launcherMask

            anchors.fill: launcherLoader
            visible: false
            layer.enabled: true

            SquircleMask {
                anchors.fill: parent
                radius: shell.radius
                bottomLeftRadius: dockWindow.renderAsNotch ? 0 : shell.radius
                bottomRightRadius: dockWindow.renderAsNotch ? 0 : shell.radius
                smoothing: Prefs.squircleF
            }

        }

        Loader {
            id: launcherLoader

            active: dockWindow.launcherBuilt && !dockWindow.externalLauncher
            width: dockWindow.menuWidth - dockWindow.panelPadding
            height: dockWindow.menuHeight - dockWindow.panelPadding
            anchors.centerIn: parent
            opacity: dockWindow.menuOpen ? 1 : 0
            visible: launcherLoader.opacity > 0
            layer.enabled: true
            layer.effect: MultiEffect {
                maskEnabled: true
                maskSource: launcherMask
            }

            sourceComponent: LauncherFace {
                targetWidth: dockWindow.menuWidth - dockWindow.panelPadding
                targetHeight: dockWindow.menuHeight - dockWindow.panelPadding
                mode: dockWindow.mode
                model: resultsModel
                appsModel: dockWindow.launcherAppsModel
                emojiModel: dockWindow.launcherEmojiModel
                gifModel: dockWindow.launcherGifModel
                resultCount: dockWindow.resultCount
                wallpaperModel: dockWindow.pickerModel
                wallpaperLocalCount: dockWindow.pickerLocalCount
                kindRailWidth: dockWindow.wallKindRailWidth
                onPickerKindRequested: (kind) => dockWindow.setSearchText(kind === "live" ? ">live" : ">wallpaper", true)
                wallHeroW: dockWindow.wallHeroW
                wallHeroH: dockWindow.wallHeroH
                wallMidW: dockWindow.wallMidW
                wallMidH: dockWindow.wallMidH
                wallSmallW: dockWindow.wallSmallW
                wallSmallH: dockWindow.wallSmallH
                wallTinyW: dockWindow.wallTinyW
                wallTinyH: dockWindow.wallTinyH
                wallCardGap: dockWindow.wallCardGap
                appliedWallpaper: dockWindow.appliedWallpaper
                highlightQuery: dockWindow.filterQuery
                pickerFlush: () => dockWindow.flushPickerFilter()
                showPowerChips: Prefs.launcherPowerChips
                powerButtons: String(Prefs.launcherPowerButtons).split(",")
                armedPower: dockWindow.armedPower
                onPowerChipTapped: (id) => dockWindow.requestPower(id)
                onActivated: (index, newInstance) => dockWindow.activateResult(index, newInstance)
                onAppActivated: (index, newInstance) => dockWindow.activateApp(index, newInstance)
                onEmojiCopied: (emoji, image, label, animated, key) => {
                    dockWindow.recordEmojiUse(key);
                    Quickshell.execDetached(["wl-copy", "--", emoji]);
                    dockWindow.menuOpen = false;
                }
                onGifCopied: (url, image, label, key) => {
                    dockWindow.recordGifUse(key);
                    Quickshell.execDetached(["wl-copy", "--", url]);
                    dockWindow.menuOpen = false;
                }
                onCloseRequested: dockWindow.menuOpen = false
                onBackRequested: dockWindow.setSearchText(dockWindow.mode === "commands" ? "" : ">")
                onTranslateSubmitted: (text) => {
                    if (dockWindow.launcherItem)
                        dockWindow.launcherItem.submitTranslate(text);
                    dockWindow.setSearchText("");
                }
                onModeRequested: (m) => {
                    if (m === "power") {
                        dockWindow.menuOpen = false;
                        dockWindow.openSession();
                        return ;
                    }
                    if (m === "widgets") {
                        dockWindow.openWidgetPanel();
                        return ;
                    }
                    dockWindow.selectMode(m);
                }
                onDeleteRequested: (index) => dockWindow.deleteResult(index)
                onHideRequested: (index) => dockWindow.hideResult(index)
                onClearRequested: Clip.wipe()
                onWallpaperChosen: (path) => {
                    if (path.indexOf("more:") === 0) {
                        RemoteWall.loadMore();
                        return ;
                    }
                    if (path.indexOf("status:") === 0)
                        return ;
                    const remote = path.indexOf("wh:") === 0 || (path.indexOf("skwd:we:") === 0 && !SkwdWall.entryForPath(path));
                    var picker = dockWindow.launcherItem ? dockWindow.launcherItem.wallStrip : null;
                    dockWindow.applyWallpaper(path, picker ? Qt.point(picker.originX, picker.originY) : Qt.point(-1, -1));
                    // a local pick closes at once and supersedes anything still
                    // downloading; a web pick stays up for the download and
                    // after it, until the user closes it
                    if (!remote) {
                        RemoteWall.cancelRemoteApply();
                        dockWindow.menuOpen = false;
                    }
                }
                onWallpaperDeleteRequested: (path) => dockWindow.deleteWallpaper(path)
                onWallpaperUndoRequested: dockWindow.undoDeleteWallpaper()
            }

            Behavior on width {
                enabled: shell.shellReady

                NumberAnimation {
                    duration: dockWindow.shellResizeMs
                    easing.type: Easing.Bezier
                    easing.bezierCurve: dockWindow.morphCurve
                }

            }

            Behavior on height {
                enabled: shell.shellReady

                NumberAnimation {
                    duration: dockWindow.shellResizeMs
                    easing.type: Easing.Bezier
                    easing.bezierCurve: dockWindow.morphCurve
                }

            }

            Behavior on opacity {
                SequentialAnimation {
                    PauseAnimation {
                        duration: Theme.ms(dockWindow.contentFadeDelay)
                    }

                    NumberAnimation {
                        duration: Theme.ms(115)
                    }

                }

            }

        }

    }

    Rectangle {
        visible: Prefs.debugRegions
        x: 0
        y: 0
        width: parent.width
        height: Math.max(0, shell.y)
        color: dockWindow.dragging ? "#3800e5ff" : "#1a00b0ff"
        border.color: dockWindow.dragging ? "#ff00e5ff" : "#8000b0ff"
        border.width: 2

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: Theme.dp(8)
            text: "dock surface headroom - " + Math.round(parent.width) + " x " + Math.round(parent.height) + " transparent" + (dockWindow.dragging ? " (INPUT LIVE: dragging)" : ", input masked out")
            color: "#cc80d8ff"
            font.pixelSize: Theme.dp(12)
            font.variableAxes: Theme.axes(12, 420, 0)
            font.family: Theme.fontFamily
        }

    }

    mask: Region {
        x: dockWindow.maskWhole ? 0 : shell.x
        y: dockWindow.maskWhole ? 0 : shell.y
        width: dockWindow.maskWhole ? dockWindow.width : (dockWindow.shellShown ? shell.width : 0)
        height: dockWindow.maskWhole ? dockWindow.height : (dockWindow.shellShown ? shell.height : 0)

        Region {
            item: revealArea.enabled ? revealArea : null
        }

    }

    Repeater {
        model: dockWindow.renderAsNotch ? 2 : 0

        DockFlare {
            required property int index

            readonly property bool isRight: index === 1

            size: Theme.dp(Prefs.dockNotchFlare)
            mirrored: isRight
            x: isRight ? shell.x + shell.width : shell.x - width
            y: shell.y + shell.height - height
            z: shell.z
            visible: dockWindow.renderAsNotch && shell.visible
        }

    }


    // compositor blur yields to the plugin glass: a circular blur region under
    // squircle glass leaves an unblurred lune at every corner
    BackgroundEffect.blurRegion: (Theme.blurAmount > 0 && shell.shellReady && dockWindow.shellShown && !dockWindow.extGlass) ? dockBlurRegion : null

    function regionLo(v) {
        return Math.ceil(v - 0.002);
    }

    function regionHi(v) {
        return Math.floor(v + 0.002);
    }

    // the shell, or while it is split, one part per island
    Region {
        id: dockBlurRegion

        Region {
            x: dockWindow.regionLo(shell.x)
            y: dockWindow.regionLo(shell.y)
            width: dockWindow.splitDrawn ? 0 : Math.max(0, dockWindow.regionHi(shell.x + shell.width) - dockWindow.regionLo(shell.x))
            height: Math.max(0, dockWindow.regionHi(shell.y + shell.height) - dockWindow.regionLo(shell.y))
            radius: shell.radius
            bottomLeftRadius: shell.bottomLeftRadius
            bottomRightRadius: shell.bottomRightRadius
        }

        Region {
            x: dockWindow.regionLo(shell.x + islandL.x)
            y: dockWindow.regionLo(shell.y + islandL.y)
            width: islandL.visible ? Math.max(0, dockWindow.regionHi(shell.x + islandL.x + islandL.width) - dockWindow.regionLo(shell.x + islandL.x)) : 0
            height: Math.max(0, dockWindow.regionHi(shell.y + islandL.y + islandL.height) - dockWindow.regionLo(shell.y + islandL.y))
            topLeftRadius: islandL.topLeftRadius
            topRightRadius: islandL.topRightRadius
            bottomLeftRadius: islandL.bottomLeftRadius
            bottomRightRadius: islandL.bottomRightRadius
        }

        Region {
            x: dockWindow.regionLo(shell.x + islandP.x)
            y: dockWindow.regionLo(shell.y + islandP.y)
            width: islandP.visible ? Math.max(0, dockWindow.regionHi(shell.x + islandP.x + islandP.width) - dockWindow.regionLo(shell.x + islandP.x)) : 0
            height: Math.max(0, dockWindow.regionHi(shell.y + islandP.y + islandP.height) - dockWindow.regionLo(shell.y + islandP.y))
            topLeftRadius: islandP.topLeftRadius
            topRightRadius: islandP.topRightRadius
            bottomLeftRadius: islandP.bottomLeftRadius
            bottomRightRadius: islandP.bottomRightRadius
        }

        Region {
            x: dockWindow.regionLo(shell.x + islandR.x)
            y: dockWindow.regionLo(shell.y + islandR.y)
            width: islandR.visible ? Math.max(0, dockWindow.regionHi(shell.x + islandR.x + islandR.width) - dockWindow.regionLo(shell.x + islandR.x)) : 0
            height: Math.max(0, dockWindow.regionHi(shell.y + islandR.y + islandR.height) - dockWindow.regionLo(shell.y + islandR.y))
            topLeftRadius: islandR.topLeftRadius
            topRightRadius: islandR.topRightRadius
            bottomLeftRadius: islandR.bottomLeftRadius
            bottomRightRadius: islandR.bottomRightRadius
        }

    }

    // one tile per pool member, so opening several windows in quick succession
    // does not make each wait for the previous reveal to finish
    readonly property int launchGhostCount: 6

    Repeater {
        model: dockWindow.launchGhostCount

        delegate: LaunchGhost {
            slot: index

            Component.onCompleted: Launch.addGhost(this)
            Component.onDestruction: Launch.removeGhost(this)
        }
    }

}
