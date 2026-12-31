import QtQuick
import QtQuick.Controls.Basic
import "."

// The walkthrough for someone new: it dims the window except for one part at a time, and says what that is for.
Popup {
    id: tour
    objectName: "tour"
    property var targets: ({})          // name -> function giving the [x, y, width, height] of that part, or null
    property int step: 0
    readonly property string key: Qt.platform.os === "osx" ? "Cmd" : "Ctrl"
    readonly property var steps: [
        { target: "", title: "Welcome to OpenRevu",
          text: "Mark up drawings, measure them and do takeoffs. This one-minute tour uses "
                + (sample ? "a sample floor plan." : "the drawing you have open.") },
        { target: "sidebar", title: "Pages",
          text: "Click a page to go to it. Right-click one to rotate, copy, delete or flatten it, or to add pages." },
        { target: "bottomBar", title: "Moving around",
          text: "Drag the drawing to move it; drag with the right button to select several markups. Zoom here, with a pinch, or double-click the drawing for the zoom box." },
        { target: "markup", title: "Mark up",
          text: "Pens, shapes, clouds, text and notes. Pick a tool, then draw. Double-click a tool to keep it for several in a row." },
        { target: "measure", title: "Measure",
          text: "Set the scale first: the last button in this group. Then use Length, Area, Perimeter and Count. "
                + "Always check one dimension you know." },
        { target: "rightGroup", title: "Find, list and share",
          text: "Search the drawing's text and every command, see all markups with their totals, and save a copy to send." },
        { target: "history", title: "Undo",
          text: "Undo and redo are here. Nothing in your file changes until you save it (" + key + "+S)." },
        { target: "ai", title: "Work with Claude or ChatGPT",
          text: "An assistant can measure and mark up the open drawing with you. Turn it on with Allow AI to Connect, in "
                + (Qt.platform.os === "osx" ? "the File menu." : "this menu.") },
        { target: "", title: "You're ready",
          text: (sample ? "Practise on the sample: with Area, click the corners of room 101. It is 16 × 13 ft, so it should read 208 sq ft."
                        : "Open a drawing and try it.")
                + " To see this again, choose Take the Tour in the " + (Qt.platform.os === "osx" ? "Help" : "More") + " menu." }
    ]
    readonly property var current: steps[step]
    readonly property bool last: step === steps.length - 1
    property bool sample: true
    signal started()                    // the parts it points at must be on screen from here

    function begin() {
        sample = !backend.hasDocument
        step = 0
        open()
    }
    function next() {
        if (step === 0)
            started()
        if (last) close()
        else ++step
    }
    onClosed: backend.tourDone()
    onOpened: forward.forceActiveFocus()

    parent: Overlay.overlay
    width: parent ? parent.width : 0
    height: parent ? parent.height : 0
    padding: 0
    modal: true
    dim: false                          // it has its own, with a gap
    focus: true
    closePolicy: Popup.CloseOnEscape
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.normal } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
    background: Item { }

    contentItem: Item {
        id: stage
        readonly property var part: tour.current.target !== "" && tour.targets[tour.current.target]
                                    ? tour.targets[tour.current.target]() : null
        readonly property bool pointing: part !== null
        readonly property real pad: 4
        // the gap in the dimming, inside the window
        readonly property real x0: pointing ? Math.max(0, part[0] - pad) : width / 2
        readonly property real y0: pointing ? Math.max(0, part[1] - pad) : height / 2
        readonly property real x1: pointing ? Math.min(width, part[0] + part[2] + pad) : width / 2
        readonly property real y1: pointing ? Math.min(height, part[1] + part[3] + pad) : height / 2

        component Dim: Rectangle { color: Theme.dimmed }
        Dim { width: stage.width; height: stage.y0 }
        Dim { y: stage.y1; width: stage.width; height: stage.height - y }
        Dim { y: stage.y0; width: stage.x0; height: stage.y1 - stage.y0 }
        Dim { x: stage.x1; y: stage.y0; width: stage.width - x; height: stage.y1 - stage.y0 }
        Rectangle {
            objectName: "tourGap"
            visible: stage.pointing
            x: stage.x0; y: stage.y0
            width: stage.x1 - stage.x0; height: stage.y1 - stage.y0
            radius: Theme.panelRadius
            color: "transparent"
            border.width: 2
            border.color: Theme.accent
        }

        Panel {
            id: card
            objectName: "tourCard"
            fill: Theme.panelSolid
            width: 340
            height: words.height + 40
            readonly property bool beside: stage.y1 - stage.y0 > stage.height / 2       // a tall part
            function within(v, size, room) { return Math.round(Math.max(Theme.edge, Math.min(v, room - size - Theme.edge))) }
            x: within(!stage.pointing ? (stage.width - width) / 2 : beside ? stage.x1 + Theme.edge
                      : (stage.x0 + stage.x1 - width) / 2, width, stage.width)
            y: within(!stage.pointing || beside ? (stage.height - height) / 2
                      : stage.y0 < stage.height / 2 ? stage.y1 + Theme.edge : stage.y0 - height - Theme.edge, height, stage.height)
            Column {
                id: words
                x: 20
                y: 20
                width: parent.width - 40
                spacing: 12
                Accessible.role: Accessible.Dialog
                Accessible.name: tour.current.title
                Text {
                    objectName: "tourTitle"
                    width: parent.width
                    text: tour.current.title
                    wrapMode: Text.Wrap
                    color: Theme.ink
                    font.pixelSize: Theme.titleText
                    font.weight: Font.DemiBold
                }
                Text {
                    objectName: "tourText"
                    width: parent.width
                    text: tour.current.text
                    wrapMode: Text.Wrap
                    color: Theme.soft
                    font.pixelSize: Theme.bodyText
                    lineHeight: 1.15
                }
                Item {
                    width: parent.width
                    height: Theme.buttonHeight
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: tour.step > 0 && !tour.last
                        text: tour.step + " of " + (tour.steps.length - 2)
                        color: Theme.soft
                        font.pixelSize: Theme.noteText
                    }
                    Row {
                        anchors.right: parent.right
                        spacing: Theme.gap
                        TextButton {
                            objectName: "tourSkip"
                            visible: !tour.last
                            flat: true
                            text: "Skip"
                            onClicked: tour.close()
                        }
                        TextButton {
                            objectName: "tourBack"
                            visible: tour.step > 1
                            text: "Back"
                            onClicked: --tour.step
                        }
                        TextButton {
                            id: forward
                            objectName: "tourNext"
                            primary: true
                            text: tour.step === 0 ? "Start" : tour.last ? "Done" : "Next"
                            onClicked: tour.next()
                        }
                    }
                }
            }
        }
    }
}
