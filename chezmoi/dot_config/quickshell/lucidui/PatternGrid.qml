import QtQuick
import qs

// One reusable pattern picker: a square grid of library thumbnails.
//
// `wallpaperKey` decides whether the choice is applied immediately (the
// wallpaper is on screen) or stored for later (the launcher is previewing a
// different card). The widget and the launcher rail both use this component.
Item {
    id: root

    property string wallpaperKey: ""
    property int columns: 2
    property string filter: ""
    property real cellSize: 0

    readonly property var shown: {
        const q = root.filter.trim().toLowerCase();
        if (q === "")
            return Patterns.library;
        return Patterns.library.filter(function (p) {
            return (String(p.id) + " " + (p.tags || []).join(" ")).toLowerCase().indexOf(q) >= 0;
        });
    }
    readonly property string current: root.wallpaperKey === "" ? "" : Patterns.currentFor(root.wallpaperKey)
    readonly property real cell: root.cellSize > 0 ? root.cellSize : Math.floor(width / Math.max(1, root.columns))


    GridView {
        id: grid

        anchors.fill: parent
        clip: true
        cellWidth: root.cell
        cellHeight: root.cell
        model: root.shown
        boundsBehavior: Flickable.StopAtBounds

        WheelHandler {
            onWheel: (wheel) => {
                grid.contentY = Math.max(0, Math.min(grid.contentHeight - grid.height,
                    grid.contentY - wheel.angleDelta.y / 3));
            }
        }

        delegate: Item {
            required property var modelData

            readonly property bool selected: String(modelData.id) === root.current

            width: grid.cellWidth
            height: grid.cellHeight

            Rectangle {
                anchors.fill: parent
                anchors.margins: Theme.dp(3)
                radius: Theme.rad(9)
                color: Theme.surfaceHigh
                border.width: parent.selected ? Math.max(1, Theme.dp(1.5)) : 0
                border.color: Theme.primary
            }

            Image {
                anchors.fill: parent
                anchors.margins: Theme.dp(8)
                source: Patterns.thumb(modelData.id)
                sourceSize: Qt.size(128, 128)
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                smooth: true
                opacity: parent.selected ? 1.0 : 0.78
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    Patterns.selectFor(root.wallpaperKey, modelData.id,
                        root.wallpaperKey !== Patterns.wallpaperKey);
                }
            }

        }

    }

}
