import QtQuick
import qs
import qs.lucidui
import "../../squircle"

// A round author picture with a tonal initial underneath.  Avatars may crop
// (they are decoration); post media never does.
Item {
    id: avatar

    required property var author
    property real size: Theme.dp(36)
    property string source: ""
    // The post feed uses round faces; a card can ask for a squircle instead.
    property real radius: avatar.size / 2
    property real smoothing: 0.5
    // Decode budget: 3× is enough for feed thumbnails; a profile face asks for
    // more so it stays sharp when it is the largest thing on the card.
    property real sourceScale: 3
    // Optional fixed decode size. A shared-element flight uses the source size
    // the card already decoded, so the flying copy is a cache hit instead of
    // a fresh decode that paints the fallback initial for a few frames.
    property real sourceSize: avatar.size * avatar.sourceScale
    // Small cards that change person often decode synchronously so the old
    // face cannot linger under the new name for a frame.
    property bool asyncLoad: true
    // Set false when an outer clip owns the shape; the inner mask then becomes
    // a square so it does not cut the outer squircle back to a circle.
    property bool clipped: true
    // Discord presence ring, drawn inside the avatar bounds so a feed column
    // does not need extra layout space for it.
    property bool online: false
    property bool statusVisible: false

    readonly property string name: String((avatar.author || {}).display_name || (avatar.author || {}).handle || "?").trim()
    readonly property string pictureSource: String((avatar.author || {}).avatar_url || "")
    readonly property bool hackernews: avatar.source === "hackernews" && pictureSource === ""
    // True when the real picture is on screen; the profile handoff waits for
    // this so it never swaps the flying copy for a blank face.
    readonly property bool ready: avatar.hackernews || avatar.pictureSource === ""
        || picture.status === Image.Ready
    // The decoded picture's real pixel size. The media viewer uses this to
    // avoid upscaling a small avatar into a large lightbox.
    readonly property int pictureWidth: Math.round(picture.implicitWidth)
    readonly property int pictureHeight: Math.round(picture.implicitHeight)

    implicitWidth: avatar.size
    implicitHeight: avatar.size

    SquircleClip {
        anchors.fill: parent
        radius: avatar.clipped ? avatar.radius : 0
        smoothing: avatar.clipped ? avatar.smoothing : 0
        color: avatar.hackernews ? Theme.primary : Theme.surfaceHighest

        LText {
            anchors.centerIn: parent
            visible: avatar.hackernews || picture.status !== Image.Ready
            role: "titleSmall"
            text: avatar.name.slice(0, 1).toUpperCase() || "?"
            color: avatar.hackernews ? Theme.fgPrimary : Theme.subtext
        }

        Image {
            id: picture

            anchors.fill: parent
            source: avatar.hackernews ? "" : avatar.pictureSource
            fillMode: Image.PreserveAspectCrop
            asynchronous: avatar.asyncLoad
            sourceSize.width: Math.max(1, Math.round(avatar.sourceSize))
            sourceSize.height: Math.max(1, Math.round(avatar.sourceSize))
            smooth: true
            cache: true
            visible: !avatar.hackernews && status === Image.Ready
        }

    }

    SquircleRect {
        anchors.fill: parent
        radius: avatar.radius
        smoothing: avatar.smoothing
        fillColor: "transparent"
        borderWidth: 2
        borderColor: avatar.online ? Theme.success : Qt.darker(Theme.primary, 1.35)
        visible: avatar.statusVisible
        z: 2
    }

}
