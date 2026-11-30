import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Mpris
import Quickshell.Wayland
import qs
pragma Singleton

// Local depth parallax for every wallpaper Lucid can show. A small Python
// worker (depth-engine.py) owns the Depth Anything V2 ONNX session and the
// 16-bit cache; this singleton only decides which image to sample, starts one
// request at a time, and publishes the paths to the background renderer.
//
// Moving wallpapers use the same depth map as their poster frame. Video keeps
// playing in the renderer. Workshop scenes get their static layers depth-warped
// inside skwd (see we-scene.py and the patched renderer), so this QML surface
// stays off for them. Widgets stay above this Background-layer surface, so
// their glass blurs the parallax without any extra clipping path.
Singleton {
    id: root

    readonly property string home: Quickshell.env("HOME")
    readonly property string assetsScript: home + "/.config/quickshell/luciddocks/spatial-assets.py"
    readonly property string depthScript: home + "/.config/quickshell/luciddocks/depth-engine.py"
    readonly property string prepScript: home + "/.config/quickshell/luciddocks/spatial-prep.py"
    // CUDA 12 ONNX Runtime when the venv is ready, else the system Python.
    readonly property string ortPython: home + "/.config/quickshell/luciddocks/ort-python.sh"
    readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || "/tmp"
    readonly property string progressPath: runtimeDir + "/lucid-spatial-depth.json"
    readonly property string pauseMarker: runtimeDir + "/lucid-spatial-paused"
    readonly property string readyFile: runtimeDir + "/lucid-spatial-ready.json"
    readonly property string requestFile: runtimeDir + "/lucid-spatial-request.json"
    // Wallpaper Engine scenes are depth-rendered inside skwd itself, so the
    // QML spatial surface stays off for them.
    readonly property bool isScene: root.sourcePath.indexOf("skwd:we:") === 0
        || root.sourcePath.indexOf("/431960/") !== -1
        || (root.entry && String(root.entry.kind || "") === "we")
        // sourcePath can still be a stale requested still while SkwdWall has
        // already moved to a scene/video. That left the old spatial layer on
        // the main output, covering the new wallpaper on only that monitor.
        || SkwdWall.currentKind === "we"
        || SkwdWall.currentPath.indexOf("skwd:we:") === 0
        || SkwdWall.currentPath.indexOf("/431960/") !== -1
    readonly property bool enabled: Prefs.spatialWallpapers && !root.isScene

    readonly property string currentPath: {
        if (SkwdWall.enabled)
            return SkwdWall.currentPath;
        return LiveWall.video !== "" ? LiveWall.video : LiveWall.picture;
    }
    property string requestedPath: ""
    property string requestedToken: ""
    property double requestedAt: 0
    // The last request file token already staged. FileView emits onLoaded for
    // its initial read and again for every watched change; processing the same
    // token twice would restart staging and clear the surface-ready map.
    property string stagedToken: ""
    readonly property string sourcePath: root.requestedPath !== "" ? root.requestedPath : root.currentPath
    readonly property var entry: SkwdWall.entryForPath(root.sourcePath)
    readonly property string currentKey: {
        if (root.sourcePath.indexOf("skwd:we:") === 0)
            return root.sourcePath.substring(5);
        if (root.entry && root.entry.key)
            return String(root.entry.key);
        return root.sourcePath;
    }
    readonly property var liveEntry: {
        const map = SkwdWall.livePreviews || {};
        return map[root.currentKey] || map[root.sourcePath] || ({});
    }

    property int generation: 0
    property int depthGeneration: 0
    property var assets: ({})
    property string motionPath: ""
    property string posterPath: ""
    property string motionKind: ""
    readonly property string sourceKind: String((root.assets && root.assets.kind) || "")
    property string depthPath: ""
    property string depthPoster: ""
    property string backgroundPath: ""
    property string mattePath: ""
    property string influencePath: ""
    property string segmentation: ""
    // "none" means the picture has no separable foreground (landscape,
    // abstract art). The depth mesh still draws the whole image, but the
    // widget subject cutout has nothing to paint, so it stays unmapped.
    readonly property bool hasSubject: root.segmentation !== "none"
    property int sourceWidth: 0
    property int sourceHeight: 0
    // Assets being prepared for the next wallpaper. The renderer keeps using
    // the committed fields above until these are complete, so switching does
    // not blank the old 3D wallpaper before the reveal covers it.
    property var nextAssets: ({})
    property string nextMotionPath: ""
    property string nextPosterPath: ""
    property string nextMotionKind: ""
    property string nextDepthPath: ""
    property string nextDepthPoster: ""
    property string nextBackgroundPath: ""
    property string nextMattePath: ""
    property string nextInfluencePath: ""
    property string nextSegmentation: ""
    property int nextSourceWidth: 0
    property int nextSourceHeight: 0
    property string renderPath: ""
    property string status: ""
    property string error: ""
    // A local mesh job is using the whole GPU. Drop the 3D wallpaper to the
    // flat one so the shell keeps its framebuffers while that job runs.
    property bool meshBusy: false
    // True while the launcher (or another shell overlay that covers the
    // wallpaper) is on screen. SpatialShake uses it to stop the idle 30 Hz
    // fullscreen 3D repaint; the mesh keeps its last pose, so there is no
    // snap when the overlay closes.
    property bool launcherOpen: false
    // The depth/parallax layer is expensive: each tick repaints a fullscreen
    // 3D surface on every output. Render it on the main output only; the side
    // outputs keep the ordinary wallpaper underneath. Set true to restore the
    // old all-outputs behavior.
    property bool renderOnSecondary: false
    property bool backendPaused: false
    property string lastPath: ""
    // Bumped by compositor focus/window events. Surfaces use it to pause their
    // animation when a real client window is on top of them, while the mesh
    // and its textures stay resident.
    property int focusRevision: 0
    // screen name -> first usable frame is on screen; the reveal waits for
    // every output, not just the one the pointer happened to be on
    property var surfaceReady: ({})
    property int surfaceRevision: 0
    property int surfaceReportCount: 0
    // Latch the first "usable frame on every output" for this request. The
    // live revealReady flag can flicker false for a frame when a mesh is
    // rebuilt, and the apply only samples the published file once: without a
    // latch it can miss the ready window and open the iris too early.
    property bool readyLatched: false
    // Hyprland has no DPMS event on its socket, and Quickshell's cached
    // monitor objects do not necessarily refresh on a DPMS change. A 0.5 Hz
    // query of the real `hyprctl monitors` state is the only reliable source.
    // The 30 Hz scene timers read this and stop when every output is off.
    property bool dpmsAwake: true
    // The idle daemon powers the outputs down after 60 s. Mirror that timeout
    // so a stale DPMS field cannot keep the 30 Hz scene alive; playback keeps
    // the guard from freezing a video that is deliberately holding the screen.
    readonly property bool mediaPlaying: {
        const players = Mpris.players ? Mpris.players.values : [];
        for (let i = 0; i < players.length; i++) {
            if (players[i].isPlaying)
                return true;
        }
        return false;
    }
    readonly property bool displaysAwake: root.dpmsAwake
        && !(idleTimeout.isIdle && !root.mediaPlaying)

    readonly property bool hasVisual: root.motionPath !== "" && root.depthPath !== ""
    // The 3D layer only covers the wallpaper it was built for. While the next
    // one is staging it fades out, leaving skwd's flat wallpaper visible, and
    // fades back in when the new depth/matte/mesh are committed.
    readonly property bool visualVisible: root.enabled && root.hasVisual
        && root.renderPath === root.sourcePath && !root.meshBusy
    readonly property bool ready: root.enabled && root.renderPath === root.sourcePath
        && root.depthPath !== "" && root.motionPath !== ""
    readonly property bool layeredReady: root.ready && root.backgroundPath !== ""
        && root.mattePath !== "" && root.influencePath !== ""
    // committed renderer state: independent of whether the next wallpaper is
    // still being prepared
    readonly property bool layeredVisual: root.hasVisual && root.backgroundPath !== ""
        && root.mattePath !== "" && root.influencePath !== ""
    // animated sources are stopped in their normal backend while the spatial
    // surface owns the screen; stills do not need that handover
    readonly property bool playbackActive: root.hasVisual && root.motionKind !== "" && root.motionKind !== "image"
    readonly property bool allSurfacesReady: {
        root.surfaceRevision;
        const screens = Quickshell.screens;
        if (!screens || screens.length === 0)
            return false;
        for (let i = 0; i < screens.length; i++) {
            const screen = screens[i];
            // Side outputs do not draw the 3D layer while renderOnSecondary is
            // off (SpatialWindows keeps their layer unmapped), so they have no
            // first frame to wait for. Requiring them here left ready=false on
            // every apply and held the iris until the spatial-wait timeout.
            if (!root.renderOnSecondary && screen !== Monitors.mainScreen)
                continue;
            if (root.surfaceReady[screen.name] !== true)
                return false;
        }
        return true;
    }
    readonly property bool revealReady: root.enabled && root.sourcePath !== ""
        && root.renderPath === root.sourcePath && root.ready && root.allSurfacesReady
    readonly property string motionUrl: root.urlFor(root.motionPath)
    readonly property string posterUrl: root.urlFor(root.posterPath)
    readonly property string depthUrl: root.urlFor(root.depthPath)
    readonly property string backgroundUrl: root.urlFor(root.backgroundPath)
    readonly property string matteUrl: root.urlFor(root.mattePath)
    readonly property string influenceUrl: root.urlFor(root.influencePath)

    function urlFor(path) {
        if (path === "" || path === undefined || path === null)
            return "";
        const value = String(path);
        if (value.indexOf("http://") === 0 || value.indexOf("https://") === 0 || value.indexOf("file://") === 0)
            return value;
        return "file://" + value.split("/").map(encodeURIComponent).join("/");
    }

    // True when the focused client window actually hides the wallpaper on this
    // screen (fullscreen or effectively full-bleed). A small focused terminal
    // used to freeze the whole scene even though most of the wallpaper was
    // still visible. A layer-shell surface (launcher, dock, widgets) does not
    // become activeToplevel, so opening those never pauses the wallpaper.
    function screenHasFocusedWindow(screen) {
        root.focusRevision;
        if (!screen || !Hyprland.activeToplevel)
            return false;
        const info = Hyprland.activeToplevel.lastIpcObject || ({});
        if (!info.size || info.size[0] <= 0 || info.mapped === false || info.hidden)
            return false;
        const fullscreen = Number(info.fullscreen || 0);
        const covers = info.size[0] >= screen.width * 0.98
            && info.size[1] >= screen.height * 0.98;
        if (fullscreen < 2 && !covers)
            return false;
        const monitor = Hyprland.monitorFor(screen);
        if (!monitor)
            return false;
        if (info.monitor !== undefined && info.monitor !== monitor.id)
            return false;
        const workspace = Hyprland.activeToplevel.workspace || info.workspace;
        if (!workspace)
            return false;
        if (monitor.activeWorkspace && workspace.id === monitor.activeWorkspace.id)
            return true;
        const special = monitor.lastIpcObject && monitor.lastIpcObject.specialWorkspace;
        return special && String(workspace.name || "") === String(special.name || "");
    }

    // True when any mapped client window lives on the screen's active
    // workspace. This is deliberately broader than screenHasFocusedWindow():
    // a windowed app still means the user is working on that workspace, so the
    // wallpaper should hold its last 3D frame instead of animating behind it.
    function screenHasWindow(screen) {
        root.focusRevision;
        if (!screen || !Hyprland.toplevels)
            return false;
        const monitor = Hyprland.monitorFor(screen);
        if (!monitor || !monitor.activeWorkspace)
            return false;
        const wsId = monitor.activeWorkspace.id;
        const list = Hyprland.toplevels.values;
        for (let i = 0; i < list.length; i++) {
            const t = list[i];
            const info = t ? t.lastIpcObject : null;
            if (!info || info.hidden || info.mapped === false)
                continue;
            if (!info.size || info.size[0] <= 0 || info.size[1] <= 0)
                continue;
            const cls = String(info.class || info.initialClass || "");
            if (cls === "org.quickshell" || cls === "quickshell")
                continue;
            if (info.workspace && info.workspace.id === wsId)
                return true;
        }
        return false;
    }

    readonly property bool allScreensFocused: {
        root.focusRevision;
        const screens = Quickshell.screens;
        if (!screens || screens.length === 0)
            return false;
        for (let i = 0; i < screens.length; i++) {
            if (!root.screenHasFocusedWindow(screens[i]))
                return false;
        }
        return true;
    }

    function reportSurface(name, ready) {
        if (!name || root.renderPath !== root.sourcePath)
            return ;
        root.surfaceReportCount++;
        const was = root.surfaceReady[name] === true;
        if (was === (ready === true))
            return ;
        const next = {};
        for (const key in root.surfaceReady)
            next[key] = root.surfaceReady[key];
        next[name] = ready === true;
        if (ready === true)
        root.surfaceReady = next;
        root.surfaceRevision++;
    }

    function acceptRequest(text) {
        var data = null;
        try {
            data = JSON.parse(text);
        } catch (e) {
            return ;
        }
        if (!data || !data.path || !data.token)
            return ;
        if (data.created && Date.now() - Number(data.created) > 15000)
            return ;
        const token = String(data.token);
        if (token === root.stagedToken)
            return ;
        root.stagedToken = token;
        root.requestedPath = String(data.path);
        root.requestedToken = token;
        root.requestedAt = Number(data.created || Date.now());
        requestExpiry.restart();
        root.lastPath = "";
        root.surfaceReady = ({});
        root.surfaceRevision++;
        root.readyLatched = false;
        root.reload(true);
        readyPublish.restart();
    }

    function publishReady() {
        const payload = JSON.stringify({
            "path": root.sourcePath,
            "token": root.requestedToken,
            // The reveal waits on this flag. It used to be written as `true` as
            // soon as the request was accepted, so the iris opened while depth,
            // matte and the first mesh were still being built. Only claim ready
            // once every output has a usable frame; when spatial is off (or the
            // wallpaper is a scene) there is nothing to wait for.
            "ready": !root.enabled || root.readyLatched || root.revealReady,
            "mesh": root.layeredReady && root.surfaceRevision > 0,
            "error": root.error,
            "seq": Date.now()
        });
        Quickshell.execDetached(["sh", "-c", "printf '%s' \"$1\" > \"$2\"", "sh", payload, root.readyFile]);
    }

    function clear() {
        assetsProc.running = false;
        depthProc.running = false;
        root.assets = ({});
        root.motionPath = "";
        root.posterPath = "";
        root.motionKind = "";
        root.depthPath = "";
        root.depthPoster = "";
        root.backgroundPath = "";
        root.mattePath = "";
        root.influencePath = "";
        root.segmentation = "";
        root.nextAssets = ({});
        root.nextMotionPath = "";
        root.nextPosterPath = "";
        root.nextMotionKind = "";
        root.nextDepthPath = "";
        root.nextDepthPoster = "";
        root.nextBackgroundPath = "";
        root.nextMattePath = "";
        root.nextInfluencePath = "";
        root.nextSegmentation = "";
        root.nextSourceWidth = 0;
        root.nextSourceHeight = 0;
        root.renderPath = "";
        root.surfaceReady = ({});
        root.surfaceRevision++;
        root.readyLatched = false;
        root.sourceWidth = 0;
        root.sourceHeight = 0;
        root.status = "";
        root.error = "";
    }

    function reload(force) {
        if (!root.enabled || root.sourcePath === "") {
            root.clear();
            return ;
        }
        if (force !== true && root.sourcePath === root.lastPath && (root.assets && root.assets.ok))
            return ;
        if (root.sourcePath !== root.lastPath) {
            // Keep the committed visual alive; stage the next one separately.
            root.nextAssets = ({});
            root.nextMotionPath = "";
            root.nextPosterPath = "";
            root.nextMotionKind = "";
            root.nextDepthPath = "";
            root.nextDepthPoster = "";
            root.nextBackgroundPath = "";
            root.nextMattePath = "";
            root.nextInfluencePath = "";
            root.nextSegmentation = "";
            root.nextSourceWidth = 0;
            root.nextSourceHeight = 0;
            root.surfaceReady = ({});
            root.surfaceRevision++;
        }
        root.lastPath = root.sourcePath;
        root.generation++;
        assetsProc.running = false;
        assetsProc.path = root.sourcePath;
        assetsProc.gen = root.generation;
        assetsStart.restart();
        root.status = "Preparing spatial assets";
    }

    function startDepth() {
        if (!root.enabled || root.nextPosterPath === "")
            return ;
        root.depthGeneration++;
        depthProc.running = false;
        prepProc.running = false;
        depthProc.image = root.nextPosterPath;
        depthProc.gen = root.depthGeneration;
        depthStart.restart();
        root.status = "Generating depth map";
        root.error = "";
    }

    function commitVisual() {
        if (root.nextMotionPath === "" || root.nextDepthPath === "")
            return ;
        // A forced re-stage of the wallpaper that is already committed (live
        // previews arriving after boot, or the same picture picked again) does
        // not change what the surfaces render. Clearing the ready map then would
        // leave it empty: renderPath does not change, so nothing re-reports.
        const sameVisual = root.renderPath === root.sourcePath;
        root.assets = root.nextAssets;
        root.motionPath = root.nextMotionPath;
        root.posterPath = root.nextPosterPath;
        root.motionKind = root.nextMotionKind;
        root.depthPath = root.nextDepthPath;
        root.depthPoster = root.nextDepthPoster;
        root.backgroundPath = root.nextBackgroundPath;
        root.mattePath = root.nextMattePath;
        root.influencePath = root.nextInfluencePath;
        root.segmentation = root.nextSegmentation;
        root.sourceWidth = root.nextSourceWidth;
        root.sourceHeight = root.nextSourceHeight;
        // Clear before changing renderPath: the renderPath change notification
        // makes each surface report, and clearing afterwards would erase it.
        if (!sameVisual) {
            root.surfaceReady = ({});
        }
        root.surfaceRevision++;
        root.renderPath = root.sourcePath;
        root.status = "";
        root.error = "";
    }

    function acceptAssets(text, path, gen) {
        if (gen !== root.generation || path !== root.sourcePath || !root.enabled)
            return ;
        var data = null;
        try {
            data = JSON.parse(text);
        } catch (e) {
            root.error = "spatial assets: invalid response";
            root.status = root.error;
            return ;
        }
        if (!data || !data.ok || !data.motion || !data.poster) {
            root.error = String((data && data.error) || "no spatial source");
            root.status = root.error;
            return ;
        }

        root.nextAssets = data;
        root.nextMotionPath = String(data.motion || "");
        root.nextMotionKind = String(data.motionKind || "image");
        root.nextPosterPath = String(data.poster || "");
        root.nextSourceWidth = Number(data.width || 0);
        root.nextSourceHeight = Number(data.height || 0);
        root.nextDepthPath = "";
        root.nextBackgroundPath = "";
        root.nextMattePath = "";
        root.nextInfluencePath = "";
        root.nextSegmentation = "";
        root.nextDepthPoster = root.nextPosterPath;
        root.startDepth();
    }

    function acceptDepth(text, gen) {
        if (gen !== root.depthGeneration)
            return ;
        var data = null;
        try {
            data = JSON.parse(text);
        } catch (e) {
            root.error = "depth engine: invalid response";
            root.status = root.error;
            return ;
        }
        if (!data || !data.ok || !data.depth) {
            root.error = String((data && data.error) || "depth generation failed");
            root.status = root.error;
            root.depthPath = "";
            return ;
        }
        root.nextDepthPath = String(data.depth || "");
        root.error = "";
        root.status = "Preparing foreground matte";
        prepStart.restart();
    }

    function acceptPrep(text, gen) {
        if (gen !== root.generation)
            return ;
        var data = null;
        try {
            data = JSON.parse(text);
        } catch (e) {
            root.error = "spatial prep: invalid response";
            root.status = root.error;
            return ;
        }
        if (!data || !data.ok || !data.background || !data.matte || !data.influence) {
            root.nextBackgroundPath = "";
            root.nextMattePath = "";
            root.nextInfluencePath = "";
            root.nextSegmentation = "";
            root.status = "";
            root.commitVisual();
            return ;
        }
        root.nextBackgroundPath = String(data.background || "");
        root.nextMattePath = String(data.matte || "");
        root.nextInfluencePath = String(data.influence || "");
        root.nextSegmentation = String(data.segmentation || "");
        root.commitVisual();
    }

    function syncBackend() {
        if (!SkwdWall.enabled)
            return ;
        // A reveal is a fullscreen opaque animation: skwd's Vulkan wallpaper
        // cannot be seen underneath and its renderer competes for the GPU.
        // Hold it for the duration, then hand the screen back.
        const want = root.playbackActive || Theme.revealActive;
        if (want === root.backendPaused)
            return ;
        root.backendPaused = want;
        backend.pause = want;
        backend.running = true;
        Quickshell.execDetached(["sh", "-c", want ? "touch \"$0\"" : "rm -f \"$0\"", root.pauseMarker]);
    }

    function releaseBackend() {
        if (!SkwdWall.enabled || !root.backendPaused)
            return ;
        root.backendPaused = false;
        backend.pause = false;
        backend.running = true;
        Quickshell.execDetached(["sh", "-c", "rm -f \"$0\"", root.pauseMarker]);
    }

    function ensureLayerOrder() {
        layerOrder.running = true;
    }

    onIsSceneChanged: readyPublish.restart()
    onEnabledChanged: {
        readyPublish.restart();
        if (root.enabled) {
            root.ensureLayerOrder();
            root.reload();
        } else {
            root.clear();
            root.releaseBackend();
        }
    }
    onCurrentPathChanged: {
        readyPublish.restart();
        if (root.requestedPath === "" && (SkwdWall.currentPath !== "" || !SkwdWall.enabled))
            root.reload();
    }
    onPlaybackActiveChanged: root.syncBackend()
    Connections {
        target: Theme

        function onRevealActiveChanged() {
            root.syncBackend();
        }
    }

    Component.onCompleted: {
        if (!root.enabled)
            return ;
        root.ensureLayerOrder();
        // a crash can leave skwd paused; the marker says the pause was ours
        Quickshell.execDetached(["sh", "-c", "[ -f \"$0\" ] && skwd-helm resume >/dev/null 2>&1; rm -f \"$0\"", root.pauseMarker]);
        root.reload();
    }

    Connections {
        target: SkwdWall

        function onCurrentPathChanged() {
            if (root.enabled)
                root.reload();
        }
        function onLivePreviewsChanged() {
            if (root.enabled)
                root.reload(true);
        }
        function onItemsChanged() {
            if (root.enabled)
                root.reload();
        }
    }

    Connections {
        target: Prefs

        // A different depth model has its own cache contract, so the wallpaper
        // on screen has to be staged again (its depth map is rebuilt once).
        function onSpatialDepthModelChanged() {
            if (!root.enabled)
                return ;
            root.lastPath = "";
            root.reload(true);
        }

    }

    Connections {
        target: LiveWall

        function onVideoChanged() {
            if (root.enabled)
                root.reload();
        }
        function onPictureChanged() {
            if (root.enabled)
                root.reload();
        }
    }

    Connections {
        target: Hyprland

        function onRawEvent(event) {
            const name = event.name;
            if (name === "configreloaded" && root.enabled && !layerOrder.running)
                root.ensureLayerOrder();
            // One refresh for every spatial surface instead of one per screen.
            // Focus changes also decide whether the mesh animation runs.
            if (name === "activewindow" || name === "activewindowv2"
                    || name === "openwindow" || name === "closewindow"
                    || name === "movewindow" || name === "movewindowv2"
                    || name === "workspace" || name === "workspacev2"
                    || name === "activespecial" || name === "activespecialv2"
                    || name === "fullscreen" || name === "changefloatingmode") {
                root.focusRevision++;
                if (!windowRefresh.running)
                    windowRefresh.restart();
            }
        }
    }

    Timer {
        id: windowRefresh

        interval: 16
        repeat: false
        onTriggered: Hyprland.refreshToplevels()
    }

    IdleMonitor {
        id: idleTimeout

        enabled: root.enabled
        timeout: 60
        respectInhibitors: true
    }

    Timer {
        id: dpmsPoll

        interval: 2000
        repeat: true
        running: root.enabled
        onTriggered: {
            if (!dpmsProbe.running)
                dpmsProbe.running = true;
        }
    }

    Process {
        id: dpmsProbe

        command: ["hyprctl", "monitors", "-j"]
        running: false
        stdout: StdioCollector {
            onStreamFinished: {
                var list = null;
                try {
                    list = JSON.parse(text());
                } catch (e) {
                    return ;
                }
                if (!list || list.length === undefined || list.length === 0)
                    return ;
                var known = false;
                var awake = false;
                for (var i = 0; i < list.length; i++) {
                    const monitor = list[i];
                    if (typeof monitor.dpmsStatus !== "boolean")
                        continue;
                    known = true;
                    if (monitor.dpmsStatus)
                        awake = true;
                }
                if (known)
                    root.dpmsAwake = awake;
            }
        }
    }

    FileView {
        id: requestStore

        path: root.requestFile
        watchChanges: true
        printErrors: false
        // watchChanges does not re-read the file on its own here; the change
        // signal only queues a reload, which then emits onLoaded.
        onFileChanged: requestStore.reload()
        onLoaded: root.acceptRequest(text())
    }

    Timer {
        id: requestExpiry

        interval: 45000
        repeat: false
        running: root.requestedPath !== ""
        onTriggered: {
            if (root.currentPath !== "" && root.currentPath !== root.requestedPath) {
                root.requestedPath = "";
                root.requestedToken = "";
                root.requestedAt = 0;
                root.lastPath = "";
                root.reload(true);
            }
        }
    }

    Timer {
        id: readyPublish

        interval: 120
        repeat: false
        onTriggered: root.publishReady()
    }

    onRevealReadyChanged: {
        if (root.revealReady)
            root.readyLatched = true;
        readyPublish.restart();
    }
    onSurfaceRevisionChanged: readyPublish.restart()
    // A generation that failed never becomes revealReady; publish the error
    // under the request token so the apply stops waiting for it.
    onErrorChanged: readyPublish.restart()

    Timer {
        id: assetsStart

        interval: 20
        repeat: false
        onTriggered: {
            if (root.enabled && assetsProc.path === root.sourcePath)
                assetsProc.running = true;
        }
    }

    Timer {
        id: depthStart

        interval: 20
        repeat: false
        onTriggered: {
            if (!root.enabled || depthProc.image !== root.nextPosterPath)
                return ;
            depthProc.running = true;
        }
    }

    Timer {
        id: prepStart

        interval: 20
        repeat: false
        onTriggered: {
            if (!root.enabled || root.nextDepthPath === "")
                return ;
            prepProc.depth = root.nextDepthPath;
            prepProc.image = root.nextPosterPath;
            prepProc.gen = root.generation;
            prepProc.running = true;
        }
    }

    Process {
        id: assetsProc

        property string path: ""
        property int gen: 0

        command: ["/usr/bin/python3", root.assetsScript, "--path", assetsProc.path]
        running: false
        stdout: StdioCollector {
            onStreamFinished: root.acceptAssets(text, assetsProc.path, assetsProc.gen)
        }
        onExited: (code) => {
            // 15/143 is our own cancellation when the wallpaper changes.
            if (code !== 0 && code !== 15 && code !== 143
                    && assetsProc.gen === root.generation) {
                root.error = "spatial assets exited " + code;
                root.status = root.error;
            }
        }
    }

    Process {
        id: depthProc

        property string image: ""
        property int gen: 0

        // On-demand spatial work gates the reveal, so it runs at normal
        // priority. Only the background warm sweep stays at nice 19.
        command: [root.ortPython, root.depthScript,
            "--image", depthProc.image, "--model", Prefs.spatialDepthModel,
            "--progress", root.progressPath]
        environment: ({
            "OMP_NUM_THREADS": "4"
        })
        running: false
        stdout: StdioCollector {
            onStreamFinished: root.acceptDepth(text, depthProc.gen)
        }
        onExited: (code) => {
            if (code !== 0 && code !== 15 && code !== 143
                    && depthProc.gen === root.depthGeneration
                    && root.status === "Generating depth map")
                root.status = "Depth engine exited " + code;
        }
    }

    Process {
        id: prepProc

        property string image: ""
        property string depth: ""
        property int gen: 0

        command: [root.ortPython, root.prepScript,
            "--image", prepProc.image, "--depth", prepProc.depth]
        running: false
        stdout: StdioCollector {
            onStreamFinished: root.acceptPrep(text, prepProc.gen)
        }
        onExited: (code) => {
            if (code !== 0 && code !== 15 && code !== 143
                    && prepProc.gen === root.generation)
                root.status = "Spatial prep exited " + code;
        }
    }

    Process {
        id: backend

        property bool pause: false

        command: ["skwd-helm", backend.pause ? "pause" : "resume"]
        running: false
    }

    Process {
        id: layerOrder

        command: ["hyprctl", "eval",
            "if not LucidSpatialOrder then LucidSpatialOrder = true " +
            "hl.layer_rule({ match = { namespace = \"skwd-wall-vk\" }, order = 6 }) " +
            "hl.layer_rule({ match = { namespace = \"skwd-paper\" }, order = 6 }) " +
            "hl.layer_rule({ match = { namespace = \"awww-daemon\" }, order = 6 }) " +
            "hl.layer_rule({ match = { namespace = \"swww-daemon\" }, order = 6 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-underlay\" }, order = 6 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-live\" }, order = 5 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-spatial\" }, order = 4 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-desktop\" }, order = 2 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-spatial-foreground\" }, order = 0 }) " +
            "hl.layer_rule({ match = { namespace = \"lucid-widgets\" }, order = 1 }) end"]
        running: false
    }

    FileView {
        path: root.progressPath
        watchChanges: true
        printErrors: false
        onLoaded: {
            var data = null;
            try {
                data = JSON.parse(text());
            } catch (e) {
                return ;
            }
            if (!data)
                return ;
            if (data.stage === "downloading-model") {
                const total = Number(data.total || 0);
                const got = Number(data.received || 0);
                root.status = total > 0
                    ? "Downloading depth model " + Math.round(got / total * 100) + "%"
                    : "Downloading depth model";
            } else if (data.stage === "generating")
                root.status = "Generating depth map";
            else if (data.stage === "writing")
                root.status = "Writing depth map";
        }
    }
}
