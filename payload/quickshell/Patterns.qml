import QtQuick
import Quickshell
import Quickshell.Io
pragma Singleton

// Pattern library state for the Surface pattern widget.
//
// - the library index is read once from ~/.local/share/lucid/patterns/library
// - wallpapers.json maps a wallpaper key to the pattern chosen for it
// - pattern.json is the latest global choice, used when a wallpaper has no entry
//
// Selecting writes through pattern-set.py, which updates both files and runs
// pattern-refresh.sh; the refresh script also consults the map on wallpaper
// changes, so the texture returns when the wallpaper comes back.
Singleton {
    id: root

    readonly property string home: Quickshell.env("HOME")
    readonly property string lib: home + "/.local/share/lucid/patterns/library"
    readonly property string indexFile: lib + "/index.json"
    readonly property string mapFile: home + "/.config/lucid/patterns/wallpapers.json"
    readonly property string configFile: home + "/.config/lucid/pattern.json"
    readonly property string lastApplied: home + "/.cache/skwd-wall-v2/last-applied.json"

    property var library: []
    property var wallpapers: ({})
    property string wallpaperKey: ""
    property string configId: ""
    property bool ready: false

    readonly property string currentId: root.currentFor(root.wallpaperKey)
    readonly property bool hasWallpaper: root.wallpaperKey !== ""

    function currentFor(key) {
        const entry = root.wallpapers[key];
        if (entry && entry.id)
            return String(entry.id);
        return root.configId;
    }

    function thumb(id) {
        return "file://" + root.lib + "/" + id + "/thumb.png";
    }

    function selectFor(key, id, defer) {
        if (!key || !id)
            return ;
        const args = ["/usr/bin/python3", root.home + "/.config/lucid/pattern-set.py",
            "--wallpaper-key", String(key), "--pattern", String(id)];
        if (defer)
            args.push("--defer");
        Quickshell.execDetached(args);
    }

    function autoFor(key, defer) {
        if (!key)
            return ;
        const args = ["/usr/bin/python3", root.home + "/.config/lucid/pattern-set.py",
            "--wallpaper-key", String(key), "--auto"];
        if (defer)
            args.push("--defer");
        Quickshell.execDetached(args);
    }

    function select(id) {
        root.selectFor(root.wallpaperKey, id, false);
    }

    function auto() {
        root.autoFor(root.wallpaperKey, false);
    }

    function readKey(text) {
        try {
            const doc = JSON.parse(text);
            const any = doc.any || doc.landscape || doc.portrait;
            if (!any)
                return "";
            if (String(any.type || "") === "we" && String(any.we_id || "") !== "")
                return "we:" + String(any.we_id);
            if (String(any.path || "") !== "")
                return "file:" + String(any.path);
        } catch (e) {
        }
        return "";
    }

    FileView {
        id: indexView

        path: root.indexFile
        blockLoading: true
        onLoaded: {
            try {
                const doc = JSON.parse(text());
                root.library = doc.patterns || [];
            } catch (e) {
                root.library = [];
            }
            root.ready = true;
        }
        onFileChanged: reload()
    }

    FileView {
        id: mapView

        path: root.mapFile
        watchChanges: true
        blockLoading: true
        onLoaded: {
            try {
                root.wallpapers = JSON.parse(text()) || ({});
            } catch (e) {
                root.wallpapers = ({});
            }
        }
        onFileChanged: reload()
    }

    FileView {
        id: configView

        path: root.configFile
        watchChanges: true
        blockLoading: true
        onLoaded: {
            try {
                const doc = JSON.parse(text());
                root.configId = String(doc.patternId || "");
            } catch (e) {
                root.configId = "";
            }
        }
        onFileChanged: reload()
    }

    FileView {
        id: lastView

        path: root.lastApplied
        watchChanges: true
        blockLoading: true
        onLoaded: {
            root.wallpaperKey = root.readKey(text());
        }
        onFileChanged: reload()
    }
}
