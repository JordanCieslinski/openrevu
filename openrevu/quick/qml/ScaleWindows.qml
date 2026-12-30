import QtQuick
import "."

// The detail windows that have their own scale, shown while a scale is being set.
Repeater {
    id: list
    required property var view
    model: backend.scaling.windows
    delegate: Item {
        id: frame
        required property var modelData
        x: modelData.x * list.view.zoom - list.view.sx
        y: modelData.y * list.view.zoom - list.view.sy
        width: modelData.w * list.view.zoom
        height: modelData.h * list.view.zoom
        Rectangle {
            anchors.fill: parent
            color: Theme.marquee
            border.color: Theme.accent
            border.width: 2
        }
        Panel {
            objectName: "scaleWindow"
            width: row.width + 16
            height: Theme.barHeight
            x: 4
            y: 4
            fill: Theme.panelSolid
            Row {
                id: row
                x: 8
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: frame.modelData.text
                    color: Theme.ink
                    font.pixelSize: Theme.noteText
                    font.weight: Font.DemiBold
                    rightPadding: 4
                }
                TextButton {
                    objectName: "changeWindow"
                    flat: true
                    text: "Change"
                    onClicked: backend.scaling.change(frame.modelData.index)
                }
                TextButton {
                    objectName: "deleteWindow"
                    flat: true
                    text: "Delete"
                    textColor: Theme.danger
                    onClicked: backend.scaling.delete(frame.modelData.index)
                }
            }
        }
    }
}
