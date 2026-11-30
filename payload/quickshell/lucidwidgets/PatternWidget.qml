import QtQuick
import qs
import qs.lucidui

// Browse the SVG pattern library and store a choice with the current wallpaper.
WidgetBody {
    id: w

    property string query: ""

    readonly property var stored: Patterns.wallpapers[Patterns.wallpaperKey]

    Item {
        anchors.fill: parent

        LText {
            id: title

            x: Theme.dp(18)
            y: Theme.dp(13)
            text: "Surface pattern"
            role: "titleSmall"
        }

        LText {
            id: current

            anchors.left: title.right
            anchors.leftMargin: Theme.dp(8)
            anchors.baseline: title.baseline
            text: Patterns.currentId === "" ? "none" : Patterns.currentId
            role: "labelSmall"
            color: Theme.subtext
            elide: Text.ElideRight
            width: Math.max(0, parent.width - x - (clear.visible ? clear.width + Theme.dp(26) : Theme.dp(18)))
        }

        Text {
            id: clear

            anchors.right: parent.right
            anchors.rightMargin: Theme.dp(18)
            anchors.baseline: title.baseline
            visible: w.stored !== undefined && w.stored !== null
            text: "Global"
            color: Theme.primary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fs(11)
            font.weight: Font.DemiBold
            font.variableAxes: Theme.axes(Theme.fs(11), 600, 0)

            TapHandler {
                onTapped: Patterns.auto()
            }
        }

        Rectangle {
            id: searchBox

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: title.bottom
            anchors.leftMargin: Theme.dp(14)
            anchors.rightMargin: Theme.dp(14)
            anchors.topMargin: Theme.dp(10)
            height: Theme.dp(30)
            radius: height / 2
            color: Theme.surfaceHigh

            TextInput {
                id: input

                anchors.fill: parent
                anchors.leftMargin: Theme.dp(11)
                anchors.rightMargin: Theme.dp(11)
                verticalAlignment: TextInput.AlignVCenter
                color: Theme.text
                selectionColor: Theme.primary
                selectedTextColor: Theme.fgPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fs(11)
                selectByMouse: true
                onTextChanged: w.query = text
            }

            Text {
                anchors.left: input.left
                anchors.verticalCenter: parent.verticalCenter
                visible: input.text === ""
                text: "Search patterns"
                color: Theme.subtextDim
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fs(11)
            }

        }

        PatternGrid {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: searchBox.bottom
            anchors.bottom: parent.bottom
            anchors.margins: Theme.dp(14)
            anchors.topMargin: Theme.dp(8)
            wallpaperKey: Patterns.wallpaperKey
            columns: 4
            filter: w.query
        }

    }

}
