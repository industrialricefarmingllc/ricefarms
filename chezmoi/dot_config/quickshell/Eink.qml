import QtQuick
import Quickshell
import Quickshell.Io
pragma Singleton

// The system-wide e-ink / Reading Mode shader toggle.
//
// shader.lua owns the actual screen_shader switch (SUPER+K). This singleton
// only exposes its state to the control centre and asks the same Lua function
// to toggle it, so the tile and the keyboard shortcut can never disagree.
Singleton {
    id: root

    readonly property string statePath: Quickshell.env("HOME") + "/.cache/quickshell/reading_mode"
    readonly property string helper: Quickshell.shellPath("scripts/lucid-eink-toggle")

    property bool active: false
    property bool busy: false
    property string error: ""

    function refresh() {
        stateFile.reload();
    }

    function toggle() {
        if (root.busy)
            return ;

        root.busy = true;
        root.error = "";
        // Answer the click immediately; the FileView below is the source of
        // truth and corrects us if Hyprland refused the shader.
        root.active = !root.active;
        toggleProc.running = false;
        toggleProc.running = true;
    }

    FileView {
        id: stateFile

        path: root.statePath
        watchChanges: true
        onFileChanged: reload()
        onLoaded: root.active = text().trim() === "on"
        onLoadFailed: root.active = false
    }

    Process {
        id: toggleProc

        command: [root.helper]

        stderr: SplitParser {
            onRead: (line) => {
                const s = String(line).trim();
                if (s !== "")
                    root.error = s;
            }
        }

        onExited: (code) => {
            root.busy = false;
            if (code !== 0) {
                root.error = root.error || "Reading Mode did not switch";
                root.refresh();
            } else {
                // shader.lua writes the file; reload in case the watcher is
                // coalescing a write that landed in the same millisecond.
                root.refresh();
            }
        }
    }

    Component.onCompleted: root.refresh()
}
