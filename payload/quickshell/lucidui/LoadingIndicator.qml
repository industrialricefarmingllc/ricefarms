import QtQuick
import QtQuick.Shapes
import qs
import "Shapes.js" as Shapes

// m3 expressive loading indicator: one shape morphing through the sequence
// while it turns. `contained` sets it on a primary-container disc
Item {
    id: li

    property bool running: visible
    property bool contained: false
    // 0 keeps the expressive sequence; 1 is a plain circle. Use it to hand the
    // shape over to a geometric iris without changing shape families abruptly.
    property real circleMorph: 0
    property color color: li.contained ? Theme.fgPrimaryContainer : Theme.primary
    readonly property var sequence: ["softBurst", "cookie9", "pentagon", "pill", "sunny", "cookie4", "oval"]
    // fraction of each shape's radial deviation from a circle that is kept.
    // 0.34 = 66% less amplitude than the authored shapes.
    property real amplitude: 0.34
    // Geometry budget. The busiest authored shape is a 9-lobe cookie (40°
    // period), so 72 samples keep 8 samples per lobe — the smallest count that
    // does not alias the sequence. The path is built at a fixed design size
    // and scaled by the item transform, so growing the halo (the iris) never
    // rebuilds the geometry.
    property int samples: 72
    readonly property int baseSize: 100
    // The morph is slow (650 ms per shape); 30 Hz is imperceptibly different
    // from the old display-rate clock. The spin below stays at the compositor
    // rate because it is a transform, not geometry.
    property int morphHz: 30
    // circleMorph is driven by the reveal progress every frame; quantising it
    // keeps the iris from rebuilding the path at the full refresh rate too.
    property int morphSteps: 20
    readonly property real morph: {
        var m = Math.max(0, Math.min(1, li.circleMorph));
        if (li.morphSteps <= 0)
            return m;
        return Math.round(m * li.morphSteps) / li.morphSteps;
    }
    // Reduced tables, built once per (sequence, samples) pair.
    readonly property var shapes: {
        var out = {};
        var n = Math.max(12, Math.min(144, li.samples));
        for (var i = 0; i < li.sequence.length; i++) {
            var name = li.sequence[i];
            if (out[name])
                continue;
            var full = Shapes.radii(name);
            var rr = [];
            for (var j = 0; j < n; j++)
                rr.push(full[Math.round(j * full.length / n) % full.length]);
            out[name] = rr;
        }
        return out;
    }
    // one scale for every shape, so none leaves the box while it turns
    readonly property real fit: {
        var max = 0;
        for (var i = 0; i < li.sequence.length; i++) {
            var r = li.shapes[li.sequence[i]];
            var top = 0;
            for (var j = 0; j < r.length; j++) top = Math.max(top, r[j]);
            max = Math.max(max, 1 + (top - 1) * li.amplitude);
        }
        return 1 / Math.max(0.0001, max);
    }
    property real t: 0
    // continuous spin, independent of the geometry clock
    property real spin: 0
    // the spring-ish settle rotation follows the continuous spin, not the
    // 30 Hz geometry clock, so the outline may step at 30 Hz but the rotation
    // never does
    readonly property real spinPhase: (li.spin / 140) % li.sequence.length
    readonly property real spinE: 1 - Math.pow(1 - Math.min(1, (li.spinPhase - Math.floor(li.spinPhase)) * 1.6), 3)

    implicitWidth: Theme.dp(44)
    implicitHeight: Theme.dp(44)

    NumberAnimation on spin {
        running: li.running && li.visible
        from: 0
        to: li.sequence.length * 140
        duration: li.sequence.length * 650
        loops: Animation.Infinite
    }

    // display-rate morph for callers that opt out of the timer
    NumberAnimation on t {
        running: li.running && li.visible && li.morphHz <= 0
        from: 0
        to: li.sequence.length
        duration: li.sequence.length * 650
        loops: Animation.Infinite
    }

    Timer {
        interval: li.morphHz > 0 ? Math.max(8, Math.round(1000 / li.morphHz)) : 1000000
        repeat: true
        running: li.running && li.visible && li.morphHz > 0
        // a stopped timer keeps t where it was; every fresh showing starts the
        // sequence from its first shape, like the display-rate animation did
        onRunningChanged: if (running) li.t = 0
        onTriggered: li.t = (li.t + interval / 650) % li.sequence.length
    }

    Rectangle {
        visible: li.contained
        anchors.fill: parent
        radius: width / 2
        color: Theme.primaryContainer
    }

    Shape {
        id: s

        readonly property int step: Math.floor(li.t) % li.sequence.length
        readonly property real f: li.t - Math.floor(li.t)
        // a spring-ish settle into each shape
        readonly property real e: 1 - Math.pow(1 - Math.min(1, s.f * 1.6), 3)
        readonly property real sz: li.width * (li.contained ? 0.62 : 0.84) * li.fit
        readonly property var radii: {
            var a = li.shapes[li.sequence[s.step]];
            var b = li.shapes[li.sequence[(s.step + 1) % li.sequence.length]];
            var amp = li.amplitude * (1 - li.morph);
            var out = [];
            for (var i = 0; i < a.length; i++)
                out.push(1 + ((a[i] + (b[i] - a[i]) * s.e) - 1) * amp);
            return out;
        }

        width: li.baseSize
        height: li.baseSize
        scale: s.sz / li.baseSize
        anchors.centerIn: parent
        rotation: li.spin + li.spinE * 50
        preferredRendererType: Shape.CurveRenderer

        ShapePath {
            fillColor: li.color
            strokeColor: "transparent"
            strokeWidth: 0

            PathSvg {
                path: Shapes.svg(s.radii, li.baseSize, 0)
            }

        }

    }

}
