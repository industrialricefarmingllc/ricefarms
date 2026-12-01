import QtQuick
import Quickshell
import Quickshell.Io
import qs
import "../../squircle"

// One avatar rendered through the same depth-engine + 3D mesh path as the
// spatial wallpaper. The flat avatar stays visible until the mesh is ready;
// after that the mesh supplies the relief, idle camera and pointer reaction.
Item {
    id: root

    property string source: ""
    property real size: 64
    property real radius: size / 2
    property real smoothing: 0.5
    property real pointerX: 0
    property real pointerY: 0
    property bool active: true

    readonly property string helper: Quickshell.shellPath("lucidwidgets/social/avatar-depth.py")
    readonly property string ortPython: Quickshell.shellPath("luciddocks/ort-python.sh")
    readonly property bool meshReady: mesh.item !== null && mesh.item.ready
    readonly property string depthUrl: root.assets
        ? "file://" + String(root.assets.depth || "") : ""
    property var assets: null
    property string error: ""

    visible: root.meshReady && root.active

    function buildCommand() {
        generate.command = [root.ortPython, root.helper,
            "--url", root.source, "--size", "256",
            "--model", Prefs.spatialDepthModel];
    }

    function restart() {
        generate.running = false;
        root.assets = null;
        root.error = "";
        if (!root.active || root.source === "")
            return ;
        buildCommand();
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
            Qt.callLater(root.syncMesh);
        } catch (error) {
            root.error = String(error);
        }
    }

    function syncMesh() {
        var item = mesh.item;
        if (!item || !root.assets)
            return ;
        var size = Math.max(64, Math.round(root.size * 4));
        item.imageZoom = 1.0;
        item.inlineView = false;
        item.foregroundOnly = true;
        item.textureSize = Qt.size(size, size);
        item.outputAspect = 1;
        item.knownSourceAspect = 1;
        item.wallpaperPath = "file://" + String(root.assets.image || "");
        item.depthPath = "file://" + String(root.assets.depth || "");
        item.mattePath = "file://" + String(root.assets.matte || "");
        item.backgroundPath = "file://" + String(root.assets.background || "");
        item.pointerX = root.pointerX;
        item.pointerY = root.pointerY;
    }

    onSourceChanged: root.restart()
    onActiveChanged: {
        if (root.active && root.assets === null)
            root.restart();
    }
    onPointerXChanged: if (mesh.item) mesh.item.pointerX = root.pointerX
    onPointerYChanged: if (mesh.item) mesh.item.pointerY = root.pointerY

    Process {
        id: generate

        running: false
        command: []

        stdout: StdioCollector {
            onStreamFinished: root.accept(this.text)
        }

        onRunningChanged: {
            if (running)
                return ;
            // A failed process leaves no JSON; make sure the flat avatar stays.
            if (root.assets === null && root.error === "")
                root.error = "depth process exited";
        }
    }

    Loader {
        id: mesh

        anchors.fill: parent
        active: root.active && root.assets !== null
        source: "../../DepthWallpaper3D.qml"
        onLoaded: root.syncMesh()
    }

    // The wallpaper surface can let the View3D paint directly; inside a small
    // widget card the reliable path is to sample its offscreen texture.
    ShaderEffect {
        anchors.fill: parent
        visible: root.meshReady
        property variant source: mesh.item ? mesh.item.view : null
        fragmentShader: Qt.resolvedUrl("../../luciddocks/shaders/avatar_mesh.frag.qsb")
    }

    // Keep the process command in one place; a source change restarts it.
    Component.onCompleted: root.restart()

    Connections {
        target: Prefs

        function onSpatialDepthModelChanged() {
            if (root.active && root.source !== "")
                root.restart();
        }
    }
}
