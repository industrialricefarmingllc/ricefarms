import QtQuick
import Quickshell
pragma Singleton

// A cross-card shared-element transition: the companion avatar flies from the
// small card to the profile header in the Social card. The overlay lives on
// the widget board, above every card, and interpolates between two rectangles
// expressed in board coordinates.
Singleton {
    id: root

    property bool active: false
    property bool landed: false
    property int generation: 0
    property var author: null
    property string source: ""
    property var from: null
    property var to: null
    property string screenName: ""

    signal finished(int generation)

    function start(authorValue, sourceValue, fromRect, toRect, screen): void {
        if (!fromRect || !toRect)
            return ;
        root.author = authorValue || ({});
        root.source = String(sourceValue || "");
        root.from = fromRect;
        root.to = toRect;
        root.screenName = String(screen || "");
        root.landed = false;
        root.generation++;
        root.active = true;
    }

    function finish(): void {
        if (!root.active)
            return ;
        // Let the real avatar become visible underneath the flying copy first,
        // then take the copy away. The other order leaves a one-frame gap.
        root.finished(root.generation);
        root.active = false;
        root.landed = false;
    }
}
