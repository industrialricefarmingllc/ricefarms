import QtQuick
import QtQuick.Layouts
import qs
import qs.lucidui
import "../../squircle"

// The companion card's person picker. It opens inside the Social card that
// hosts the companion on this screen, so the feed's own sources decide who can
// be followed. People are grouped by source; a row is a whole person, not a
// post.
Item {
    id: picker

    required property var people
    required property var sources
    property string selectedKey: ""
    property var host: null
    property bool loading: false

    signal picked(var person)
    signal closeRequested()

    property string query: ""
    property int cursor: -1
    clip: true

    // The picker replaces the feed inside the card, so it needs its own
    // surface. Without this the liquid-glass wallpaper and the feed behind it
    // make the rows unreadable.
    SquircleRect {
        anchors.fill: parent
        anchors.margins: Theme.dp(2)
        radius: Theme.rad(14)
        fillColor: picker.host ? picker.host.fill : Theme.surfaceContainer
        smoothing: Prefs.squircleF
    }

    readonly property var filtered: {
        var needle = picker.query.trim().toLowerCase();
        var out = [];
        for (var i = 0; i < (picker.people || []).length; i++) {
            var person = picker.people[i];
            if (!person || typeof person !== "object" || String(person.key || "") === "")
                continue;
            if (needle !== "") {
                var hay = (String(person.display_name || "") + " "
                    + String(person.handle || "") + " "
                    + String(person.group_title || "") + " "
                    + String(person.source || "")).toLowerCase();
                if (hay.indexOf(needle) < 0)
                    continue;
            }
            out.push(person);
        }
        return out;
    }
    readonly property var groups: {
        var bySource = ({});
        var order = [];
        for (var i = 0; i < picker.filtered.length; i++) {
            var person = picker.filtered[i];
            var id = String(person.group || person.source || "");
            if (!bySource[id]) {
                bySource[id] = {"id": id, "people": []};
                order.push(id);
            }
            bySource[id].people.push(person);
        }
        var out = [];
        for (var g = 0; g < order.length; g++) {
            var group = bySource[order[g]];
            var info = picker.sourceInfo(group.id);
            var first = group.people.length > 0 ? group.people[0] : ({});
            out.push({
                "id": group.id,
                "title": info ? String(info.title || group.id)
                    : String(first.group_title || group.id),
                "glyph": info ? String(info.glyph || "public") : "public",
                "color": info ? String(info.color || Theme.primary) : Theme.primary,
                "people": group.people
            });
        }
        return out;
    }
    readonly property int flatCount: picker.filtered.length

    function sourceInfo(id) {
        for (var i = 0; i < (picker.sources || []).length; i++) {
            if (String(picker.sources[i].id || "") === String(id || ""))
                return picker.sources[i];
        }
        return null;
    }

    function flatPerson(index) {
        if (index < 0)
            return null;
        var at = 0;
        for (var g = 0; g < picker.groups.length; g++) {
            var group = picker.groups[g];
            if (!group)
                continue;
            var rows = group.people || [];
            if (index < at + rows.length)
                return rows[index - at];
            at += rows.length;
        }
        return null;
    }

    function stepCursor(delta) {
        if (picker.flatCount === 0) {
            picker.cursor = -1;
            return ;
        }
        var next = picker.cursor + delta;
        if (next < 0)
            next = picker.flatCount - 1;
        if (next >= picker.flatCount)
            next = 0;
        picker.cursor = next;
        scrollTo(next);
    }

    function scrollTo(index) {
        var rowHeight = Theme.dp(52);
        var target = Theme.dp(12) + index * rowHeight;
        var maxY = Math.max(0, scroll.contentHeight - scroll.height);
        if (target < scroll.contentY)
            scroll.contentY = target;
        else if (target + rowHeight > scroll.contentY + scroll.height)
            scroll.contentY = Math.min(maxY, target + rowHeight - scroll.height);
    }

    function pickCursor() {
        var person = picker.flatPerson(picker.cursor);
        if (person)
            picker.picked(person);
    }

    function pickFirst() {
        if (picker.flatCount > 0)
            picker.picked(picker.flatPerson(picker.cursor >= 0 ? picker.cursor : 0));
    }

    function scrollKey(key) {
        var maxY = Math.max(0, scroll.contentHeight - scroll.height);
        if (key === Qt.Key_PageUp)
            scroll.contentY = Math.max(0, scroll.contentY - scroll.height * 0.9);
        else if (key === Qt.Key_PageDown)
            scroll.contentY = Math.min(maxY, scroll.contentY + scroll.height * 0.9);
        else if (key === Qt.Key_Home)
            scroll.contentY = 0;
        else if (key === Qt.Key_End)
            scroll.contentY = maxY;
        else
            return false;

        return true;
    }

    onQueryChanged: picker.cursor = -1

    onVisibleChanged: {
        if (picker.visible)
            return ;
        picker.query = "";
        picker.cursor = -1;
        if (picker.host)
            picker.host.endEdit();
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: Theme.dp(14)
        spacing: Theme.dp(10)

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.dp(8)

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                LText {
                    role: "titleSmall"
                    text: Tr.t("People")
                    color: Theme.text
                }

                LText {
                    Layout.fillWidth: true
                    role: "labelSmall"
                    text: picker.loading && picker.flatCount === 0
                        ? Tr.t("Loading people…")
                        : picker.flatCount + (picker.flatCount === 1
                            ? Tr.t(" person") : Tr.t(" people"))
                    color: Theme.subtextDim
                    elide: Text.ElideRight
                }

            }

            LoadingIndicator {
                Layout.preferredWidth: Theme.dp(14)
                Layout.preferredHeight: Theme.dp(14)
                running: picker.loading
                visible: picker.loading
                color: Theme.subtextDim
            }

            IconButton {
                icon: "close"
                size: "xs"
                onClicked: picker.closeRequested()
            }

        }

        Flickable {
            id: scroll

            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: width
            contentHeight: list.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            interactive: contentHeight > height

            WheelHandler {
                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                onWheel: (event) => {
                    var angle = Number(event.angleDelta.y || 0);
                    var dy = angle !== 0 ? (angle / 120) * 60 : Number(event.pixelDelta.y || 0);
                    var maxY = Math.max(0, scroll.contentHeight - scroll.height);
                    var from = scroll.contentY;
                    var pending = wheelAnim.running ? Number(wheelAnim.to) - from : 0;
                    var sameWay = (dy > 0 && pending <= 0) || (dy < 0 && pending >= 0);
                    var base = wheelAnim.running && sameWay ? Number(wheelAnim.to) : from;
                    var to = Math.max(0, Math.min(maxY, base - dy * 2.4));
                    if (Math.abs(to - from) >= 0.5) {
                        wheelAnim.stop();
                        wheelAnim.from = from;
                        wheelAnim.to = to;
                        wheelAnim.restart();
                    }
                    event.accepted = true;
                }
            }

            NumberAnimation {
                id: wheelAnim

                target: scroll
                property: "contentY"
                duration: Theme.durQuick
                easing.type: Easing.OutCubic
            }

            Column {
                id: list

                width: scroll.width
                spacing: Theme.dp(10)

                Repeater {
                    model: picker.groups

                    Column {
                        id: groupBlock

                        required property var modelData

                        readonly property var group: groupBlock.modelData || ({})
                        readonly property var rows: groupBlock.group.people || []

                        width: list.width
                        spacing: Theme.dp(4)

                        RowLayout {
                            width: parent.width
                            height: Theme.dp(26)
                            spacing: Theme.dp(7)

                            Icon {
                                Layout.leftMargin: Theme.dp(4)
                                name: String(groupBlock.group.glyph || "public")
                                size: Theme.dp(15)
                                color: String(groupBlock.group.color || Theme.primary)
                            }

                            LText {
                                Layout.fillWidth: true
                                role: "labelSmall"
                                text: String(groupBlock.group.title || "")
                                color: Theme.subtext
                                elide: Text.ElideRight
                            }

                            LText {
                                role: "labelSmall"
                                tabular: true
                                text: String(groupBlock.rows.length)
                                color: Theme.subtextDim
                            }

                        }

                        Repeater {
                            model: groupBlock.rows

                            Item {
                                id: personRow

                                required property var modelData

                                function p() {
                                    return personRow.modelData || ({});
                                }

                                readonly property bool current: picker.selectedKey !== ""
                                    && picker.selectedKey === String(personRow.p().key || "")
                                readonly property bool focused: {
                                    var at = picker.flatPerson(picker.cursor);
                                    return at !== null && at !== undefined
                                        && String(at.key || "") === String(personRow.p().key || "");
                                }

                                width: list.width
                                height: Theme.dp(50)

                                SquircleRect {
                                    anchors.fill: parent
                                    radius: Theme.rad(14)
                                    fillColor: personRow.current ? Theme.primaryContainer
                                        : (personHover.containsMouse || personRow.focused ? Theme.surfaceHighest : Theme.surfaceHigh)
                                    borderWidth: personRow.focused && !personRow.current ? 1 : 0
                                    borderColor: Theme.alpha(Theme.primary, 0.55)
                                    smoothing: Prefs.squircleF
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: Theme.dp(8)
                                    anchors.rightMargin: Theme.dp(10)
                                    spacing: Theme.dp(9)

                                    Item {
                                        Layout.preferredWidth: Theme.dp(34)
                                        Layout.preferredHeight: Theme.dp(34)

                                        SocialAvatar {
                                            anchors.fill: parent
                                            author: personRow.p().author || personRow.p()
                                            source: String(personRow.p().source || "")
                                            size: Theme.dp(34)
                                            sourceScale: 6
                                            online: personRow.p().online === true
                                            statusVisible: String(personRow.p().source || "") !== ""
                                        }

                                        Rectangle {
                                            anchors.right: parent.right
                                            anchors.bottom: parent.bottom
                                            width: Theme.dp(10)
                                            height: width
                                            radius: width / 2
                                            color: personRow.p().online === true ? Theme.success : Theme.surfaceHighest
                                            border.width: 1.5
                                            border.color: personRow.current ? Theme.primaryContainer : Theme.surfaceContainer
                                        }

                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 0

                                        LText {
                                            Layout.fillWidth: true
                                            role: "labelLarge"
                                            text: String(personRow.p().display_name || personRow.p().handle || "")
                                            color: personRow.current ? Theme.fgPrimaryContainer : Theme.text
                                            elide: Text.ElideRight
                                        }

                                        LText {
                                            Layout.fillWidth: true
                                            role: "labelSmall"
                                            text: personRow.p().handle
                                                ? "@" + String(personRow.p().handle)
                                                : (personRow.p().online === true ? Tr.t("Online") : Tr.t("Offline"))
                                            color: personRow.current ? Theme.fgPrimaryContainer : Theme.subtextDim
                                            elide: Text.ElideRight
                                        }

                                    }

                                    Rectangle {
                                        Layout.preferredWidth: Theme.dp(18)
                                        Layout.preferredHeight: width
                                        radius: width / 2
                                        color: Theme.primary
                                        visible: Number(personRow.p().unread || 0) > 0

                                        LText {
                                            anchors.centerIn: parent
                                            role: "labelSmall"
                                            tabular: true
                                            text: Number(personRow.p().unread || 0) > 99
                                                ? "99+" : String(personRow.p().unread || 0)
                                            color: Theme.fgPrimary
                                        }

                                    }

                                    Icon {
                                        visible: personRow.current
                                        name: "check"
                                        size: Theme.dp(16)
                                        color: Theme.primary
                                    }

                                }

                                MouseArea {
                                    id: personHover

                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: picker.picked(personRow.p())
                                }

                            }

                        }

                    }

                }

            }

        }

        LText {
            Layout.fillWidth: true
            visible: picker.flatCount === 0
            role: "bodySmall"
            text: picker.query.trim() !== ""
                ? Tr.t("No matching people.")
                : Tr.t("No people yet. Open the Social card to load a feed.")
            color: Theme.subtextDim
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
        }

    }

}
