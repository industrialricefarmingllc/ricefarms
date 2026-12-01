import QtMultimedia
import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs

// One screen's depth-parallax surface. It is drawn on the Background layer
// below widgets, so widget glass blurs the moving wallpaper and every widget
// keeps its own input without a clipping overlay.
Item {
    id: surface

    required property var screen
    property bool foregroundOnly: false
    // Off for a widget cutout with no widgets on screen, so it does not build
    // a mesh nobody can see.
    property bool renderingEnabled: true
    readonly property real devicePixelRatio: screen ? Math.max(1, Number(screen.devicePixelRatio || 1)) : 1
    readonly property size textureSize: Qt.size(
        Math.max(1, Math.round(width * surface.devicePixelRatio)),
        Math.max(1, Math.round(height * surface.devicePixelRatio)))
    readonly property bool pointerHere: {
        if (!SpatialPointer.valid || !surface.screen)
            return false;
        return SpatialPointer.x >= surface.screen.x
            && SpatialPointer.x < surface.screen.x + surface.screen.width
            && SpatialPointer.y >= surface.screen.y
            && SpatialPointer.y < surface.screen.y + surface.screen.height;
    }
    // True while the pointer is over a mapped client window: the wallpaper
    // should not swing toward it there, only its own passive motion should
    // continue. Widgets are layer surfaces, not clients, so they keep the
    // parallax.
    function windowAt(px, py) {
        if (!surface.screen || !Hyprland.toplevels)
            return false;
        const monitor = Hyprland.monitorFor(surface.screen);
        const spaces = [];
        if (monitor && monitor.activeWorkspace)
            spaces.push(monitor.activeWorkspace);
        const special = monitor && monitor.lastIpcObject && monitor.lastIpcObject.specialWorkspace
            ? String(monitor.lastIpcObject.specialWorkspace.name || "") : "";
        if (special !== "") {
            for (const ws of Hyprland.workspaces.values) {
                if (ws.name === special)
                    spaces.push(ws);
            }
        }
        // hyprctl reports window geometry in the same logical layout space as
        // the cursor position and the screen rects
        for (const ws of spaces) {
            if (!ws || !ws.toplevels)
                continue;
            for (const toplevel of ws.toplevels.values) {
                const info = toplevel.lastIpcObject;
                if (!info || !info.at || !info.size || info.hidden || info.mapped === false)
                    continue;
                const x = info.at[0] - surface.screen.x;
                const y = info.at[1] - surface.screen.y;
                const w = info.size[0];
                const h = info.size[1];
                if (px >= x && px < x + w && py >= y && py < y + h)
                    return true;
            }
        }
        return false;
    }
    readonly property bool pointerOverWindow: {
        if (!surface.pointerHere)
            return false;
        return surface.windowAt(SpatialPointer.x - surface.screen.x,
            SpatialPointer.y - surface.screen.y);
    }
    // How much of the pointer's travel the camera follows. The idle circle is
    // added later, so this only scales the cursor's own influence.
    readonly property real pointerGain: 0.33
    readonly property real rawPointerX: {
        if (!surface.pointerHere || surface.pointerOverWindow)
            return 0;
        const center = (SpatialPointer.x - surface.screen.x) / Math.max(1, surface.screen.width);
        return surface.pointerGain * Math.max(-1, Math.min(1, center * 2 - 1));
    }
    readonly property real rawPointerY: {
        if (!surface.pointerHere || surface.pointerOverWindow)
            return 0;
        const center = (SpatialPointer.y - surface.screen.y) / Math.max(1, surface.screen.height);
        return surface.pointerGain * Math.max(-1, Math.min(1, center * 2 - 1));
    }
    // The renderer's own eased coordinate, not the cursor service's 30 Hz grid,
    // is what the shader sees. This keeps small movement smooth.
    // A focused client window means nobody can see the parallax response.
    // Freeze the last rendered frame and stop every animation source, but keep
    // the Loader, meshes and textures resident so returning to the desktop is
    // instant (and no expensive mesh rebuild is triggered).
    // Freeze while any application is open on this workspace, not just while
    // one covers the whole output. A windowed browser/game still owns the
    // workspace, and animating a full-screen 3D layer behind it is wasted work.
    readonly property bool windowFocused: SpatialWall.screenHasWindow(surface.screen)
    property bool frozen: false
    property bool freezePending: false
    // Cross-fade the whole 3D visual over the flat wallpaper. Applied to the
    // outputs rather than the surface itself: animating the layer window's
    // root opacity crashes Quickshell here.
    property real visualFade: SpatialWall.visualVisible ? 1 : 0
    property real pointerX: 0
    property real pointerY: 0
    // Raw target from the cursor service; pointerX/Y ease toward these at the
    // compositor's frame rate rather than the 60 Hz QML animation clock.
    property real targetPointerX: 0
    property real targetPointerY: 0
    property real lastPointerFrame: 0
    // The value the shaders actually draw. It stops moving when an app window
    // owns the workspace, so a frozen surface cannot keep repainting just
    // because the passive camera tick or a pointer event arrived.
    property vector2d drawPointer: Qt.vector2d(0, 0)

    function updateDrawPointer() {
        if (surface.windowFocused)
            return ;
        surface.drawPointer = Qt.vector2d(
            Math.max(-1, Math.min(1, surface.pointerX + SpatialShake.lookX)),
            Math.max(-1, Math.min(1, surface.pointerY + SpatialShake.lookY)));
    }

    Connections {
        target: SpatialShake

        function onTick() {
            surface.updateDrawPointer();
        }

    }

    Behavior on visualFade {
        // Fade in gently when the new mesh is committed, but take the old
        // wallpaper off screen fast when the selection moves: the iris opens
        // within ~400 ms of the apply, and a 450 ms fade-out was still showing
        // the previous picture over the new flat wallpaper.
        NumberAnimation {
            duration: SpatialWall.visualVisible ? 450 : 90
            easing.type: Easing.OutCubic
        }
    }
    // Mouse-driven camera travel eases over 500 ms. This is frame-driven
    // rather than a QML Behavior: Behavior's animation clock updates at 60 Hz,
    // which is visibly choppy on the 165 Hz output. FrameAnimation runs at the
    // compositor refresh, so the camera follows in display-rate steps.
    FrameAnimation {
        running: !surface.windowFocused
        onTriggered: {
            const now = elapsedTime;
            const dt = surface.lastPointerFrame > 0
                ? Math.max(0.001, Math.min(0.05, now - surface.lastPointerFrame))
                : 1 / 60;
            surface.lastPointerFrame = now;
            const alpha = 1 - Math.exp(-dt / 0.5);
            if (Math.abs(surface.targetPointerX - surface.pointerX) > 1e-6)
                surface.pointerX += (surface.targetPointerX - surface.pointerX) * alpha;
            if (Math.abs(surface.targetPointerY - surface.pointerY) > 1e-6)
                surface.pointerY += (surface.targetPointerY - surface.pointerY) * alpha;
        }
    }
    onRawPointerXChanged: if (!surface.windowFocused) surface.targetPointerX = surface.rawPointerX
    onRawPointerYChanged: if (!surface.windowFocused) surface.targetPointerY = surface.rawPointerY
    onWindowFocusedChanged: {
        if (surface.windowFocused)
            surface.beginFreeze();
        else
            surface.endFreeze();
        if (!surface.windowFocused) {
            surface.targetPointerX = surface.rawPointerX;
            surface.targetPointerY = surface.rawPointerY;
            surface.pointerX = surface.rawPointerX;
            surface.pointerY = surface.rawPointerY;
            surface.lastPointerFrame = 0;
            surface.updateDrawPointer();
        }
        surface.syncVideo();
    }
    Component.onCompleted: {
        surface.targetPointerX = surface.rawPointerX;
        surface.targetPointerY = surface.rawPointerY;
        surface.pointerX = surface.rawPointerX;
        surface.pointerY = surface.rawPointerY;
        surface.updateDrawPointer();
        surface.syncVideo();
        surface.reportReady();
    }

    function syncVideo() {
        if (mesh3d.item) {
            surface.syncMesh();
            mesh3d.item.animationPaused = surface.windowFocused;
            surface.renderRevision++;
        }
        if (SpatialWall.motionKind === "video" && SpatialWall.motionPath !== "" && SpatialWall.hasVisual) {
            if (player.source.toString() !== SpatialWall.motionUrl)
                player.source = SpatialWall.motionUrl;
            // Do not clear the source while frozen: the freeze texture already
            // holds the last frame, and keeping the demuxer avoids a reload on
            // the first gesture after focus returns.
            if (surface.windowFocused)
                player.pause();
            else
                player.play();
        } else {
            player.pause();
            player.source = "";
        }
    }

    readonly property bool useStill: surface.foregroundOnly || SpatialWall.motionKind === "image"
    readonly property bool wantVideo: !surface.foregroundOnly && SpatialWall.motionKind === "video"
    readonly property bool wantGif: !surface.foregroundOnly && SpatialWall.motionKind === "gif"
    readonly property bool videoReady: !wantVideo || player.mediaStatus === MediaPlayer.BufferedMedia
        || player.mediaStatus === MediaPlayer.BufferingMedia
        || player.mediaStatus === MediaPlayer.LoadedMedia
    readonly property bool meshReady: mesh3d.item !== null && mesh3d.item.ready
    property bool meshFailed: false
    property int meshRetries: 0
    // Bumped whenever the 3D scene committed a new camera pose or became
    // ready. The widget cutout captures this surface on demand; without this
    // the foreground stayed at the pose it had when the widgets appeared, so
    // each widget sat in a stale patch of the nearest wallpaper layer.
    property int renderRevision: 0
    readonly property bool layeredImagesReady: SpatialWall.layeredVisual
        && backgroundMap.status === Image.Ready
        && matteMap.status === Image.Ready
        && influenceMap.status === Image.Ready
    readonly property bool visualReady: SpatialWall.hasVisual
        && ((mesh3d.active && !surface.meshFailed) ? surface.meshReady : surface.sourceReady)
    readonly property bool sourceReady: depthMap.status === Image.Ready
        && (surface.useStill ? still.status === Image.Ready
            : (wantGif ? animated.status === Image.Ready : videoReady))
        && (!SpatialWall.layeredVisual || (matteMap.status === Image.Ready
            && (surface.foregroundOnly || surface.layeredImagesReady)))

    Item {
        id: media

        anchors.fill: parent
        // ShaderEffectSource still needs the item rendered; hideSource keeps
        // the un-shaded copy from painting on top of the shader.
        visible: surface.renderingEnabled

        Image {
            id: still

            anchors.fill: parent
            fillMode: Image.PreserveAspectCrop
            source: surface.useStill
                ? (surface.foregroundOnly ? SpatialWall.posterUrl : SpatialWall.motionUrl) : ""
            sourceSize: surface.textureSize
            asynchronous: true
            cache: true
            visible: surface.useStill
            onStatusChanged: {
                if (status === Image.Ready && motionTexture)
                    motionTexture.scheduleUpdate();
            }
        }

        AnimatedImage {
            id: animated

            anchors.fill: parent
            fillMode: Image.PreserveAspectCrop
            source: SpatialWall.motionKind === "gif" ? SpatialWall.motionUrl : ""
            sourceSize: surface.textureSize
            asynchronous: true
            cache: false
            playing: SpatialWall.hasVisual && SpatialWall.motionKind === "gif"
                && !surface.windowFocused
            visible: SpatialWall.motionKind === "gif"
        }

        MediaPlayer {
            id: player

            loops: MediaPlayer.Infinite
            videoOutput: videoOut
            audioOutput: AudioOutput {
                muted: true
            }
            onErrorOccurred: (error, message) => console.warn("spatial-wall:", message)
        }

        VideoOutput {
            id: videoOut

            anchors.fill: parent
            fillMode: VideoOutput.PreserveAspectCrop
            visible: SpatialWall.motionKind === "video"
        }

    }

    ShaderEffectSource {
        id: motionTexture

        sourceItem: media
        hideSource: true
        // animated sources repaint continuously; a still is captured once.
        // The frozen surface keeps its last texture, so live can be off too.
        live: (surface.wantGif || surface.wantVideo) && !surface.windowFocused
        smooth: true
        textureSize: surface.textureSize
        visible: false
    }

    Image {
        id: depthMap

        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: SpatialWall.depthUrl
        sourceSize: surface.textureSize
        asynchronous: true
        cache: true
        visible: false
    }

    Image {
        id: backgroundMap

        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: SpatialWall.backgroundUrl
        sourceSize: surface.textureSize
        asynchronous: true
        cache: true
        visible: false
    }

    Image {
        id: matteMap

        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: SpatialWall.matteUrl
        sourceSize: surface.textureSize
        asynchronous: true
        cache: true
        visible: false
    }

    Image {
        id: influenceMap

        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: SpatialWall.influenceUrl
        sourceSize: surface.textureSize
        asynchronous: true
        cache: true
        visible: false
    }

    // True depth mesh for stills. Videos and Workshop scenes keep the layered
    // shader because the mesh is built from one still depth map.
    Loader {
        id: mesh3d

        anchors.fill: parent
        // Hidden only after the freeze texture has been captured; the Loader
        // stays active, so the scene graph and mesh cache remain resident.
        visible: !surface.frozen
        active: surface.renderingEnabled && SpatialWall.layeredVisual
            && (!surface.foregroundOnly
                || (SpatialWall.hasSubject && SpatialWall.sourceKind !== "video"))
        source: "DepthWallpaper3D.qml"
        onLoaded: {
            surface.meshFailed = false;
            surface.meshRetries = 0;
            surface.syncMesh();
            mesh3d.item.animationPaused = surface.windowFocused;
        }
        onStatusChanged: {
            if (status === Loader.Error) {
                surface.meshFailed = true;
                console.warn("spatial-wall: 3D mesh unavailable; using layered shader");
                // A reload during a live edit can leave the component in an
                // error state; try twice before settling on the fallback.
                if (surface.meshRetries < 2) {
                    surface.meshRetries++;
                    meshRetry.restart();
                }
            }
        }
    }

    // A single static copy of the last 3D frame. ShaderEffectSource with
    // live:false keeps the texture after its visible source is hidden, so the
    // paused wallpaper still looks like the 3D scene instead of falling back
    // to the flat wallpaper. Nothing animates or re-renders here.
    Item {
        id: freezeLayer

        anchors.fill: parent
        // Keep the previous frame while a new wallpaper's mesh is rebuilding;
        // meshReady going false must not expose the flat wallpaper.
        visible: surface.frozen

        ShaderEffectSource {
            id: freezeTexture

            anchors.fill: parent
            sourceItem: mesh3d
            hideSource: false
            live: false
            recursive: false
            smooth: true
            textureSize: surface.textureSize
            visible: freezeLayer.visible
        }
    }

    Timer {
        id: freezeSettle

        // Two frames: enough for the capture to land before the View3D is
        // hidden, without a visible flash or a long extra render window.
        interval: 34
        repeat: false
        onTriggered: {
            surface.freezePending = false;
            surface.frozen = true;
        }
    }

    function beginFreeze() {
        if (!surface.meshReady)
            return ;
        if (mesh3d.item)
            mesh3d.item.animationPaused = true;
        // Also used to refresh a previously frozen frame after a wallpaper
        // change: let the new mesh paint once while the capture lands.
        surface.frozen = false;
        surface.freezePending = true;
        freezeTexture.scheduleUpdate();
        freezeSettle.restart();
    }

    function endFreeze() {
        freezeSettle.stop();
        surface.freezePending = false;
        surface.frozen = false;
        if (mesh3d.item)
            mesh3d.item.animationPaused = false;
        motionTexture.scheduleUpdate();
        surface.syncPointer();
        surface.renderRevision++;
    }

    Timer {
        id: meshRetry

        interval: 800
        repeat: false
        onTriggered: {
            mesh3d.active = false;
            mesh3d.active = true;
        }
    }

    // Report this output's first usable frame. A 0x0 surface is not composited
    // (e.g. its spatial layer never mapped after an output reconfiguration);
    // there is no first frame to wait for, so it must not hold the reveal's
    // ready handshake. Reporting it as ready also fills SpatialWall.surfaceReady
    // for outputs that would otherwise never report at all.
    function reportReady() {
        if (surface.foregroundOnly || !surface.screen)
            return ;
        SpatialWall.reportSurface(surface.screen.name, surface.width <= 0 || surface.visualReady);
    }

    function syncMesh() {
        if (!mesh3d.item)
            return ;
        // Geometry rebuilds on depthPath/mattePath. Set the size hints before
        // them so the first build already has the final aspect and no second
        // build is spent correcting it.
        mesh3d.item.outputAspect = surface.width > 0 && surface.height > 0
            ? surface.width / surface.height : 16 / 9;
        mesh3d.item.knownSourceAspect = SpatialWall.sourceWidth > 0
            && SpatialWall.sourceHeight > 0
            ? SpatialWall.sourceWidth / SpatialWall.sourceHeight : 0;
        mesh3d.item.liveSource = surface.foregroundOnly
            ? null
            : (SpatialWall.motionKind === "video" ? videoOut
                : (SpatialWall.motionKind === "gif" ? animated : null));
        mesh3d.item.wallpaperPath = SpatialWall.motionUrl;
        mesh3d.item.backgroundPath = SpatialWall.backgroundUrl;
        mesh3d.item.foregroundOnly = surface.foregroundOnly;
        mesh3d.item.hasSubject = SpatialWall.hasSubject;
        mesh3d.item.mattePath = SpatialWall.matteUrl;
        mesh3d.item.depthPath = SpatialWall.depthUrl;
        mesh3d.item.textureSize = surface.textureSize;
        mesh3d.item.animationPaused = surface.windowFocused;
        surface.syncPointer();
    }

    // Pointer motion at 30 Hz only changes two uniforms/camera values. Doing
    // the full path/material assignment for it was unnecessary QML work.
    function syncPointer() {
        if (!mesh3d.item || surface.windowFocused)
            return ;
        mesh3d.item.pointerX = surface.pointerX;
        mesh3d.item.pointerY = surface.pointerY;
    }

    onVisualReadyChanged: {
        surface.reportReady();
    }
    onMeshReadyChanged: {
        surface.reportReady();
        // A wallpaper committed while a window is focused still needs one
        // fresh freeze frame; otherwise the old wallpaper would stay visible.
        if (surface.windowFocused && surface.meshReady)
            surface.beginFreeze();
        surface.renderRevision++;
    }
    onSourceReadyChanged: {
        surface.reportReady();
        surface.renderRevision++;
    }
    onWidthChanged: { surface.syncMesh(); surface.renderRevision++; }
    onHeightChanged: { surface.syncMesh(); surface.renderRevision++; }
    onPointerXChanged: {
        surface.syncPointer();
        surface.updateDrawPointer();
    }
    onPointerYChanged: {
        surface.syncPointer();
        surface.updateDrawPointer();
    }

    ShaderEffect {
        anchors.fill: parent
        visible: surface.renderingEnabled && SpatialWall.hasVisual && !SpatialWall.layeredVisual
            && surface.sourceReady && motionTexture.sourceItem !== null
        // The QML source and depth are already aspect-cropped to this surface,
        // so the shader's cropScale is 1; its small inset is the overscan that
        // keeps a parallax edge from ever revealing empty texture.
        property variant source: motionTexture
        property variant depthMap: depthMap
        property vector2d pointer: surface.drawPointer
        property vector2d cropScale: Qt.vector2d(1, 1)
        property real fade: surface.visualFade
        fragmentShader: Qt.resolvedUrl("luciddocks/shaders/spatial_parallax.frag.qsb")
    }

    ShaderEffect {
        anchors.fill: parent
        visible: surface.renderingEnabled && SpatialWall.layeredVisual && !surface.meshReady
            && surface.sourceReady && motionTexture.sourceItem !== null
        property variant source: motionTexture
        property variant background: backgroundMap
        property variant matte: matteMap
        property variant influence: influenceMap
        property variant depthMap: depthMap
        property vector2d pointer: surface.drawPointer
        property vector2d cropScale: Qt.vector2d(1, 1)
        property real foregroundOnly: surface.foregroundOnly ? 1 : 0
        property real fade: surface.visualFade
        fragmentShader: Qt.resolvedUrl("luciddocks/shaders/spatial_layered.frag.qsb")
    }

    Connections {
        target: mesh3d.item

        // The mesh emits this only when it actually committed a new camera
        // matrix. The foreground capture follows it one-for-one, so the cutout
        // around each widget is never a frame behind the wallpaper.
        function onCameraUpdated() { surface.renderRevision++ }
    }

    Connections {
        target: SpatialWall

        function onMotionKindChanged() {
            surface.syncVideo();
            motionTexture.scheduleUpdate();
        }
        function onMotionPathChanged() {
            surface.syncVideo();
            motionTexture.scheduleUpdate();
        }
        function onReadyChanged() {
            surface.syncVideo();
            motionTexture.scheduleUpdate();
            surface.syncMesh();
            surface.reportReady();
        }
        function onLayeredReadyChanged() { surface.syncMesh(); }
        function onDepthPathChanged() { surface.syncMesh(); }
        function onBackgroundPathChanged() { surface.syncMesh(); }
        function onMattePathChanged() { surface.syncMesh(); }
        function onInfluencePathChanged() { surface.syncMesh(); }
        function onSourceWidthChanged() { surface.syncMesh(); }
        function onSourceHeightChanged() { surface.syncMesh(); }
        function onRenderPathChanged() {
            surface.reportReady();
        }
        // a commit that leaves renderPath unchanged still bumps the revision;
        // the surfaces re-assert readiness so a cleared map can never stick
        function onSurfaceRevisionChanged() {
            surface.reportReady();
        }
    }

    IpcHandler {
        target: "spatial-wall-" + (surface.screen ? surface.screen.name : "unknown")
            + (surface.foregroundOnly ? "-fg" : "")

        // test hook: is this screen-local point over a client window?
        function covered(px: real, py: real): string {
            return JSON.stringify({
                "at": [px, py],
                "covered": surface.windowAt(px, py)
            });
        }

        function snapshot(): string {
            return JSON.stringify({
                visible: SpatialWall.hasVisual,
                kind: SpatialWall.motionKind,
                motion: SpatialWall.motionPath,
                poster: SpatialWall.posterPath,
                depth: SpatialWall.depthPath,
                layered: SpatialWall.layeredReady,
                mesh: surface.meshReady,
                meshStatus: mesh3d.status,
                sourcePath: SpatialWall.sourcePath,
                renderPath: SpatialWall.renderPath,
                readyFlag: SpatialWall.ready,
                revealReady: SpatialWall.revealReady,
                surfaces: SpatialWall.surfaceReady,
                surfaceReports: SpatialWall.surfaceReportCount,
                segmentation: SpatialWall.segmentation,
                background: SpatialWall.backgroundPath,
                matte: SpatialWall.mattePath,
                influence: SpatialWall.influencePath,
                status: SpatialWall.status,
                error: SpatialWall.error,
                pointerX: surface.pointerX,
                pointerY: surface.pointerY,
                overWindow: surface.pointerOverWindow,
                visualVisible: SpatialWall.visualVisible,
                renderPath: SpatialWall.renderPath,
                lookX: SpatialShake.lookX,
                lookY: SpatialShake.lookY,
                shake: [SpatialShake.x, SpatialShake.y, SpatialShake.z],
                pointerHere: surface.pointerHere,
                frozen: surface.frozen,
                geometry: {
                    "width": surface.width,
                    "height": surface.height,
                    "textureW": surface.textureSize.width,
                    "textureH": surface.textureSize.height,
                    "renderingEnabled": surface.renderingEnabled,
                    "windowVisible": surface.parent ? surface.parent.visible : null,
                    "windowScreen": surface.parent && surface.parent.screen ? surface.parent.screen.name : "",
                    "meshActive": mesh3d.active,
                    "meshItem": mesh3d.item !== null,
                    "sourceReady": surface.sourceReady,
                    "visualReady": surface.visualReady,
                    "depthStatus": depthMap.status,
                    "stillStatus": still.status,
                    "bgStatus": backgroundMap.status,
                    "matteStatus": matteMap.status,
                    "influenceStatus": influenceMap.status
                },
                windowFocused: surface.windowFocused,
                pointer: [SpatialPointer.x, SpatialPointer.y],
                monName: Hyprland.monitorFor(surface.screen) ? Hyprland.monitorFor(surface.screen).name : "",
                monWs: Hyprland.monitorFor(surface.screen) && Hyprland.monitorFor(surface.screen).activeWorkspace
                    ? Hyprland.monitorFor(surface.screen).activeWorkspace.id : -1,
                monIpcWs: Hyprland.monitorFor(surface.screen) && Hyprland.monitorFor(surface.screen).lastIpcObject
                    && Hyprland.monitorFor(surface.screen).lastIpcObject.activeWorkspace
                    ? Hyprland.monitorFor(surface.screen).lastIpcObject.activeWorkspace.id : -1,
                windowCount: Hyprland.monitorFor(surface.screen) && Hyprland.monitorFor(surface.screen).activeWorkspace
                    && Hyprland.monitorFor(surface.screen).activeWorkspace.toplevels
                    ? Hyprland.monitorFor(surface.screen).activeWorkspace.toplevels.values.length : -1,
                screenRect: surface.screen ? [surface.screen.x, surface.screen.y, surface.screen.width, surface.screen.height] : []
            });
        }
    }

    // Toplevel geometry is refreshed once by SpatialWall for every output.
    // Doing it here as well multiplied the hyprctl calls by the screen count.
}
