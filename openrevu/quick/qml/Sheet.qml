import QtQuick
import QtQuick.Controls.Basic
import "."

// A question in the middle of the window.
Popup {
    id: sheet
    property string title
    property string message: ""
    default property alias content: body.data
    property alias buttons: actions.data
    anchors.centerIn: Overlay.overlay
    modal: true
    focus: true
    width: 360
    padding: 20
    closePolicy: Popup.CloseOnEscape
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.normal; easing.type: Easing.OutCubic } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
    background: Panel { fill: Theme.panelSolid }
    Overlay.modal: Rectangle { color: Theme.scrim }
    contentItem: Column {
        spacing: 12
        Accessible.role: Accessible.Dialog
        Accessible.name: sheet.title
        Text {
            width: parent.width
            text: sheet.title
            wrapMode: Text.Wrap
            color: Theme.ink
            font.pixelSize: Theme.titleText
            font.weight: Font.DemiBold
        }
        Text {
            visible: text !== ""
            width: parent.width
            text: sheet.message
            wrapMode: Text.Wrap
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
        Column { id: body; width: parent.width; spacing: Theme.gap }
        Row {
            id: actions
            anchors.right: parent.right
            spacing: Theme.gap
        }
    }
}
