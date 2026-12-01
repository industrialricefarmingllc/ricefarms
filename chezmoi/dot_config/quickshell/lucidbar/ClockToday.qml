import QtQuick
import Quickshell
import Quickshell.Io
import "../lucidwidgets"
import qs
import qs.lucidui

// the clock app's first page: the time, the sky, and what is next
Item {
    id: page

    property var host: null
    property date now: Loc.now()
    readonly property var wx: WeatherSource.report
    readonly property bool night: page.wx ? !page.wx.isDay : (page.now.getHours() < 6 || page.now.getHours() >= 20)
    // every third hour of the next day
    readonly property var hours: {
        if (!page.wx || !page.wx.hours)
            return [];

        const out = [];
        for (let i = 0; i < page.wx.hours.length && out.length < 8; i += 3) out.push(page.wx.hours[i])
        return out;
    }
    // tomorrow onward: the week ahead
    readonly property var week: page.wx && page.wx.days ? page.wx.days.slice(1, 8) : []

    signal addRequested()

    property var allProgress: []
    readonly property string todayKey: page.dateKey(page.now)
    readonly property var todayProgress: page.allProgress.filter((entry) => {
        return entry && entry.date === page.todayKey;
    })

    function dateKey(d) {
        return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    }

    function addProgress() {
        const text = todayProgressField.text.trim();
        if (text === "")
            return ;

        Quickshell.execDetached([
            Quickshell.env("HOME") + "/.local/bin/tsm-time",
            "progress", "add", "--date", page.todayKey, "--", text
        ]);
        todayProgressField.text = "";
        progressReload.restart();
    }

    implicitHeight: hero.height + Theme.dp(12) + progressCard.height + Theme.dp(12) + next.height

    // The cookie dial used to run a 500 ms RotationAnimation every second at
    // the monitor's full refresh rate (82 extra frames/s at 165 Hz). A 30 Hz
    // Timer interpolation is visually identical for a 6°/s decoration and
    // costs a fraction of that.
    property real dialAngle: 0
    property real dialFrom: 0
    property real dialTo: 0
    property double dialStartMs: 0
    property bool dialActive: false
    readonly property int dialTarget: page.now.getSeconds() * 6

    onDialTargetChanged: {
        if (!page.visible) {
            page.dialAngle = page.dialTarget;
            page.dialFrom = page.dialAngle;
            page.dialTo = page.dialAngle;
            page.dialActive = false;
            return;
        }
        var from = page.dialAngle % 360;
        if (from < 0)
            from += 360;
        var to = page.dialTarget;
        if (to < from)
            to += 360;
        page.dialFrom = from;
        page.dialTo = to;
        page.dialStartMs = Date.now();
        page.dialActive = true;
    }

    Timer {
        id: dialTimer

        interval: 33
        repeat: true
        running: page.visible && page.dialActive
        onTriggered: {
            var t = Math.min(1, (Date.now() - page.dialStartMs) / 500);
            var e = 1 - Math.pow(1 - t, 3);
            page.dialAngle = page.dialFrom + (page.dialTo - page.dialFrom) * e;
            if (t >= 1) {
                page.dialAngle = page.dialTo % 360;
                page.dialFrom = page.dialAngle;
                page.dialTo = page.dialAngle;
                page.dialActive = false;
            }
        }
    }

    Timer {
        interval: 1000
        repeat: true
        running: page.visible && !Theme.revealActive
        triggeredOnStart: true
        onTriggered: page.now = Loc.now()
    }

    FileView {
        id: progressFile

        path: Quickshell.env("HOME") + "/.local/share/tsm-time/progress.json"
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                const data = JSON.parse(progressFile.text() || "{}");
                page.allProgress = Array.isArray(data.entries) ? data.entries : [];
            } catch (e) {
                page.allProgress = [];
            }
        }
    }

    Timer {
        id: progressReload

        interval: 700
        onTriggered: progressFile.reload()
    }

    Timer {
        interval: 3000
        repeat: true
        running: true
        onTriggered: progressFile.reload()
    }

    Rectangle {
        id: hero

        width: Theme.dp(250)
        height: Theme.dp(330)
        radius: Theme.shapeXl
        color: Theme.withBlur(Theme.primaryContainer)
        clip: true

        // a scalloped dial that turns with the seconds, the way pixel's clock does
        MaterialShape {
            anchors.centerIn: timeCol
            width: Theme.dp(210)
            height: Theme.dp(210)
            shape: "cookie12"
            color: Theme.alpha(Theme.fgPrimaryContainer, 0.08)
            rotation: page.dialAngle

        }

        Column {
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.margins: Theme.dp(22)
            spacing: 0

            LText {
                role: "titleMedium"
                weight: 600
                color: Theme.fgPrimaryContainer
                text: page.now.toLocaleDateString(Qt.locale(), "dddd")
            }

            LText {
                role: "bodyMedium"
                color: Theme.alpha(Theme.fgPrimaryContainer, 0.75)
                text: page.now.toLocaleDateString(Qt.locale(), "d MMMM")
            }

        }

        Column {
            id: timeCol

            anchors.centerIn: parent
            anchors.verticalCenterOffset: Theme.dp(2)
            spacing: -Theme.dp(16)

            LText {
                anchors.horizontalCenter: parent.horizontalCenter
                size: Theme.fs(74)
                weight: 620
                rounded: 100
                color: Theme.fgPrimaryContainer
                text: {
                    const h = page.now.getHours();
                    return Prefs.clock24h ? String(h).padStart(2, "0") : String(h % 12 === 0 ? 12 : h % 12);
                }
            }

            LText {
                id: minuteText

                anchors.horizontalCenter: parent.horizontalCenter
                size: Theme.fs(74)
                weight: 620
                rounded: 100
                color: Theme.primary
                text: String(page.now.getMinutes()).padStart(2, "0")

                // a third line under the stack, anchored so the column keeps its axis
                LText {
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.top: parent.bottom
                    anchors.topMargin: -Theme.dp(16)
                    size: Theme.fs(26)
                    weight: 620
                    rounded: 100
                    tabular: true
                    color: Theme.alpha(Theme.fgPrimaryContainer, 0.55)
                    text: String(page.now.getSeconds()).padStart(2, "0")
                }

            }

        }

        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: Theme.dp(20)
            spacing: Theme.dp(6)

            Rectangle {
                visible: !Prefs.clock24h
                anchors.verticalCenter: parent.verticalCenter
                width: ampm.implicitWidth + Theme.dp(16)
                height: Theme.dp(24)
                radius: Theme.dp(12)
                color: Theme.alpha(Theme.fgPrimaryContainer, 0.1)

                LText {
                    id: ampm

                    anchors.centerIn: parent
                    role: "labelMedium"
                    color: Theme.fgPrimaryContainer
                    text: page.now.getHours() < 12 ? "AM" : "PM"
                }

            }

            LText {
                anchors.verticalCenter: parent.verticalCenter
                role: "labelMedium"
                color: Theme.alpha(Theme.fgPrimaryContainer, 0.75)
                text: Lockscreen.greeting + (Lockscreen.displayName !== "" ? ", " + Lockscreen.displayName.split(" ")[0] : "")
            }

        }

    }

    Rectangle {
        id: weather

        anchors.left: hero.right
        anchors.leftMargin: Theme.dp(12)
        anchors.right: parent.right
        height: hero.height
        radius: Theme.shapeXl
        color: Theme.withBlur(Theme.surfaceHigh)

        PatternOverlay {
            anchors.fill: parent
            radius: parent.radius
            smoothing: 0
            intensity: 0.75
            surfaceFill: parent.color
        }

        Column {
            visible: page.wx === null
            anchors.centerIn: parent
            spacing: Theme.dp(10)

            LoadingIndicator {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: WeatherSource.busy
            }

            LText {
                anchors.horizontalCenter: parent.horizontalCenter
                role: "bodyMedium"
                color: Theme.subtext
                text: WeatherSource.lastError !== "" ? Tr.t("Weather is unavailable — ") + WeatherSource.lastError : Tr.t("Fetching the forecast")
            }

        }

        Item {
            visible: page.wx !== null
            anchors.fill: parent
            anchors.margins: Theme.dp(20)

            Row {
                id: nowRow

                spacing: Theme.dp(14)

                Item {
                    width: Theme.dp(64)
                    height: Theme.dp(64)

                    MaterialShape {
                        anchors.fill: parent
                        shape: "sunny"
                        color: Theme.tertiaryContainer
                        rotation: 8
                    }

                    WeatherIcon {
                        anchors.centerIn: parent
                        size: Theme.dp(44)
                        kind: page.wx ? WeatherSource.kindFor(page.wx.code, page.night) : "clear"
                        tint: Theme.fgTertiaryContainer
                        cloudColor: Theme.fgTertiaryContainer
                    }

                }

                Column {
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 0

                    Row {
                        spacing: Theme.dp(2)

                        LText {
                            role: "displaySmall"
                            weight: 600
                            rounded: 100
                            text: page.wx ? Units.deg(page.wx.tempC, page.wx.tempF) : ""
                        }

                    }

                    LText {
                        role: "bodyMedium"
                        color: Theme.subtext
                        text: page.wx ? WeatherSource.descFor(page.wx.code) + (page.wx.days && page.wx.days.length ? "  ·  " + Units.deg(page.wx.days[0].maxC, page.wx.days[0].maxF) + " / " + Units.deg(page.wx.days[0].minC, page.wx.days[0].minF) : "") : ""
                    }

                }

            }

            LText {
                anchors.right: parent.right
                anchors.top: parent.top
                width: Math.min(implicitWidth, parent.width - nowRow.width - Theme.dp(20))
                horizontalAlignment: Text.AlignRight
                role: "labelMedium"
                color: Theme.subtext
                text: WeatherSource.place
                elide: Text.ElideRight
            }

            Flow {
                id: chips

                anchors.top: nowRow.bottom
                anchors.topMargin: Theme.dp(14)
                width: parent.width
                spacing: Theme.dp(6)

                Repeater {
                    model: page.wx ? [["thermostat", Tr.t("Feels ") + Units.deg(page.wx.feelsC, page.wx.feelsF)], ["water_drop", page.wx.humidity + "%"], ["air", Units.wind(page.wx.windKmph, page.wx.windMph) + " " + Tr.t(page.wx.windDir || "")], ["umbrella", (page.wx.pop || 0) + "%"], ["light_mode", Tr.t("UV ") + page.wx.uv]] : []

                    Rectangle {
                        required property var modelData

                        width: chipRow.implicitWidth + Theme.dp(20)
                        height: Theme.dp(28)
                        radius: Theme.dp(14)
                        color: Theme.withBlur(Theme.surfaceHighest)

                        Row {
                            id: chipRow

                            anchors.centerIn: parent
                            spacing: Theme.dp(5)

                            Icon {
                                anchors.verticalCenter: parent.verticalCenter
                                name: modelData[0]
                                size: Theme.dp(15)
                                color: Theme.primary
                            }

                            LText {
                                anchors.verticalCenter: parent.verticalCenter
                                role: "labelMedium"
                                text: modelData[1]
                            }

                        }

                    }

                }

            }

            // the next day, three hours at a time
            Row {
                id: hourly

                anchors.top: chips.bottom
                anchors.topMargin: Theme.dp(14)
                width: parent.width

                Repeater {
                    model: page.hours

                    Column {
                        required property var modelData
                        required property int index

                        width: hourly.width / Math.max(1, page.hours.length)
                        spacing: Theme.dp(4)

                        LText {
                            anchors.horizontalCenter: parent.horizontalCenter
                            role: "labelSmall"
                            color: index === 0 ? Theme.primary : Theme.subtext
                            text: index === 0 ? Tr.t("Now") : new Date(modelData.time).toLocaleTimeString(Qt.locale(), Prefs.clock24h ? "HH" : "h AP").replace(":00", "")
                        }

                        WeatherIcon {
                            anchors.horizontalCenter: parent.horizontalCenter
                            size: Theme.dp(26)
                            animate: false
                            kind: WeatherSource.kindFor(modelData.code, !modelData.day)
                            tint: Theme.primary
                            cloudColor: Theme.subtext
                        }

                        LText {
                            anchors.horizontalCenter: parent.horizontalCenter
                            role: "labelLarge"
                            rounded: 100
                            text: Units.deg(modelData.tempC, modelData.tempF)
                        }

                    }

                }

            }

            Rectangle {
                id: rule

                anchors.top: hourly.bottom
                anchors.topMargin: Theme.dp(12)
                width: parent.width
                height: 1
                color: Theme.divider
            }

            Row {
                id: daily

                anchors.top: rule.bottom
                anchors.topMargin: Theme.dp(10)
                width: parent.width

                Repeater {
                    model: page.week

                    Column {
                        required property var modelData

                        width: daily.width / Math.max(1, page.week.length)
                        spacing: Theme.dp(4)

                        WeatherIcon {
                            anchors.horizontalCenter: parent.horizontalCenter
                            size: Theme.dp(24)
                            animate: false
                            kind: WeatherSource.kindFor(modelData.code, false)
                            tint: Theme.primary
                            cloudColor: Theme.subtext
                        }

                        Column {
                            anchors.horizontalCenter: parent.horizontalCenter
                            spacing: 0

                            LText {
                                anchors.horizontalCenter: parent.horizontalCenter
                                role: "labelMedium"
                                text: new Date(modelData.date + Tr.t("T12:00")).toLocaleDateString(Qt.locale(), "ddd")
                            }

                            LText {
                                anchors.horizontalCenter: parent.horizontalCenter
                                role: "labelSmall"
                                color: Theme.subtext
                                text: Units.deg(modelData.maxC, modelData.maxF) + " " + Units.deg(modelData.minC, modelData.minF)
                            }

                        }

                    }

                }

            }

        }

    }

    Rectangle {
        id: progressCard

        anchors.top: hero.bottom
        anchors.topMargin: Theme.dp(12)
        width: parent.width
        height: progressBody.implicitHeight + Theme.dp(28)
        radius: Theme.shapeXl
        color: Theme.withBlur(Theme.surfaceHigh)
        clip: true

        PatternOverlay {
            anchors.fill: parent
            radius: parent.radius
            smoothing: 0
            intensity: 0.75
            surfaceFill: parent.color
        }

        Item {
            anchors.fill: parent
            anchors.margins: Theme.dp(14)

            Column {
                id: progressBody

                width: parent.width
                spacing: Theme.dp(6)

                Row {
                    width: parent.width
                    spacing: Theme.dp(10)

                    Item {
                        width: Theme.dp(30)
                        height: Theme.dp(30)
                        anchors.verticalCenter: parent.verticalCenter

                        MaterialShape {
                            anchors.fill: parent
                            shape: "cookie9"
                            color: Theme.secondaryContainer
                        }

                        Icon {
                            anchors.centerIn: parent
                            name: "check_circle"
                            size: Theme.dp(18)
                            fill: 1
                            color: Theme.fgSecondaryContainer
                        }

                    }

                    Column {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - Theme.dp(40)
                        spacing: 0

                        LText {
                            role: "titleSmall"
                            text: Tr.t("Progress") + (page.todayProgress.length > 0 ? "  ·  " + page.todayProgress.length : "")
                        }

                    }

                }

                Column {
                    id: progressList

                    x: Theme.dp(10)
                    width: parent.width - Theme.dp(10)
                    spacing: Theme.dp(4)
                    bottomPadding: page.todayProgress.length > 0 ? Theme.dp(3) : 0

                    Repeater {
                        model: page.todayProgress

                        Row {
                            required property var modelData

                            width: progressList.width
                            spacing: Theme.dp(7)

                            Icon {
                                anchors.top: parent.top
                                anchors.topMargin: Theme.dp(1)
                                name: "check_circle"
                                size: Theme.dp(14)
                                fill: 1
                                color: Theme.primary
                            }

                            LText {
                                width: parent.width - Theme.dp(21)
                                role: "bodySmall"
                                color: Theme.text
                                wrapMode: Text.WordWrap
                                text: modelData.text
                            }

                        }

                    }

                }

                Row {
                    width: parent.width
                    spacing: Theme.dp(8)

                    TextField {
                        id: todayProgressField

                        width: parent.width - progressAddBtn.width - Theme.dp(8)
                        variant: "search"
                        icon: ""
                        placeholder: Tr.t("Add another change")
                        containerColor: Theme.withBlur(Theme.surfaceHighest)
                        onAccepted: page.addProgress()
                    }

                    Button {
                        id: progressAddBtn

                        variant: "tonal"
                        icon: "add"
                        text: Tr.t("Add")
                        anchors.verticalCenter: parent.verticalCenter
                        disabled: todayProgressField.text.trim() === ""
                        onClicked: page.addProgress()
                    }

                }

            }

        }

    }

    Rectangle {
        id: next

        anchors.top: progressCard.bottom
        anchors.topMargin: Theme.dp(12)
        width: parent.width
        height: Theme.dp(62)
        radius: Theme.shapeXl
        color: Theme.withBlur(Theme.surfaceHigh)

        PatternOverlay {
            anchors.fill: parent
            radius: parent.radius
            smoothing: 0
            intensity: 0.75
            surfaceFill: parent.color
        }

        Row {
            anchors.left: parent.left
            anchors.leftMargin: Theme.dp(14)
            anchors.verticalCenter: parent.verticalCenter
            spacing: Theme.dp(12)

            Item {
                width: Theme.dp(38)
                height: Theme.dp(38)
                anchors.verticalCenter: parent.verticalCenter

                MaterialShape {
                    anchors.fill: parent
                    shape: "cookie9"
                    color: Agenda.next ? Theme.secondaryContainer : Theme.withBlur(Theme.surfaceHighest)
                }

                Icon {
                    anchors.centerIn: parent
                    name: Agenda.next ? "notifications_active" : "event_available"
                    size: Theme.dp(20)
                    fill: 1
                    color: Agenda.next ? Theme.fgSecondaryContainer : Theme.subtext
                }

            }

            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0

                LText {
                    role: "titleSmall"
                    text: Agenda.next ? Agenda.next.item.name : Tr.t("Nothing coming up")
                }

                LText {
                    role: "bodySmall"
                    color: Theme.subtext
                    text: Agenda.next ? Agenda.next.at.toLocaleDateString(Qt.locale(), "ddd d MMM") + " · " + Agenda.timeText(Agenda.next.item) + " · " + Agenda.untilText(Agenda.next.at) : Tr.t("Reminders you add show up here")
                }

            }

        }

        Button {
            anchors.right: parent.right
            anchors.rightMargin: Theme.dp(12)
            anchors.verticalCenter: parent.verticalCenter
            variant: "tonal"
            icon: "add"
            text: Tr.t("Reminder")
            onClicked: page.addRequested()
        }

    }

}
