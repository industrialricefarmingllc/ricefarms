import QtQuick
import QtQuick3D
import qs
import Kos.Spatial3D 1.0

Item {
    id: root
    property bool foregroundOnly: false
    // False for a background-only spatial contract (no separable subject):
    // the depth mesh draws the whole picture and there is no subject model.
    property bool hasSubject: true
    // The wallpaper surface uses the offscreen path; a small in-card avatar
    // asks for the inline path so the View3D paints inside the widget scene.
    property bool inlineView: false
    // Exposed so a small card can sample the offscreen View3D texture itself.
    property alias view: view
    property url wallpaperPath
    property url depthPath
    property url backgroundPath
    property url mattePath
    property size textureSize: Qt.size(Math.max(1, width), Math.max(1, height))
    property real pointerX: 0
    property real pointerY: 0
    // A small avatar amplifies the shared tremble and the camera tilt; the
    // wallpaper keeps the neutral 1/1.
    property real lookGain: 1
    property real tiltScale: 1
    // Set by SpatialSurface's freeze/endFreeze handshake. This view has no
    // animation clock of its own: the camera only moves when the surface
    // pushes pointerX/pointerY (and the surface stops doing that while a
    // window owns the output).
    property bool animationPaused: false
    // set by SpatialSurface while the wallpaper under it changes
    property real fadeOpacity: 1
    // Emitted after the camera pose was actually committed. Consumers that
    // capture this View3D update on this signal instead of running a live
    // capture at the display refresh rate.
    signal cameraUpdated()
    property real outputAspect: width > 0 && height > 0 ? width / height : 16 / 9
    // The resolver already knows the poster size; using it avoids one mesh
    // rebuild when the QML Image finishes decoding.
    property real knownSourceAspect: 0
    // A VideoOutput / AnimatedImage / ShaderEffectSource for live video frames.
    // When set, the mesh samples the live frame instead of the poster file.
    property Item liveSource: null
    property real imageZoom: 1.16
    // Optional ring painted by the subject shader. It lives on the 3D surface,
    // so it follows the same perspective as the squircle edge.
    property color borderColor: "transparent"
    property real borderWidth: 0
    readonly property real focusZ: -depthGeometry.focusDistance
    readonly property real foregroundTravel: 0.005
    readonly property vector2d boundedPointer: Qt.vector2d(
        Math.max(-1, Math.min(1, root.pointerX + SpatialShake.lookX * root.lookGain)),
        Math.max(-1, Math.min(1, root.pointerY + SpatialShake.lookY * root.lookGain)))
    readonly property real focusHalfHeight: depthGeometry.focusDistance
        * Math.tan(Math.PI * 42 / 360)
    readonly property real shakeScale: depthGeometry.focusDistance * SpatialShake.amplitude
    readonly property bool ready: depthGeometry.valid
        && (!root.hasSubject || foregroundGeometry.valid)
        && (root.liveSource !== null || sourceInfo.status === Image.Ready)
        && (root.liveSource !== null || backgroundInfo.status === Image.Ready)
        && matteInfo.status === Image.Ready
    readonly property real sourceAspect: root.knownSourceAspect > 0
        ? root.knownSourceAspect
        : (sourceInfo.implicitHeight > 0
            ? sourceInfo.implicitWidth / sourceInfo.implicitHeight : outputAspect)
    readonly property vector2d cropScale: Qt.vector2d(
        Math.min(1, outputAspect / sourceAspect),
        Math.min(1, sourceAspect / outputAspect))

    Image {
        id: sourceInfo
        visible: false
        source: root.liveSource !== null ? "" : root.wallpaperPath
        autoTransform: true
        fillMode: Image.PreserveAspectCrop
        sourceSize: root.textureSize
        asynchronous: true
    }
    Image {
        id: backgroundInfo
        visible: false
        source: root.liveSource !== null ? "" : root.backgroundPath
        sourceSize: root.textureSize
        asynchronous: true
    }
    Image {
        id: matteInfo
        visible: false
        source: root.mattePath
        sourceSize: root.textureSize
        asynchronous: true
    }

    View3D {
        id: view
        anchors.fill: parent
        visible: root.ready
        camera: camera
        renderMode: root.inlineView ? View3D.Inline : View3D.Offscreen
        environment: SceneEnvironment {
            backgroundMode: SceneEnvironment.Transparent
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: SceneEnvironment.Medium
        }

        PerspectiveCamera {
            id: camera
            fieldOfView: 42
            fieldOfViewOrientation: PerspectiveCamera.Vertical
            clipNear: 0.01
            clipFar: 100
            position: Qt.vector3d(0, 0, 0)
            Component.onCompleted: lookAt(Qt.vector3d(0, 0, root.focusZ))
        }

        Model {
            visible: !root.foregroundOnly && root.backgroundPath.toString().length > 0
            // Background is transparent (fade) and the subject is transparent,
            // so Qt sorts them by distance to their *bounds centre*: a scene
            // whose floor pulls the background centroid in front of the subject
            // makes the background paint last and erase it. Force the
            // background to sort behind the subject.
            depthBias: 10.0
            position: Qt.vector3d(0, 0, -depthGeometry.backgroundDistance)
            source: "#Rectangle"
            scale: Qt.vector3d(
                root.imageZoom * 2 * depthGeometry.backgroundDistance
                    * Math.tan(Math.PI * 42 / 360) * root.outputAspect / 100,
                root.imageZoom * 2 * depthGeometry.backgroundDistance
                    * Math.tan(Math.PI * 42 / 360) / 100, 1)
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                cullMode: Material.NoCulling
                property real fade: root.fadeOpacity
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                vertexShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_background.vert")
                // This plane sits behind the mesh and is only visible through
                // small disocclusion gaps; one tap is enough there.
                fragmentShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_backdrop.frag")
                property TextureInput backgroundTexture: TextureInput {
                    texture: Texture {
                        source: root.liveSource !== null ? "" : root.backgroundPath
                        sourceItem: root.liveSource
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                        tilingModeHorizontal: Texture.ClampToEdge
                        tilingModeVertical: Texture.ClampToEdge
                    }
                }
            }
        }

        Model {
            visible: !root.foregroundOnly
            // Same sort fix as the plane above: the depth mesh's bounds centre
            // can sit in front of the subject's (a near floor drags it there),
            // and then this model is drawn last and paints over the cutout.
            depthBias: 10.0
            geometry: DepthMeshGeometry {
                id: depthGeometry
                depthPath: root.depthPath
                mattePath: root.mattePath
                imageZoom: root.imageZoom
                outputAspect: root.outputAspect
                sourceAspect: root.sourceAspect
            }
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                cullMode: Material.NoCulling
                property real fade: root.fadeOpacity
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                vertexShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_background.vert")
                fragmentShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_background.frag")
                property TextureInput backgroundTexture: TextureInput {
                    texture: Texture {
                        source: root.liveSource !== null ? "" : root.backgroundPath
                        sourceItem: root.liveSource
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                        tilingModeHorizontal: Texture.ClampToEdge
                        tilingModeVertical: Texture.ClampToEdge
                    }
                }
            }
        }

        // The subject shares the background's camera, with its own depth
        // relief. Sample the original soft matte at fragment resolution so
        // fingers and hair are not clipped to a coarse triangle silhouette.
        Model {
            visible: root.hasSubject
            // Keep the subject sorted in front of the two background models
            // even when a near floor pulls their bounds centre forward.
            depthBias: -10.0
            // Orbiting around the focus plane leaves the subject almost
            // stationary. Add a small near-field translation, opposite the
            // far field, without rebuilding the mesh or separating its matte.
            position: Qt.vector3d(
                -root.boundedPointer.x * root.focusHalfHeight * root.outputAspect
                    * root.foregroundTravel * 2,
                root.boundedPointer.y * root.focusHalfHeight
                    * root.foregroundTravel * 2, 0)
            geometry: DepthMeshGeometry {
                id: foregroundGeometry
                foreground: true
                depthPath: root.depthPath
                mattePath: root.mattePath
                imageZoom: root.imageZoom
                outputAspect: root.outputAspect
                sourceAspect: root.sourceAspect
            }
            materials: CustomMaterial {
                shadingMode: CustomMaterial.Unshaded
                cullMode: Material.NoCulling
                property real fade: root.fadeOpacity
                // 1 for the cutout surface that sits above the widget layer:
                // its matte has to be opaque inside the subject, otherwise the
                // glass underneath bleeds through the soft edge band.
                property real fgOnly: root.foregroundOnly ? 1 : 0
                property color borderColor: root.borderColor
                property real borderWidth: root.borderWidth
                sourceBlend: CustomMaterial.One
                destinationBlend: CustomMaterial.OneMinusSrcAlpha
                depthDrawMode: Material.NeverDepthDraw
                vertexShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_subject.vert")
                fragmentShader: Qt.resolvedUrl("lucidspatial3d/shaders/spatial_subject.frag")
                property TextureInput sourceTexture: TextureInput {
                    enabled: true
                    texture: Texture {
                        source: root.liveSource !== null ? "" : root.wallpaperPath
                        sourceItem: root.liveSource
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                        tilingModeHorizontal: Texture.ClampToEdge
                        tilingModeVertical: Texture.ClampToEdge
                    }
                }
                property TextureInput matteTexture: TextureInput {
                    enabled: true
                    texture: Texture {
                        source: root.mattePath
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                        tilingModeHorizontal: Texture.ClampToEdge
                        tilingModeVertical: Texture.ClampToEdge
                    }
                }
                property TextureInput backgroundTexture: TextureInput {
                    enabled: true
                    texture: Texture {
                        source: root.liveSource !== null ? "" : root.backgroundPath
                        sourceItem: root.liveSource
                        minFilter: Texture.Linear
                        magFilter: Texture.Linear
                        tilingModeHorizontal: Texture.ClampToEdge
                        tilingModeVertical: Texture.ClampToEdge
                    }
                }
            }
        }
    }

    function updateCamera() {
        const tiltX = root.boundedPointer.x
        const tiltY = root.boundedPointer.y
        const yaw = tiltX * Math.PI * 4 / 180 * root.tiltScale
        const pitch = -tiltY * Math.PI * 3 / 180 * root.tiltScale
        const radius = depthGeometry.focusDistance
        camera.position = Qt.vector3d(
            Math.sin(yaw) * Math.cos(pitch) * radius + SpatialShake.x * root.shakeScale,
            Math.sin(pitch) * radius + SpatialShake.y * root.shakeScale,
            root.focusZ + Math.cos(yaw) * Math.cos(pitch) * radius
                + SpatialShake.z * root.shakeScale)
        camera.lookAt(Qt.vector3d(0, 0, root.focusZ))
        root.cameraUpdated()
    }
    onBoundedPointerChanged: updateCamera()
    onOutputAspectChanged: updateCamera()
    Connections {
        target: depthGeometry
        function onFocusDistanceChanged() { root.updateCamera() }
    }
    Connections {
        target: SpatialShake
        function onTick() { root.updateCamera() }
    }
    Component.onCompleted: updateCamera()
}
