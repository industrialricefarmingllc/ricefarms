import QtQuick

// Samples a small, hidden copy of a cover image and reports its mean luma.
// Used to choose light or dark text over a full-card background image. A
// service-provided value is preferred when it exists; this is the fallback for
// every other source and for remote images.
Item {
    id: root

    property string source: ""
    property real luminance: -1
    readonly property bool measured: root.luminance >= 0

    // Kept in the scene graph (and nearly transparent) so Canvas actually
    // paints and the 8x8 readback runs.
    width: 16
    height: 16

    onSourceChanged: root.reload()

    function reload() {
        root.luminance = -1;
        if (root.source === "")
            return ;
        if (canvas.isImageLoaded(root.source))
            canvas.requestPaint();
        else
            canvas.loadImage(root.source);
    }

    Component.onCompleted: root.reload()

    Canvas {
        id: canvas

        anchors.fill: parent

        onImageLoaded: {
            if (canvas.isImageLoaded(root.source))
                canvas.requestPaint();
        }
        onPaint: {
            var ctx = canvas.getContext("2d");
            ctx.clearRect(0, 0, canvas.width, canvas.height);
            if (!canvas.isImageLoaded(root.source))
                return ;
            ctx.drawImage(root.source, 0, 0, canvas.width, canvas.height);
            var data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
            var total = 0;
            var count = 0;
            for (var i = 0; i < data.length; i += 4) {
                if (data[i + 3] < 8)
                    continue;
                total += (0.2126 * data[i] + 0.7152 * data[i + 1] + 0.0722 * data[i + 2]) / 255;
                count++;
            }
            if (count > 0)
                root.luminance = total / count;
        }
    }
}
