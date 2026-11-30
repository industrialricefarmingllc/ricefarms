import QtQuick
import Quickshell
import Quickshell.Io
pragma Singleton

Singleton {
    id: root

    readonly property string home: Quickshell.env("HOME")
    property bool loaded: false
    // set when the file on disk predates the board covering the whole output
    property bool needsLift: false
    property int nextId: 1
    property int topZ: 1
    // the primary layer reports its size here so spawn() can place a card sensibly
    property real canvasW: 1920
    property real canvasH: 1080
    readonly property int count: instances.count
    // one mask slot per widget on each layer, so the desktop holds this many
    readonly property int capacity: 20
    readonly property bool full: instances.count >= root.capacity
    readonly property alias model: instances
    // uid of the widget currently taking keystrokes, if any
    property string editUid: ""
    // uid of the card currently held by the pointer, and of the one showing its menu
    property string dragUid: ""
    property string menuUid: ""
    // the card under a drag or a resize and where it is this moment, before the
    // store hears of it: the desktop icons step out of its way as it goes
    property string liveUid: ""
    property rect liveRect: Qt.rect(0, 0, 0, 0)
    // uid -> {x, y, w, h} in the global layout for every card the pointer is
    // carrying. the layer on each output draws the part that overlaps it, so a
    // card can cross a seam while it is in hand
    property var dragRects: ({})
    // the desktop's selection box while it is out, {screen, x, y, w, h} in board coords
    property var marquee: null
    // uid -> true for every card the box caught; they drag as one
    property var selection: ({})
    // the preset on the desktop right now, "" once the arrangement is your own
    property string presetId: ""
    // presets saved from your own desktop, in the same shape as the built-in ones
    property var userPresets: []
    // the unsaved arrangement a preset last replaced, so it is one click away
    property var lastLayout: []
    // the interface size the stored positions were laid out at; see fitToScale
    property real laidScale: 1
    // cards a preset took off while they still held something you wrote
    property var stash: []
    // every wallpaper keeps its own board: what is used and where it sits
    property var boards: ({})
    // the wallpaper whose board `instances` holds right now
    property string boardKey: ""
    // cards asked to sit on every wallpaper. each board still keeps its own copy,
    // so moving one only moves it on that wallpaper; this holds the latest copy,
    // whose position is where a wallpaper without one opens it first
    property var everywhereCards: []
    // what set-wallpaper.sh last wrote: the picture awww shows, and the video if
    // one is playing. the video is the wallpaper; its frame is only the still
    property string wallpaperPicture: ""
    property string wallpaperVideo: ""
    property bool wallpaperPictureRead: false
    property bool wallpaperVideoRead: false
    readonly property bool wallpaperLoaded: root.wallpaperPictureRead && root.wallpaperVideoRead
    // the primary screen's cards as plain entries, for drawing it small
    property var desktopLayout: []
    // the screen the widget panel is open on, "" while it is shut
    property string panelScreen: ""
    // a card lifted out of the gallery is in hand, even though no desktop card is
    property bool panelDragging: false
    readonly property bool panelOpen: root.panelScreen !== ""
    // a card the panel is pointing at, outlined on the desktop
    property string spotUid: ""
    // the card a drop from the panel made, so it settles in place instead of popping up
    property string landingUid: ""
    // the last layout only has somewhere to go back to while something else is showing
    readonly property bool canRestore: root.lastLayout.length > 0 && (root.presetId !== "" || instances.count === 0)

    signal spawned(string uid)

    // the layer covers the whole output, so a card can be dragged under the bar or
    // the dock on purpose. a freshly spawned one should still land clear of them:
    // these mirror the two windows' own exclusive zones
    readonly property real spawnTop: Prefs.barEnabled ? Prefs.effectiveBarTopMargin + Theme.dp(Prefs.barHeight) + Prefs.shellGap : 0
    // a dynamic dock has no zone but is up whenever the desktop is
    readonly property real spawnBottom: (Prefs.dockEnabled && (!Prefs.dockAutoHide || Prefs.dockDynamicHide)) ? Theme.dp(Prefs.dockIconSize + 20) + Prefs.effectiveDockBottomMargin + Prefs.shellGap : 0

    // Cards share one width grid. With the 20px inner margin either side folded
    // in, every card is a whole number of 120px columns wide:
    //   1 column  =  80  (the vertical media capsule)
    //   2 columns = 200  (square faces and the small indicator styles)
    //   3 columns = 320  (every ordinary card — the common width)
    //   4–6       = 440 / 560 / 680  (the wide strips: search, glance, games,
    //                                  visualiser)
    // Width plus its inner margin is therefore always a multiple of the base
    // column, and only a genuinely smaller face is allowed to break the common
    // width. The catalogue's w/h are authored at interface scale 1.
    readonly property real widthColumn: 120
    readonly property real cardInset: 20
    readonly property real cardWidth: 3 * widthColumn - cardInset * 2
    readonly property real smallWidth: 2 * widthColumn - cardInset * 2

    // one entry per category; a variant is another face on the same data, not another widget
    readonly property var catalogue: [{
        "id": "clock",
        "name": "Clock",
        "blurb": "The time, in as much or as little detail as you want it.",
        "variants": [{
            "id": "digital",
            "name": "Digital",
            "blurb": "Time over the date, weighted like a headline.",
            "w": 320,
            "h": 148
        }, {
            "id": "stack",
            "name": "Stacked",
            "blurb": "Hour above minute, the way the bar draws it.",
            "w": 320,
            "h": 236
        }, {
            "id": "analog",
            "name": "Analog",
            "blurb": "Hands and ticks. Turn on seconds for a sweep.",
            "w": 200,
            "h": 200
        }, {
            "id": "shape",
            "name": "Shape",
            "blurb": "The time set inside one big expressive shape.",
            "w": 200,
            "h": 200
        }, {
            "id": "minimal",
            "name": "Minimal",
            "blurb": "One line of time, no container behind it.",
            "w": 320,
            "h": 96
        }, {
            "id": "world",
            "name": "World",
            "blurb": "Three cities at once, with their offsets.",
            "w": 320,
            "h": 200
        }, {
            "id": "oval",
            "name": "Oval",
            "blurb": "The time on a band across a round face, the day over it.",
            "w": 200,
            "h": 200
        }, {
            "id": "dial",
            "name": "Dial",
            "blurb": "Bold hands on a scalloped face, the seconds as a dot.",
            "w": 200,
            "h": 200
        }],
        "options": [{
            "key": "hourMode",
            "label": "Hours",
            "type": "choice",
            "def": "auto",
            "choices": [{
                "key": "auto",
                "label": "Shell"
            }, {
                "key": "12",
                "label": "12"
            }, {
                "key": "24",
                "label": "24"
            }]
        }, {
            "key": "seconds",
            "label": "Show seconds",
            "type": "bool",
            "def": false,
            "variants": ["digital", "stack", "analog", "shape", "minimal", "world", "oval"]
        }, {
            "key": "dot",
            "label": "Seconds dot",
            "type": "bool",
            "def": true,
            "variants": ["dial"]
        }, {
            "key": "showDate",
            "label": "Show the date",
            "type": "bool",
            "def": true
        }, {
            "key": "shape",
            "label": "Shape",
            "type": "choice",
            "def": "cookie9",
            "variants": ["shape"],
            "choices": [{
                "key": "cookie9",
                "label": "Cookie"
            }, {
                "key": "sunny",
                "label": "Sunny"
            }, {
                "key": "clover8",
                "label": "Clover"
            }, {
                "key": "pentagon",
                "label": "Pentagon"
            }, {
                "key": "flower",
                "label": "Flower"
            }]
        }, {
            "key": "zones",
            "label": "Cities",
            "type": "choice",
            "def": "eu",
            "variants": ["world"],
            "choices": [{
                "key": "eu",
                "label": "Europe"
            }, {
                "key": "us",
                "label": "Americas"
            }, {
                "key": "asia",
                "label": "Asia"
            }, {
                "key": "mine",
                "label": "Yours"
            }]
        }]
    }, {
        "id": "calendar",
        "name": "Calendar",
        "blurb": "Where you are in the month, at a glance.",
        "variants": [{
            "id": "month",
            "name": "Month",
            "blurb": "The full grid, today marked.",
            "w": 320,
            "h": 306
        }, {
            "id": "week",
            "name": "Week",
            "blurb": "Seven days on a strip.",
            "w": 320,
            "h": 132
        }, {
            "id": "today",
            "name": "Today",
            "blurb": "One enormous date and its weekday.",
            "w": 200,
            "h": 200
        }, {
            "id": "agenda",
            "name": "Agenda",
            "blurb": "Today's date beside your next reminders.",
            "w": 320,
            "h": 200
        }],
        "options": [{
            "key": "showMonthName",
            "label": "Show the month",
            "type": "bool",
            "def": true
        }]
    }, {
        "id": "progress",
        "name": "Progress",
        "blurb": "How much of the day, the week, the month and the year has gone.",
        "variants": [{
            "id": "ring",
            "name": "Ring",
            "blurb": "One wavy ring for the stretch you pick.",
            "w": 200,
            "h": 200
        }, {
            "id": "bars",
            "name": "Bars",
            "blurb": "Day, week, month and year, a bar each.",
            "w": 320,
            "h": 204
        }, {
            "id": "dots",
            "name": "Year",
            "blurb": "Every day of the year as a dot, the ones gone filled in.",
            "w": 320,
            "h": 212
        }],
        "options": [{
            "key": "span",
            "label": "Counts",
            "type": "choice",
            "def": "day",
            "variants": ["ring"],
            "choices": [{
                "key": "day",
                "label": "Day"
            }, {
                "key": "week",
                "label": "Week"
            }, {
                "key": "month",
                "label": "Month"
            }, {
                "key": "year",
                "label": "Year"
            }]
        }]
    }, {
        "id": "system",
        "name": "System",
        "blurb": "Processor, memory and disk while you work.",
        "variants": [{
            "id": "rings",
            "name": "Rings",
            "blurb": "A thick ring per reading, its icon inside.",
            "w": 320,
            "h": 150
        }, {
            "id": "bars",
            "name": "Meters",
            "blurb": "Labelled bars stacked in a column.",
            "w": 320,
            "h": 170
        }, {
            "id": "graph",
            "name": "Graph",
            "blurb": "Two minutes of the processor, drawn.",
            "w": 320,
            "h": 200
        }, {
            "id": "tiles",
            "name": "Tiles",
            "blurb": "Each reading in its own tile, filling as it climbs.",
            "w": 320,
            "h": 220
        }, {
            "id": "network",
            "name": "Network",
            "blurb": "What is coming in and going out, live.",
            "w": 320,
            "h": 170
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "Just the numbers, in a row.",
            "w": 200,
            "h": 80
        }],
        "options": [{
            "key": "showCpu",
            "label": "Processor",
            "type": "bool",
            "def": true,
            "variants": ["rings", "bars", "graph", "tiles", "compact"]
        }, {
            "key": "showRam",
            "label": "Memory",
            "type": "bool",
            "def": true,
            "variants": ["rings", "bars", "graph", "tiles", "compact"]
        }, {
            "key": "showDisk",
            "label": "Disk",
            "type": "bool",
            "def": true,
            "variants": ["rings", "bars", "graph", "tiles", "compact"]
        }, {
            "key": "showTemp",
            "label": "Temperature",
            "type": "bool",
            "def": false,
            "variants": ["rings", "bars", "graph", "tiles", "compact"]
        }, {
            "key": "showGpu",
            "label": "Graphics, where the card reports it",
            "type": "bool",
            "def": false,
            "variants": ["rings", "bars", "graph", "tiles", "compact"]
        }, {
            "key": "interval",
            "label": "Refresh",
            "type": "choice",
            "def": "2",
            "choices": [{
                "key": "1",
                "label": "1s"
            }, {
                "key": "2",
                "label": "2s"
            }, {
                "key": "5",
                "label": "5s"
            }]
        }]
    }, {
        "id": "thermal",
        "name": "Thermals",
        "blurb": "The graphics card, the fans, and how hot it is all running.",
        "variants": [{
            "id": "detail",
            "name": "Detail",
            "blurb": "The graphics card in full, each fan, and the power profile.",
            "w": 320,
            "h": 236
        }, {
            "id": "rings",
            "name": "Rings",
            "blurb": "GPU heat and load, CPU heat and the fans as arc gauges.",
            "w": 320,
            "h": 158
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "Two temperatures and a fan speed, in a row.",
            "w": 200,
            "h": 90
        }],
        "options": [{
            "key": "showFans",
            "label": "Fans",
            "type": "bool",
            "def": true
        }, {
            "key": "showControls",
            "label": "Power profile and game mode",
            "type": "bool",
            "def": true,
            "variants": ["detail"]
        }, {
            "key": "interval",
            "label": "Refresh",
            "type": "choice",
            "def": "2",
            "choices": [{
                "key": "2",
                "label": "2s"
            }, {
                "key": "5",
                "label": "5s"
            }, {
                "key": "10",
                "label": "10s"
            }]
        }]
    }, {
        "id": "network",
        "name": "Network",
        "blurb": "Which connection you are on, and what is moving over it.",
        "variants": [{
            "id": "graph",
            "name": "Graph",
            "blurb": "A minute of download and upload, drawn.",
            "w": 320,
            "h": 186
        }, {
            "id": "detail",
            "name": "Detail",
            "blurb": "Address, signal, VPN and whether the internet answers.",
            "w": 320,
            "h": 204
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "Down and up, as two numbers.",
            "w": 200,
            "h": 90
        }],
        "options": [{
            "key": "units",
            "label": "Units",
            "type": "choice",
            "def": "bytes",
            "choices": [{
                "key": "bytes",
                "label": "MB/s"
            }, {
                "key": "bits",
                "label": "Mbit/s"
            }]
        }, {
            "key": "showAddress",
            "label": "Show addresses",
            "type": "bool",
            "def": true,
            "variants": ["detail"]
        }, {
            "key": "interval",
            "label": "Refresh",
            "type": "choice",
            "def": "1",
            "choices": [{
                "key": "1",
                "label": "1s"
            }, {
                "key": "2",
                "label": "2s"
            }, {
                "key": "5",
                "label": "5s"
            }]
        }]
    }, {
        "id": "battery",
        "name": "Battery",
        "blurb": "Charge, and how long it has left.",
        "variants": [{
            "id": "ring",
            "name": "Ring",
            "blurb": "A thick ring, turning a shape while it charges.",
            "w": 200,
            "h": 200
        }, {
            "id": "bar",
            "name": "Bar",
            "blurb": "The cell itself, filling side on.",
            "w": 320,
            "h": 112
        }, {
            "id": "detail",
            "name": "Detail",
            "blurb": "Charge, state, time left and draw.",
            "w": 320,
            "h": 170
        }, {
            "id": "devices",
            "name": "Devices",
            "blurb": "This computer and every wireless battery beside it.",
            "w": 320,
            "h": 176
        }],
        "options": [{
            "key": "showTime",
            "label": "Time remaining",
            "type": "bool",
            "def": true
        }, {
            "key": "warnLow",
            "label": "Turn red under 20%",
            "type": "bool",
            "def": true
        }]
    }, {
        "id": "toggles",
        "name": "Quick toggles",
        "blurb": "Wi-Fi, Bluetooth, Do not disturb and more, a tap away on the desktop.",
        "variants": [{
            "id": "shapes",
            "name": "Shapes",
            "blurb": "Round switches that turn into shapes as they come on.",
            "w": 200,
            "h": 200
        }, {
            "id": "row",
            "name": "Row",
            "blurb": "A pill of buttons that square up when on.",
            "w": 320,
            "h": 88
        }, {
            "id": "tiles",
            "name": "Tiles",
            "blurb": "Quick Settings tiles, with each one's state spelled out.",
            "w": 320,
            "h": 168
        }],
        "options": [{
            "key": "set",
            "label": "Toggles",
            "type": "choice",
            "def": "connect",
            "choices": [{
                "key": "connect",
                "label": "Radios"
            }, {
                "key": "evening",
                "label": "Evening"
            }, {
                "key": "sound",
                "label": "Sound"
            }]
        }]
    }, {
        "id": "media",
        "name": "Media",
        "blurb": "Whatever is playing, with its artwork.",
        "variants": [{
            "id": "card",
            "name": "Card",
            "blurb": "Artwork above the title and controls.",
            "w": 320,
            "h": 435
        }, {
            "id": "row",
            "name": "Row",
            "blurb": "Artwork beside the title and controls.",
            "w": 320,
            "h": 118
        }, {
            "id": "art",
            "name": "Artwork",
            "blurb": "The cover edge to edge, the track over it.",
            "w": 200,
            "h": 200
        }, {
            "id": "disc",
            "name": "Disc",
            "blurb": "The cover as a record that turns while it plays.",
            "w": 200,
            "h": 200
        }, {
            "id": "pill",
            "name": "Pill",
            "blurb": "A capsule, the cover round at one end with the track's progress circling it.",
            "w": 320,
            "h": 92
        }, {
            "id": "orbit",
            "name": "Orbit",
            "blurb": "A round face: the cover at its heart, a wavy ring of progress, the controls along its foot.",
            "w": 200,
            "h": 200
        }, {
            "id": "shape",
            "name": "Shape",
            "blurb": "The cover cut to a shape of its own, a new one easing in with every track.",
            "w": 200,
            "h": 300
        }, {
            "id": "capsule",
            "name": "Capsule",
            "blurb": "A tall pill: the cover on top, the track turned on its side.",
            "w": 80,
            "h": 380
        }],
        "options": [{
            "key": "artTint",
            "label": "Colours from the artwork",
            "type": "bool",
            "def": true
        }, {
            "key": "showProgress",
            "label": "Progress bar",
            "type": "bool",
            "def": true
        }, {
            "key": "scroll",
            "label": "Scroll long titles",
            "type": "bool",
            "def": true,
            "variants": ["card", "row", "pill", "capsule"]
        }]
    }, {
        "id": "visualiser",
        "name": "Visualiser",
        "blurb": "Whatever is coming out of your speakers, drawn.",
        "variants": [{
            "id": "bars",
            "name": "Bars",
            "blurb": "Columns off the baseline. Stretch it the width of the screen.",
            "w": 680,
            "h": 140,
            "resizable": true,
            "minW": 120,
            "minH": 36,
            "maxW": 5120,
            "maxH": 900
        }, {
            "id": "mirror",
            "name": "Mirror",
            "blurb": "The same bands, opened out from a centre line.",
            "w": 680,
            "h": 160,
            "resizable": true,
            "minW": 120,
            "minH": 40,
            "maxW": 5120,
            "maxH": 900
        }, {
            "id": "wave",
            "name": "Wave",
            "blurb": "One filled curve instead of separate bars.",
            "w": 560,
            "h": 150,
            "resizable": true,
            "minW": 120,
            "minH": 40,
            "maxW": 5120,
            "maxH": 900
        }],
        "options": [{
            "key": "density",
            "label": "Detail",
            "type": "choice",
            "def": "normal",
            "choices": [{
                "key": "wide",
                "label": "Coarse"
            }, {
                "key": "normal",
                "label": "Normal"
            }, {
                "key": "fine",
                "label": "Fine"
            }]
        }, {
            "key": "tint",
            "label": "Bar colour",
            "type": "choice",
            "def": "accent",
            "choices": [{
                "key": "accent",
                "label": "Accent"
            }, {
                "key": "gradient",
                "label": "Gradient"
            }, {
                "key": "mono",
                "label": "White"
            }]
        }, {
            "key": "frost",
            "label": "Frosted bars",
            "type": "bool",
            "def": true
        }, {
            "key": "rounded",
            "label": "Rounded tips",
            "type": "bool",
            "def": true,
            "variants": ["bars", "mirror"]
        }, {
            "key": "flip",
            "label": "Hang from the top",
            "type": "bool",
            "def": false,
            "variants": ["bars", "wave"]
        }, {
            "key": "idleFade",
            "label": "Hide when silent",
            "type": "bool",
            "def": true
        }]
    }, {
        "id": "games",
        "name": "Games",
        "blurb": "Your installed Steam games, one click from playing.",
        "variants": [{
            "id": "shelf",
            "name": "Shelf",
            "blurb": "Covers in a row, last played first. Drag an edge to fit more.",
            "w": 440,
            "h": 236,
            "resizable": true,
            "minW": 160,
            "minH": 190,
            "maxW": 3840,
            "maxH": 560
        }, {
            "id": "hero",
            "name": "Last played",
            "blurb": "The game you played last, over its artwork.",
            "w": 320,
            "h": 172
        }, {
            "id": "list",
            "name": "List",
            "blurb": "One row per game.",
            "w": 320,
            "h": 280
        }],
        "options": [{
            "key": "order",
            "label": "Order",
            "type": "choice",
            "def": "recent",
            "variants": ["shelf", "list"],
            "choices": [{
                "key": "recent",
                "label": "Last played"
            }, {
                "key": "name",
                "label": "A–Z"
            }]
        }, {
            "key": "gameModeOnLaunch",
            "label": "Game mode on launch",
            "type": "bool",
            "def": false
        }]
    }, {
        "id": "shortcuts",
        "name": "Shortcuts",
        "blurb": "Your dock's apps on shapes of their own, one tap from open.",
        "variants": [{
            "id": "shapes",
            "name": "Shapes",
            "blurb": "Four apps on four shapes, straight on the wallpaper.",
            "w": 200,
            "h": 200
        }, {
            "id": "row",
            "name": "Row",
            "blurb": "A pill of apps that bloom under the pointer.",
            "w": 320,
            "h": 88
        }, {
            "id": "folder",
            "name": "Folder",
            "blurb": "Four apps with their names, like a folder on a phone.",
            "w": 200,
            "h": 236
        }],
        "options": [{
            "key": "start",
            "label": "Dock apps",
            "type": "choice",
            "def": "0",
            "choices": [{
                "key": "0",
                "label": "1–4"
            }, {
                "key": "4",
                "label": "5–8"
            }, {
                "key": "8",
                "label": "9–12"
            }]
        }]
    }, {
        "id": "search",
        "name": "Search",
        "blurb": "The launcher's search, kept on the desktop.",
        "variants": [{
            "id": "pill",
            "name": "Pill",
            "blurb": "A search bar like a phone's, emoji and the clipboard at its end.",
            "w": 440,
            "h": 72
        }, {
            "id": "bar",
            "name": "With modes",
            "blurb": "The search bar over the launcher's modes, each on a shape.",
            "w": 440,
            "h": 172
        }],
        "options": []
    }, {
        "id": "github",
        "name": "GitHub",
        "blurb": "Your contributions, the way your profile draws them.",
        "variants": [{
            "id": "year",
            "name": "Year",
            "blurb": "The contribution graph. Drag an edge to fit more weeks.",
            "w": 440,
            "h": 176,
            "resizable": true,
            "minW": 200,
            "minH": 150,
            "maxW": 3840,
            "maxH": 320
        }, {
            "id": "streak",
            "name": "Streak",
            "blurb": "Days in a row, today and the year, over the last few days.",
            "w": 320,
            "h": 168
        }],
        "options": [{
            "key": "months",
            "label": "Month names",
            "type": "bool",
            "def": true,
            "variants": ["year"]
        }, {
            "key": "user",
            "label": "",
            "type": "hidden",
            "def": ""
        }]
    }, {
        "id": "weather",
        "name": "Weather",
        "blurb": "Conditions now and over the next few days.",
        "variants": [{
            "id": "current",
            "name": "Current",
            "blurb": "Temperature, condition and the feel of it.",
            "w": 320,
            "h": 168
        }, {
            "id": "forecast",
            "name": "Forecast",
            "blurb": "Today plus the next three days.",
            "w": 320,
            "h": 232
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "An icon and a number.",
            "w": 200,
            "h": 96
        }, {
            "id": "hourly",
            "name": "Hourly",
            "blurb": "The next twelve hours as a temperature curve.",
            "w": 320,
            "h": 188
        }, {
            "id": "detail",
            "name": "Details",
            "blurb": "Feels like, high and low, rain, humidity and wind beside the reading.",
            "w": 320,
            "h": 204
        }],
        "options": []
    }, {
        "id": "sun",
        "name": "Sun",
        "blurb": "Sunrise, sunset and the daylight left, worked out where you are.",
        "variants": [{
            "id": "arc",
            "name": "Arc",
            "blurb": "The sun on its road across the sky, both ends of the day under it.",
            "w": 320,
            "h": 184
        }, {
            "id": "times",
            "name": "Times",
            "blurb": "Sunrise over sunset, a wave between them.",
            "w": 320,
            "h": 176
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "Whichever comes next, and when.",
            "w": 200,
            "h": 88
        }],
        "options": []
    }, {
        "id": "notes",
        "name": "Notes",
        "blurb": "A scrap of paper that survives a reboot.",
        "variants": [{
            "id": "sticky",
            "name": "Sticky",
            "blurb": "A tinted square in soft, round type.",
            "w": 200,
            "h": 200
        }, {
            "id": "lined",
            "name": "Lined",
            "blurb": "A ruled sheet that counts your words.",
            "w": 320,
            "h": 240
        }, {
            "id": "headline",
            "name": "Headline",
            "blurb": "One line in display type, sized to fill the card.",
            "w": 320,
            "h": 150
        }],
        "options": [{
            "key": "tint",
            "label": "",
            "type": "hidden",
            "def": ""
        }, {
            "key": "edited",
            "label": "",
            "type": "hidden",
            "def": 0
        }, {
            "key": "text",
            "label": "",
            "type": "hidden",
            "def": ""
        }]
    }, {
        "id": "todo",
        "name": "To-do",
        "blurb": "A short list you can tick off.",
        "variants": [{
            "id": "list",
            "name": "List",
            "blurb": "Everything, with a checkbox each.",
            "w": 320,
            "h": 300
        }, {
            "id": "focus",
            "name": "Focus",
            "blurb": "The next thing, big, with done and later.",
            "w": 320,
            "h": 220
        }],
        "options": [{
            "key": "hideDone",
            "label": "Hide finished items",
            "type": "bool",
            "def": false
        }, {
            "key": "items",
            "label": "",
            "type": "hidden",
            "def": "[]"
        }]
    }, {
        "id": "palette",
        "name": "Palette",
        "blurb": "The colours the shell is currently built from.",
        "variants": [{
            "id": "swatches",
            "name": "Roles",
            "blurb": "Six roles, each in its own shape. Click to copy.",
            "w": 320,
            "h": 232
        }, {
            "id": "ramp",
            "name": "Ramp",
            "blurb": "The accent walked down its tonal scale.",
            "w": 320,
            "h": 140
        }, {
            "id": "scheme",
            "name": "Scheme",
            "blurb": "Four key colours, each a column of tones.",
            "w": 320,
            "h": 220
        }],
        "options": [{
            "key": "showHex",
            "label": "Show hex values",
            "type": "bool",
            "def": true
        }]
    }, {
        "id": "pattern",
        "name": "Surface pattern",
        "blurb": "Pick a texture for this wallpaper. The choice is stored with the wallpaper.",
        "variants": [{
            "id": "grid",
            "name": "Grid",
            "blurb": "Search and pick from every pattern in the library.",
            "w": 320,
            "h": 360
        }],
        "options": []
    }, {
        "id": "kdeconnect",
        "name": "Phone",
        "blurb": "Phone status, battery, signal and quick controls via KDE Connect.",
        "variants": [{
            "id": "card",
            "name": "Card",
            "blurb": "Battery, signal and a row of quick actions.",
            "w": 320,
            "h": 150
        }, {
            "id": "compact",
            "name": "Compact",
            "blurb": "One row: the phone, its charge, a ring button.",
            "w": 200,
            "h": 80
        }, {
            "id": "remote",
            "name": "Remote",
            "blurb": "What the phone is playing, and the quick actions.",
            "w": 320,
            "h": 214
        }],
        "options": [{
            "key": "showShare",
            "label": "Send file button",
            "type": "bool",
            "def": true
        }, {
            "key": "showRing",
            "label": "Ring button",
            "type": "bool",
            "def": true
        }, {
            "key": "showClipboard",
            "label": "Clipboard button",
            "type": "bool",
            "def": true
        }, {
            "key": "showBrowse",
            "label": "Browse files button",
            "type": "bool",
            "def": true,
            "variants": ["card", "remote"]
        }, {
            "key": "deviceId",
            "label": "",
            "type": "hidden",
            "def": ""
        }]
    }, {
        "id": "timer",
        "name": "Timer",
        "blurb": "Countdowns, a pomodoro and a stopwatch, shared with the bar's clock.",
        "variants": [{
            "id": "ring",
            "name": "Countdown",
            "blurb": "The nearest timer in a ring, or one-tap lengths to start one.",
            "w": 200,
            "h": 250
        }, {
            "id": "pomodoro",
            "name": "Pomodoro",
            "blurb": "Focus and break phases, a dot for every round.",
            "w": 200,
            "h": 280
        }, {
            "id": "stopwatch",
            "name": "Stopwatch",
            "blurb": "Hundredths in the accent, lap and reset beside it.",
            "w": 320,
            "h": 170
        }],
        "options": [{
            "key": "presets",
            "label": "Quick lengths",
            "type": "choice",
            "def": "1,5,10,25",
            "variants": ["ring"],
            "choices": [{
                "key": "1,5,10,25",
                "label": "Short"
            }, {
                "key": "5,15,30,60",
                "label": "Long"
            }, {
                "key": "3,4,8,12",
                "label": "Kitchen"
            }]
        }]
    }, {
        "id": "glance",
        "name": "At a Glance",
        "blurb": "The date and weather, and the one thing worth knowing now.",
        "variants": [{
            "id": "line",
            "name": "On the wallpaper",
            "blurb": "White type straight on the wallpaper, no card.",
            "w": 440,
            "h": 96
        }, {
            "id": "card",
            "name": "Card",
            "blurb": "The same two lines on a tonal card.",
            "w": 440,
            "h": 110
        }],
        "options": []
    }, {
        "id": "photo",
        "name": "Photo",
        "blurb": "A frame that turns over your pictures on its own.",
        "variants": [{
            "id": "frame",
            "name": "Frame",
            "blurb": "The photo filling the card, its date on a chip.",
            "w": 320,
            "h": 220
        }, {
            "id": "shape",
            "name": "Shape",
            "blurb": "Cut to an expressive shape, straight on the wallpaper.",
            "w": 200,
            "h": 200
        }, {
            "id": "polaroid",
            "name": "Print",
            "blurb": "A print with the day it was taken written under it.",
            "w": 200,
            "h": 270
        }],
        "options": [{
            "key": "source",
            "label": "Pictures from",
            "type": "choice",
            "def": "pictures",
            "choices": [{
                "key": "pictures",
                "label": "Pictures"
            }, {
                "key": "wallpapers",
                "label": "Wallpapers"
            }, {
                "key": "screenshots",
                "label": "Screenshots"
            }]
        }, {
            "key": "every",
            "label": "Change every",
            "type": "choice",
            "def": "15",
            "choices": [{
                "key": "0",
                "label": "Never"
            }, {
                "key": "5",
                "label": "5 min"
            }, {
                "key": "15",
                "label": "15 min"
            }, {
                "key": "60",
                "label": "Hour"
            }]
        }, {
            "key": "shape",
            "label": "Shape",
            "type": "choice",
            "def": "cookie12",
            "variants": ["shape"],
            "choices": [{
                "key": "cookie12",
                "label": "Cookie"
            }, {
                "key": "clover4",
                "label": "Clover"
            }, {
                "key": "arch",
                "label": "Arch"
            }, {
                "key": "circle",
                "label": "Circle"
            }]
        }, {
            "key": "showDate",
            "label": "Show the date",
            "type": "bool",
            "def": true,
            "variants": ["frame"]
        }]
    }, {
        "id": "fetch",
        "name": "Fetch",
        "blurb": "Your machine, the way a fetch script prints it.",
        "variants": [{
            "id": "card",
            "name": "Card",
            "blurb": "The Lucida mark, who you are, and a labelled list.",
            "w": 320,
            "h": 344
        }, {
            "id": "terminal",
            "name": "Terminal",
            "blurb": "A prompt and the fetch printed under it in mono.",
            "w": 320,
            "h": 318
        }],
        "options": []
    }, {
        "id": "mesh",
        "name": "Mesh studio",
        "blurb": "Drop a photo and every object in it is lifted to a 3D mesh.",
        "variants": [{
            "id": "studio",
            "name": "Studio",
            "blurb": "The crop behind, the mesh over it, and a bar for the piece.",
            "w": 320,
            "h": 300
        }],
        "options": [{
            "key": "engine",
            "label": "Engine",
            "type": "choice",
            "def": "local",
            "choices": [{
                "key": "local",
                "label": "This GPU (local)"
            }, {
                "key": "mock",
                "label": "Mock (instant, for UI work)"
            }]
        }, {
            "key": "prompts",
            "label": "",
            "type": "hidden",
            "def": "teddy bear, chair"
        }]
    }, {
        "id": "social",
        "name": "Social",
        "blurb": "Every source you follow, in one tweet-shaped feed.",
        "variants": [{
            "id": "feed",
            "name": "Feed",
            "blurb": "Posts, media, likes and comments from the sources this card chose.",
            "w": 320,
            "h": 320,
            "resizable": true,
            "resizeAxis": "vertical",
            // One quarter ambience widget plus the 16 px snap gap. The base
            // 320 px is exactly two of them (152 + 16 + 152), so each step
            // adds another quarter to the stack instead of landing 8 px short.
            "resizeStep": 168,
            "minH": 240,
            "maxH": 1800
        }],
        "options": [{
            "key": "socialAtEnd",
            "label": "",
            "type": "hidden",
            "def": []
        }, {
            "key": "socialSourcesOff",
            "label": "",
            "type": "hidden",
            "def": []
        }, {
            "key": "socialStreamsOff",
            "label": "",
            "type": "hidden",
            "def": []
        }, {
            "key": "socialStreamsOn",
            "label": "",
            "type": "hidden",
            "def": []
        }, {
            "key": "socialHidden",
            "label": "",
            "type": "hidden",
            "def": []
        }]
    }, {
        "id": "socialuser",
        "name": "Social Person",
        "blurb": "One person from your social feed, with presence and unread posts.",
        "variants": [{
            "id": "face",
            "name": "Person",
            "blurb": "A 68 px avatar with presence, a spatial tilt and an unread badge.",
            "w": 68,
            "h": 68
        }],
        "options": []
    }, {
        "id": "ambience",
        "name": "Ambience",
        "blurb": "A YouTube soundtrack for each wallpaper, looped quietly at half volume.",
        // this one belongs to every wallpaper: the point is that the room changes
        // with the picture, not that you have to place a card again each time
        "everywhere": true,
        "variants": [{
            "id": "disc",
            "name": "Disc",
            "blurb": "A living record, the current track and the three controls.",
            "w": 320,
            "h": 300
        }, {
            "id": "quarter",
            "name": "Quarter",
            "blurb": "A 152 px square with only the record; a tap opens the running order.",
            "w": 152,
            "h": 152
        }, {
            "id": "row",
            "name": "Strip",
            "blurb": "One compact line: cover, title, and the way into the running order.",
            "w": 440,
            "h": 118
        }, {
            "id": "panel",
            "name": "Programme",
            "blurb": "The full running order, with a field for new YouTube links.",
            "w": 440,
            "h": 430,
            "resizable": true,
            "resizeAxis": "vertical",
            "minH": 380,
            "maxH": 900
        }],
        "options": []
    }, {
        "id": "opencode",
        "name": "OpenCode",
        "blurb": "The sessions open in your OpenCode windows, and which are working.",
        "variants": [{
            "id": "list",
            "name": "Sessions",
            "blurb": "Every open session, with its status, name and folder.",
            "w": 320,
            "h": 320,
            "resizable": true,
            "resizeAxis": "vertical",
            "minH": 160,
            "maxH": 900
        }, {
            "id": "grid",
            "name": "Status grid",
            "blurb": "Only each session's loading or done icon, in a small grid.",
            "w": 152,
            "h": 152
        }],
        "options": [{
            "key": "hideIdle",
            "label": "Hide done sessions",
            "type": "bool",
            "def": false
        }, {
            "key": "showPath",
            "label": "Show the folder",
            "type": "bool",
            "def": true,
            "variants": ["list"]
        }]
    }, {
        "id": "gate",
        "name": "Lucid Gate",
        "blurb": "Your compute balance, today's tasks and the next gate.",
        "variants": [{
            "id": "quarter",
            "name": "Quarter",
            "blurb": "A 152 px square with the compute balance and the task strip.",
            "w": 152,
            "h": 152
        }],
        "options": []
    }]

    // the full-width bars every preset stands on. listed first in each, so the cards
    // after them sit on top wherever a peak reaches up behind one
    readonly property var footBars: ({ "type": "visualiser", "variant": "bars", "at": "bl", "x": 0, "y": 940, "w": 1920, "h": 140, "stretch": true, "pinned": true, "opts": { "density": "fine" } })

    // laid out on a 1920x1080 screen. "at" pins a card to an edge, t/m/b then l/c/r,
    // so a cluster holds together at any other size; "stretch" pins both sides.
    // cards stop at y 924, clear of the bars
    readonly property var presets: [{
        "id": "collage",
        "name": "Collage",
        "blurb": "Notes, cover art, the time and your charge, stacked on the right.",
        "cards": [
            root.footBars,
            { "type": "notes", "variant": "sticky", "at": "tr", "x": 1646, "y": 112 },
            { "type": "media", "variant": "art", "at": "tr", "x": 1386, "y": 185 },
            { "type": "battery", "variant": "ring", "at": "tr", "x": 1658, "y": 372, "zoom": 1.25 },
            { "type": "clock", "variant": "stack", "at": "tr", "x": 1410, "y": 445 }
        ]
    }, {
        "id": "bookends",
        "name": "Bookends",
        "blurb": "Date and weather on the left, the time and your music on the right.",
        "cards": [
            root.footBars,
            { "type": "calendar", "variant": "month", "at": "tl", "x": 20, "y": 110 },
            { "type": "weather", "variant": "compact", "at": "tl", "x": 26, "y": 432, "zoom": 1.5 },
            { "type": "clock", "variant": "stack", "at": "tr", "x": 1612, "y": 178, "zoom": 1.25 },
            { "type": "media", "variant": "card", "at": "tr", "x": 1612, "y": 489 }
        ]
    }, {
        "id": "dashboard",
        "name": "Dashboard",
        "blurb": "The day down the left, the machine and your list down the right.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "stack", "at": "tl", "x": 46, "y": 287, "zoom": 1.25 },
            { "type": "media", "variant": "card", "at": "tl", "x": 349, "y": 283 },
            { "type": "calendar", "variant": "month", "at": "tl", "x": 33, "y": 618 },
            { "type": "weather", "variant": "compact", "at": "tl", "x": 349, "y": 734, "zoom": 1.5 },
            { "type": "battery", "variant": "bar", "at": "tr", "x": 1622, "y": 126 },
            { "type": "system", "variant": "rings", "at": "tr", "x": 1578, "y": 260 },
            { "type": "system", "variant": "graph", "at": "tr", "x": 1562, "y": 434 },
            { "type": "todo", "variant": "list", "at": "tr", "x": 1586, "y": 636 }
        ]
    }, {
        "id": "minimal",
        "name": "Minimal",
        "blurb": "Just the time on the wallpaper, and the music along the bottom.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "minimal", "at": "bl", "x": 56, "y": 756, "zoom": 1.75 }
        ]
    }, {
        "id": "focus",
        "name": "Focus",
        "blurb": "The time and what is left to do, front and centre.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "analog", "at": "tc", "x": 652, "y": 120, "zoom": 1.25 },
            { "type": "todo", "variant": "focus", "at": "tc", "x": 933, "y": 120, "zoom": 1.25 }
        ]
    }, {
        "id": "planner",
        "name": "Planner",
        "blurb": "The hour, the month, a list and a notepad, in reading order.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "digital", "at": "tl", "x": 40, "y": 100 },
            { "type": "todo", "variant": "list", "at": "tl", "x": 356, "y": 100 },
            { "type": "calendar", "variant": "month", "at": "tl", "x": 40, "y": 264 },
            { "type": "notes", "variant": "lined", "at": "tl", "x": 356, "y": 404 }
        ]
    }, {
        "id": "studio",
        "name": "Studio",
        "blurb": "Big cover art, and the sound as one flowing wave beside it.",
        "cards": [
            { "type": "visualiser", "variant": "wave", "at": "bl", "x": 422, "y": 930, "w": 1498, "h": 150, "stretch": true, "pinned": true, "opts": { "tint": "gradient" } },
            { "type": "media", "variant": "art", "at": "bl", "x": 40, "y": 674, "zoom": 1.5 }
        ]
    }, {
        "id": "moodboard",
        "name": "Moodboard",
        "blurb": "Your palette beside the cover art, and a note for ideas.",
        "cards": [
            root.footBars,
            { "type": "media", "variant": "art", "at": "tl", "x": 40, "y": 100 },
            { "type": "palette", "variant": "swatches", "at": "tl", "x": 300, "y": 100 },
            { "type": "palette", "variant": "ramp", "at": "tl", "x": 300, "y": 288 },
            { "type": "notes", "variant": "sticky", "at": "tl", "x": 40, "y": 360, "opts": { "tint": "tertiary" } }
        ]
    }, {
        "id": "briefing",
        "name": "Briefing",
        "blurb": "The day across the top, a timer and a photo under it.",
        "cards": [
            root.footBars,
            { "type": "glance", "variant": "line", "at": "tl", "x": 40, "y": 96 },
            { "type": "timer", "variant": "ring", "at": "tl", "x": 40, "y": 214 },
            { "type": "photo", "variant": "shape", "at": "tl", "x": 300, "y": 214 },
            { "type": "calendar", "variant": "agenda", "at": "tr", "x": 1560, "y": 96 },
            { "type": "fetch", "variant": "terminal", "at": "tr", "x": 1510, "y": 320 }
        ]
    }, {
        "id": "traveller",
        "name": "Traveller",
        "blurb": "Three cities, the forecast and the week ahead.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "world", "at": "tr", "x": 964, "y": 100 },
            { "type": "weather", "variant": "forecast", "at": "tr", "x": 1244, "y": 100 },
            { "type": "calendar", "variant": "week", "at": "tr", "x": 1580, "y": 100 }
        ]
    }, {
        "id": "monitor",
        "name": "Monitor",
        "blurb": "Load, memory, disk and charge, tucked into a corner.",
        "cards": [
            root.footBars,
            { "type": "system", "variant": "rings", "at": "br", "x": 1284, "y": 556 },
            { "type": "battery", "variant": "detail", "at": "br", "x": 1632, "y": 558 },
            { "type": "system", "variant": "bars", "at": "br", "x": 1308, "y": 730 },
            { "type": "system", "variant": "graph", "at": "br", "x": 1592, "y": 738 }
        ]
    }, {
        "id": "corners",
        "name": "Corners",
        "blurb": "One card in each corner and nothing in the middle.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "digital", "at": "tl", "x": 40, "y": 100 },
            { "type": "weather", "variant": "current", "at": "tr", "x": 1616, "y": 100 },
            { "type": "media", "variant": "row", "at": "bl", "x": 40, "y": 806 },
            { "type": "battery", "variant": "bar", "at": "br", "x": 1632, "y": 806 }
        ]
       }, {
        "id": "expressive",
        "name": "Expressive",
        "blurb": "Shaped toggles and apps, the sun and the day's progress, in Material You's shapes.",
        "cards": [
            root.footBars,
            { "type": "clock", "variant": "dial", "at": "tl", "x": 40, "y": 96 },
            { "type": "toggles", "variant": "shapes", "at": "tl", "x": 276, "y": 92 },
            { "type": "progress", "variant": "ring", "at": "tl", "x": 48, "y": 336 },
            { "type": "sun", "variant": "times", "at": "tl", "x": 268, "y": 350 },
            { "type": "search", "variant": "pill", "at": "tr", "x": 1440, "y": 96 },
            { "type": "weather", "variant": "detail", "at": "tr", "x": 1540, "y": 186 },
            { "type": "shortcuts", "variant": "shapes", "at": "tr", "x": 1652, "y": 408 }
        ]
    }]

    // every way the store finishes loading, an empty or missing file included
    onLoadedChanged: root.fitToScale()

    function typeAt(typeId) {
        for (var i = 0; i < root.catalogue.length; i++) {
            if (root.catalogue[i].id === typeId)
                return root.catalogue[i];

        }
        return null;
    }

    function variantAt(typeId, variantId) {
        var t = root.typeAt(typeId);
        if (!t)
            return null;

        for (var i = 0; i < t.variants.length; i++) {
            if (t.variants[i].id === variantId)
                return t.variants[i];

        }
        return t.variants[0];
    }

    // a variant that carries its own size instead of taking the catalogue's
    function resizable(typeId, variantId) {
        var v = root.variantAt(typeId, variantId);
        return v !== null && v.resizable === true;
    }

    // what a card's stored size is drawn at: a catalogue size follows the interface
    // size, a card that was dragged to its own size keeps it. `at` defaults to now
    function sizeScale(typeId, variantId, at) {
        if (root.resizable(typeId, variantId))
            return 1;

        return at !== undefined ? at : Prefs.interfaceScale;
    }

    // a new card's stored size: the catalogue's as authored, or for a card that keeps
    // its own size, the catalogue's at the interface size it is born at
    function freshSize(typeId, v) {
        if (v.resizable !== true)
            return ({
                "w": v.w,
                "h": v.h
            });

        var lim = root.sizeLimits(typeId, v.id);
        var k = Prefs.interfaceScale;
        return ({
            "w": Math.round(Math.max(lim.minW, Math.min(lim.maxW, v.w * k))),
            "h": Math.round(Math.max(lim.minH, Math.min(lim.maxH, v.h * k)))
        });
    }

    // Resize snapping for every resizable card. The step is half of the
    // catalogue's shorter side (its 1:1 reference): 160 for the 320 square
    // Social card, 70 for the 140-high visualiser, and so on. The grid is
    // anchored to the catalogue size, not zero, so a new card sits exactly on
    // a step. A variant may override it with `resizeStep`.
    function resizeStep(typeId, variantId) {
        var v = root.variantAt(typeId, variantId);
        if (!v || v.resizable !== true)
            return 0;

        if (v.resizeStep !== undefined)
            return Math.max(0, Number(v.resizeStep) || 0);

        return Math.max(1, Math.round(Math.min(Number(v.w) || 0, Number(v.h) || 0) / 2));
    }

    function sizeLimits(typeId, variantId) {
        var v = root.variantAt(typeId, variantId);
        // A vertical-only card keeps the catalogue width, scaled the same way a
        // fresh resizable card is. Its height is still the user's to drag.
        if (v && v.resizeAxis === "vertical") {
            var fixedW = Math.round((v.w || 320) * Prefs.interfaceScale);
            return ({
                "minW": fixedW,
                "maxW": fixedW,
                "minH": (v.minH) ? v.minH : 60,
                "maxH": (v.maxH) ? v.maxH : 2160
            });
        }
        return ({
            "minW": (v && v.minW) ? v.minW : 120,
            "minH": (v && v.minH) ? v.minH : 60,
            "maxW": (v && v.maxW) ? v.maxW : 5120,
            "maxH": (v && v.maxH) ? v.maxH : 2160
        });
    }

    // Snap a saved/custom size to the variant's explicit resize grid. Used for
    // the Social card so a 480 px height migrates to 488 px (three quarter
    // ambience widgets with the 16 px snap gaps) instead of staying 8 px short.
    function snapResizeSize(typeId, variantId, w, h) {
        var v = root.variantAt(typeId, variantId);
        if (!v || v.resizeStep === undefined)
            return {"w": w, "h": h};
        var step = Number(v.resizeStep) || 0;
        if (step <= 0)
            return {"w": w, "h": h};
        var k = Prefs.interfaceScale;
        var lim = root.sizeLimits(typeId, variantId);
        var nw = Math.max(lim.minW, Math.min(lim.maxW, Number(w) || 0));
        var nh = Math.max(lim.minH, Math.min(lim.maxH, Number(h) || 0));
        var baseW = (Number(v.w) || 0) * k;
        var baseH = (Number(v.h) || 0) * k;
        var unit = step * k;
        if (v.resizeAxis === "vertical") {
            nh = baseH + Math.round((nh - baseH) / unit) * unit;
        } else {
            nw = baseW + Math.round((nw - baseW) / unit) * unit;
            nh = baseH + Math.round((nh - baseH) / unit) * unit;
        }
        nw = Math.max(lim.minW, Math.min(lim.maxW, nw));
        nh = Math.max(lim.minH, Math.min(lim.maxH, nh));
        return {"w": Math.round(nw), "h": Math.round(nh)};
    }

    // every card can sit on any of the m3 containers
    readonly property var toneOption: ({
        "key": "tone",
        "label": "Colour",
        "type": "choice",
        "def": "auto",
        "choices": [{
            "key": "auto",
            "label": "Auto"
        }, {
            "key": "surface",
            "label": "Surface"
        }, {
            "key": "primary",
            "label": "Primary"
        }, {
            "key": "secondary",
            "label": "Secondary"
        }, {
            "key": "tertiary",
            "label": "Tertiary"
        }]
    })

    function allOptions(t) {
        return t.options.concat([root.toneOption]);
    }

    // options the given variant actually honours
    function optionsFor(typeId, variantId) {
        var t = root.typeAt(typeId);
        if (!t)
            return [];

        return root.allOptions(t).filter((o) => {
            return o.type !== "hidden" && (!o.variants || o.variants.indexOf(variantId) >= 0);
        });
    }

    function defaultOptions(typeId) {
        var t = root.typeAt(typeId);
        var out = {};
        if (!t)
            return out;

        var all = root.allOptions(t);
        for (var i = 0; i < all.length; i++) out[all[i].key] = all[i].def
        return out;
    }

    function indexOf(uid) {
        for (var i = 0; i < instances.count; i++) {
            if (instances.get(i).uid === uid)
                return i;

        }
        return -1;
    }

    function countOfType(typeId) {
        var n = 0;
        for (var i = 0; i < instances.count; i++) {
            if (instances.get(i).wtype === typeId)
                n++;

        }
        return n;
    }

    function countOfVariant(typeId, variantId) {
        var n = 0;
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (e.wtype === typeId && e.wvariant === variantId)
                n++;

        }
        return n;
    }

    // walks a coarse grid for the first slot that clears everything already placed.
    // `where` is optional: {screen, w, h, avoid}, for a screen other than the main one
    // and a rect, such as the widget panel, that a fresh card should not land under
    function freeSpot(w, h, where) {
        var o = where || ({});
        var W = o.w || root.canvasW;
        var H = o.h || root.canvasH;
        var pad = 28;
        var step = 24;
        var top = root.spawnTop + pad;
        var maxX = Math.max(pad, W - w - pad);
        var maxY = Math.max(top, H - root.spawnBottom - h - pad);
        var taken = [];
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (!e.closing && (o.screen === undefined || root.isOnScreen(e, o.screen)))
                taken.push({
                "x": e.wx,
                "y": e.wy,
                "w": e.bw * e.zoom * root.sizeScale(e.wtype, e.wvariant),
                "h": e.bh * e.zoom * root.sizeScale(e.wtype, e.wvariant)
            });

        }
        if (o.avoid)
            taken.push(o.avoid);

        // on the icons' screen, twice: clear of the icons too if it can be, then
        // of the other cards alone (icons step aside for a card, never the reverse)
        var iconScreen = DesktopIcons.live && DesktopIcons.screen && (o.screen === undefined || o.screen === DesktopIcons.screen.name);
        for (var pass = iconScreen ? 0 : 1; pass < 2; pass++) {
            for (var y = top; y <= maxY; y += step) {
                for (var x = pad; x <= maxX; x += step) {
                    var clear = pass === 1 || !DesktopIcons.overlapsIcons(x, y, w, h);
                    for (var k = 0; k < taken.length && clear; k++) {
                        var t = taken[k];
                        if (x < t.x + t.w + 18 && x + w + 18 > t.x && y < t.y + t.h + 18 && y + h + 18 > t.y)
                            clear = false;

                    }
                    if (clear)
                        return ({
                            "x": x,
                            "y": y
                        });

                }
            }
        }
        var n = instances.count;
        var left = o.avoid ? Math.min(maxX, o.avoid.x + o.avoid.w + pad) : pad;
        return ({
            "x": Math.min(maxX, left + (n % 8) * 34),
            "y": Math.min(maxY, top + (n % 8) * 34)
        });
    }

    function setLive(uid, x, y, w, h) {
        root.liveRect = Qt.rect(x, y, w, h);
        root.liveUid = uid;
    }

    // a card with no screen of its own follows the main one
    function isOnScreen(e, name) {
        if (e.screenName !== "")
            return e.screenName === name;

        var scr = root.primaryScreen();
        return scr !== null && scr.name === name;
    }

    // the output a point in the global layout lands on. points in the gap
    // between two outputs fall back to the nearest one, so a drop always has
    // somewhere to go
    function screenAt(x, y) {
        var list = Quickshell.screens;
        for (var i = 0; i < list.length; i++) {
            var s = list[i];
            // the live-capture outputs are not places a card can live
            if (String(s.name || "").indexOf("HEADLESS") === 0)
                continue;

            var sx = (s.x !== undefined) ? Number(s.x) : 0;
            var sy = (s.y !== undefined) ? Number(s.y) : 0;
            if (x >= sx && x < sx + s.width && y >= sy && y < sy + s.height)
                return s;

        }
        var best = null;
        var bestD = Infinity;
        for (var j = 0; j < list.length; j++) {
            var t = list[j];
            if (String(t.name || "").indexOf("HEADLESS") === 0)
                continue;

            var tx = (t.x !== undefined) ? Number(t.x) : 0;
            var ty = (t.y !== undefined) ? Number(t.y) : 0;
            var dx = x - (tx + t.width / 2);
            var dy = y - (ty + t.height / 2);
            var d = dx * dx + dy * dy;
            if (d < bestD) {
                bestD = d;
                best = t;
            }
        }
        return best;
    }

    // Flat [value, guide, value, guide, ...] scratch lists. A snap runs at
    // pointer rate; building a fresh object per candidate showed up as GC work.
    property var snapXsBuffer: []
    property var snapYsBuffer: []
    property var snapResult: ({ "x": 0, "y": 0, "gx": -1, "gy": -1 })

    // where a card dragged to nx, ny settles: the screen's edges and centre lines and
    // the other cards' edges, centres and a gap beside them. `others` are items with
    // x, y, width, height. gx/gy are the guide lines to draw, -1 for none
    function snapBox(W, H, w, h, nx, ny, others) {
        var pad = 20;
        var gap = 16;
        var xs = root.snapXsBuffer;
        var ys = root.snapYsBuffer;
        xs.length = 0;
        ys.length = 0;
        xs.push(pad, pad, W - pad - w, W - pad, (W - w) / 2, W / 2);
        ys.push(pad, pad, H - pad - h, H - pad, (H - h) / 2, H / 2);
        for (var i = 0; i < others.length; i++) {
            var f = others[i];
            xs.push(f.x, f.x, f.x + f.width - w, f.x + f.width,
                f.x + (f.width - w) / 2, f.x + f.width / 2,
                f.x + f.width + gap, -1, f.x - gap - w, -1);
            ys.push(f.y, f.y, f.y + f.height - h, f.y + f.height,
                f.y + (f.height - h) / 2, f.y + f.height / 2,
                f.y + f.height + gap, -1, f.y - gap - h, -1);
        }
        var ix = root.nearestSnapIndex(nx, xs);
        var iy = root.nearestSnapIndex(ny, ys);
        var out = root.snapResult;
        out.x = ix >= 0 ? xs[ix] : nx;
        out.y = iy >= 0 ? ys[iy] : ny;
        out.gx = ix >= 0 ? xs[ix + 1] : -1;
        out.gy = iy >= 0 ? ys[iy + 1] : -1;
        return out;
    }

    function nearestSnapIndex(pos, cands) {
        var best = -1;
        var bd = 9;
        for (var i = 0; i < cands.length; i += 2) {
            var d = Math.abs(pos - cands[i]);
            if (d < bd) {
                bd = d;
                best = i;
            }
        }
        return best;
    }

    function spawn(typeId, variantId) {
        var v = root.variantAt(typeId, variantId);
        if (!v || root.full)
            return "";

        var size = root.freshSize(typeId, v);
        var k = root.sizeScale(typeId, v.id);
        var spot = root.freeSpot(size.w * k, size.h * k);
        return root.spawnAt(typeId, v.id, spot.x, spot.y, "", false);
    }

    // a card at a given spot; `landed` is a drop from the panel, already in place
    function spawnAt(typeId, variantId, x, y, screenName, landed) {
        var v = root.variantAt(typeId, variantId);
        if (!v || root.full)
            return "";

        var uid = "w" + root.nextId;
        root.nextId += 1;
        root.topZ += 1;
        if (landed === true)
            root.landingUid = uid;

        var size = root.freshSize(typeId, v);
        var type = root.typeAt(typeId);
        var everywhere = type !== null && type.everywhere === true;
        instances.append({
            "uid": uid,
            "wtype": typeId,
            "wvariant": v.id,
            "wx": Math.round(x),
            "wy": Math.round(y),
            "bw": size.w,
            "bh": size.h,
            "pinned": false,
            "everywhere": everywhere,
            "zoom": 1,
            "zOrder": root.topZ,
            "screenName": screenName || "",
            "optsJson": JSON.stringify(root.defaultOptions(typeId)),
            "closing": false,
            "born": true
        });
        if (everywhere)
            root.rememberEverywhere(instances.get(instances.count - 1));

        root.edited();
        root.save();
        root.spawned(uid);
        return uid;
    }

    function openPanel(screenName) {
        var name = screenName || "";
        if (name === "") {
            var scr = Monitors.focusedScreen || root.primaryScreen();
            name = scr ? scr.name : "";
        }
        if (name === "")
            return ;

        // the panel is where widgets are put out, so they come back with it
        Prefs.widgetsEnabled = true;
        root.menuUid = "";
        root.editUid = "";
        root.clearSelection();
        root.panelScreen = name;
    }

    function closePanel() {
        root.panelScreen = "";
        root.spotUid = "";
    }

    function togglePanel(screenName) {
        if (root.panelOpen)
            root.closePanel();
        else
            root.openPanel(screenName);
    }

    function close(uid) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        // taking a shared card off means taking it off every wallpaper, not just
        // leaving it to be put back on the next one
        if (root.isEverywhere(uid))
            root.removeEverywhereCopies(uid);

        instances.setProperty(i, "closing", true);
        root.edited();
        purgeTimer.restart();
    }

    function purge() {
        for (var i = instances.count - 1; i >= 0; i--) {
            if (instances.get(i).closing)
                instances.remove(i);

        }
        root.touched();
        root.save();
    }

    // an unsaved layout is set aside before it is cleared away, so it can come back
    function closeAll() {
        if (root.presetId === "" && root.liveCount() > 0)
            root.lastLayout = root.snapshot(true);

        for (var i = 0; i < instances.count; i++) {
            if (instances.get(i).everywhere === true)
                root.removeEverywhereCopies(instances.get(i).uid);

            instances.setProperty(i, "closing", true);
        }
        root.edited();
        purgeTimer.restart();
    }

    function closeType(typeId) {
        for (var i = 0; i < instances.count; i++) {
            if (instances.get(i).wtype === typeId) {
                if (instances.get(i).everywhere === true)
                    root.removeEverywhereCopies(instances.get(i).uid);

                instances.setProperty(i, "closing", true);
            }
        }
        root.edited();
        purgeTimer.restart();
    }

    // a press without travel still lands here, so only a real move counts as an edit
    function setPos(uid, x, y) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var e = instances.get(i);
        if (e.wx === Math.round(x) && e.wy === Math.round(y))
            return ;

        instances.setProperty(i, "wx", Math.round(x));
        instances.setProperty(i, "wy", Math.round(y));
        root.edited();
        root.save();
    }

    // a card let go on another output: its place is now local to that screen,
    // and the primary one keeps the empty name that follows the main display
    function placeOn(uid, scr, gx, gy, w, h) {
        var i = root.indexOf(uid);
        if (i < 0 || !scr)
            return ;

        var e = instances.get(i);
        var prime = root.primaryScreen();
        // a card that stays where it was keeps the name it had; only a card
        // that really crossed gets a new one, and the primary stays unnamed so
        // it still follows the main display
        var here = (e.screenName === "") ? (prime !== null ? prime.name : "") : e.screenName;
        var name = (here === scr.name) ? e.screenName : ((prime !== null && prime.name === scr.name) ? "" : scr.name);
        var sx = (scr.x !== undefined) ? Number(scr.x) : 0;
        var sy = (scr.y !== undefined) ? Number(scr.y) : 0;
        var x = Math.round(Math.max(0, Math.min(scr.width - w, gx - sx)));
        var y = Math.round(Math.max(0, Math.min(scr.height - h, gy - sy)));
        if (e.screenName === name && e.wx === x && e.wy === y)
            return ;

        instances.setProperty(i, "screenName", name);
        instances.setProperty(i, "wx", x);
        instances.setProperty(i, "wy", y);
        root.edited();
        root.save();
    }

    function setPinned(uid, v) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        // a shared card has a place on every wallpaper, so it cannot be locked
        // down on just one of them
        if (v === true && instances.get(i).everywhere === true)
            return ;

        instances.setProperty(i, "pinned", v);
        root.save();
    }

    function togglePinned(uid) {
        var i = root.indexOf(uid);
        if (i >= 0)
            root.setPinned(uid, !instances.get(i).pinned);

    }

    // "everywhere" is separate from "pinned": a pinned card is locked in place,
    // an everywhere card is copied onto every wallpaper's board
    function setEverywhere(uid, v) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var on = v === true;
        if ((instances.get(i).everywhere === true) === on)
            return ;

        instances.setProperty(i, "everywhere", on);
        if (on) {
            // "on every wallpaper" and "locked in place" pull in opposite
            // directions: a shared card still has to be movable on each one
            instances.setProperty(i, "pinned", false);
            root.rememberEverywhere(instances.get(i));
        } else {
            root.forgetEverywhere(uid);
            var after = Object.assign({}, root.boards);
            for (var key2 in after) {
                if (key2 === root.boardKey)
                    continue;

                after[key2] = root.boardWithoutCard(after[key2], uid);
            }
            root.boards = after;
        }
        root.save();
    }

    function toggleEverywhere(uid) {
        var i = root.indexOf(uid);
        if (i >= 0)
            root.setEverywhere(uid, !(instances.get(i).everywhere === true));

    }

    function setVariant(uid, variantId) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var e = instances.get(i);
        var v = root.variantAt(e.wtype, variantId);
        if (!v)
            return ;

        // a size you dragged survives a style swap, as long as the new style owns
        // its size too
        var keep = v.resizable === true && root.resizable(e.wtype, e.wvariant);
        var lim = root.sizeLimits(e.wtype, v.id);
        var size = root.freshSize(e.wtype, v);
        instances.setProperty(i, "wvariant", v.id);
        instances.setProperty(i, "bw", keep ? Math.max(lim.minW, Math.min(lim.maxW, e.bw)) : size.w);
        instances.setProperty(i, "bh", keep ? Math.max(lim.minH, Math.min(lim.maxH, e.bh)) : size.h);
        root.edited();
        root.save();
    }

    function cycleVariant(uid) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var e = instances.get(i);
        var t = root.typeAt(e.wtype);
        if (!t)
            return ;

        for (var k = 0; k < t.variants.length; k++) {
            if (t.variants[k].id === e.wvariant) {
                root.setVariant(uid, t.variants[(k + 1) % t.variants.length].id);
                return ;
            }
        }
    }

    function setSize(uid, w, h) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var e = instances.get(i);
        var lim = root.sizeLimits(e.wtype, e.wvariant);
        var snapped = root.snapResizeSize(e.wtype, e.wvariant, w, h);
        var nw = Math.round(Math.max(lim.minW, Math.min(lim.maxW, snapped.w)));
        var nh = Math.round(Math.max(lim.minH, Math.min(lim.maxH, snapped.h)));
        if (e.bw === nw && e.bh === nh)
            return ;

        instances.setProperty(i, "bw", nw);
        instances.setProperty(i, "bh", nh);
        root.edited();
        root.save();
    }

    function resetSize(uid) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var e = instances.get(i);
        var v = root.variantAt(e.wtype, e.wvariant);
        if (v) {
            var size = root.freshSize(e.wtype, v);
            root.setSize(uid, size.w, size.h);
        }

    }

    function setScale(uid, v) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        instances.setProperty(i, "zoom", Math.max(0.75, Math.min(1.75, v)));
        root.edited();
        root.save();
    }

    function setScreen(uid, name) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        instances.setProperty(i, "screenName", name);
        root.edited();
        root.save();
    }

    function setOption(uid, key, value) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var opts = JSON.parse(instances.get(i).optsJson);
        if (opts[key] === value)
            return ;

        opts[key] = value;
        instances.setProperty(i, "optsJson", JSON.stringify(opts));
        // An everywhere card keeps its options only in the shared entry; board
        // copies are serialised without opts. Update that copy before saving,
        // or the next restart silently reverts every option.
        if (instances.get(i).everywhere === true)
            root.refreshEverywhereEntry(uid);
        root.save();
    }

    function setOptions(uid, changes) {
        var i = root.indexOf(uid);
        if (i < 0)
            return ;

        var opts = JSON.parse(instances.get(i).optsJson);
        var dirty = false;
        for (var k in changes) {
            if (opts[k] !== changes[k]) {
                opts[k] = changes[k];
                dirty = true;
            }
        }
        if (!dirty)
            return ;

        instances.setProperty(i, "optsJson", JSON.stringify(opts));
        if (instances.get(i).everywhere === true)
            root.refreshEverywhereEntry(uid);
        root.save();
    }

    function refreshEverywhereEntry(uid) {
        var at = root.everywhereIndex(uid);
        var i = root.indexOf(uid);
        if (at < 0 || i < 0)
            return ;
        // Mutate the shared entry in place. Reassigning everywhereCards here
        // makes every output rebuild its card model during a plain option
        // click, which reads as duplicate cards flying in from the other
        // monitors.
        var target = root.everywhereCards[at];
        var fresh = root.entryOf(instances.get(i));
        for (var key in fresh)
            target[key] = fresh[key];
    }

    // a fresh object each time, or the var never signals
    function select(uid, on) {
        if ((root.selection[uid] === true) === on)
            return ;

        var next = Object.assign({}, root.selection);
        if (on)
            next[uid] = true;
        else
            delete next[uid];
        root.selection = next;
    }

    function clearSelection() {
        if (Object.keys(root.selection).length > 0)
            root.selection = ({});

    }

    function raise(uid) {
        var i = root.indexOf(uid);
        if (i < 0 || instances.get(i).zOrder === root.topZ)
            return ;

        root.topZ += 1;
        instances.setProperty(i, "zOrder", root.topZ);
        root.save();
    }

    function readOption(optsJson, typeId, key) {
        var d = root.defaultOptions(typeId);
        try {
            var o = JSON.parse(optsJson);
            return o[key] !== undefined ? o[key] : d[key];
        } catch (e) {
            return d[key];
        }
    }

    // The most recently placed card of a type that has a value for a content
    // option. Used by the widget panel so a fresh preview can show the image a
    // mesh card already has instead of the empty drop surface.
    function latestOption(typeId, key) {
        var best = "";
        var bestZ = -1;
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (e.wtype !== typeId || e.closing)
                continue;
            var value = root.readOption(e.optsJson, typeId, key);
            if (value === undefined || value === "")
                continue;
            var z = e.zOrder || 0;
            if (z < bestZ)
                continue;
            best = value;
            bestZ = z;
        }
        return best;
    }

    // anything done by hand to what is placed or where
    function edited() {
        root.presetId = "";
        root.touched();
    }

    function touched() {
        Qt.callLater(root.refreshDesktop);
    }

    function refreshDesktop() {
        var next = root.snapshot(true);
        if (JSON.stringify(next) !== JSON.stringify(root.desktopLayout))
            root.desktopLayout = next;

    }

    // the main display is wherever the shell sits, the first one otherwise
    function primaryScreen() {
        return Monitors.mainScreen;
    }

    // presets only ever arrange the primary screen; cards on the others are left alone
    function onPrimary(e) {
        var scr = root.primaryScreen();
        return e.screenName === "" || (scr !== null && e.screenName === scr.name);
    }

    function liveCount() {
        var n = 0;
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (!e.closing && root.onPrimary(e))
                n++;

        }
        return n;
    }

    // one card in the shape widgets.json, a layout and the stash all share
    function entryOf(e) {
        return ({
            "uid": e.uid,
            "type": e.wtype,
            "variant": e.wvariant,
            "wx": e.wx,
            "wy": e.wy,
            "bw": e.bw,
            "bh": e.bh,
            "pinned": e.everywhere === true ? false : e.pinned,
            "everywhere": e.everywhere === true,
            "zoom": e.zoom,
            "zOrder": e.zOrder,
            "screenName": e.screenName,
            "opts": JSON.parse(e.optsJson)
        });
    }

    function snapshot(primaryOnly) {
        var out = [];
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (!e.closing && (primaryOnly !== true || root.onPrimary(e)))
                out.push(root.entryOf(e));

        }
        return out;
    }

    // one card from the file onto the live board
    function appendEntry(e) {
        var v = root.variantAt(e.type, e.variant);
        if (!v)
            return ;

        var opts = root.defaultOptions(e.type);
        for (var k in (e.opts || {})) opts[k] = e.opts[k]
        root.topZ = Math.max(root.topZ, e.zOrder || 1);
        var bw = (v.resizable === true && e.bw) ? e.bw : v.w;
        var bh = (v.resizable === true && e.bh) ? e.bh : v.h;
        if (v.resizeStep !== undefined && e.bh) {
            var snapped = root.snapResizeSize(e.type, v.id, bw, bh);
            bw = snapped.w;
            bh = snapped.h;
        }
        instances.append({
            "uid": e.uid,
            "wtype": e.type,
            "wvariant": v.id,
            "wx": typeof e.wx === "number" ? e.wx : 40,
            "wy": typeof e.wy === "number" ? e.wy : 40,
            "bw": bw,
            "bh": bh,
            // a shared card is positioned wallpaper by wallpaper, so a stale
            // lock from before it was shared must not keep it stuck in place
            "pinned": e.everywhere === true ? false : e.pinned === true,
            "everywhere": e.everywhere === true,
            "zoom": e.zoom || 1,
            "zOrder": e.zOrder || 1,
            "screenName": e.screenName || "",
            "optsJson": JSON.stringify(opts),
            "closing": false,
            "born": false
        });
    }

    // the board on screen in the shape the file keeps it
    function currentBoard() {
        return ({
            "instances": root.snapshot(false),
            "stash": root.stash,
            "last": root.lastLayout,
            "preset": root.presetId
        });
    }

    function copyCard(e) {
        var out = Object.assign({}, e);
        out.opts = JSON.parse(JSON.stringify(e.opts || {}));
        return out;
    }

    function everywhereIndex(uid) {
        for (var i = 0; i < root.everywhereCards.length; i++) {
            if (root.everywhereCards[i].uid === uid)
                return i;
        }
        return -1;
    }

    function isEverywhere(uid) {
        return root.everywhereIndex(uid) >= 0;
    }

    // the latest definition of a shared card, and the place a new wallpaper
    // should first put it
    function rememberEverywhere(e) {
        var card = root.entryOf(e);
        card.everywhere = true;
        card.pinned = false;
        var list = root.everywhereCards.slice();
        var at = root.everywhereIndex(card.uid);
        if (at >= 0)
            list[at] = card;
        else
            list.push(card);
        root.everywhereCards = list;
    }

    function forgetEverywhere(uid) {
        var at = root.everywhereIndex(uid);
        if (at < 0)
            return ;

        var list = root.everywhereCards.slice();
        list.splice(at, 1);
        root.everywhereCards = list;
    }

    function boardWithoutCard(b, uid) {
        if (!b)
            return b;

        var src = Array.isArray(b.instances) ? b.instances : [];
        return Object.assign({}, b, {
            "instances": src.filter((c) => {
                return c.uid !== uid;
            })
        });
    }

    // a shared card that moves or resizes only moves or resizes on this
    // wallpaper; its new place and size become what a wallpaper without a copy
    // opens it at
    function syncEverywhereCards() {
        if (root.everywhereCards.length === 0)
            return ;

        var list = root.everywhereCards.slice();
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            if (e.closing || e.everywhere !== true)
                continue;

            var card = root.entryOf(e);
            var at = root.everywhereIndex(e.uid);
            if (at >= 0)
                list[at] = card;
            else
                list.push(card);
        }
        root.everywhereCards = list;
    }

    // taking a shared card off the desktop takes it off every wallpaper
    function removeEverywhereCopies(uid) {
        root.forgetEverywhere(uid);
        var next = Object.assign({}, root.boards);
        for (var key in next) next[key] = root.boardWithoutCard(next[key], uid)
        root.boards = next;
    }

    // put the current board back under its own wallpaper
    function rememberBoard() {
        if (root.boardKey === "")
            return ;

        root.syncEverywhereCards();
        var next = Object.assign({}, root.boards);
        next[root.boardKey] = root.currentBoard();
        root.boards = next;
    }

    // swap the desktop over to another wallpaper's board. a wallpaper never used
    // before starts with the shared cards where they were last seen
    function showBoard(key) {
        root.boardKey = key;
        root.menuUid = "";
        root.editUid = "";
        root.dragUid = "";
        root.dragRects = ({});
        root.liveUid = "";
        root.landingUid = "";
        root.spotUid = "";
        root.clearSelection();
        instances.clear();
        root.topZ = 1;
        var b = root.boards[key];
        var shared = root.everywhereCards;
        if (!b) {
            root.stash = [];
            root.lastLayout = [];
            root.presetId = "";
            for (var s = 0; s < shared.length; s++) root.appendEntry(shared[s])
            root.refreshDesktop();
            return ;
        }
        var byUid = {};
        for (var s = 0; s < shared.length; s++) byUid[shared[s].uid] = shared[s]
        var list = Array.isArray(b.instances) ? b.instances : [];
        var present = {};
        for (var i = 0; i < list.length; i++) {
            var e = list[i];
            var base = byUid[e.uid];
            if (base === undefined) {
                // a stale shared mark on a card nobody shares any more: keep the
                // card where it is on this wallpaper, but stop treating it as shared
                if (e.everywhere === true) {
                    var local = root.copyCard(e);
                    local.everywhere = false;
                    root.appendEntry(local);
                } else {
                    root.appendEntry(e);
                }
            } else {
                // the widget itself follows the shared copy; its place and size
                // on this wallpaper stay what this wallpaper was given
                var placed = root.copyCard(base);
                placed.wx = typeof e.wx === "number" ? e.wx : base.wx;
                placed.wy = typeof e.wy === "number" ? e.wy : base.wy;
                placed.bw = typeof e.bw === "number" ? e.bw : base.bw;
                placed.bh = typeof e.bh === "number" ? e.bh : base.bh;
                placed.zoom = e.zoom !== undefined ? e.zoom : base.zoom;
                placed.zOrder = e.zOrder !== undefined ? e.zOrder : base.zOrder;
                placed.screenName = e.screenName !== undefined ? e.screenName : base.screenName;
                placed.everywhere = true;
                root.appendEntry(placed);
            }
            present[e.uid] = true;
        }
        // a board first seen before a card was shared gets it where it was last seen
        for (var j = 0; j < shared.length; j++) {
            if (present[shared[j].uid] !== true)
                root.appendEntry(shared[j]);
        }
        root.stash = Array.isArray(b.stash) ? b.stash : [];
        root.lastLayout = Array.isArray(b.last) ? b.last : [];
        root.presetId = (typeof b.preset === "string" && root.presetAt(b.preset) !== null) ? b.preset : "";
        root.refreshDesktop();
    }

    function wallpaperKey() {
        return root.wallpaperVideo !== "" ? root.wallpaperVideo : root.wallpaperPicture;
    }

    // the caches have spoken: show the board that belongs to this wallpaper
    function adoptWallpaper() {
        if (!root.loaded || !root.wallpaperLoaded)
            return ;

        var key = root.wallpaperKey();
        if (key === "")
            return ;

        // a file from before boards existed has one layout and no owner: it
        // belongs to whatever is on screen at the moment
        if (root.boardKey === "") {
            root.boardKey = key;
            if (root.boards[key] !== undefined)
                root.showBoard(key);
            else
                root.rememberBoard();

            root.save();
            return ;
        }
        if (key === root.boardKey)
            return ;

        root.rememberBoard();
        root.showBoard(key);
        root.save();
    }

    // built-ins first, so a built-in tile never re-reads when a saved preset changes
    function presetAt(id) {
        for (var i = 0; i < root.presets.length; i++) {
            if (root.presets[i].id === id)
                return root.presets[i];

        }
        for (var j = 0; j < root.userPresets.length; j++) {
            if (root.userPresets[j].id === id)
                return root.userPresets[j];

        }
        return null;
    }

    function userPresetNamed(name) {
        var key = String(name).trim().toLowerCase();
        for (var i = 0; i < root.userPresets.length; i++) {
            if (String(root.userPresets[i].name).toLowerCase() === key)
                return root.userPresets[i];

        }
        return null;
    }

    function presetLayout(id) {
        return root.layoutOf(root.presetAt(id));
    }

    // a preset's cards placed on the primary screen. a preset remembers the screen it
    // was laid out on, and the whole arrangement scales from that one to this one
    function layoutOf(p) {
        if (!p || !Array.isArray(p.cards))
            return [];

        var scr = root.primaryScreen();
        var W = scr ? scr.width : root.canvasW;
        var H = scr ? scr.height : root.canvasH;
        var RW = p.refW || 1920;
        var RH = p.refH || 1080;
        // the interface size the preset's cards were drawn at when it was made
        var r = p.refScale || 1;
        var s = Math.max(0.6, Math.min(1.6, Math.min(W / RW, H / RH)));
        var out = [];
        for (var i = 0; i < p.cards.length; i++) {
            var c = p.cards[i];
            var v = root.variantAt(c.type, c.variant);
            if (!v)
                continue;

            var z0 = c.zoom || 1;
            var zoom = Math.round(z0 * s * 100) / 100;
            var bw = (v.resizable === true && c.w) ? c.w : v.w;
            var bh = (v.resizable === true && c.h) ? c.h : v.h;
            var kr = root.sizeScale(c.type, v.id, r);
            var refW = bw * z0 * kr;
            var refH = bh * z0 * kr;
            var at = c.at || "tl";
            var x = c.x * s;
            if (c.stretch === true)
                bw = (W - (RW - c.x - refW) * s - x) / zoom;
            else if (at.charAt(1) === "r")
                x = W - (RW - c.x - refW) * s - bw * zoom * kr;
            else if (at.charAt(1) === "c")
                x = W / 2 + (c.x + refW / 2 - RW / 2) * s - bw * zoom * kr / 2;
            var y = c.y * s;
            if (at.charAt(0) === "b")
                y = H - (RH - c.y - refH) * s - bh * zoom * kr;
            else if (at.charAt(0) === "m")
                y = H / 2 + (c.y + refH / 2 - RH / 2) * s - bh * zoom * kr / 2;
            if (v.resizable === true) {
                var lim = root.sizeLimits(c.type, v.id);
                bw = Math.max(lim.minW, Math.min(lim.maxW, bw));
                bh = Math.max(lim.minH, Math.min(lim.maxH, bh));
            }
            var entry = {
                "type": c.type,
                "variant": v.id,
                "wx": Math.round(Math.max(0, Math.min(W - bw * zoom * kr, x))),
                "wy": Math.round(Math.max(0, Math.min(H - bh * zoom * kr, y))),
                "bw": Math.round(bw),
                "bh": Math.round(bh),
                "zoom": zoom,
                "pinned": c.pinned === true,
                "screenName": "",
                "opts": c.opts || ({})
            };
            // a saved preset knows which cards it was made from
            if (c.uid !== undefined)
                entry.uid = c.uid;

            out.push(entry);
        }
        var now = Prefs.interfaceScale;
        if (Math.abs(now - r) >= 0.001) {
            var pos = root.rescaled(out, W, H, r, now);
            for (var j = 0; j < out.length; j++) {
                out[j].wx = pos[j].x;
                out[j].wy = pos[j].y;
            }
        }
        return out;
    }

    // for each box, the extent of the cluster it is part of: boxes within a hand's
    // width of each other, among the ones `linked` lets join up
    function clusterExtents(box, linked) {
        var group = box.map((b, i) => {
            return i;
        });
        var find = (i) => {
            while (group[i] !== i)
                i = group[i];
            return i;
        };
        var near = 48;
        for (var i = 0; i < box.length; i++) {
            for (var j = i + 1; j < box.length; j++) {
                var a = box[i];
                var b = box[j];
                if (linked(i) && linked(j) && a.x - near < b.x + b.w && b.x - near < a.x + a.w && a.y - near < b.y + b.h && b.y - near < a.y + a.h)
                    group[find(i)] = find(j);

            }
        }
        var ext = {};
        for (var k = 0; k < box.length; k++) {
            var g = find(k);
            var r = ext[g] || ({
                "x0": Infinity,
                "y0": Infinity,
                "x1": -Infinity,
                "y1": -Infinity
            });
            r.x0 = Math.min(r.x0, box[k].x);
            r.y0 = Math.min(r.y0, box[k].y);
            r.x1 = Math.max(r.x1, box[k].x + box[k].w);
            r.y1 = Math.max(r.y1, box[k].y + box[k].h);
            ext[g] = r;
        }
        return box.map((b, n) => {
            return ext[find(n)];
        });
    }

    // where cards laid out at interface size `from` sit at `to`: each cluster is scaled
    // about the edge or corner of the screen it is nearest, so a cluster in a corner
    // stays in that corner and closes up rather than drifting to the top left. a card
    // that keeps its own size stays put. cards: {type, variant, wx, wy, bw, bh, zoom}
    function rescaled(cards, W, H, from, to) {
        var f = to / from;
        var box = cards.map((c) => {
            var k = root.sizeScale(c.type, c.variant, from);
            return ({
                "x": c.wx,
                "y": c.wy,
                "w": c.bw * (c.zoom || 1) * k,
                "h": c.bh * (c.zoom || 1) * k,
                "fixed": !root.resizable(c.type, c.variant)
            });
        });
        var ext = root.clusterExtents(box, (i) => {
            return box[i].fixed;
        });
        return box.map((b, i) => {
            if (!b.fixed)
                return ({
                "x": b.x,
                "y": b.y
            });

            var e = ext[i];
            var cx = (e.x0 + e.x1) / 2;
            var cy = (e.y0 + e.y1) / 2;
            var ax = cx < W / 3 ? e.x0 : (cx > W * 2 / 3 ? e.x1 : cx);
            var ay = cy < H / 3 ? e.y0 : (cy > H * 2 / 3 ? e.y1 : cy);
            return ({
                "x": Math.round(Math.max(0, Math.min(W - b.w * f, ax + (b.x - ax) * f))),
                "y": Math.round(Math.max(0, Math.min(H - b.h * f, ay + (b.y - ay) * f)))
            });
        });
    }

    function screenNamed(name) {
        if (name === "")
            return root.primaryScreen();

        for (var i = 0; i < Quickshell.screens.length; i++) {
            if (Quickshell.screens[i].name === name)
                return Quickshell.screens[i];

        }
        return null;
    }

    // plain entries from the file, moved the way fitToScale moves the live ones
    function rescaleEntries(list, from, to) {
        var out = [];
        var groups = {};
        for (var i = 0; i < list.length; i++) {
            var e = list[i];
            var scr = root.screenNamed(e.screenName || "");
            var key = scr ? scr.name : "";
            if (!groups[key])
                groups[key] = {
                "scr": scr,
                "at": [],
                "cards": []
            };

            groups[key].at.push(i);
            groups[key].cards.push({
                "type": e.type !== undefined ? e.type : e.wtype,
                "variant": e.variant !== undefined ? e.variant : e.wvariant,
                "wx": e.wx,
                "wy": e.wy,
                "bw": e.bw,
                "bh": e.bh,
                "zoom": e.zoom
            });
        }
        for (var j = 0; j < list.length; j++) out.push(list[j])
        for (var name in groups) {
            var g = groups[name];
            if (g.scr === null)
                continue;

            var pos = root.rescaled(g.cards, g.scr.width, g.scr.height, from, to);
            for (var n = 0; n < g.at.length; n++) {
                var at = g.at[n];
                out[at] = Object.assign({}, out[at], {
                    "wx": pos[n].x,
                    "wy": pos[n].y
                });
            }
        }
        return out;
    }

    // stored positions belong to the interface size they were laid out at. when that
    // changes, every screen's clusters are regrouped once and the new size written
    // down. waits for Prefs, whose defaults would otherwise pass for the user's size
    function fitToScale() {
        if (!root.loaded || !Prefs.loaded)
            return ;

        var from = root.laidScale;
        var to = Prefs.interfaceScale;
        if (Math.abs(to - from) < 0.001)
            return ;

        root.laidScale = to;
        var screens = {};
        for (var i = 0; i < instances.count; i++) {
            var e = instances.get(i);
            var scr = e.closing ? null : root.screenNamed(e.screenName);
            // a card on a screen that is not connected keeps its place
            if (scr === null)
                continue;

            if (!screens[scr.name])
                screens[scr.name] = {
                "scr": scr,
                "at": [],
                "cards": []
            };

            screens[scr.name].at.push(i);
            screens[scr.name].cards.push({
                "type": e.wtype,
                "variant": e.wvariant,
                "wx": e.wx,
                "wy": e.wy,
                "bw": e.bw,
                "bh": e.bh,
                "zoom": e.zoom
            });
        }
        for (var name in screens) {
            var g = screens[name];
            var pos = root.rescaled(g.cards, g.scr.width, g.scr.height, from, to);
            for (var n = 0; n < g.at.length; n++) {
                instances.setProperty(g.at[n], "wx", pos[n].x);
                instances.setProperty(g.at[n], "wy", pos[n].y);
            }
        }
        // every other wallpaper's board was laid out at the old size too
        var boards = {};
        for (var kb in root.boards) {
            if (kb === root.boardKey)
                continue;

            var b = root.boards[kb];
            boards[kb] = {
                "instances": root.rescaleEntries(Array.isArray(b.instances) ? b.instances : [], from, to),
                "stash": Array.isArray(b.stash) ? b.stash : [],
                "last": Array.isArray(b.last) ? root.rescaleEntries(b.last, from, to) : [],
                "preset": typeof b.preset === "string" ? b.preset : ""
            };
        }
        root.boards = boards;
        // the copy new wallpapers start from was laid out at the old size too
        if (root.everywhereCards.length > 0)
            root.everywhereCards = root.rescaleEntries(root.everywhereCards, from, to);

        // the layout a preset replaced comes back at the size everything else is
        var main = root.primaryScreen();
        if (main && root.lastLayout.length > 0) {
            var back = root.rescaled(root.lastLayout, main.width, main.height, from, to);
            root.lastLayout = root.lastLayout.map((c, m) => {
                return Object.assign({}, c, {
                    "wx": back[m].x,
                    "wy": back[m].y
                });
            });
        }
        root.touched();
        root.save();
    }

    // the desktop written down as a preset: each cluster pinned to the edge it sits
    // nearest, so the arrangement still hugs its corners on a screen of another size
    function presetFromDesktop(id, name) {
        var scr = root.primaryScreen();
        var W = scr ? scr.width : root.canvasW;
        var H = scr ? scr.height : root.canvasH;
        var cards = root.snapshot(true);
        var box = cards.map((c) => {
            var w = c.bw * c.zoom * root.sizeScale(c.type, c.variant);
            var h = c.bh * c.zoom * root.sizeScale(c.type, c.variant);
            return ({
                "x": Math.max(0, Math.min(W - w, c.wx)),
                "y": Math.max(0, Math.min(H - h, c.wy)),
                "w": w,
                "h": h
            });
        });
        // a resizable card run out to a screen edge keeps both of its sides pinned
        var stretch = cards.map((c, i) => {
            return root.resizable(c.type, c.variant) && box[i].w >= W / 2 && (box[i].x <= 4 || box[i].x + box[i].w >= W - 4);
        });
        // cards within a hand's width of each other move as one
        var ext = root.clusterExtents(box, (i) => {
            return !stretch[i];
        });
        var out = [];
        for (var n = 0; n < cards.length; n++) {
            var c = cards[n];
            var e = ext[n];
            var cx = (e.x0 + e.x1) / 2;
            var cy = (e.y0 + e.y1) / 2;
            out.push({
                "uid": c.uid,
                "type": c.type,
                "variant": c.variant,
                "at": (cy < H / 3 ? "t" : (cy > H * 2 / 3 ? "b" : "m")) + (cx < W / 3 ? "l" : (cx > W * 2 / 3 ? "r" : "c")),
                "x": Math.round(box[n].x),
                "y": Math.round(box[n].y),
                "w": c.bw,
                "h": c.bh,
                "zoom": c.zoom,
                "stretch": stretch[n],
                "pinned": c.pinned === true,
                "opts": c.opts
            });
        }
        return ({
            "id": id,
            "name": name,
            "refW": W,
            "refH": H,
            "refScale": Prefs.interfaceScale,
            "saved": Date.now(),
            "cards": out
        });
    }

    // keeps the primary screen as a preset of your own; a name already in use is
    // updated where it stands rather than doubled
    function savePreset(name) {
        var clean = String(name).trim().substring(0, 32);
        if (clean === "" || root.liveCount() === 0)
            return "";

        var old = root.userPresetNamed(clean);
        var id = old !== null ? old.id : "user-" + Date.now().toString(36);
        var p = root.presetFromDesktop(id, old !== null ? old.name : clean);
        var list = root.userPresets.slice();
        var at = -1;
        for (var i = 0; i < list.length; i++) {
            if (list[i].id === id)
                at = i;

        }
        if (at >= 0)
            list[at] = p;
        else
            list.unshift(p);
        root.userPresets = list;
        root.presetId = id;
        root.save();
        return id;
    }

    // the widgets on the desktop stay where they are; only the preset goes
    function deletePreset(id) {
        var list = root.userPresets.filter((q) => {
            return q.id !== id;
        });
        if (list.length === root.userPresets.length)
            return false;

        root.userPresets = list;
        if (root.presetId === id)
            root.presetId = "";

        root.save();
        return true;
    }

    // the options nobody picks from a menu: the text of a note, the items of a list
    function isContentKey(typeId, key) {
        var t = root.typeAt(typeId);
        if (!t)
            return false;

        for (var i = 0; i < t.options.length; i++) {
            if (t.options[i].key === key)
                return t.options[i].type === "hidden";

        }
        return false;
    }

    function holdsContent(typeId, opts) {
        var d = root.defaultOptions(typeId);
        for (var k in opts) {
            if (root.isContentKey(typeId, k) && opts[k] !== undefined && opts[k] !== d[k])
                return true;

        }
        return false;
    }

    // incoming options win, except anything you wrote, which stays with its card
    function mergeOpts(typeId, current, incoming) {
        var d = root.defaultOptions(typeId);
        var out = {};
        for (var k in d) out[k] = d[k]
        for (var k1 in current) out[k1] = current[k1]
        for (var k2 in incoming) {
            if (root.isContentKey(typeId, k2) && out[k2] !== undefined && out[k2] !== d[k2])
                continue;

            out[k2] = incoming[k2];
        }
        return out;
    }

    // moves what is already out onto a new layout instead of rebuilding it, so a card
    // that stays slides to its new spot and keeps whatever you wrote in it
    function arrange(plan) {
        root.menuUid = "";
        root.editUid = "";
        root.clearSelection();
        var live = [];
        for (var i = 0; i < instances.count; i++) {
            var r = instances.get(i);
            if (!r.closing && root.onPrimary(r))
                live.push({
                "uid": r.uid,
                "wtype": r.wtype,
                "wvariant": r.wvariant,
                "wx": r.wx,
                "wy": r.wy
            });

        }
        // reading order, so the upper of two alike cards takes the upper slot
        live.sort((a, b) => {
            return a.wy !== b.wy ? a.wy - b.wy : a.wx - b.wx;
        });
        var stash = root.stash.slice();
        var taken = {};
        var pick = plan.map(() => {
            return null;
        });
        var fromLive = (e, test) => {
            for (var j = 0; j < live.length; j++) {
                if (!taken[live[j].uid] && test(e, live[j])) {
                    taken[live[j].uid] = true;
                    return ({
                        "live": true,
                        "uid": live[j].uid
                    });
                }
            }
            return null;
        };
        var fromStash = (e, test) => {
            for (var j = 0; j < stash.length; j++) {
                if (test(e, stash[j]))
                    return ({
                    "live": false,
                    "entry": stash.splice(j, 1)[0]
                });

            }
            return null;
        };
        // the same card, then one parked earlier, then the same look, then the same kind
        var passes = [(e) => {
            return fromLive(e, (a, m) => {
                return a.uid !== undefined && a.uid === m.uid;
            });
        }, (e) => {
            return fromStash(e, (a, s) => {
                return a.uid !== undefined && a.uid === s.uid;
            });
        }, (e) => {
            return fromLive(e, (a, m) => {
                return a.type === m.wtype && a.variant === m.wvariant;
            });
        }, (e) => {
            return fromLive(e, (a, m) => {
                return a.type === m.wtype;
            });
        }, (e) => {
            return fromStash(e, (a, s) => {
                return a.type === s.type;
            });
        }];
        for (var q = 0; q < passes.length; q++) {
            for (var p = 0; p < plan.length; p++) {
                if (pick[p] === null)
                    pick[p] = passes[q](plan[p]);

            }
        }
        for (var n = 0; n < plan.length; n++) {
            var e = plan[n];
            var v = root.variantAt(e.type, e.variant);
            if (!v)
                continue;

            var got = pick[n];
            var place = {
                "wvariant": v.id,
                "wx": e.wx,
                "wy": e.wy,
                "bw": v.resizable === true ? e.bw : v.w,
                "bh": v.resizable === true ? e.bh : v.h,
                "pinned": e.pinned === true,
                "everywhere": e.everywhere === true,
                "zoom": e.zoom || 1,
                "zOrder": ++root.topZ,
                "screenName": e.screenName || ""
            };
            if (got !== null && got.live) {
                var k = root.indexOf(got.uid);
                place.everywhere = e.everywhere === true || instances.get(k).everywhere === true;
                place.optsJson = JSON.stringify(root.mergeOpts(e.type, JSON.parse(instances.get(k).optsJson), e.opts || {}));
                instances.set(k, place);
                continue;
            }
            var base = got !== null ? got.entry : null;
            place.everywhere = e.everywhere === true || (base !== null && base.everywhere === true);
            var uid = base !== null ? base.uid : (e.uid !== undefined ? e.uid : "w" + root.nextId++);
            place.optsJson = JSON.stringify(root.mergeOpts(e.type, base !== null ? (base.opts || {}) : {}, e.opts || {}));
            place.closing = false;
            place.born = true;
            // a card still fading out from a moment ago turns round instead of doubling up
            var fading = root.indexOf(uid);
            taken[uid] = true;
            if (fading >= 0) {
                instances.set(fading, place);
            } else {
                place.uid = uid;
                place.wtype = e.type;
                instances.append(place);
            }
        }
        for (var g = 0; g < live.length; g++) {
            if (taken[live[g].uid])
                continue;

            var at = root.indexOf(live[g].uid);
            var gone = instances.get(at);
            // a card asked to stay on every wallpaper is not cleared away by a
            // preset on just this one
            if (gone.everywhere === true)
                continue;

            if (root.holdsContent(gone.wtype, JSON.parse(gone.optsJson)))
                stash.push(root.entryOf(gone));

            instances.setProperty(at, "closing", true);
        }
        root.stash = stash.slice(-12);
        purgeTimer.restart();
        root.touched();
        root.save();
    }

    function applyPreset(id) {
        var plan = root.presetLayout(id);
        if (plan.length === 0)
            return false;

        // an arrangement nobody saved is set aside first, so a preset never costs you one
        if (root.presetId === "" && root.liveCount() > 0)
            root.lastLayout = root.snapshot(true);

        root.arrange(plan);
        root.presetId = id;
        return true;
    }

    function restoreLast() {
        if (!root.canRestore)
            return false;

        root.arrange(root.lastLayout);
        root.presetId = "";
        return true;
    }

    // widgets used to live on a layer the bar had already pushed down, so every
    // coordinate in an older file is short by the strip it reserved. the shift is
    // read off Prefs, so this has to wait for it: before that the answer would be
    // whatever the JsonAdapter defaults say rather than what the bar is doing
    function liftOntoFullBoard() {
        if (!root.needsLift || !Prefs.loaded)
            return ;

        root.needsLift = false;
        var dy = root.spawnTop;
        if (dy > 0) {
            for (var i = 0; i < instances.count; i++) instances.setProperty(i, "wy", instances.get(i).wy + dy)
        }
        root.touched();
        root.save();
    }

    // A drag or resize must not serialise the whole store: with a few hundred
    // archived wallpaper boards that is ~10 ms of JSON on V4, landing as a
    // dropped frame right after the card is picked up. Hold the write until
    // the pointer lets go, then save once.
    property bool saveDeferred: false

    function save() {
        if (root.dragUid !== "" || root.liveUid !== "") {
            root.saveDeferred = true;
            return ;
        }
        saveDebounce.restart();
    }

    function flushDeferredSave() {
        if (!root.saveDeferred || root.dragUid !== "" || root.liveUid !== "")
            return ;

        root.saveDeferred = false;
        saveDebounce.restart();
    }

    onDragUidChanged: root.flushDeferredSave()
    onLiveUidChanged: root.flushDeferredSave()

    function serialise() {
        // An "everywhere" card is the same widget on every wallpaper; its board
        // copies need only the place and size, not another copy of its options.
        // Writing those once in `everywhere` takes the store from ~1 MB to
        // ~200 KB and the V4 stringify from ~10 ms to ~2 ms.
        var shared = {};
        for (var s = 0; s < root.everywhereCards.length; s++) {
            var sharedCard = root.everywhereCards[s];
            if (sharedCard && sharedCard.uid)
                shared[sharedCard.uid] = true;
        }
        var boards = root.boards;
        var compact = null;
        for (var key in boards) {
            var board = boards[key];
            if (!board || !Array.isArray(board.instances))
                continue;

            var list = board.instances;
            var changed = false;
            for (var i = 0; i < list.length; i++) {
                var entry = list[i];
                if (!entry || entry.everywhere !== true || shared[entry.uid] !== true)
                    continue;

                if (!changed) {
                    list = list.slice();
                    changed = true;
                }
                var stripped = Object.assign({}, entry);
                delete stripped.opts;
                list[i] = stripped;
            }
            if (changed) {
                if (!compact)
                    compact = Object.assign({}, boards);

                compact[key] = Object.assign({}, board, {
                    "instances": list
                });
            }
        }
        return JSON.stringify({
            "version": 2,
            "nextId": root.nextId,
            "boardFull": true,
            "laidScale": root.laidScale,
            "current": root.boardKey,
            "boards": compact || boards,
            "everywhere": root.everywhereCards,
            "preset": root.presetId,
            "saved": root.userPresets,
            "last": root.lastLayout,
            "stash": root.stash,
            "instances": root.snapshot(false)
        }, null, 2);
    }

    function restore(raw) {
        var data = null;
        try {
            data = JSON.parse(raw);
        } catch (e) {
            data = null;
        }
        instances.clear();
        root.topZ = 1;
        root.laidScale = (data && typeof data.laidScale === "number") ? data.laidScale : 1;
        root.boards = (data && data.boards && typeof data.boards === "object") ? data.boards : {};
        root.boardKey = (data && typeof data.current === "string") ? data.current : "";
        root.everywhereCards = (data && Array.isArray(data.everywhere)) ? data.everywhere.filter((e) => {
            return e && typeof e.uid === "string" && typeof e.type === "string";
        }) : [];
        if (!data || !data.instances) {
            root.loaded = true;
            if (root.boardKey !== "" && root.boards[root.boardKey] !== undefined)
                root.showBoard(root.boardKey);
            root.adoptWallpaper();
            return ;
        }
        for (var i = 0; i < data.instances.length; i++) root.appendEntry(data.instances[i])
        root.nextId = Math.max(data.nextId || 1, instances.count + 1);
        root.userPresets = Array.isArray(data.saved) ? data.saved.filter((p) => {
            return p && typeof p.id === "string" && typeof p.name === "string" && Array.isArray(p.cards);
        }) : [];
        root.presetId = (typeof data.preset === "string" && root.presetAt(data.preset) !== null) ? data.preset : "";
        root.lastLayout = Array.isArray(data.last) ? data.last : [];
        root.stash = Array.isArray(data.stash) ? data.stash : [];
        root.needsLift = data.boardFull !== true;
        root.loaded = true;
        root.refreshDesktop();
        root.adoptWallpaper();
        root.liftOntoFullBoard();
        root.fitToScale();
    }

    Connections {
        function onLoadedChanged() {
            root.liftOntoFullBoard();
            root.fitToScale();
        }

        function onInterfaceScaleChanged() {
            root.fitToScale();
        }

        target: Prefs
    }

    ListModel {
        id: instances
    }

    // long enough that the card has finished fading out before it is destroyed,
    // at whatever animation speed the user has chosen
    Timer {
        id: purgeTimer

        interval: Math.max(60, Math.round(340 * Theme.motionScale))
        onTriggered: root.purge()
    }

    Timer {
        id: saveDebounce

        interval: 220
        onTriggered: {
            if (!root.loaded)
                return ;
            // The press that starts a drag already asked for a save, before
            // dragUid was set. Do not let that timer fire mid-gesture; the
            // release flushes it once the card is down.
            if (root.dragUid !== "" || root.liveUid !== "") {
                root.saveDeferred = true;
                return ;
            }
            root.rememberBoard();
            stateFile.setText(root.serialise());
        }
    }

    // set-wallpaper.sh writes the picture here; a video, if one is playing, lands
    // alongside it. both are read before a board is picked, so a video is never
    // mistaken for its still frame at start-up
    FileView {
        id: wallpaperFile

        path: root.home + "/.cache/current_wallpaper"
        blockLoading: true
        // Updating the board while the wallpaper reveal is drawing is what
        // makes the transition stutter; catch up after it closes.
        watchChanges: !Theme.revealActive
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            root.wallpaperPicture = text().trim();
            root.wallpaperPictureRead = true;
            wallpaperSettle.restart();
        }
        onLoadFailed: {
            root.wallpaperPictureRead = true;
            wallpaperSettle.restart();
        }
    }

    FileView {
        id: liveWallpaperFile

        path: root.home + "/.cache/current_live_wallpaper"
        blockLoading: true
        watchChanges: !Theme.revealActive
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            root.wallpaperVideo = (text().split("\n")[0] || "").trim();
            root.wallpaperVideoRead = true;
            wallpaperSettle.restart();
        }
        onLoadFailed: {
            root.wallpaperVideoRead = true;
            wallpaperSettle.restart();
        }
    }

    Connections {
        target: Theme

        function onRevealActiveChanged() {
            if (Theme.revealActive)
                return;
            wallpaperFile.reload();
            liveWallpaperFile.reload();
        }
    }

    // one change writes the video first and the picture after it: wait for both
    // before moving the board, or the video would flash its frame's board
    Timer {
        id: wallpaperSettle

        interval: 80
        onTriggered: root.adoptWallpaper()
    }

    FileView {
        id: stateFile

        path: root.home + "/.config/quickshell/lucidwidgets/widgets.json"
        blockLoading: true
        printErrors: false
        onLoaded: {
            if (!root.loaded)
                root.restore(text());

        }
        onLoadFailed: {
            root.loaded = true;
            root.adoptWallpaper();
        }
    }

}
