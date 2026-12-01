import QtQuick
import Quickshell
pragma Singleton

// Frame-rate smoothed cursor position for the pattern specular.
//
// SpatialPointer is event-driven; the glass rim's original pointer light eases
// with a 0.5 s exponential.  Doing that centrally here keeps one animation for
// every surface instead of a timer/FX per card, and it runs at the compositor
// refresh rather than QML's 60 Hz behavior clock.
Singleton {
    id: root

    property real x: 0
    property real y: 0
    property bool ready: false
    property real last: -1

    readonly property bool active: SpatialPointer.valid

    function snap() {
        root.x = SpatialPointer.x;
        root.y = SpatialPointer.y;
        root.ready = true;
    }

    onActiveChanged: {
        if (root.active)
            root.snap();
        else {
            root.ready = false;
            root.last = -1;
        }
    }

    Component.onCompleted: if (root.active)
        root.snap()

    FrameAnimation {
        running: root.active

        onTriggered: {
            if (!root.ready) {
                root.snap();
                root.last = elapsedTime;
                return ;
            }
            const now = elapsedTime;
            const dt = root.last > 0 ? Math.max(0.001, Math.min(0.05, now - root.last)) : 1 / 60;
            root.last = now;
            const alpha = 1 - Math.exp(-dt / 0.5);
            if (Math.abs(SpatialPointer.x - root.x) > 0.01)
                root.x += (SpatialPointer.x - root.x) * alpha;
            if (Math.abs(SpatialPointer.y - root.y) > 0.01)
                root.y += (SpatialPointer.y - root.y) * alpha;
        }
    }
}
