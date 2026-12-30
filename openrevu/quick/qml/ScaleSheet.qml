import QtQuick
import QtQuick.Controls.Basic
import "."

// Set Scale, and the length of a measured line. It is not modal and keeps to the left, over the thumbnails, so that
// the detail windows drawn on the page can be changed or deleted while it is open.
Sheet {
    id: sheet
    objectName: "scaleSheet"
    property string measured: ""
    property string problem: ""
    property string apply: "page"
    property bool accepted: false            // closed any other way (Cancel, Escape, another file) is a cancel
    readonly property bool changing: backend.scaling.changing
    anchors.centerIn: undefined
    parent: Overlay.overlay
    x: Theme.sidebarEdge
    y: 100
    modal: false
    closePolicy: Popup.CloseOnEscape
    title: measured ? "Calibrate scale" : changing ? "Change the window's scale" : "Set scale"
    message: measured ? "The line is " + measured + ". How long is it really?" : ""
    onOpened: {
        problem = ""
        accepted = false
        backend.clearSelection()         // the inspector would be in the way of the windows
        backend.scaling.sheetOpen = true
        if (measured) { real.text = ""; real.forceActiveFocus() }
        else set.forceActiveFocus()
    }
    onClosed: {
        backend.scaling.sheetOpen = false
        if (!accepted) backend.scaling.cancel()
    }
    function start(line) { measured = line; if (!line) apply = "page"; open() }
    function accept() {
        if (measured) {
            problem = backend.calibrate(real.text, unit.currentText)
            if (!problem) { accepted = true; close() }
        } else {
            const preset_ = preset.currentIndex > 0 ? preset.currentText : ""
            accepted = true
            close()
            backend.scaling.choose(preset_, apply)
        }
    }
    function cancel() { close() }

    Row {
        visible: sheet.measured !== ""
        width: parent.width
        spacing: Theme.gap
        Field {
            id: real
            width: parent.width - unit.width - Theme.gap
            label: "Real length"
            placeholderText: "For example 12' 6\""
            onAccepted: sheet.accept()
        }
        Picker {
            id: unit
            width: 80
            height: Theme.buttonHeight
            model: ["ft", "in", "yd", "m", "cm", "mm"]
            Accessible.name: "Unit"
            Tip { visible: unit.hovered; text: "Unit" }
        }
    }
    Picker {
        id: preset
        objectName: "scalePreset"
        visible: sheet.measured === ""
        width: parent.width
        height: Theme.buttonHeight
        model: ["Measure a known distance"].concat(backend.scalePresets)
        Accessible.name: "Scale"
        Tip { visible: preset.hovered && !preset.popup.visible; text: "Scale" }
    }
    Text {
        visible: ways.visible
        text: "Apply to"
        color: Theme.soft
        font.pixelSize: Theme.noteText
    }
    Row {
        id: ways
        visible: sheet.measured === "" && !sheet.changing
        width: parent.width
        spacing: Theme.gap
        Repeater {
            model: [["page", "This page"], ["all", "All pages"], ["window", "Detail window"]]
            delegate: TextButton {
                id: way
                required property var modelData
                objectName: "apply_" + modelData[0]
                readonly property bool chosen: sheet.apply === modelData[0]
                text: modelData[1]
                flat: true
                width: (ways.width - 2 * Theme.gap) / 3
                Accessible.checkable: true
                Accessible.checked: chosen
                onClicked: sheet.apply = modelData[0]
                background: Rectangle {
                    radius: Theme.buttonRadius
                    color: way.chosen || way.hovered ? Theme.hover : "transparent"
                    border.width: way.chosen ? 2 : 1
                    border.color: way.chosen ? Theme.accent : Theme.line
                    FocusRing { control: way }
                }
            }
        }
    }
    Text {
        visible: text !== ""
        width: parent.width
        text: sheet.problem
        wrapMode: Text.Wrap
        color: Theme.danger
        font.pixelSize: Theme.noteText
    }
    buttons: [
        TextButton { text: "Cancel"; onClicked: sheet.cancel() },
        TextButton { id: set; objectName: "setScale"; text: "Set"; primary: true; onClicked: sheet.accept() }
    ]
}
