import QtQuick
import qs
import qs.lucidui
import "social"

// The flying avatar for the companion → profile transition. One instance per
// widget board; it reads the two rectangles in board coordinates from the
// AvatarFlight singleton and animates between them.
Item {
    id: layer

    property string screenName: ""
    readonly property int generation: AvatarFlight.generation

    readonly property var from: AvatarFlight.from || ({"x": 0, "y": 0, "width": 0, "height": 0})
    readonly property var to: AvatarFlight.to || layer.from
    property real progress: 0

    visible: AvatarFlight.active && AvatarFlight.screenName === layer.screenName
    enabled: false
    z: 10000

    x: layer.from.x + (layer.to.x - layer.from.x) * layer.progress
    y: layer.from.y + (layer.to.y - layer.from.y) * layer.progress
    width: layer.from.width + (layer.to.width - layer.from.width) * layer.progress
    height: layer.from.height + (layer.to.height - layer.from.height) * layer.progress

    SocialAvatar {
        anchors.fill: parent
        author: AvatarFlight.author || ({})
        source: AvatarFlight.source
        size: Math.min(layer.width, layer.height)
        // The companion decoded the same face at 6× its avatar size. Matching
        // that here makes the flying copy a pixmap-cache hit, not a new decode
        // that shows the placeholder initial.
        sourceSize: Math.max(1, Math.round(layer.from.width * 6))
        sourceScale: 6
        asyncLoad: false
    }

    NumberAnimation {
        id: fly

        target: layer
        property: "progress"
        from: 0
        to: 1
        duration: Math.max(1, Theme.durSlowSpatial - 50)
        // A much stronger ease-out than the shared spatial curve: the avatar
        // leaves the small card quickly and settles into the profile face.
        easing.type: Easing.OutQuint
        onFinished: {
            if (AvatarFlight.active && AvatarFlight.screenName === layer.screenName)
                AvatarFlight.landed = true;
        }
    }

    onVisibleChanged: {
        if (!layer.visible) {
            fly.stop();
            return ;
        }
        layer.progress = 0;
        fly.restart();
    }

    onGenerationChanged: {
        if (!layer.visible)
            return ;
        layer.progress = 0;
        fly.restart();
    }
}
