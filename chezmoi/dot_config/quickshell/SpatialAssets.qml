import QtQuick
import Quickshell
pragma Singleton

// The depth helper is the expensive part of a spatial face. The companion,
// profile, feed and full-view all ask for the same person, so keep the helper's
// result here: the first face runs the depth engine and every other face opens
// with the same image/depth/matte files instead of starting the process again.
Singleton {
    id: root

    property var entries: ({})

    function key(url, size, model): string {
        return String(url || "") + "|" + String(size || 0) + "|" + String(model || "");
    }

    function get(url, size, model): var {
        return root.entries[root.key(url, size, model)] || null;
    }

    function put(url, size, model, value): void {
        if (!value)
            return ;
        var next = Object.assign({}, root.entries);
        next[root.key(url, size, model)] = value;
        var keys = Object.keys(next);
        // A person list can be long; the oldest entries are cheap to recreate.
        if (keys.length > 64)
            delete next[keys[0]];
        root.entries = next;
    }
}
