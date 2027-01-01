pragma Singleton
import QtQuick

// Every colour, size and duration of the interface.
QtObject {
    property string mode: "system"
    property bool reducedMotion: false
    readonly property bool dark: mode === "dark" || (mode === "system" && Application.styleHints.colorScheme === Qt.Dark)

    readonly property color bg: dark ? "#1b1b1d" : "#ececee"
    readonly property color panel: dark ? "#fc2c2c2f" : "#fcfcfcfd"
    readonly property color panelSolid: dark ? "#2c2c2f" : "#fcfcfd"
    readonly property color strip: dark ? "#141416" : "#e4e4e7"
    readonly property color ink: dark ? "#f2f2f4" : "#1d1d1f"
    readonly property color soft: dark ? "#a8a8ae" : "#65656a"
    readonly property color line: dark ? "#1affffff" : "#14000000"
    readonly property color hover: dark ? "#1affffff" : "#0f000000"
    readonly property color press: dark ? "#2effffff" : "#1f000000"
    readonly property color field: dark ? "#1f1f22" : "#ffffff"
    readonly property color accent: dark ? "#3d8bff" : "#0a6cff"
    readonly property color accentText: dark ? "#74adff" : "#005ecb"
    readonly property color accentFill: "#0064e6"
    readonly property color accentInk: "#ffffff"
    readonly property color danger: dark ? "#ff8079" : "#c4281f"
    readonly property color shadow: dark ? "#66000000" : "#1a000000"
    readonly property color scrim: "#33000000"
    readonly property color dimmed: "#73000000"          // around the part the walkthrough points at
    readonly property color paper: "#ffffff"
    readonly property color paperInk: "#000000"
    readonly property color paperSoft: "#66666b"
    readonly property color paperEdge: "#24000000"
    readonly property color marquee: "#1a0a6cff"
    readonly property color formField: "#210a6cff"          // where a form can be filled in
    readonly property color textSelection: "#520a6cff"
    // the zoom box lies on the drawing, which is white in both appearances
    readonly property color zoomFill: dark ? "#333f7fd8" : "#241394bf"    // faint: the drawing shows through
    readonly property color zoomInk: dark ? "#1f56c4" : "#0f2a70"
    readonly property color zoomGlyph: "#ffffff"
    readonly property color snap: "#d1006c"        // unlike the accent and the markups, on white paper

    readonly property var trafficLights: ["#ff5f57", "#febc2e", "#28c840"]

    // Colours offered for markups.
    readonly property var swatches: ["#e5392f", "#f08c00", "#f5d000", "#2f9e62", "#0a6cff", "#8e44c9", "#1d1d1f", "#ffffff"]

    readonly property int gap: 8
    readonly property int half: 4
    readonly property int edge: 14
    readonly property int sidebarEdge: 10
    readonly property int sidebarWidth: 240
    readonly property int inspectorWidth: 248
    readonly property int listWidth: 300
    readonly property int panelRadius: 14
    readonly property int rowRadius: 10
    readonly property int buttonRadius: 8
    readonly property int thumbRadius: 3
    readonly property int buttonWidth: 34
    readonly property int buttonHeight: 32
    readonly property int barHeight: 42
    readonly property int rowHeight: 36
    readonly property int stripHeight: 38
    readonly property int bannerHeight: 40
    readonly property int tabHeight: 24
    readonly property int tabMinWidth: 118
    readonly property int tabMaxWidth: 200
    readonly property int iconSize: 18
    readonly property real iconStroke: 1.5
    readonly property real hairline: 0.5
    readonly property int shadowBlur: 18
    readonly property int shadowOffset: 4
    readonly property int handleSize: 8
    readonly property int zoomBoxWidth: 92
    readonly property int zoomBoxHeight: 180
    readonly property int zoomBoxRadius: 14

    readonly property int smallText: 11
    readonly property int noteText: 12
    readonly property int bodyText: 13
    readonly property int titleText: 14
    readonly property int bigText: 30

    readonly property int fast: reducedMotion ? 0 : 120
    readonly property int normal: reducedMotion ? 0 : 180
    readonly property int tipDelay: 600
    readonly property int toastTime: 5000
}
