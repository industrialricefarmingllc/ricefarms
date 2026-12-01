import QtQuick
import Quickshell
import Quickshell.Io
import qs
import "../lucidui"

// The day's tracked interaction total, shown beside the clock's date/time and
// beside the recording chip.  Same pill language as the recording chip, but
// blue and non-interactive.
Item {
    id: root

    property var snapshot: ({})
    property bool ready: false
    property real nowMs: Date.now()
    readonly property int totalSeconds: Math.max(0, Math.floor(Number(root.snapshot.total_seconds) || 0))
    readonly property bool live: root.snapshot.active === true
    readonly property bool pending: root.snapshot.pending === true
    readonly property bool relevantOpen: root.snapshot.relevant_open === true
    readonly property bool cancelling: root.snapshot.cancel_pending === true
        && Number(root.snapshot.cancel_until_epoch || 0) * 1000 > root.nowMs
    readonly property real updatedMs: {
        const epoch = Number(root.snapshot.updated_epoch || 0);
        if (epoch > 0)
            return epoch * 1000;

        const value = Date.parse(root.snapshot.updated || "");
        return isNaN(value) ? 0 : value;
    }
    // The status file is written every 2s.  While a session is live, carry the
    // elapsed time forward locally so the seconds tick between writes; stop if
    // the file becomes stale (e.g. the daemon died) instead of counting forever.
    readonly property real displaySeconds: {
        if (!root.live || root.cancelling || root.updatedMs <= 0)
            return root.totalSeconds;

        const age = Math.max(0, (root.nowMs - root.updatedMs) / 1000);
        return root.totalSeconds + (age <= 12 ? age : 0);
    }
    readonly property bool statusFresh: root.updatedMs > 0 && (root.nowMs - root.updatedMs) < 15000
    readonly property string label: root.formatTotal(root.displaySeconds)
    // A blue that reads on both Lucid palettes; fixed blue rather than the
    // accent so it stays recognisably "tracked time" on a warm theme.
    readonly property bool green: root.live || root.pending
    readonly property color ink: root.cancelling ? (Theme.isLight ? "#7a4f00" : "#ffd66b") : (root.green ? (Theme.isLight ? "#2e7d32" : "#a7f3a0") : (Theme.isLight ? "#0b57d0" : "#a8c7ff"))
    readonly property color fill: root.cancelling ? (Theme.isLight ? "#ffefc2" : Theme.alpha("#f6c445", 0.24)) : (root.green ? (Theme.isLight ? "#dcfce7" : Theme.alpha("#4ade80", 0.24)) : (Theme.isLight ? "#dbeafe" : Theme.alpha("#4f8cff", 0.22)))

    visible: root.ready && root.relevantOpen && root.statusFresh
    implicitWidth: root.visible ? chip.width : 0
    implicitHeight: root.visible ? chip.height : 0
    width: implicitWidth
    height: implicitHeight

    function formatTotal(seconds) {
        const total = Math.max(0, Math.floor(Number(seconds) || 0));
        const hours = Math.floor(total / 3600);
        const minutes = Math.floor((total % 3600) / 60);
        const secs = Math.floor(total % 60);
        return hours + ":" + String(minutes).padStart(2, "0") + ":" + String(secs).padStart(2, "0");
    }

    Rectangle {
        id: chip

        anchors.centerIn: parent
        width: chipRow.implicitWidth + Theme.dp(16)
        height: Theme.dp(24)
        radius: Theme.dp(12)
        color: root.fill

        Behavior on color {
            ColorAnimation {
                duration: 200
            }
        }

        Row {
            id: chipRow

            anchors.centerIn: parent
            spacing: Theme.dp(5)

            Icon {
                anchors.verticalCenter: parent.verticalCenter
                name: "schedule"
                size: Theme.dp(14)
                color: root.ink

                Behavior on color {
                    ColorAnimation {
                        duration: 200
                    }
                }
            }

            LText {
                anchors.verticalCenter: parent.verticalCenter
                role: "labelLarge"
                weight: 660
                tabular: true
                color: root.ink
                text: root.label

                Behavior on color {
                    ColorAnimation {
                        duration: 200
                    }
                }
            }

        }

    }

    FileView {
        id: statusFile

        path: Quickshell.env("HOME") + "/.local/share/tsm-time/status.json"
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                root.snapshot = JSON.parse(statusFile.text() || "{}");
                root.ready = true;
            } catch (e) {
            }
        }
    }

    // Ticks the local elapsed-second display between status writes.
    Timer {
        interval: 1000
        repeat: true
        running: true
        onTriggered: root.nowMs = Date.now()
    }

    // The shell runs with QS_DISABLE_FILE_WATCHER=1, so the watch cannot be
    // relied on.  The status file is tiny; polling it keeps the counter within
    // a few seconds of the daemon without any IPC plumbing.
    Timer {
        interval: 1000
        repeat: true
        running: true
        onTriggered: statusFile.reload()
    }

}
