import QtQuick
import QtQuick.Effects
import QtQuick.Shapes
import Quickshell
import Quickshell.Io
import qs
import qs.lucidui
import "../squircle"
import "social"

// One person from the Social feed, with presence and unread posts.
//
// Each card keeps its own selected person in its own options, so two copies of
// the companion can follow different people. The SocialCompanion singleton
// only carries the shared seen timestamps, the live people/sources and the
// picker/profile routing.
WidgetBody {
    id: w

    defaultTone: "surface"

    readonly property bool previewPerson: w.preview
    readonly property var samplePerson: ({
        "key": "twitter:preview",
        "source": "twitter",
        "id": "preview",
        "handle": "ada",
        "display_name": "Ada Lovelace",
        "avatar_url": "",
        "profile_url": "",
        "latest_at": ""
    })
    readonly property var localPerson: {
        var stored = w.opt("socialPerson");
        return SocialCompanion.cleanPerson(stored);
    }
    readonly property var person: w.previewPerson ? w.samplePerson : w.localPerson
    readonly property string personKey: w.previewPerson
        ? "twitter:preview" : SocialCompanion.keyOf(w.localPerson)
    readonly property var liveStatus: w.previewPerson ? null : SocialCompanion.personByKey(w.personKey)
    readonly property var source: {
        if (w.previewPerson)
            return {"id": "twitter", "title": "X", "glyph": "public", "color": "#1d9bf0"};
        if (w.person)
            return SocialCompanion.sourceInfo(w.person.source);
        return null;
    }
    readonly property bool online: w.previewPerson ? true
        : (w.liveStatus !== null && w.liveStatus.online === true)
    readonly property int unread: w.previewPerson ? 3
        : (w.liveStatus !== null ? Number(w.liveStatus.unread || 0) : 0)
    readonly property string screenName: w.host && w.host.board ? String(w.host.board.screenName || "") : ""
    readonly property string ipcTarget: w.screenName !== ""
        ? "socialuser-" + w.screenName.toLowerCase() + "-" + w.uid : "socialuser"
    // 68 × 68: four of these plus the standard 16 px snap gap fill a 320 px
    // card, and a 2 × 2 grid fills a 152 px quarter card. The face is about a
    // quarter smaller than the card's inner square, leaving room for the ring.
    readonly property real avatarSize: Math.max(Theme.dp(33),
        Math.round((Math.min(w.width, w.height) - Theme.dp(18)) * 0.77) + Theme.dp(5))
    readonly property real avatarCircleRadius: w.avatarSize / 2
    readonly property real avatarSquircleRadius: Theme.rad(w.avatarSize * 0.32)
    property real avatarRadius: w.avatarCircleRadius
    readonly property real avatarSmoothing: 0.5
    readonly property real badgeSize: Theme.dp(14)
    readonly property string personName: w.person
        ? String(w.person.display_name || w.person.handle || w.person.id || "")
        : ""
    // The unselected face is the same "sources" glyph the main Social card
    // uses for its source button, so the two cards read as one system.
    readonly property string sourceGlyph: "hub"
    readonly property color sourceColor: w.inkDim

    Behavior on avatarRadius {
        NumberAnimation {
            duration: Theme.durFastSpatial + 150
            easing.type: Easing.Bezier
            easing.bezierCurve: Theme.curveFastSpatial
        }
    }

    onAvatarPressedChanged: {
        w.avatarRadius = w.avatarPressed ? w.avatarSquircleRadius : w.avatarCircleRadius;
    }

    property string hint: ""
    property bool avatarHovered: false
    property bool avatarPressed: false
    // ------------------------------------------------------------ spatial avatar
    // A tiny version of the wallpaper camera: local pointer inside the card
    // plus the same slow idle orbit. The shader gets a synthetic radial depth
    // map, so the face stays steadier than the edges without a depth model.
    property real pointerTargetX: 0
    property real pointerTargetY: 0
    property real pointerSmoothX: 0
    property real pointerSmoothY: 0
    property real idlePhase: 0
    property real idleX: 0
    property real idleY: 0
    property real spatialFade: 0
    // The 2D parallax shader is deliberately subtle on the wallpaper; the
    // avatar amplifies it and adds a visible tilt so the depth reads at this
    // size.
    readonly property real spatialGain: 2.6
    readonly property bool spatialOn: Prefs.spatialWallpapers && Prefs.motionScale > 0
        && (w.live || w.preview) && Widgets.dragUid === ""
    readonly property bool localIdle: w.spatialOn && !SpatialShake.running
    readonly property real lookX: {
        if (!w.spatialOn)
            return 0;
        var idle = SpatialShake.running ? SpatialShake.lookX : w.idleX;
        return Math.max(-1, Math.min(1, w.pointerSmoothX * 0.33 + idle));
    }
    readonly property real lookY: {
        if (!w.spatialOn)
            return 0;
        var idle = SpatialShake.running ? SpatialShake.lookY : w.idleY;
        return Math.max(-1, Math.min(1, w.pointerSmoothY * 0.33 + idle));
    }

    Behavior on pointerSmoothX {
        NumberAnimation { duration: 150; easing.type: Easing.OutCubic }
    }

    Behavior on pointerSmoothY {
        NumberAnimation { duration: 150; easing.type: Easing.OutCubic }
    }

    Behavior on spatialFade {
        NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
    }

    function stepIdle() {
        w.idlePhase += 1 / 15;
        var p = w.idlePhase;
        var ramp = Math.min(1, p / 20);
        var ease = ramp * ramp * (3 - 2 * ramp);
        var sweep = Math.sin(2 * Math.PI * (p % 20) / 20);
        var angle = (Math.PI / 2) * sweep;
        w.idleX = 0.2125 * ease * Math.cos(angle);
        w.idleY = 0.2125 * ease * Math.sin(angle);
    }

    onPointerTargetXChanged: w.pointerSmoothX = w.pointerTargetX
    onPointerTargetYChanged: w.pointerSmoothY = w.pointerTargetY

    onSpatialOnChanged: {
        if (!w.spatialOn) {
            w.pointerTargetX = 0;
            w.pointerTargetY = 0;
            w.pointerSmoothX = 0;
            w.pointerSmoothY = 0;
            w.idlePhase = 0;
            w.idleX = 0;
            w.idleY = 0;
        }
        w.spatialFade = w.spatialOn ? 1 : 0;
    }

    Timer {
        interval: 66
        repeat: true
        running: w.localIdle
        onTriggered: w.stepIdle()
    }

    function colorForSource(id) {
        switch (String(id || "")) {
        case "twitter": return "#1d9bf0";
        case "bluesky": return "#1185fe";
        case "hackernews": return "#ff6600";
        case "youtube": return "#ff0033";
        case "discord": return "#5865f2";
        case "nexusmods": return "#da8e35";
        }
        return Theme.primary;
    }

    function showHint(text) {
        w.hint = text;
        hintTimer.restart();
    }

    function openPicker() {
        if (w.preview || !w.live)
            return ;
        SocialCompanion.requestPicker(w.screenName, w.uid, w.personKey);
        if (SocialCompanion.pickerUnavailable)
            w.showHint(Tr.t("Add a Social card to choose people"));
    }

    function avatarRect() {
        if (!w.host || !w.host.board)
            return null;
        var zoom = w.host.zoom > 0 ? w.host.zoom : 1;
        return {
            "x": w.host.x + avatarWrap.x * zoom,
            "y": w.host.y + avatarWrap.y * zoom,
            "width": w.avatarSize * zoom,
            "height": w.avatarSize * zoom
        };
    }

    function openProfile() {
        if (w.preview || !w.live || !w.person)
            return ;
        SocialCompanion.requestProfile(w.person, w.screenName, w.avatarRect());
        if (SocialCompanion.profileUnavailable)
            w.showHint(Tr.t("Open the Social card to view this profile"));
    }

    onLiveChanged: {
        SocialCompanion.registerCompanion(w.uid, w.screenName, w.live);
    }

    onScreenNameChanged: {
        SocialCompanion.registerCompanion(w.uid, w.screenName, w.live);
    }

    Component.onCompleted: {
        SocialCompanion.registerCompanion(w.uid, w.screenName, w.live);
        // Seed an older card from the global selection that preceded
        // per-card choices. New cards start on the hub icon.
        if (w.opt("socialPerson") === undefined && SocialCompanion.legacySelected !== null)
            w.setOpt("socialPerson", SocialCompanion.slimPerson(SocialCompanion.legacySelected));
    }

    Component.onDestruction: SocialCompanion.registerCompanion(w.uid, w.screenName, false)

    Connections {
        target: SocialCompanion

        function onPersonPicked(requesterUid, person) {
            if (requesterUid !== w.uid)
                return ;
            w.setOpt("socialPerson", person);
            SocialCompanion.requestProfile(person, w.screenName, w.avatarRect());
        }
    }

    Timer {
        interval: 60000
        repeat: true
        running: w.live
        onTriggered: SocialCompanion.registerCompanion(w.uid, w.screenName, true)
    }

    Item {
        anchors.fill: parent

        HoverHandler {
            id: cardPointer

            onPointChanged: {
                if (!cardPointer.hovered)
                    return ;
                var p = cardPointer.point.position;
                w.pointerTargetX = Math.max(-1, Math.min(1, (p.x / Math.max(1, w.width)) * 2 - 1));
                w.pointerTargetY = Math.max(-1, Math.min(1, (p.y / Math.max(1, w.height)) * 2 - 1));
            }

            onHoveredChanged: {
                if (!cardPointer.hovered) {
                    w.pointerTargetX = 0;
                    w.pointerTargetY = 0;
                }
            }
        }

        // ------------------------------------------------------- interactions
        // The background is the "change person" surface. It sits under the
        // avatar and badge so their own targets win.
        StateLayer {
            anchors.fill: parent
            radius: Theme.rad(12)
            tint: w.ink
            disabled: w.preview
            onClicked: w.openPicker()
        }

        // ------------------------------------------------------- source state
        // Same circular source button as the main Social card's header, down
        // to the IconButton's hover, ripple, jelly and press radius.
        Rectangle {
            anchors.centerIn: parent
            width: Theme.dp(36)
            height: width
            radius: width / 2
            color: Theme.surfaceHigh
            visible: w.person === null
            opacity: w.person === null ? 1 : 0

            Behavior on opacity {
                NumberAnimation {
                    duration: Theme.durDefaultSpatial
                    easing.type: Easing.Bezier
                    easing.bezierCurve: Theme.curveDefaultSpatial
                }
            }

            IconButton {
                anchors.centerIn: parent
                icon: "hub"
                size: "xs"
                tintOverride: w.inkDim
                onClicked: w.openPicker()
            }
        }

        // ---------------------------------------------------------- the avatar
        Item {
            id: avatarWrap

            anchors.centerIn: parent
            width: w.avatarSize
            height: w.avatarSize
            visible: w.person !== null
            scale: w.online ? 1.025 : 1.0
            opacity: w.person !== null ? 1 : 0
            transform: Jelly {
                id: avatarSquish

                target: w
                frequency: 6.5
            }

            Behavior on scale {
                SpringAnimation {
                    spring: 2.0
                    damping: 0.24
                    epsilon: 0.01
                }
            }

            Behavior on opacity {
                NumberAnimation {
                    duration: Theme.durDefaultSpatial
                    easing.type: Easing.Bezier
                    easing.bezierCurve: Theme.curveDefaultSpatial
                }
            }

            Item {
                id: avatarLayer

                anchors.fill: parent
                visible: w.person !== null
                    && (w.avatarPressed || avatarFace.reveal < 0.999)
                opacity: 1 - avatarFace.reveal

                SquircleClip {
                    anchors.fill: parent
                    radius: w.avatarRadius
                    smoothing: w.avatarSmoothing
                    color: Theme.surfaceHighest

                    LText {
                        anchors.centerIn: parent
                        visible: !avatarImage.visible
                        role: "titleSmall"
                        text: w.person
                            ? String(w.person.display_name || w.person.handle || "?").slice(0, 1).toUpperCase()
                            : "?"
                        color: Theme.subtext
                    }

                    Image {
                        id: avatarImage

                        anchors.fill: parent
                        source: w.person ? String(w.person.avatar_url || "") : ""
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: false
                        cache: true
                        smooth: true
                        sourceSize.width: Math.max(1, Math.round(w.avatarSize * 6))
                        sourceSize.height: Math.max(1, Math.round(w.avatarSize * 6))
                        visible: source !== "" && status === Image.Ready
                        // Only the picture moves with the camera; the fixed
                        // clip, outline and badge stay put.
                        rotation: w.spatialOn && !w.avatarPressed ? w.lookX * 10 : 0
                        scale: (w.spatialOn ? 1.04 + w.lookY * 0.03 : 1.0)
                            * (w.avatarPressed ? 0.92 : 1.0)
                        transform: Rotation {
                            origin.x: w.avatarSize / 2
                            origin.y: w.avatarSize / 2
                            axis { x: 0; y: 1; z: 0 }
                            angle: w.spatialOn && !w.avatarPressed ? w.lookY * 14 : 0
                        }
                        layer.enabled: visible
                        layer.effect: MultiEffect {
                            saturation: (w.online
                                || (w.person && w.person.server === true)) ? 0 : -0.5
                            Behavior on saturation {
                                NumberAnimation {
                                    duration: Theme.durDefaultSpatial
                                    easing.type: Easing.Bezier
                                    easing.bezierCurve: Theme.curveDefaultSpatial
                                }
                            }
                        }
                    }
                }
            }

            // The real depth-engine/mesh avatar. The flat face underneath
            // stays visible until the mesh is ready, and the mesh steps aside
            // while pressed so the circle→squircle morph can play.
            SpatialFace {
                id: avatarFace

                anchors.fill: parent
                source: w.person ? String(w.person.avatar_url || "") : ""
                author: w.person || ({})
                sourceId: w.person ? String(w.person.source || "") : ""
                size: w.avatarSize
                radius: w.avatarRadius
                smoothing: w.avatarSmoothing
                active: w.spatialOn && !w.avatarPressed
                cameraGain: 3
                cameraTilt: 1
                z: 2
            }

            // The wallpaper's parallax shader, with a synthetic radial depth
            // map: the centre of the face stays steadier, the edges move.
            ShaderEffectSource {
                id: avatarTexture

                sourceItem: avatarLayer
                hideSource: w.spatialFade > 0.99
                live: w.spatialFade > 0.01
                recursive: true
                visible: false
            }

            Shape {
                id: depthShape

                width: 128
                height: 128
                visible: true
                z: -10

                ShapePath {
                    fillGradient: RadialGradient {
                        centerX: 64
                        centerY: 64
                        centerRadius: 64
                        focalX: 64
                        focalY: 64
                        focalRadius: 0

                        GradientStop { position: 0.0; color: "#ffffff" }
                        GradientStop { position: 0.58; color: "#a0a0a0" }
                        GradientStop { position: 1.0; color: "#000000" }
                    }

                    startX: 0
                    startY: 0

                    PathLine { x: 128; y: 0 }
                    PathLine { x: 128; y: 128 }
                    PathLine { x: 0; y: 128 }
                    PathLine { x: 0; y: 0 }
                }
            }

            ShaderEffectSource {
                id: depthTexture

                sourceItem: depthShape
                hideSource: true
                live: w.spatialFade > 0.01
                width: 128
                height: 128
                visible: false
            }

            // The depth engine's real map, once the avatar helper has produced
            // it. Until then the synthetic radial map above keeps the card
            // moving.
            Image {
                id: realDepth

                source: avatarFace.depthUrl
                visible: false
                asynchronous: true
                cache: true
                fillMode: Image.PreserveAspectCrop
            }

            SquircleClip {
                anchors.fill: parent
                radius: w.avatarRadius
                smoothing: w.avatarSmoothing
                visible: w.spatialFade > 0.01
                opacity: w.spatialFade

                ShaderEffect {
                    anchors.fill: parent
                    property variant source: avatarTexture
                    property variant depthMap: realDepth.status === Image.Ready
                        ? realDepth : depthTexture
                    property vector2d pointer: Qt.vector2d(
                        w.lookX * w.spatialGain, w.lookY * w.spatialGain)
                    property vector2d cropScale: Qt.vector2d(1, 1)
                    property real fade: 1
                    fragmentShader: Qt.resolvedUrl("../luciddocks/shaders/spatial_parallax.frag.qsb")
                }
            }

            SquircleRect {
                anchors.centerIn: parent
                width: w.avatarSize + 4
                height: width
                radius: w.avatarRadius + 2
                fillColor: "transparent"
                borderWidth: 2
                borderColor: w.online ? Theme.success : Qt.darker(Theme.primary, 1.35)
                smoothing: w.avatarSmoothing
                opacity: 1
                z: 3

                Behavior on borderColor {
                    ColorAnimation {
                        duration: Theme.durDefaultSpatial
                        easing.type: Easing.Bezier
                        easing.bezierCurve: Theme.curveDefaultSpatial
                    }
                }
            }

            // The avatar's button layer. It lives inside avatarWrap so the
            // hover/press spring carries the hit area and the ripple with it.
            SquircleClip {
                anchors.fill: parent
                radius: w.avatarRadius
                smoothing: w.avatarSmoothing
                visible: w.person !== null
                z: 4

                StateLayer {
                    id: avatarArea

                    anchors.fill: parent
                    radius: 0
                    tint: w.ink
                    disabled: w.preview || w.person === null
                    onContainsMouseChanged: w.avatarHovered = containsMouse
                    onPositionChanged: (mouse) => {
                        if (!containsMouse)
                            return ;
                        avatarFace.pointerX = Math.max(-1, Math.min(1,
                            (mouse.x / Math.max(1, width)) * 2 - 1));
                        avatarFace.pointerY = Math.max(-1, Math.min(1,
                            (mouse.y / Math.max(1, height)) * 2 - 1));
                    }
                    onExited: {
                        avatarFace.pointerX = 0;
                        avatarFace.pointerY = 0;
                    }
                    onPressedChanged: {
                        w.avatarPressed = pressed;
                        avatarSquish.kick(pressed ? -0.12 : 0.09);
                    }
                    onClicked: w.openProfile()
                }
            }
        }

        // ------------------------------------------------------------- badge
        Rectangle {
            id: unreadBadge

            anchors.top: parent.top
            anchors.right: parent.right
            anchors.margins: Theme.dp(2)
            width: w.badgeSize
            height: width
            radius: width / 2
            color: Theme.primary
            border.width: 1
            border.color: w.fill
            z: 2
            visible: w.person !== null && w.unread > 0

            LText {
                anchors.centerIn: parent
                role: "labelSmall"
                tabular: true
                text: w.unread > 99 ? "99+" : String(w.unread)
                color: Theme.fgPrimary
                onTextChanged: badgePop.restart()
            }

            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: w.openProfile()
            }

            SequentialAnimation {
                id: badgePop

                NumberAnimation {
                    target: unreadBadge
                    property: "scale"
                    to: 1.22
                    duration: Theme.durFastSpatial
                    easing.type: Easing.Bezier
                    easing.bezierCurve: Theme.curveFastSpatial
                }

                NumberAnimation {
                    target: unreadBadge
                    property: "scale"
                    to: 1.0
                    duration: Theme.durDefaultEffects
                    easing.type: Easing.Bezier
                    easing.bezierCurve: Theme.curveDefaultSpatial
                }
            }
        }

        // ------------------------------------------------------- interactions
        // (the avatar's own button layer lives inside avatarWrap, so it scales
        // with the hover/press spring)

        // The hint text stays in the diagnostics even at this size; the card
        // itself is too small for a readable label.
        Timer {
            id: hintTimer

            interval: 2400
            onTriggered: w.hint = ""
        }

    }

    // Live diagnostics for the companion. `qs ipc call -- socialuser-<screen>
    // state` is how the selection, presence, unread count and spatial camera
    // are checked against the running shell.
    Loader {
        active: w.live && !w.preview
        sourceComponent: Component {
            IpcHandler {
                target: w.ipcTarget

                function state(): string {
                    return JSON.stringify({
                        "uid": w.uid,
                        "screen": w.screenName,
                        "w": Math.round(w.width),
                        "h": Math.round(w.height),
                        "frameX": w.host ? Math.round(w.host.x) : -1,
                        "frameY": w.host ? Math.round(w.host.y) : -1,
                        "boardW": w.host && w.host.board ? Math.round(w.host.board.width) : -1,
                        "boardH": w.host && w.host.board ? Math.round(w.host.board.height) : -1,
                        "avatarX": w.avatarRect() ? Math.round(w.avatarRect().x) : -1,
                        "avatarY": w.avatarRect() ? Math.round(w.avatarRect().y) : -1,
                        "bw": w.host ? Math.round(w.host.bw) : 0,
                        "bh": w.host ? Math.round(w.host.bh) : 0,
                        "zoom": w.host ? w.host.zoom : 0,
                        "uiScale": Theme.uiScale,
                        "selected": w.personKey,
                        "person": w.personName,
                        "online": w.online,
                        "unread": w.unread,
                        "seen": String((SocialCompanion.seen || ({}))[w.personKey] || ""),
                        "host": w.person ? String(w.person.hostUid || "") : "",
                        "people": SocialCompanion.people.length,
                        "sources": SocialCompanion.sources.length,
                        "picker": w.companionPickerHost,
                        "spatial": w.spatialOn,
                        "meshReady": avatarFace.ready,
                        "meshPainted": avatarFace.meshReady,
                        "meshError": avatarFace.error,
                        "lookX": Math.round(w.lookX * 1000) / 1000,
                        "lookY": Math.round(w.lookY * 1000) / 1000,
                        "faceLookX": Math.round(avatarFace.lookX * 1000) / 1000,
                        "faceLookY": Math.round(avatarFace.lookY * 1000) / 1000,
                        "faceIdleX": Math.round(avatarFace.idleX * 1000) / 1000,
                        "faceIdleY": Math.round(avatarFace.idleY * 1000) / 1000,
                        "hint": w.hint
                    });
                }

                function mesh(enable: bool): bool {
                    avatarFace.meshEnabled = enable;
                    return avatarFace.meshEnabled;
                }

                function people(): string {                    var out = [];
                    for (var i = 0; i < SocialCompanion.people.length; i++) {
                        var person = SocialCompanion.people[i];
                        out.push(String(person.key || "") + "|" + String(person.display_name || "")
                            + "|" + (person.online === true ? "online" : "offline")
                            + "|" + String(person.unread || 0));
                    }
                    return out.join("\n");
                }

                function pick(key: string): string {
                    for (var i = 0; i < SocialCompanion.people.length; i++) {
                        if (String(SocialCompanion.people[i].key || "") === key) {
                            w.setOpt("socialPerson", SocialCompanion.slimPerson(SocialCompanion.people[i]));
                            SocialCompanion.markSeenAt(SocialCompanion.people[i],
                                String(SocialCompanion.people[i].latest_at || ""));
                            return w.personKey;
                        }
                    }
                    return "";
                }

                function picker(): string {
                    SocialCompanion.requestPicker(w.screenName, w.uid, w.personKey);
                    return JSON.stringify({
                        "open": SocialCompanion.pickerOpen,
                        "host": SocialCompanion.pickerHostUid,
                        "unavailable": SocialCompanion.pickerUnavailable
                    });
                }

                function profile(): string {
                    if (!w.person)
                        return "";
                    SocialCompanion.requestProfile(w.person, w.screenName);
                    return JSON.stringify({
                        "host": SocialCompanion.profileHostUid,
                        "unavailable": SocialCompanion.profileUnavailable
                    });
                }

                function flyProfile(): string {
                    if (!w.person)
                        return "";
                    w.openProfile();
                    return JSON.stringify({
                        "host": SocialCompanion.profileHostUid,
                        "from": w.avatarRect()
                    });
                }

                function markOld(): string {
                    if (w.personKey === "")
                        return "";
                    SocialCompanion.seen[w.personKey] = "1970-01-01T00:00:00Z";
                    SocialCompanion.save();
                    SocialCompanion.seenUpdated();
                    return w.personKey;
                }
            }
        }
    }
}
