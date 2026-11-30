// Game-mode shell: the Lucid application launcher only.
//
// The full shell (bar, dock, widgets, wallpaper, gate, notifications...) is
// stopped while a game runs. This config loads only the Dock's launcher models
// and the LucidLauncher surface, plus the launcher's global shortcuts.
//
// Run with: quickshell -p ~/.config/quickshell/launcher-only.qml
import QtQuick
import Quickshell
import Quickshell.Hyprland
import qs
import qs.luciddocks

ShellRoot {
    Dock {
        id: dock
        // Keep the dock surface out of the game's way and out of the focus
        // race with LucidLauncher; it is here for its models and app list.
        launcherOnly: true
    }

    LucidLauncher {
        dock: dock
        toast: null
    }

    // Keep the lucid-launch helper working from Hyprland binds/scripts while
    // the full shell is parked.
    GlobalShortcut {
        name: "launch"
        description: "Lucid: launch an application with a placeholder"
        onPressed: Launch.pollRequests()
    }
}
