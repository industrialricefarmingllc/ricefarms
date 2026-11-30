import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.UPower
import Quickshell.Wayland
import qs
pragma Singleton

// Warm one pattern motif in the background under the same policy as
// SpatialWarm: AC power, two minutes of idle input, no fullscreen game/film,
// and never while a real wallpaper apply is running.  The Python runner gets a
// VRAM fraction cap and a cancel marker, because `nice` cannot throttle GPU
// compute.
Singleton {
    id: root

    readonly property string home: Quickshell.env("HOME")
    readonly property string script: home + "/.config/lucid/krea/warm.sh"
    readonly property string cancelFile: home + "/.cache/lucid/krea/cancel"
    readonly property bool idle: idleMonitor.isIdle
    readonly property bool fullscreen: {
        const info = Hyprland.activeToplevel ? Hyprland.activeToplevel.lastIpcObject : null;
        return !!(info && info.fullscreen);
    }
    readonly property bool enabled: Theme.patternOn && Theme.patternProvider === "krea"
    readonly property bool busy: Theme.revealActive || SpatialWall.status !== "" || warm.running
    readonly property bool allowed: root.enabled && !UPower.onBattery
        && root.idle && !root.fullscreen && !root.busy
    property string lastLine: ""

    function restart() {
        if (!root.allowed) {
            Quickshell.execDetached(["touch", root.cancelFile]);
            warm.running = false;
            return ;
        }
        Quickshell.execDetached(["rm", "-f", root.cancelFile]);
        if (warm.running)
            return ;
        warm.running = true;
    }

    onAllowedChanged: root.restart()
    onEnabledChanged: root.restart()
    Component.onCompleted: root.restart()

    IdleMonitor {
        id: idleMonitor

        enabled: true
        timeout: 120
        respectInhibitors: true
    }

    // Re-check 30 minutes after a result; warm.sh itself exits immediately when
    // the motif already exists.
    Timer {
        interval: 30 * 60 * 1000
        repeat: true
        running: root.allowed
        onTriggered: root.restart()
    }

    Process {
        id: warm

        running: false
        command: ["/usr/bin/ionice", "-c", "3", "/usr/bin/nice", "-n", "19", root.script]
        environment: ({
            "LUCID_KREA_CANCEL": root.cancelFile
        })
        stdout: SplitParser {
            onRead: (line) => {
                root.lastLine = line;
            }
        }
        onExited: (code) => {
            if (root.allowed)
                Quickshell.execDetached(["rm", "-f", root.cancelFile]);
        }
    }
}
