import QtQuick
import Quickshell
import Quickshell.Io
import qs
import qs.lucidui
import "." as Docks

// the launcher's face, on the m3 search anatomy: a head that carries the mark
// and the modes, the results under it, and a 56dp search bar at whichever end
// the settings put it
Item {
    id: face

    // "apps" | "commands" | "web" | "run" | "emoji" | "gifs" | "theme" | "wallpaper" | "live" | "clipboard"
    property string mode: "apps"
    // the top-centre launcher starts as just the head/tabs row
    property bool headOnly: false
    // The launcher surface and head draw first; model/picker/grid work starts
    // only after the reveal has finished and this turns true.
    property bool contentReady: true
    // launcher surface on screen (distinct from the face's own visible flag)
    property bool shellVisible: false
    // True during the hidden startup pass. The grids may build and decode, but
    // they must not play an entrance nobody can see.
    property bool prewarming: false
    // The wall's layout box, taken from the settled open panel rather than the
    // live face width. The collapsed head is narrower; laying the wall out
    // against it made the column count, page size and every icon layer change
    // on each open. For the dock-embedded face there is no collapsed state, so
    // the live size is already stable.
    readonly property real gridLayoutWidth: {
        if (!face.hostScreen)
            return face.width;

        const ring = Theme.dp(4);
        const padH = 6;
        const scale = 1.35;
        const maxW = (face.hostScreen.width - Theme.dp(80) - padH * 2 - ring * 2) / scale;
        const oldW = Math.min(maxW, Math.round((Prefs.launcherPanelWidth || Theme.dp(760)) * 0.75));
        return Math.max(1, Math.min(maxW, Math.round(oldW * 3)));
    }
    readonly property real gridLayoutHeight: {
        if (!face.hostScreen)
            return face.height;

        const ring = Theme.dp(4);
        const padV = 8;
        const scale = 1.35;
        const barBottom = Prefs.barEnabled ? Prefs.effectiveBarTopMargin + Prefs.barHeight + Prefs.shellGap : 0;
        const openContentH = Math.min(Theme.dp(430),
            (face.hostScreen.height - barBottom - Theme.dp(40) - ring * 2) / scale - padV * 2);
        return Math.max(1, openContentH - face.chromeHeight);
    }

    function cycleTab(dir) {
        if (face.displayMode === "translate") {
            face.cycleMode(dir);
            return ;
        }
        if (!face.modes || face.modes.length === 0)
            return ;
        const keys = face.modes.map((m) => m.key);
        let i = keys.indexOf(face.mode);
        if (i < 0)
            i = 0;
        face.modeRequested(keys[(i + dir + keys.length) % keys.length]);
    }
    property var model: null
    // the unfiltered app wall, kept apart from `model`: that stream carries
    // every result kind and the frequent/all-apps headers, which have no place
    // on a tile grid
    property var appsModel: null
    property var emojiModel: null
    property var gifModel: null
    property var wallpaperModel: null
    // how many leading cards are local; Home/End stop before web results
    property int wallpaperLocalCount: 0
    // Settings -> Theme picks the style; unknown names fall back to the strip
    readonly property var pickerFiles: ({
        "strip": "WallpaperStrip.qml",
        "pills": "WallpaperPills.qml",
        "tiles": "WallpaperTiles.qml",
        "bento": "WallpaperBento.qml"
    })
    property int pickerIndex: -1
    // furthest card the user has stepped to this boot; End returns here rather
    // than to the last local wallpaper. /run survives a shell restart but not
    // the machine, which is exactly the session the user asked for.
    property int pickerReach: 0
    property string pickerReachPath: ""
    property bool pickerReachLoaded: false
    // First End goes to the furthest wallpaper reached this boot; a second
    // consecutive End continues to the very end of the picker list.
    property bool pickerEndArmed: false
    // true only while End itself is moving the selection, so the ordinary
    // currentIndex handler does not immediately clear the armed state.
    property bool pickerEndSetting: false
    // set while a sync/restore moves the strip: only user movement extends reach
    property bool pickerProgrammatic: false
    readonly property string pickerReachFile: (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/lucid-wallpaper-reach"
    readonly property bool pickerGrid: face.pickerStyle === "tiles"
    readonly property bool pickerUpDown: Prefs.wallpaperPickerKeys === "updown"
    property bool pickerSettling: false
    // set by hand, never bound: see the Connections on Prefs below for why
    property string pickerStyle: "strip"
    readonly property var wallStrip: pickerLoader.item
    property string appliedWallpaper: ""
    property int wallHeroW: Theme.dp(340)
    property int wallHeroH: Theme.dp(211)
    property int wallMidW: Theme.dp(238)
    property int wallMidH: Theme.dp(148)
    property int wallSmallW: Theme.dp(150)
    property int wallSmallH: Theme.dp(93)
    property int wallTinyW: Theme.dp(100)
    property int wallTinyH: Theme.dp(62)
    property int wallCardGap: Theme.dp(10)
    property alias searchText: searchInput.text
    property string highlightQuery: ""
    // the dock's queued wallpaper filter; Enter must not act on the rows from
    // before the last keystroke
    property var pickerFlush: null
    // how many rows can actually be picked, set by the dock as it builds them
    property int resultCount: 0
    readonly property string placeholder: ({
        "clipboard": Tr.t("Search clipboard history"),
        "translate": Tr.t("Type a sentence, or > to ask/refine"),
        "web": Tr.t("Search the web"),
        "run": Tr.t("Type a command line"),
        "emoji": Tr.t("Find an emoji"),
        "gifs": Tr.t("Find a favourite GIF"),
        "commands": Tr.t("Search commands"),
        "theme": Tr.t("Search themes"),
        "wallpaper": Tr.t("Search local, Wallhaven, Workshop"),
        "live": Tr.t("Search local, Wallhaven, Workshop")
    })[face.displayMode] || Tr.t("Search apps and settings")
    readonly property string modeIcon: ({
        "commands": "keyboard_command_key",
        "clipboard": "content_paste",
        "translate": "translate",
        "wallpaper": "wallpaper",
        "live": "movie",
        "theme": "palette",
        "web": "travel_explore",
        "run": "terminal_2",
        "emoji": "mood",
        "gifs": "gif"
    })[face.displayMode] || "search"
    // the head's trailing readout: what the panel is holding right now
    readonly property string countLabel: {
        if (face.pickerMode || face.resultCount === 0)
            return "";

        const n = face.resultCount;
        if (face.displayMode === "apps" && face.highlightQuery === "")
            return Tr.fmt(Tr.n("%1 app", "%1 apps", n), n);

        return Tr.fmt(Tr.n("%1 result", "%1 results", n), n);
    }
    property real targetWidth: width
    property real targetHeight: height
    // m3 metrics, shared with the dock's geometry through Prefs
    readonly property real cs: Prefs.launcherScale
    readonly property int searchHeight: Prefs.launcherSearchH
    readonly property int headHeight: Prefs.launcherHeadH
    readonly property bool headOn: Prefs.launcherModeBar
    readonly property bool searchTop: Prefs.launcherSearchTop
    readonly property int chromeHeight: Prefs.launcherChromeH
    readonly property int headBlock: face.headOn ? face.headHeight + Prefs.launcherHeadGap : 0
    // the launcher's modes, reachable by prefix, by pill or by Ctrl and a digit
    readonly property var modes: [{
        "key": "apps",
        "label": Tr.t("Apps"),
        "icon": "apps"
    }, {
        "key": "wallpaper",
        "label": Tr.t("Wallpapers"),
        "icon": "wallpaper"
    }, {
        "key": "emoji",
        "label": Tr.t("Emoji"),
        "icon": "mood"
    }, {
        "key": "gifs",
        "label": Tr.t("GIFs"),
        "icon": "gif",
        "iconScale": 2
    }, {
        "key": "translate",
        "label": Tr.t("Translate"),
        "icon": "translate"
    }, {
        "key": "power",
        "label": Tr.t("Power"),
        "icon": "power_settings_new",
        "leaves": true
    }]
    readonly property real stableContentHeight: Math.max(0, face.targetHeight - face.chromeHeight)
    // what the empty state needs, so the dock never sizes the panel under it
    readonly property real emptyHeight: resultList.emptyExtent
    property string displayMode: "apps"
    property bool tabsFocused: false
    // the Pictures / Live switch beside the picker, as wide as the dock makes room for
    property int kindRailWidth: 0
    // pictures and videos share the picker, a tab each
    readonly property bool pickerMode: face.displayMode === "wallpaper" || face.displayMode === "live"
    // the picker styles are separate files and construct a slot item for every
    // wallpaper in the folder. Only the cards near the selection build their
    // picture (the `near` gate in the picker), but the slot construction is
    // still first-use work. The dock warms it once the launcher has settled, so
    // the first visit is a switch; the tab itself also marks it used for a
    // session that opens straight onto it.
    property bool pickerEverUsed: false
    // cold open: the picker is requested but not constructed until contentReady
    property bool pickerWanted: false
    onPickerModeChanged: {
        if (face.pickerMode) {
            face.pickerWanted = true;
            if (face.contentReady)
                face.pickerEverUsed = true;
        }
    }
    onContentReadyChanged: {
        if (face.contentReady && face.pickerWanted)
            face.pickerEverUsed = true;
    }
    readonly property bool resultsVisible: !face.pickerMode && face.displayMode !== "translate"
    // the unfiltered app list is pibble's tile wall; anything typed falls
    // through to the list, which carries windows, commands, settings and the
    // calculator as well as apps
    readonly property bool gridVisible: face.resultsVisible && face.displayMode === "apps"
    readonly property bool emojiVisible: face.displayMode === "emoji"
    readonly property bool gifVisible: face.displayMode === "gifs"
    readonly property bool listVisible: face.resultsVisible && !face.gridVisible && !face.emojiVisible && !face.gifVisible
    // what the dock sizes the panel to while the wall is the whole content
    readonly property real appsHeight: appsGrid.naturalHeight
    // clipboard: the first Ctrl+Shift+Del arms clearing everything, a second within 3 s does it
    property bool clearArmed: false
    // bumped whenever the dock rewrites the results, so the preview re-reads the selected row
    property int resultsRevision: 0
    readonly property string clipEntryId: {
        face.resultsRevision;
        const r = face.displayMode === "clipboard" ? resultList.rowAt(resultList.currentIndex) : null;
        return r && r.selectable && r.kind === "clip" ? r.payload : "";
    }
    property bool justOpened: false
    // the power buttons at the end of the search field, while nothing is typed
    property bool showPowerChips: false
    property var powerButtons: []
    // the one waiting on a second press
    property string armedPower: ""
    // the surface's frame on its output, so an activation can give the launch
    // animation the icon's rect in screen coordinates
    property var hostScreen: null
    property real windowX: 0
    property real windowY: 0

    signal powerChipTapped(string id)

    signal activated(int index, bool newInstance)
    // the app wall's own activation: its index is into `appsModel`, not the
    // mixed result stream `activated` carries
    signal appActivated(int index, bool newInstance)
    signal emojiCopied(string emoji, string image, string label, bool animated, string key)
    signal gifCopied(string url, string image, string label, string key)
    signal widgetAdded(string name)
    signal closeRequested()
    signal translateSubmitted(string text)
    // "wallpaper" or "live", from the switch beside the picker
    signal pickerKindRequested(string kind)
    signal wallpaperChosen(string path)
    signal wallpaperDeleteRequested(string path)
    signal wallpaperUndoRequested()
    signal backRequested()
    signal modeRequested(string mode)
    signal deleteRequested(int index)
    signal hideRequested(int index)
    signal clearRequested()

    Component.onCompleted: face.pickerStyle = Prefs.wallpaperPickerStyle

    // the icon a launch starts from, in global logical screen coordinates:
    // the view maps to this window's scene, the frame adds the output origin
    function iconRectFor(index) {
        var item = face.gridVisible && !face.headOnly ? appsGrid.iconItemFor(index) : (face.listVisible && !face.headOnly ? resultList.iconItemFor(index) : null);
        if (!item)
            return null;

        var a = item.mapToItem(null, 0, 0);
        var b = item.mapToItem(null, item.width, item.height);
        const sx = face.windowX + (face.hostScreen ? face.hostScreen.x : 0);
        const sy = face.windowY + (face.hostScreen ? face.hostScreen.y : 0);
        return {
            "x": a.x + sx,
            "y": a.y + sy,
            "width": Math.abs(b.x - a.x),
            "height": Math.abs(b.y - a.y)
        };
    }

    // the launcher's own centre, for a row whose icon is not on screen
    function fallbackIconRect() {
        const sx = face.windowX + (face.hostScreen ? face.hostScreen.x : 0);
        const sy = face.windowY + (face.hostScreen ? face.hostScreen.y : 0);
        const w = Math.round(Theme.dp(40) * face.cs);
        return {
            "x": sx + Math.round(face.width * face.scale / 2 - w / 2),
            "y": sy + Math.round(Theme.dp(46)),
            "width": w,
            "height": w
        };
    }

    // Build the wallpaper picker ahead of its first visit. The component, its
    // card delegates and the first decoded thumbnails are then already there
    // when Pictures/Live is picked. The loader stays active afterwards, so this
    // costs one construction per session, not one per tab.
    function prewarmTabs() {
        console.log("TABTIMING prewarm picker", Date.now());
        face.pickerEverUsed = true;
    }

    // undo the last picker delete; with a filter typed Ctrl+Z belongs to the
    // search field instead
    Shortcut {
        sequence: "Ctrl+Z"
        enabled: face.visible && face.pickerMode && face.highlightQuery === "" && face.wallStrip !== null
        onActivated: face.wallpaperUndoRequested()
    }

    // one small write per movement, and only after the user settles on a card
    Timer {
        id: reachSave

        interval: 200
        repeat: false
        onTriggered: face.savePickerReach()
    }

    FileView {
        id: reachStore

        path: face.pickerReachFile
        watchChanges: false
        printErrors: false
        onLoaded: face.loadPickerReach(text())
    }

    function setWallpaperIndex(i) {
        face.pickerProgrammatic = true;
        face.pickerIndex = i;
        if (wallStrip)
            wallStrip.setIndexImmediate(i);
        face.pickerProgrammatic = false;
    }

    // Home still goes to the first local card. End uses the furthest card the
    // user actually reached this boot, because that is the point they left off.
    function jumpLocal(which) {
        if (!wallStrip || face.wallpaperLocalCount <= 0)
            return ;

        // End once takes the last local match (or the furthest reached with no
        // filter); End again continues to the final row in the whole model,
        // including remote results.
        if (which === "end" && face.pickerEndArmed) {
            face.pickerEndArmed = false;
            wallStrip.userMoved = true;
            face.pickerEndSetting = true;
            face.setWallpaperIndex(wallStrip.count - 1);
            face.pickerEndSetting = false;
            return ;
        }

        // a deliberate move: stop the opening placement timer from pulling the
        // selection back to the wallpaper that is currently applied
        wallStrip.userMoved = true;
        face.pickerEndArmed = which === "end" && face.wallpaperLocalCount - 1 < wallStrip.count - 1;
        face.pickerEndSetting = true;
        face.setWallpaperIndex(which === "end" ? face.wallpaperLocalCount - 1 : 0);
        face.pickerEndSetting = false;
    }

    // Ctrl+R walks a random sequence; Ctrl+Shift+R returns to the card the
    // previous Ctrl+R landed on. The cursor keeps a forward branch alive only
    // until a new random pick is made.
    property var randomPicks: []
    property int randomPos: -1

    // Ctrl+R picks a card from what the picker currently shows, without
    // applying it: Enter or a click still decides. The "more" and "status"
    // placeholders are not wallpapers, so they are skipped.
    function jumpRandom() {
        if (!wallStrip || !wallStrip.model || wallStrip.count <= 0)
            return ;

        var choices = [];
        for (var i = 0; i < wallStrip.count; i++) {
            var item = wallStrip.model.get(i);
            var path = item ? String(item.path || "") : "";
            if (path === "" || path.indexOf("more:") === 0 || path.indexOf("status:") === 0)
                continue;
            choices.push(i);
        }
        if (choices.length === 0)
            return;

        var pick = choices[Math.floor(Math.random() * choices.length)];
        if (choices.length > 1 && pick === wallStrip.currentIndex)
            pick = choices[(choices.indexOf(pick) + 1) % choices.length];

        var picked = wallStrip.model.get(pick);
        var picks = face.randomPicks.slice(0, face.randomPos + 1);
        picks.push(picked ? String(picked.path || "") : "");
        face.randomPicks = picks;
        face.randomPos = picks.length - 1;

        // A random jump is a deliberate move, like Home/End, so the opening
        // placement timer leaves it where it landed.
        wallStrip.userMoved = true;
        face.setWallpaperIndex(pick);
    }

    function jumpRandomBack() {
        if (!wallStrip || face.randomPos <= 0)
            return ;

        var next = face.randomPos - 1;
        var path = face.randomPicks[next];
        if (path === undefined || path === "")
            return ;

        for (var i = 0; i < wallStrip.count; i++) {
            var item = wallStrip.model.get(i);
            if (item && String(item.path || "") === path) {
                face.randomPos = next;
                wallStrip.userMoved = true;
                face.setWallpaperIndex(i);
                return ;
            }
        }
    }

    function pickerReachIndex() {
        if (!wallStrip || wallStrip.count <= 0)
            return -1;

        if (face.pickerReachPath !== "") {
            for (let i = 0; i < wallStrip.count; i++) {
                const item = wallStrip.model.get(i);
                if (item && item.path === face.pickerReachPath)
                    return i;
            }
        }
        return Math.max(0, Math.min(wallStrip.count - 1, face.pickerReach));
    }

    function jumpReach() {
        if (!wallStrip || wallStrip.count <= 0)
            return ;

        if (face.pickerEndArmed) {
            face.pickerEndArmed = false;
            wallStrip.userMoved = true;
            face.pickerEndSetting = true;
            face.setWallpaperIndex(wallStrip.count - 1);
            face.pickerEndSetting = false;
            return ;
        }

        const at = face.pickerReachIndex();
        if (at >= 0) {
            wallStrip.userMoved = true;
            face.pickerEndSetting = true;
            face.setWallpaperIndex(at);
            face.pickerEndSetting = false;
            face.pickerEndArmed = at < wallStrip.count - 1;
        }
    }

    function notePickerReach(index) {
        face.pickerReachLoaded = true;
        if (!face.pickerMode || index < 0 || index <= face.pickerReach)
            return ;

        let path = "";
        if (wallStrip && index < wallStrip.count) {
            const item = wallStrip.model.get(index);
            if (item)
                path = String(item.path || "");
        }
        face.pickerReach = index;
        face.pickerReachPath = path;
        reachSave.restart();
    }

    function loadPickerReach(text) {
        if (face.pickerReachLoaded)
            return ;

        const lines = String(text).split("\n");
        const index = parseInt(lines[0], 10);
        if (!isNaN(index) && index >= 0)
            face.pickerReach = index;
        if (lines.length > 1)
            face.pickerReachPath = lines[1].replace(/\s+$/, "");
        face.pickerReachLoaded = true;
    }

    function savePickerReach() {
        Quickshell.execDetached(["sh", "-c", "printf '%s\\n%s\\n' \"$1\" \"$2\" > \"$3\"", "sh", String(face.pickerReach), face.pickerReachPath, face.pickerReachFile]);
    }

    // a picker that was just swapped in (the style changed) starts where the last one was
    function restorePickerIndex() {
        if (wallStrip && face.pickerIndex >= 0) {
            face.pickerProgrammatic = true;
            wallStrip.setIndexImmediate(face.pickerIndex);
            face.pickerProgrammatic = false;
        }
    }

    readonly property int wallpaperCurrentIndex: wallStrip ? wallStrip.currentIndex : -1
    // The card the pointer is on, else the keyboard selection. The dock warms
    // its spatial cache while the picker is open, so the click does not pay for
    // the first-use depth/matte generation.
    readonly property string hoveredWallpaperPath: {
        const strip = wallStrip;
        if (!strip || !face.pickerMode)
            return "";
        let at = typeof strip.hoveredIndex === "number" ? strip.hoveredIndex : -1;
        if (at < 0 && typeof strip.currentIndex === "number")
            at = strip.currentIndex;
        if (at < 0 || !strip.model || at >= strip.model.count)
            return "";
        const item = strip.model.get(at);
        return item && item.path ? String(item.path) : "";
    }
    // The same card's per-wallpaper key, so the pattern rail can follow the
    // hover/selection before the wallpaper is applied.
    readonly property string hoveredWallpaperKey: {
        const strip = wallStrip;
        if (!strip || !face.pickerMode)
            return "";
        let at = typeof strip.hoveredIndex === "number" ? strip.hoveredIndex : -1;
        if (at < 0 && typeof strip.currentIndex === "number")
            at = strip.currentIndex;
        if (at < 0 || !strip.model || at >= strip.model.count)
            return "";
        const item = strip.model.get(at);
        if (!item)
            return "";
        const p = String(item.path || "");
        const k = String(item.key || "");
        if (p.indexOf("skwd:we:") === 0)
            return "we:" + p.substring(8);
        if (k.indexOf("we:") === 0)
            return k;
        if (p.indexOf("/") === 0)
            return "file:" + p;
        return "";
    }
    readonly property bool patternRailOn: face.pickerMode
    // One column at the size the old two-column rail gave each tile: the rail
    // halves with it instead of stretching one column across both.
    readonly property int patternRailWidth: Theme.dp(86)

    function wallpaperKeyFor(path, key) {
        const p = String(path || "");
        const k = String(key || "");
        if (p.indexOf("skwd:we:") === 0)
            return "we:" + p.substring(8);
        if (k.indexOf("we:") === 0)
            return k;
        if (p.indexOf("/") === 0)
            return "file:" + p;
        return "";
    }

    readonly property string appliedWallpaperKey: {
        const explicit = face.wallpaperKeyFor(face.appliedWallpaper, "");
        return explicit !== "" ? explicit : Patterns.wallpaperKey;
    }
    // `last-applied.json` is authoritative; dock.appliedWallpaper can lag a
    // wallpaper changed outside the picker.
    readonly property string patternRailKey: Patterns.wallpaperKey !== "" ? Patterns.wallpaperKey : face.appliedWallpaperKey



    function resetSelection() {
        face.pickerEndArmed = false;
        resultList.resetSelection();
        appsGrid.resetSelection();
        emojiGrid.resetSelection();
        gifBento.resetSelection();
    }

    // Back to the first frame once the launcher has closed (but its surface is
    // still mapped). The dock resets the mode and query; this drops the bits
    // that live only on the face, so reopening never inherits the previous
    // visit's picker card, armed action, translated conversation or selection.
    function resetAfterClose() {
        face.pickerIndex = -1;
        face.pickerSettling = false;
        face.tabsFocused = false;
        face.clearArmed = false;
        face.resetSelection();
        face.resetTranslate();
    }

    function resultsChanged() {
        resultList.ensureSelectable();
        face.resultsRevision++;
    }

    function armOrClear() {
        if (face.clearArmed) {
            face.clearArmed = false;
            disarmTimer.stop();
            face.clearRequested();
        } else {
            face.clearArmed = true;
            disarmTimer.restart();
        }
    }

    function syncDisplayMode() {
        const syncStart = Date.now();
        face.displayMode = face.mode;
        face.clearArmed = false;
        face.resetSelection();
        console.log("TABTIMING syncDisplayMode", face.displayMode, Date.now() - syncStart);
    }

    function requestModeTransition() {
        if (!face.visible || face.justOpened) {
            face.syncDisplayMode();
            return ;
        }
        // The fade-through used to hold the old content on screen for 90ms,
        // then spend another 210ms growing the new content in. A tab switch
        // has to feel like a switch; the head still animates its selection.
        modeFade.stop();
        contentArea.opacity = 1;
        contentArea.scale = 1;
        face.syncDisplayMode();
    }

    // Tab walks the mode set, so every mode is one key away from the keyboard too.
    function focusSearch() {
        face.tabsFocused = false;
        searchInput.forceActiveFocus();
    }

    // the external launcher opens folded to its head. Reaching for the app wall
    // from there should open it rather than move a selection nobody can see.
    function revealGrid() {
        if (!face.headOnly)
            return false;

        face.modeRequested("apps");
        return true;
    }

    // Arrow Up from the language row lands here: the tab strip owns the arrow
    // keys until Down or Return goes back to the search field.
    function focusModeTabs() {
        if (!face.headOn) {
            face.focusSearch();
            return ;
        }
        face.tabsFocused = true;
        headBand.forceActiveFocus();
    }

    // Tab walks every launcher tab, including the Power leaf.
    function cycleMode(delta) {
        if (face.displayMode === "translate" && translatePane.languageEngaged) {
            translatePane.cycleLanguage(delta);
            return ;
        }

        var stops = face.modes;
        var at = -1;
        for (var i = 0; i < stops.length; i++) {
            if (stops[i].key === face.displayMode)
                at = i;

        }
        if (at === -1)
            at = 0;

        var next = stops[(at + delta + stops.length) % stops.length];
        face.modeRequested(next.key);
    }

    function submit(newInstance) {
        if (face.displayMode === "translate") {
            const text = String(face.highlightQuery || "").trim();
            // A staged image is a valid submission on its own; Enter sends it
            // with whatever text the field happens to hold.
            if (text !== "" || (translatePane && translatePane.hasAttachment))
                face.translateSubmitted(text);
            return ;
        }

        if (face.emojiVisible) {
            emojiGrid.activateCurrent();
            return ;
        }

        if (face.gifVisible) {
            gifBento.activateCurrent();
            return ;
        }

        if (face.gridVisible) {
            if (!face.headOnly)
                appsGrid.activateCurrent(newInstance);
            else
                face.revealGrid();
            return ;
        }

        if (face.pickerMode) {
            if (face.pickerFlush)
                face.pickerFlush();

            if (wallStrip)
                wallStrip.activateCurrent();

        } else
            resultList.activateCurrent(newInstance);
    }

    function submitTranslate(text) {
        translatePane.submit(text);
    }

    readonly property bool translateLanguageEngaged: translatePane.languageEngaged

    function translateLanguage(code) {
        translatePane.selectLanguage(code);
    }

    function activateTranslateLanguage() {
        face.tabsFocused = false;
        translatePane.activateLanguage();
    }

    function pasteTranslateImage() {
        if (face.displayMode !== "translate")
            return false;
        return translatePane ? translatePane.pasteImage() : false;
    }

    // Typing while the language row or the mode strip owns the keyboard should
    // hand the field the character immediately, not wait for Return.
    function typeIntoInput(text) {
        if (text === "")
            return;
        face.focusSearch();
        var pos = Math.max(0, Math.min(searchInput.text.length, searchInput.cursorPosition));
        searchInput.text = searchInput.text.slice(0, pos) + text + searchInput.text.slice(pos);
        searchInput.cursorPosition = pos + text.length;
    }

    function cycleTranslateLanguage(delta) {
        translatePane.cycleLanguage(delta);
    }

    function translateStatus() {
        return translatePane.status();
    }

    function resetTranslate() {
        translatePane.reset();
    }

    onModeChanged: {
        face.randomPicks = [];
        face.randomPos = -1;
        face.requestModeTransition();
    }
    focus: true
    Keys.onEscapePressed: face.closeRequested()
    Keys.onPressed: (event) => {
        if (face.pickerMode && event.key === Qt.Key_R) {
            if ((event.modifiers & Qt.ControlModifier) !== 0
                    && (event.modifiers & (Qt.AltModifier | Qt.MetaModifier)) === 0) {
                if ((event.modifiers & Qt.ShiftModifier) !== 0)
                    face.jumpRandomBack();
                else
                    face.jumpRandom();
                event.accepted = true;
                return ;
            }
            // the old Shift+R gesture is gone; keep it from typing an R into
            // the picker query instead
            if ((event.modifiers & Qt.ShiftModifier) !== 0) {
                event.accepted = true;
                return ;
            }
        }
        if (event.key === Qt.Key_Super_L || event.key === Qt.Key_Super_R) {
            face.closeRequested()
            event.accepted = true
            return ;
        }
        // Paste works wherever focus sits in the launcher, not only on the mode
        // strip or the language rail.
        if ((event.modifiers & Qt.ControlModifier) !== 0 && event.key === Qt.Key_V && face.displayMode === "translate") {
            event.accepted = true;
            face.pasteTranslateImage();
            return ;
        }
        if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            face.cycleTab((event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier)) ? -1 : 1);
            event.accepted = true;
        }
    }

    onVisibleChanged: {
        if (!face.visible)
            return ;

        face.justOpened = true;
        face.syncDisplayMode();
        searchInput.forceActiveFocus();
        face.justOpened = false;
        headBand.playEntrance();
    }

    Timer {
        id: disarmTimer

        interval: 3000
        onTriggered: face.clearArmed = false
    }

    // m3 fade through: the old mode leaves on the accelerating curve, the new
    // one grows back in rather than cross-fading over it
    SequentialAnimation {
        id: modeFade

        NumberAnimation {
            target: contentArea
            property: "opacity"
            to: 0
            duration: Theme.ms(90)
            easing.type: Easing.Bezier
            easing.bezierCurve: Theme.easeEmphasizedAccel
        }

        ScriptAction {
            script: {
                contentArea.scale = 0.94;
                face.syncDisplayMode();
            }
        }

        ParallelAnimation {
            NumberAnimation {
                target: contentArea
                property: "opacity"
                to: 1
                duration: Theme.ms(210)
                easing.type: Easing.Bezier
                easing.bezierCurve: Theme.easeEmphasizedDecel
            }

            NumberAnimation {
                target: contentArea
                property: "scale"
                to: 1
                duration: Theme.ms(210)
                easing.type: Easing.Bezier
                easing.bezierCurve: Theme.easeEmphasizedDecel
            }

        }
    }

    LauncherHead {
        id: headBand

        x: 0
        y: 0
        width: face.width
        height: face.headHeight
        visible: face.headOn
        modes: face.modes
        // the Live tab is the wallpaper picker too
        current: face.displayMode === "live" ? "wallpaper" : face.displayMode
        countLabel: face.countLabel
        focus: face.tabsFocused
        keyboardFocused: face.tabsFocused
        onActiveFocusChanged: if (!headBand.activeFocus) face.tabsFocused = false
        Keys.onLeftPressed: face.cycleMode(-1)
        Keys.onRightPressed: face.cycleMode(1)
        Keys.onTabPressed: (event) => {
            face.cycleMode(event.modifiers & Qt.ShiftModifier ? -1 : 1);
            event.accepted = true;
        }
        Keys.onBacktabPressed: (event) => {
            face.cycleMode(-1);
            event.accepted = true;
        }
        Keys.onDownPressed: face.focusSearch()
        Keys.onReturnPressed: face.focusSearch()
        Keys.onEnterPressed: face.focusSearch()
        Keys.onEscapePressed: face.closeRequested()
        Keys.onPressed: (event) => {
            if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_V) {
                event.accepted = true;
                face.pasteTranslateImage();
                return;
            }
            if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab || event.key === Qt.Key_Up || event.key === Qt.Key_Down || event.key === Qt.Key_Left || event.key === Qt.Key_Right || event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Escape)
                return;
            if ((event.modifiers & (Qt.ControlModifier | Qt.MetaModifier)) !== 0)
                return;
            if (event.text !== "" && event.text.charCodeAt(0) >= 32) {
                event.accepted = true;
                face.typeIntoInput(event.text);
            }
        }
        onChosen: (key) => {
            face.tabsFocused = false;
            face.modeRequested(key);
            searchInput.forceActiveFocus();
        }
        onHomeRequested: {
            face.tabsFocused = false;
            face.modeRequested("apps");
            searchInput.forceActiveFocus();
        }
    }

    Rectangle {
        x: 0
        y: face.headHeight + Math.round(Prefs.launcherHeadGap / 2)
        width: face.width
        height: 1
        color: Theme.divider
        visible: face.headOn && !face.searchTop
        opacity: resultList.scrolled && resultList.visible ? 1 : 0

        Behavior on opacity {
            NumberAnimation {
                duration: Theme.durFastEffects
            }

        }

    }



    Item {
        id: contentArea
        visible: !face.headOnly

        // explicit y, not a conditional anchor: an anchor once set never lets go
        x: 0
        y: face.headBlock + (face.searchTop ? face.searchHeight + Prefs.launcherContentGap : 0)
        width: face.width
        height: face.stableContentHeight
        transformOrigin: Item.Center
        clip: true

        Docks.LauncherGrid {
            id: appsGrid

            anchors.fill: parent
            visible: face.gridVisible && !face.headOnly && face.contentReady
            active: face.gridVisible && !face.headOnly && face.contentReady && face.mode === "apps" && !face.prewarming
            layoutWidth: face.gridLayoutWidth
            layoutHeight: face.gridLayoutHeight
            // defer the whole wall (and its icon decodes) until the body is
            // actually requested; the collapsed head needs none of it
            model: (face.headOnly || !face.contentReady) ? null : face.appsModel
            revision: face.resultsRevision
            onActivated: (index, newInstance) => face.appActivated(index, newInstance)
        }

        Docks.LauncherGrid {
            id: emojiGrid

            anchors.fill: parent
            visible: face.emojiVisible && !face.headOnly && face.contentReady
            active: face.emojiVisible && !face.headOnly && face.contentReady && !face.prewarming
            layoutWidth: face.gridLayoutWidth
            layoutHeight: face.gridLayoutHeight
            emojiMode: true
            // The dock warms the emoji index for this tab. Let its first page
            // fill (and decode its glyphs) even while the launcher is folded,
            // so opening Emoji does not pay for them as it appears.
            model: face.contentReady ? face.emojiModel : null
            revision: face.resultsRevision
            emptyLabel: Tr.t("No emoji match")
            onActivated: (index, newInstance) => {
                var item = face.emojiModel ? face.emojiModel.get(index) : null;
                // Server emoji copy their fake-nitro CDN link; Unicode ones
                // still copy the character itself. The toast gets the artwork
                // (and a name) rather than the URL.
                var em = item ? (item.copy || item.emoji || "") : "";
                if (em !== "") {
                    var image = item && item.image ? item.image : "";
                    face.emojiCopied(em, image, item ? (item.image ? (item.title || Tr.t("Emoji")) : (item.emoji || "")) : "", item ? item.animated === true : false, item ? item.key : "");
                }
            }
        }

        Docks.GifBento {
            id: gifBento

            anchors.fill: parent
            visible: face.gifVisible && !face.headOnly && face.contentReady
            active: face.gifVisible && !face.headOnly
            contentReady: face.contentReady
            shellVisible: face.shellVisible
            model: face.gifModel
            stableHeight: face.stableContentHeight
            onActivated: (url, image, label, key) => face.gifCopied(url, image, label, key)
        }

        LauncherList {
            id: resultList

            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            // the clipboard shares the width with its preview
            width: face.displayMode === "clipboard" ? Math.round(parent.width * 0.54) : parent.width
            visible: face.listVisible && !face.headOnly && face.contentReady
            // Detach the model while hidden so the 50-row list (icons included)
            // doesn't keep delegates alive in wallpaper/power modes; the ListView
            // only instantiates the visible window on return.
            model: (face.listVisible && !face.headOnly && face.contentReady) ? face.model : null
            query: face.highlightQuery
            revision: face.resultsRevision
            stableHeight: face.stableContentHeight
            emptyLabel: {
                if (face.displayMode === "commands")
                    return Tr.t("No commands found");

                if (face.displayMode === "theme")
                    return Tr.t("No themes found");

                if (face.displayMode === "emoji")
                    return Tr.t("No emoji match");

                if (face.displayMode === "gifs")
                    return Tr.t("No favourite GIFs yet");

                if (face.displayMode === "clipboard")
                    return Clip.available ? Tr.t("Nothing copied yet") : Tr.t("Clipboard history is off");

                return Tr.t("Nothing matches that");
            }
            emptyHint: {
                if (face.displayMode === "clipboard")
                    return Clip.available ? Tr.t("Anything you copy from here on shows up in this list.") : Tr.t("Install cliphist and what you copy is kept for you.");

                if (face.displayMode === "apps")
                    return Tr.t("Try a shorter word, or start with one of these:");

                return "";
            }
            // the prefixes, offered where an empty result is the moment they help
            showPrefixes: face.displayMode === "apps"
            onPrefixChosen: (p) => {
                searchInput.text = p;
                searchInput.forceActiveFocus();
            }
            onActivated: (index, newInstance) => {
                return face.activated(index, newInstance);
            }
            onDeleteRequested: (index) => {
                return face.deleteRequested(index);
            }
            onHideRequested: (index) => {
                return face.hideRequested(index);
            }
        }

        TranslatePane {
            id: translatePane

            anchors.fill: parent
            visible: face.displayMode === "translate" && face.contentReady
            // one M3 type step below the head's labelLarge, at the same scale
            languageLabelSize: Theme.typeSize("labelMedium") * face.cs
            onFocusInputRequested: face.focusSearch()
            onTabsFocusRequested: face.focusModeTabs()
            onTypeIntoInputRequested: (text) => face.typeIntoInput(text)
        }

        ClipPreview {
            anchors.left: resultList.right
            anchors.leftMargin: Theme.dp(12)
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            visible: face.displayMode === "clipboard"
            entryId: face.clipEntryId
            clearArmed: face.clearArmed
        }

        // Pictures and Live, tall enough to be seen as the two halves of the picker
        Column {
            id: kindRail

            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: Math.max(0, face.kindRailWidth - Theme.dp(12))
            spacing: Theme.dp(8)
            visible: face.pickerMode && face.kindRailWidth > 0

            Repeater {
                model: [{
                    "key": "wallpaper",
                    "label": Tr.t("Pictures"),
                    "icon": "wallpaper"
                }, {
                    "key": "live",
                    "label": Tr.t("Live"),
                    "icon": "movie"
                }]

                Item {
                    id: kind

                    required property var modelData
                    readonly property bool on: face.displayMode === kind.modelData.key
                    readonly property color content: kind.on ? Theme.fgAccent : Theme.subtext

                    width: kindRail.width
                    height: (kindRail.height - kindRail.spacing) / 2

                    Rectangle {
                        anchors.fill: parent
                        radius: Theme.shapeXl
                        color: kind.on ? Theme.accent : Theme.withBlur(Theme.surfaceHigh)

                        Behavior on color {
                            ColorAnimation {
                                duration: Theme.durDefaultEffects
                            }

                        }

                        StateLayer {
                            radius: Theme.shapeXl
                            tint: kind.content
                            onClicked: {
                                face.pickerKindRequested(kind.modelData.key);
                                searchInput.forceActiveFocus();
                            }
                        }

                    }

                    Column {
                        anchors.centerIn: parent
                        spacing: Theme.dp(6)

                        Icon {
                            anchors.horizontalCenter: parent.horizontalCenter
                            name: kind.modelData.icon
                            size: Theme.dp(26)
                            fill: kind.on ? 1 : 0
                            color: kind.content
                        }

                        LText {
                            anchors.horizontalCenter: parent.horizontalCenter
                            role: "labelLarge"
                            text: kind.modelData.label
                            color: kind.content
                        }

                    }

                }

            }

        }

        Loader {
            id: pickerLoader

            anchors.fill: parent
            anchors.leftMargin: kindRail.visible ? face.kindRailWidth : 0
            anchors.rightMargin: face.patternRailOn ? face.patternRailWidth + Theme.dp(10) : 0
            visible: face.pickerMode
            active: face.pickerEverUsed
            source: face.pickerFiles[face.pickerStyle] || face.pickerFiles.strip
            onLoaded: {
                console.log("TABTIMING picker loaded", Date.now());
                pickerRestore.restart();
            }
        }

        // A style change is taken in this order on purpose: the old picker reports
        // index 0 as it is torn down, and the new one does the same while its model
        // arrives, neither of which is the user moving. So the index is read first,
        // moves in the middle are ignored, and the new picker is put back where it was.
        Connections {
            function onWallpaperPickerStyleChanged() {
                if (wallStrip)
                    face.pickerIndex = wallStrip.currentIndex;

                face.pickerSettling = true;
                face.pickerStyle = Prefs.wallpaperPickerStyle;
                pickerRestore.restart();
            }

            target: Prefs
        }

        Timer {
            id: pickerRestore

            interval: 60
            onTriggered: {
                face.restorePickerIndex();
                pickerSettle.restart();
            }
        }

        Timer {
            id: pickerSettle

            interval: 300
            onTriggered: face.pickerSettling = false
        }

        // the picker styles share one interface; these hand it the panel's numbers
        Binding { target: pickerLoader.item; property: "model"; value: face.wallpaperModel; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "heroW"; value: face.wallHeroW; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "heroH"; value: face.wallHeroH; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "midW"; value: face.wallMidW; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "midH"; value: face.wallMidH; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "smallW"; value: face.wallSmallW; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "smallH"; value: face.wallSmallH; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "tinyW"; value: face.wallTinyW; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "tinyH"; value: face.wallTinyH; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "itemGap"; value: face.wallCardGap; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "appliedPath"; value: face.appliedWallpaper; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "filterText"; value: face.highlightQuery; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "live"; value: face.displayMode === "live"; when: pickerLoader.item !== null }
        Binding { target: pickerLoader.item; property: "stableHeight"; value: face.stableContentHeight; when: pickerLoader.item !== null }

        Connections {
            function onChosen(path) {
                face.wallpaperChosen(path);
            }

            function onWallpaperDeleteRequested(path) {
                face.wallpaperDeleteRequested(path);
            }

            function onCurrentIndexChanged() {
                // an empty model reports 0 while it is being refilled; that is
                // not the user picking the first card
                if (pickerLoader.item && pickerLoader.item.count > 0 && !face.pickerSettling) {
                    face.pickerIndex = pickerLoader.item.currentIndex;
                    if (!face.pickerProgrammatic)
                        face.notePickerReach(face.pickerIndex);
                    if (!face.pickerEndSetting)
                        face.pickerEndArmed = false;
                }
            }

            target: pickerLoader.item
            ignoreUnknownSignals: true
        }

        // One column reserved beside the picker for the surface pattern of the
        // card under the cursor. Picking here stores the choice with that
        // wallpaper (deferred until it is applied, unless it already is).
        Item {
            id: patternRail

            visible: face.patternRailOn
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: face.patternRailOn ? face.patternRailWidth : 0
            clip: true

            readonly property string key: face.patternRailKey

            PatternGrid {
                anchors.fill: parent
                anchors.margins: Theme.dp(4)
                visible: patternRail.key !== ""
                wallpaperKey: patternRail.key
                columns: 1
            }

        }

    }

    // m3 search bar: 56dp tall, fully rounded, on surface container high
    Rectangle {
        id: searchBar
        // stays focusable so typing can start while the body is still folded;
        // zero height removes its layout space too
        height: face.headOnly ? 0 : face.searchHeight
        opacity: face.headOnly ? 0 : 1

        readonly property bool typing: searchInput.text !== ""

        x: 0
        y: face.searchTop ? face.headBlock : face.height - face.searchHeight
        width: face.width
        radius: Theme.pill(height)
        color: searchBar.typing ? Theme.withBlur(Theme.surfaceHighest) : Theme.withBlur(Theme.surfaceHigh)

        Behavior on color {
            ColorAnimation {
                duration: Theme.durDefaultEffects
            }

        }

        PatternOverlay {
            anchors.fill: parent
            radius: parent.radius
            smoothing: 0
            intensity: 0.6
            surfaceFill: parent.color
            allowed: !face.headOnly
        }

        Item {
            id: leadingButton

            readonly property bool isBack: face.mode !== "apps"

            width: Math.round(40 * face.cs)
            height: Math.round(40 * face.cs)
            x: Theme.dp(8)
            anchors.verticalCenter: parent.verticalCenter

            Rectangle {
                anchors.fill: parent
                radius: Theme.pill(width)
                color: Theme.text
                opacity: leadingButton.isBack ? (leadTap.pressed ? Theme.statePressed : (leadHover.hovered ? Theme.stateHover : 0)) : 0

                Behavior on opacity {
                    NumberAnimation {
                        duration: Theme.durQuick
                    }

                }

            }

            Icon {
                anchors.centerIn: parent
                name: leadingButton.isBack ? "arrow_back" : face.modeIcon
                size: Math.round(24 * face.cs)
                color: Theme.primary
            }

            HoverHandler {
                id: leadHover

                enabled: leadingButton.isBack
            }

            TapHandler {
                id: leadTap

                enabled: leadingButton.isBack
                onTapped: face.backRequested()
            }

        }

        TextInput {
            id: searchInput

            // m3 InputTextFont: body large, on surface
            readonly property int typeSize: Math.round(Theme.typeSize("bodyLarge") * face.cs)

            anchors.left: leadingButton.right
            anchors.leftMargin: Theme.dp(8)
            anchors.right: powerChips.visible ? powerChips.left : clearButton.left
            anchors.rightMargin: Theme.dp(8)
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: searchInput.typeSize
            font.variableAxes: Theme.axes(searchInput.typeSize, Theme.typeWeight("bodyLarge"), 0)
            clip: true
            focus: true
            selectByMouse: true
            selectionColor: Theme.alpha(Theme.accent, 0.35)
            selectedTextColor: Theme.text
            onTextChanged: face.resetSelection()
            onActiveFocusChanged: if (searchInput.activeFocus) face.tabsFocused = false
            Accessible.name: Tr.t("Search")
            Accessible.description: face.placeholder
            Accessible.editable: true
            Accessible.searchEdit: true
            Accessible.focusable: true
            Accessible.focused: searchInput.activeFocus
            // the picker takes one pair of arrows (Settings -> Theme -> Arrow keys)
            // and the search field keeps the other; Tiles is a grid and takes all four
            Keys.onUpPressed: (event) => {
                if (face.gridVisible) {
                    if (!face.revealGrid())
                        appsGrid.stepVertical(-1);
                    event.accepted = true;
                } else if (face.emojiVisible) {
                    emojiGrid.stepVertical(-1);
                    event.accepted = true;
                } else if (face.gifVisible) {
                    gifBento.stepVertical(-1);
                    event.accepted = true;
                } else if (face.listVisible) {
                    resultList.step(-1);
                    event.accepted = true;
                } else if (face.pickerMode && wallStrip && face.pickerGrid)
                    wallStrip.stepVertical(-1);
                else if (face.pickerMode && wallStrip && face.pickerUpDown)
                    wallStrip.step(-1);

            }
            Keys.onDownPressed: (event) => {
                if (face.gridVisible) {
                    if (!face.revealGrid())
                        appsGrid.stepVertical(1);
                    event.accepted = true;
                } else if (face.displayMode === "translate") {
                    translatePane.activateLanguage();
                } else if (face.emojiVisible) {
                    emojiGrid.stepVertical(1);
                    event.accepted = true;
                } else if (face.gifVisible) {
                    gifBento.stepVertical(1);
                    event.accepted = true;
                } else if (face.listVisible) {
                    resultList.step(1);
                    event.accepted = true;
                } else if (face.pickerMode && wallStrip && face.pickerGrid)
                    wallStrip.stepVertical(1);
                else if (face.pickerMode && wallStrip && face.pickerUpDown)
                    wallStrip.step(1);

            }
            Keys.onLeftPressed: (event) => {
                if (face.gridVisible) {
                    if (!face.revealGrid())
                        appsGrid.stepHorizontal(-1);
                    event.accepted = true;
                } else if (face.emojiVisible) {
                    emojiGrid.stepHorizontal(-1);
                    event.accepted = true;
                } else if (face.gifVisible) {
                    gifBento.stepHorizontal(-1);
                    event.accepted = true;
                } else if (face.pickerMode && (face.pickerGrid || !face.pickerUpDown)) {
                    if (wallStrip)
                        wallStrip.step(-1);
                    event.accepted = true;
                } else {
                    event.accepted = false;
                }
            }
            Keys.onRightPressed: (event) => {
                if (face.gridVisible) {
                    if (!face.revealGrid())
                        appsGrid.stepHorizontal(1);
                    event.accepted = true;
                } else if (face.emojiVisible) {
                    emojiGrid.stepHorizontal(1);
                    event.accepted = true;
                } else if (face.gifVisible) {
                    gifBento.stepHorizontal(1);
                    event.accepted = true;
                } else if (face.pickerMode && (face.pickerGrid || !face.pickerUpDown) && face.wallpaperModel) {
                    if (wallStrip)
                        wallStrip.step(1);
                    event.accepted = true;
                } else {
                    event.accepted = false;
                }
            }
            Keys.onDeletePressed: (event) => {
                // browsing the picker: Delete trashes the highlighted card.
                // With a filter typed the key belongs to the search field.
                if (face.pickerMode && face.highlightQuery === "" && wallStrip && wallStrip.deleteHighlighted()) {
                    event.accepted = true;
                } else if (face.displayMode === "clipboard" && (event.modifiers & Qt.ControlModifier) && (event.modifiers & Qt.ShiftModifier)) {
                    face.armOrClear();
                    event.accepted = true;
                } else if (face.displayMode === "clipboard" && resultList.isSelectable(resultList.currentIndex)) {
                    face.deleteRequested(resultList.currentIndex);
                    event.accepted = true;
                } else {
                    event.accepted = false;
                }
            }
            Keys.onTabPressed: (event) => {
                face.cycleMode(event.modifiers & Qt.ShiftModifier ? -1 : 1);
                event.accepted = true;
            }
            Keys.onBacktabPressed: (event) => {
                face.cycleMode(-1);
                event.accepted = true;
            }
            // Ctrl and a digit jumps straight to a mode, in the order the head shows them
            Keys.onPressed: (event) => {
                if (face.gifVisible && event.key === Qt.Key_R) {
                    if ((event.modifiers & Qt.ControlModifier) !== 0
                            && (event.modifiers & (Qt.AltModifier | Qt.MetaModifier)) === 0) {
                        if ((event.modifiers & Qt.ShiftModifier) !== 0)
                            gifBento.jumpRandomBack();
                        else
                            gifBento.jumpRandom();
                        event.accepted = true;
                        return ;
                    }
                }
                if (face.pickerMode && event.key === Qt.Key_R) {
                    if ((event.modifiers & Qt.ControlModifier) !== 0
                            && (event.modifiers & (Qt.AltModifier | Qt.MetaModifier)) === 0) {
                        if ((event.modifiers & Qt.ShiftModifier) !== 0)
                            face.jumpRandomBack();
                        else
                            face.jumpRandom();
                        event.accepted = true;
                        return ;
                    }
                    // Shift+R used to be the random picker; swallow it so it
                    // cannot filter the query and move the selection instead
                    if ((event.modifiers & Qt.ShiftModifier) !== 0) {
                        event.accepted = true;
                        return ;
                    }
                }
                if (face.pickerMode && (event.key === Qt.Key_Home || event.key === Qt.Key_End)) {
                    // End resumes at the furthest card reached this boot. A
                    // typed filter is a different list, so it keeps its old
                    // local-end behaviour.
                    if (event.key === Qt.Key_End)
                        face.highlightQuery === "" ? face.jumpReach() : face.jumpLocal("end");
                    else
                        face.jumpLocal("start");
                    event.accepted = true;
                    return ;
                }
                if (event.key === Qt.Key_Super_L || event.key === Qt.Key_Super_R) {
                    face.closeRequested()
                    event.accepted = true
                    return ;
                }
                if ((event.modifiers & Qt.ControlModifier) !== 0 && event.key === Qt.Key_V && face.displayMode === "translate") {
                    // Start the image probe but leave the event unaccepted so a
                    // text clipboard still pastes into the field as usual.
                    face.pasteTranslateImage();
                    return ;
                }
                if (face.gridVisible && (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown)) {
                    if (!face.revealGrid())
                        appsGrid.pageMove(event.key === Qt.Key_PageDown ? 1 : -1);
                    event.accepted = true;
                    return ;
                }
                if (face.emojiVisible && (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown)) {
                    emojiGrid.pageMove(event.key === Qt.Key_PageDown ? 1 : -1);
                    event.accepted = true;
                    return ;
                }
                if (face.gifVisible && (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown)) {
                    gifBento.pageMove(event.key === Qt.Key_PageDown ? 1 : -1);
                    event.accepted = true;
                    return ;
                }
                if (!(event.modifiers & Qt.ControlModifier) || event.key < Qt.Key_1 || event.key > Qt.Key_9) {
                    event.accepted = false;
                    return ;
                }
                var at = event.key - Qt.Key_1;
                if (at < face.modes.length)
                    face.modeRequested(face.modes[at].key);

                event.accepted = true;
            }
            Keys.onEscapePressed: face.closeRequested()
            // Holding Return is a repeat, not a request for another launch.
            // The dock also debounces a slow second press while the panel is
            // closing; this stops the keyboard's own auto-repeat at the source.
            Keys.onReturnPressed: (event) => {
                if (event.isAutoRepeat) {
                    event.accepted = true;
                    return;
                }
                face.submit((event.modifiers & (Qt.ShiftModifier | Qt.ControlModifier)) !== 0);
            }
            Keys.onEnterPressed: (event) => {
                if (event.isAutoRepeat) {
                    event.accepted = true;
                    return;
                }
                face.submit((event.modifiers & (Qt.ShiftModifier | Qt.ControlModifier)) !== 0);
            }

            // the placeholder rolls over when the mode changes, rather than cutting
            LText {
                id: ghost

                anchors.verticalCenter: parent.verticalCenter
                x: Theme.dp(2)
                role: "bodyLarge"
                size: searchInput.typeSize
                text: face.placeholder
                color: Theme.subtext
                Accessible.ignored: true
                visible: searchInput.text === ""
                z: -1

                onTextChanged: rollIn.restart()

                SequentialAnimation {
                    id: rollIn

                    ParallelAnimation {
                        NumberAnimation {
                            target: ghost
                            property: "opacity"
                            from: 0
                            to: 1
                            duration: Theme.durEnter
                        }

                        NumberAnimation {
                            target: ghost
                            property: "anchors.verticalCenterOffset"
                            from: 7
                            to: 0
                            duration: Theme.durEnter
                            easing.type: Easing.Bezier
                            easing.bezierCurve: Theme.easeEmphasizedDecel
                        }

                    }

                }

            }

        }

        // in a fixed order whatever order they were picked in; restart, shut down
        // and log out turn to the error colour and want a second press
        Row {
            id: powerChips

            readonly property var shown: Power.actions.filter((a) => {
                return face.powerButtons.indexOf(a.id) !== -1;
            })

            visible: face.showPowerChips && !searchBar.typing && face.mode === "apps" && powerChips.shown.length > 0
            anchors.right: parent.right
            anchors.rightMargin: Theme.dp(8)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Theme.dp(2)

            Repeater {
                model: powerChips.shown

                Item {
                    id: chip

                    required property var modelData
                    readonly property bool armed: face.armedPower === chip.modelData.id

                    width: Math.round(36 * face.cs)
                    height: Math.round(36 * face.cs)

                    Rectangle {
                        anchors.fill: parent
                        radius: chip.armed ? Math.round(10 * face.cs) : Theme.pill(width)
                        color: chip.armed ? Theme.error : Theme.text
                        opacity: chip.armed ? 1 : (chipTap.pressed ? Theme.statePressed : (chipHover.hovered ? Theme.stateHover : 0))

                        Behavior on radius {
                            NumberAnimation {
                                duration: Theme.durFastSpatial
                                easing.type: Easing.Bezier
                                easing.bezierCurve: Theme.curveFastSpatial
                            }

                        }

                    }

                    Icon {
                        anchors.centerIn: parent
                        name: chip.modelData.icon
                        size: Math.round(20 * face.cs)
                        color: chip.armed ? Theme.fgError : (chipHover.hovered ? Theme.text : Theme.subtext)
                    }

                    HoverHandler {
                        id: chipHover
                    }

                    TapHandler {
                        id: chipTap

                        onTapped: face.powerChipTapped(chip.modelData.id)
                    }

                }

            }

        }

        Item {
            id: clearButton

            width: searchBar.typing ? Math.round(40 * face.cs) : 0
            height: Math.round(40 * face.cs)
            anchors.right: parent.right
            anchors.rightMargin: searchBar.typing ? Theme.dp(8) : 0
            anchors.verticalCenter: parent.verticalCenter
            visible: searchBar.typing

            Rectangle {
                anchors.fill: parent
                radius: Theme.pill(width)
                color: Theme.text
                opacity: clearTap.pressed ? Theme.statePressed : (clearHover.hovered ? Theme.stateHover : 0)

                Behavior on opacity {
                    NumberAnimation {
                        duration: Theme.durQuick
                    }

                }

            }

            Icon {
                anchors.centerIn: parent
                name: "close"
                size: Math.round(22 * face.cs)
                color: clearHover.hovered ? Theme.text : Theme.subtext
            }

            HoverHandler {
                id: clearHover
            }

            TapHandler {
                id: clearTap

                onTapped: {
                    searchInput.text = "";
                    searchInput.forceActiveFocus();
                }
            }

            Behavior on width {
                NumberAnimation {
                    duration: Theme.durShort
                    easing.type: Easing.OutCubic
                }

            }

        }

    }

}
