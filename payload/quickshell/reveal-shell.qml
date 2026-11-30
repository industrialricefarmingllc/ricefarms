import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs

// Standalone drawing-reveal process.
//
// The main shell no longer owns the reveal surfaces. This Quickshell instance
// has its own GUI/render thread and event loop, so palette writes, Dock/widget
// rebuilds and theme fanout in the main shell cannot stall the drawing.
//
// It is kept alive by lucid-reveal.service. set-wallpaper.sh talks to the
// "lucid-reveal" IPC target; the ready/covered markers it writes are the same
// files the apply script already waits for.
ShellRoot {
    Variants {
        id: revealPanels

        model: Quickshell.screens

        WallpaperReveal {
        }
    }

    IpcHandler {
        target: "lucid-reveal"

        function reveal(id: string, path: string, mode: string, zoom: string): void {
            for (let i = 0; i < revealPanels.instances.length; i++)
                revealPanels.instances[i].beginReveal(id, path, mode, zoom);
        }

        function conceal(id: string): void {
            for (let i = 0; i < revealPanels.instances.length; i++)
                revealPanels.instances[i].endReveal(id);
        }
    }
}
