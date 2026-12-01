import QtQuick
import QtQuick.Shapes
import Quickshell
import Quickshell.Io
import qs
import "../../squircle"
import "."

// Real-depth parallax for one avatar. The depth engine produces a depth map
// for the picture; this shader displaces the far parts of the face with the
// shared idle camera and the local pointer. A hidden 4× copy is the texture
// source, so the parallax never degrades to the card's 34–78 px face.
Item {
    id: root

    property string source: ""
    property var author: null
    property string sourceId: ""
    property real size: 64
    property real radius: size / 2
    property real smoothing: 0.5
    property bool active: true
    // Diagnostic switch: the mesh is the real render path; the shader stays
    // available for comparison and as the fallback.
    property bool meshEnabled: true
    // Idle camera strength. The earlier stronger pass was halved; every avatar
    // (feed post, comment, profile, person widget) now shares this level.
    property real cameraGain: 3
    property real cameraTilt: 1
    // The mesh camera yaws ~4°/pitch 3° at full pointer. The 2D shader's raw
    // 0.16 UV shift is about 4–5× that at avatar scale, which made feed and
    // thread faces swing much harder than the profile/person mesh. Scale it
    // to the same effective displacement.
    property real parallaxScale: 0.22
    property bool online: false
    property bool statusVisible: false
    // A companion can paint its online ring into the mesh so the border
    // follows the same perspective as the face. Other faces leave this clear.
    property color borderColor: "transparent"

    // 0 = the flat avatar, 1 = the 3D face. The one-second ramp is the shared
    // default→3D transition; callers fade their flat copy by 1 - reveal.
    property real reveal: 0
    // Scrolling recycles delegates; a full fade on every recycled face reads
    // as a flash. Feed cards set this to 0 while the list is moving.
    property int revealDuration: 1000
    property int assetSize: 256
    // Small feed/comment faces use a radial depth map instead of spawning the
    // depth engine for every post. The profile and person widget keep the real
    // engine/mesh.
    property bool syntheticDepth: false

    property real pointerX: 0
    property real pointerY: 0
    // The pointer is the target; the camera follows it with a 500 ms low-pass
    // so quick mouse moves do not snap the mesh pose.
    property real cameraX: root.pointerX
    property real cameraY: root.pointerY
    property real idlePhase: 0
    property real idleX: 0
    property real idleY: 0
    readonly property bool localIdle: root.active && !SpatialShake.running
    readonly property real lookX: root.cameraX
        + (SpatialShake.running ? SpatialShake.lookX : root.idleX) * root.cameraGain
    readonly property real lookY: root.cameraY
        + (SpatialShake.running ? SpatialShake.lookY : root.idleY) * root.cameraGain

    readonly property string helper: Quickshell.shellPath("lucidwidgets/social/avatar-depth.py")
    readonly property string depthUrl: root.assets
        ? "file://" + String(root.assets.depth || "") : ""
    readonly property bool ready: root.active && (root.syntheticDepth
        ? hiFace.ready
        : (root.assets !== null && depthImage.status === Image.Ready))
    // The same depth-engine mesh the spatial wallpaper uses. It renders
    // offscreen into a texture that the squircle clip samples; the 2D depth
    // shader below stays as the fallback for the frames before the mesh is
    // ready.
    readonly property bool meshReady: root.active && root.meshEnabled
        && mesh.item !== null && mesh.item.ready
    readonly property bool faceReady: root.meshEnabled ? root.meshReady : root.ready
    property var assets: null
    property string error: ""

    visible: root.reveal > 0.001
    opacity: root.reveal

    function restart() {
        generate.running = false;
        revealAnim.stop();
        root.reveal = 0;
        root.assets = null;
        root.error = "";
        if (!root.active || root.source === "")
            return ;
        if (root.syntheticDepth) {
            // The radial depth map is static and the avatar texture only
            // changes with the source (handled by onSourceChanged). Re-capturing
            // both here turned every scroll stop into a burst of offscreen
            // render passes.
            if (hiFace.ready)
                revealAnim.restart();
            return ;
        }
        // One asset size per display class keeps the companion, profile and
        // feed on the same depth map and mesh cache entry for one person.
        root.assetSize = root.size > 160 ? 512 : 256;
        var model = Prefs.spatialDepthModel;
        var cached = SpatialAssets.get(root.source, root.assetSize, model);
        if (cached) {
            root.assets = cached;
            Qt.callLater(root.syncMesh);
            return ;
        }
        generate.command = ["/usr/bin/python3", root.helper,
            "--url", root.source, "--size", String(root.assetSize),
            "--model", model];
        generate.running = true;
    }

    function accept(text) {
        try {
            var value = JSON.parse(text || "{}");
            if (!value.ok) {
                root.error = String(value.error || "depth generation failed");
                return ;
            }
            root.assets = value;
            SpatialAssets.put(root.source, root.assetSize,
                Prefs.spatialDepthModel, value);
            Qt.callLater(root.syncMesh);
        } catch (error) {
            root.error = String(error);
        }
    }

    function syncPointer() {
        var item = mesh.item;
        if (!item)
            return ;
        item.pointerX = root.cameraX + root.idleX * root.cameraGain;
        item.pointerY = root.cameraY + root.idleY * root.cameraGain;
    }

    function syncMesh() {
        var item = mesh.item;
        if (!item || !root.assets)
            return ;
        item.imageZoom = 1.0;
        item.inlineView = false;
        item.foregroundOnly = true;
        // The avatar is small, so the shared camera needs a stronger idle
        // orbit and tilt than the fullscreen wallpaper.
        item.lookGain = root.cameraGain;
        item.tiltScale = root.cameraTilt;
        item.textureSize = Qt.size(root.assetSize, root.assetSize);
        item.outputAspect = 1;
        item.knownSourceAspect = 1;
        item.wallpaperPath = "file://" + String(root.assets.image || "");
        item.depthPath = "file://" + String(root.assets.depth || "");
        item.mattePath = "file://" + String(root.assets.matte || "");
        item.backgroundPath = "file://" + String(root.assets.background || "");
        // The ring is drawn by the subject shader in the same 3D pass, so it
        // skews with the squircle instead of sitting on it as a flat outline.
        // The SDF gradient at the edge is ~4, so 8/size gives a ~2 px band.
        item.borderColor = root.borderColor;
        item.borderWidth = root.borderColor.a > 0.01
            ? 8.0 / Math.max(1, root.size) : 0;
        // DepthWallpaper3D adds SpatialShake itself, so only the local idle and
        // pointer offset are forwarded here.
        root.syncPointer();
    }

    function stepIdle() {
        root.idlePhase += 1 / 15;
        var p = root.idlePhase;
        var ramp = Math.min(1, p / 20);
        var ease = ramp * ramp * (3 - 2 * ramp);
        var sweep = Math.sin(2 * Math.PI * (p % 20) / 20);
        var angle = (Math.PI / 2) * sweep;
        root.idleX = 0.2125 * ease * Math.cos(angle);
        root.idleY = 0.2125 * ease * Math.sin(angle);
    }

    onSourceChanged: {
        faceTexture.scheduleUpdate();
        root.restart();
    }
    onFaceReadyChanged: {
        // Latch the face once it has appeared. A transient false while the
        // mesh rebuilds used to reset the fade, which read as a flash.
        if (root.faceReady && root.active && root.reveal < 0.999)
            revealAnim.restart();
    }
    onActiveChanged: {
        if (!root.active) {
            revealAnim.stop();
            root.reveal = 0;
        } else {
            // The synthetic path keeps its captured textures across a scroll;
            // only the reveal needs to restart.
            if (!root.syntheticDepth)
                faceTexture.scheduleUpdate();
            if (root.assets === null)
                root.restart();
            else if (root.faceReady)
                revealAnim.restart();
        }
    }
    onBorderColorChanged: if (mesh.item) mesh.item.borderColor = root.borderColor

    Behavior on borderColor {
        ColorAnimation {
            duration: Theme.durDefaultSpatial
            easing.type: Easing.Bezier
            easing.bezierCurve: Theme.curveDefaultSpatial
        }
    }

    NumberAnimation {
        id: revealAnim

        target: root
        property: "reveal"
        to: 1
        duration: root.revealDuration
        easing.type: Easing.InOutQuad
    }

    Process {
        id: generate

        running: false
        command: []

        stdout: StdioCollector {
            onStreamFinished: root.accept(this.text)
        }
    }

    // A high-resolution, squircle-clipped copy for the shader to sample. It is
    // hidden by the ShaderEffectSource, so it never paints over the card.
    SocialAvatar {
        id: hiFace

        width: Math.max(64, Math.round(root.size * 4))
        height: width
        author: root.author || ({"avatar_url": root.source})
        source: root.sourceId
        size: width
        clipped: false
        radius: root.radius * 4
        smoothing: root.smoothing
        sourceScale: 3
    }

    ShaderEffectSource {
        id: faceTexture

        sourceItem: hiFace
        hideSource: true
        // The avatar picture is static. Capturing it every frame was a second
        // 60 Hz readback per face for no visible change.
        live: false
        smooth: true
        visible: false
    }

    Connections {
        target: hiFace

        function onReadyChanged() {
            if (hiFace.ready)
                faceTexture.scheduleUpdate();
        }
    }

    Image {
        id: depthImage

        source: root.depthUrl
        visible: false
        asynchronous: true
        cache: true
        fillMode: Image.PreserveAspectCrop
    }

    // The synthetic depth map is a static radial gradient: near white in the
    // centre, black at the edge. It costs no worker process and is plenty at
    // feed/comment sizes.
    Shape {
        id: syntheticDepthShape

        width: 128
        height: 128
        visible: false

        ShapePath {
            fillGradient: RadialGradient {
                centerX: 64
                centerY: 64
                centerRadius: 64
                focalX: 64
                focalY: 64
                focalRadius: 0

                GradientStop { position: 0.0; color: "#ffffff" }
                GradientStop { position: 0.58; color: "#a0a0a0" }
                GradientStop { position: 1.0; color: "#000000" }
            }

            startX: 0
            startY: 0

            PathLine { x: 128; y: 0 }
            PathLine { x: 128; y: 128 }
            PathLine { x: 0; y: 128 }
            PathLine { x: 0; y: 0 }
        }
    }

    ShaderEffectSource {
        id: syntheticDepthTexture

        sourceItem: syntheticDepthShape
        hideSource: true
        live: false
        width: 128
        height: 128
        visible: false
    }

    onSyntheticDepthChanged: {
        if (root.syntheticDepth) {
            syntheticDepthTexture.scheduleUpdate();
            faceTexture.scheduleUpdate();
            root.restart();
        }
    }

    Loader {
        id: mesh

        anchors.fill: parent
        // Offscreen: the View3D paints into a texture, which the squircle clip
        // samples. Inline painting ignores the feed's clip and spills over the
        // whole widget, and it cannot be masked to the avatar shape.
        active: root.active && root.assets !== null && root.meshEnabled
        source: "../../DepthWallpaper3D.qml"
        onLoaded: root.syncMesh()
    }

    ShaderEffectSource {
        id: meshTexture

        sourceItem: mesh.item ? mesh.item.view : null
        hideSource: true
        // The mesh camera changes at 15 Hz when idle and on pointer moves.
        // Capturing at the display rate was the largest per-avatar cost.
        live: false
        smooth: true
        visible: false
    }

    Connections {
        target: mesh.item

        function onCameraUpdated() {
            meshTexture.scheduleUpdate();
        }
    }

    onMeshReadyChanged: if (root.meshReady) meshTexture.scheduleUpdate()

    onCameraXChanged: root.syncPointer()
    onCameraYChanged: root.syncPointer()
    onIdleXChanged: root.syncPointer()
    onIdleYChanged: root.syncPointer()

    Behavior on cameraX {
        SmoothedAnimation {
            duration: 500
        }
    }

    Behavior on cameraY {
        SmoothedAnimation {
            duration: 500
        }
    }

    HoverHandler {
        id: hover

        onPointChanged: {
            var p = point.position;
            root.pointerX = Math.max(-1, Math.min(1,
                (p.x / Math.max(1, root.width)) * 2 - 1));
            root.pointerY = Math.max(-1, Math.min(1,
                (p.y / Math.max(1, root.height)) * 2 - 1));
        }
        onHoveredChanged: {
            if (!hovered) {
                root.pointerX = 0;
                root.pointerY = 0;
            }
        }
    }

    Timer {
        interval: 66
        repeat: true
        running: root.localIdle
        onTriggered: root.stepIdle()
    }

    SquircleRect {
        anchors.fill: parent
        radius: root.radius
        smoothing: root.smoothing
        fillColor: "transparent"
        borderWidth: 2
        borderColor: root.online ? Theme.success : Qt.darker(Theme.primary, 1.35)
        visible: root.statusVisible
        z: 20
    }

    SquircleClip {
        anchors.fill: parent
        radius: root.radius
        smoothing: root.smoothing

        ShaderEffect {
            anchors.fill: parent
            visible: root.meshReady
            property variant source: meshTexture
            fragmentShader: Qt.resolvedUrl("../../luciddocks/shaders/avatar_mesh.frag.qsb")
        }

        ShaderEffect {
            anchors.fill: parent
            visible: root.ready && !root.meshReady
            property variant source: faceTexture
            property variant depthMap: root.syntheticDepth
                ? syntheticDepthTexture : depthImage
            property vector2d pointer: Qt.vector2d(
                Math.max(-1, Math.min(1, root.lookX)) * root.parallaxScale,
                Math.max(-1, Math.min(1, root.lookY)) * root.parallaxScale)
            property real fade: 1
            fragmentShader: Qt.resolvedUrl("../../luciddocks/shaders/avatar_parallax.frag.qsb")
        }
    }

    Component.onCompleted: {
        faceTexture.scheduleUpdate();
        syntheticDepthTexture.scheduleUpdate();
        root.restart();
    }
}
