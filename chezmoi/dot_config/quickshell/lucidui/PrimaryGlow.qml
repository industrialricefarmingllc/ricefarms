import QtQuick
import qs

// Reusable rim + radial overlay for primary-coloured backgrounds.
Item {
    id: root

    property color baseColor: Theme.primary
    property color rimColor: "#ffffff"
    property color glowColor: "#ffffff"
    property real radius: 0
    property real topLeftRadius: -1
    property real topRightRadius: -1
    property real bottomLeftRadius: -1
    property real bottomRightRadius: -1
    property real smoothing: 0
    property real rimStrength: 0.7
    property real glowStrength: 0.22
    property vector2d glowCenter: Qt.vector2d(0.38, 0.30)
    property real glowRadius: 1.15
    property bool active: true

    readonly property real saturation: {
        const r = root.baseColor.r, g = root.baseColor.g, b = root.baseColor.b;
        const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
        return mx <= 0.001 ? 0 : (mx - mn) / mx;
    }
    readonly property bool saturated: root.saturation >= 0.22 && root.baseColor.a > 0.01

    readonly property real _tl: root.topLeftRadius >= 0 ? root.topLeftRadius : root.radius
    readonly property real _tr: root.topRightRadius >= 0 ? root.topRightRadius : root.radius
    readonly property real _br: root.bottomLeftRadius >= 0 ? root.bottomLeftRadius : root.radius
    readonly property real _bl: root.bottomRightRadius >= 0 ? root.bottomRightRadius : root.radius
    readonly property real exponent: 2 + 4 * Math.max(0, Math.min(1, root.smoothing))

    visible: width > 1 && height > 1 && root.active && root.saturated

    ShaderEffect {
        anchors.fill: parent
        property color baseColor: root.baseColor
        property color rimColor: root.rimColor
        property color glowColor: root.glowColor
        property vector2d itemSize: Qt.vector2d(width, height)
        property vector4d radii: Qt.vector4d(root._tl, root._tr, root._br, root._bl)
        property real exponent: root.exponent
        property real rimStrength: root.rimStrength
        property real glowStrength: root.glowStrength
        property vector2d glowCenter: root.glowCenter
        property real glowRadius: root.glowRadius
        fragmentShader: Qt.resolvedUrl("primary_glow.frag.qsb")
    }
}
