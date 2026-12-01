import QtQuick
import Quickshell
import Quickshell.Io
pragma Singleton

// The shell's baked, blurred wallpaper (wallpaper-softlight.py). PatternOverlay
// samples it at the surface's screen position so the rim reflects the real
// ambient colour instead of a flat white or a palette guess.
Singleton {
    id: root

    readonly property string pathFile: Quickshell.env("HOME") + "/.cache/quickshell/wallpaper-softlight.path"
    property string imagePath: ""
    readonly property bool ready: imagePath !== ""

    FileView {
        path: root.pathFile
        watchChanges: true

        onLoaded: root.imagePath = text().trim()
        onFileChanged: reload()
    }
}
