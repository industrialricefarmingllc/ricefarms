import QtQuick
import QtQuick.Window
import Quickshell
import qs
import "../squircle"

// Screen-anchored seamless surface texture.
//
// Drop this in above the glass/background and below the content.  It is
// clipped to the shared squircle curve, tiles the palette-coloured PNG written
// by pattern-refresh.sh, and offsets every surface by its window-space origin
// so neighbouring pills read as one continuous material instead of each one
// restarting the motif.
Item {
    id: root

    // Per-surface multiplier: 0.5 on a 40 px pill, 1.0 on a panel.
    property real intensity: 1.0
    // Let the host hide the texture while a shader body or a group background
    // owns the silhouette.
    property bool allowed: true
    property bool frosted: false
    // The colour the host actually paints behind the texture. A transparent
    // fill means there is no coloured surface to decorate; do not turn a
    // see-through glass/gap into a patterned rectangle.
    property color surfaceFill: "transparent"
    property real radius: 0
    property real topLeftRadius: -1
    property real topRightRadius: -1
    property real bottomLeftRadius: -1
    property real bottomRightRadius: -1
    property real smoothing: 0.0

    readonly property real aspect: Math.max(0.05, Math.min(20, Theme.patternAspect))
    // Size the two-period tile by area: a wide pattern gets a wider, shorter
    // tile and a tall one the inverse, so every pattern covers the same screen
    // area per repeat instead of inheriting its native width.
    readonly property int tileW: Math.max(16, Math.round(Theme.dp(Theme.patternScale) * Math.sqrt(aspect)))
    readonly property int tileH: Math.max(16, Math.round(Theme.dp(Theme.patternScale) / Math.sqrt(aspect)))
    readonly property real dpr: Screen.devicePixelRatio > 0 ? Screen.devicePixelRatio : 1
    readonly property point world: root.mapToItem(null, 0, 0)
    // The texture belongs to the painted surface, so its strength follows that
    // surface's own alpha.  A glass card at 40% opacity should not get a
    // full-strength pattern just because it has a fill.
    readonly property real inkOpacity: Math.max(0, Math.min(1, Theme.patternOpacity * Theme.patternIntensity * root.intensity * root.surfaceFill.a))
    readonly property bool hasFill: root.surfaceFill.a > 0.01

    // The rim's default light is the top-right diagonal.  Follow the compositor
    // cursor from there so the pattern highlight sweeps with the pointer, in
    // the same screen space the wallpaper parallax already uses.
    readonly property var shellScreen: {
        const screens = Quickshell.screens;
        for (let i = 0; i < screens.length; i++) {
            if (screens[i].name === Screen.name)
                return screens[i];
        }
        return null;
    }
    readonly property vector3d lightDir: {
        const scr = root.shellScreen;
        const on = PatternLight.ready && scr !== null && scr.width > 0 && scr.height > 0;
        const nx = on ? Math.max(-1, Math.min(1, ((PatternLight.x - scr.x) / scr.width - 0.5) * 2)) : 0;
        const ny = on ? Math.max(-1, Math.min(1, ((PatternLight.y - scr.y) / scr.height - 0.5) * 2)) : 0;
        const x = 0.805 + nx * 0.55;
        const y = -0.593 + ny * 0.55;
        const z = 0.62;
        const n = Math.sqrt(x * x + y * y + z * z);
        return Qt.vector3d(x / n, y / n, z / n);
    }

    visible: root.allowed && root.hasFill && Theme.patternOn && Theme.patternTile !== "" && root.width > 1 && root.height > 1
    z: 0

    SquircleClip {
        anchors.fill: parent
        color: "transparent"
        radius: root.radius
        topLeftRadius: root.topLeftRadius
        topRightRadius: root.topRightRadius
        bottomLeftRadius: root.bottomLeftRadius
        bottomRightRadius: root.bottomRightRadius
        smoothing: root.smoothing

        // The tile is uploaded once and sampled in a shader so the surface can
        // carry the diagonal grade, the pointer-light specular and the pattern
        // blend in the same pass.  Both the grade and the pattern use soft
        // light; `softMix` keeps the pattern from over-powering the surface.
        Image {
            id: tileTex

            source: Theme.patternTile
            sourceSize: Qt.size(Math.round(root.tileW * root.dpr), Math.round(root.tileH * root.dpr))
            visible: false
            asynchronous: true
            cache: true
            smooth: true
        }

        Image {
            id: backdropImage

            source: PatternBackdrop.ready ? "file://" + PatternBackdrop.imagePath : ""
            visible: false
            asynchronous: true
            cache: true
            smooth: true
        }

        ShaderEffect {
            id: texture

            // World-anchored: subtract the surface's window-space origin modulo
            // one tile, then overscan by two tiles so no edge is ever exposed.
            readonly property int tw: root.tileW
            readonly property int th: root.tileH

            x: -(((root.world.x % tw) + tw) % tw)
            y: -(((root.world.y % th) + th) % th)
            width: Math.ceil((root.width + tw * 2) / tw) * tw
            height: Math.ceil((root.height + th * 2) / th) * th

            property variant source: tileTex
            property color baseColor: root.surfaceFill
            property real strength: root.inkOpacity
            property real grade: 0.28 * root.surfaceFill.a
            property real specStrength: 0.55 * root.surfaceFill.a
            property real softMix: 0.75
            property vector4d radii: Qt.vector4d(
                root.topLeftRadius >= 0 ? root.topLeftRadius : root.radius,
                root.topRightRadius >= 0 ? root.topRightRadius : root.radius,
                root.bottomLeftRadius >= 0 ? root.bottomLeftRadius : root.radius,
                root.bottomRightRadius >= 0 ? root.bottomRightRadius : root.radius)
            property real exponent: 2 + 4 * Math.max(0, Math.min(1, root.smoothing))
            property real rimStrength: 0.85 * root.surfaceFill.a
            property color rimColor: Theme.patternInk
            property real frost: root.frosted ? 0.55 : 0.0
            property variant backdropTex: backdropImage
            property real backdropReady: PatternBackdrop.ready ? 1 : 0
            property vector2d screenOrigin: Qt.vector2d(
                (root.shellScreen ? root.shellScreen.x : 0) + root.world.x,
                (root.shellScreen ? root.shellScreen.y : 0) + root.world.y)
            property vector2d screenSize: Qt.vector2d(
                root.shellScreen ? root.shellScreen.width : Math.max(1, Screen.width),
                root.shellScreen ? root.shellScreen.height : Math.max(1, Screen.height))
            property vector3d lightDir: root.lightDir
            property vector2d texel: Qt.vector2d(1.0 / Math.max(1, root.tileW * root.dpr), 1.0 / Math.max(1, root.tileH * root.dpr))
            property vector2d tiles: Qt.vector2d(texture.width / tw, texture.height / th)
            property vector2d itemSize: Qt.vector2d(texture.width, texture.height)
            property vector2d surfaceOffset: Qt.vector2d(-texture.x, -texture.y)
            property vector2d surfaceSize: Qt.vector2d(root.width, root.height)

            fragmentShader: Qt.resolvedUrl("pattern_softlight.frag.qsb")
        }

    }

}
