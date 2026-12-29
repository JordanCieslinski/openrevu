import QtQuick
import QtQuick.Controls.Basic
import "."

Panel {
    id: panel
    signal closeRequested()

    Text {
        x: 18
        y: 16
        text: "Markups"
        color: Theme.ink
        font.pixelSize: Theme.titleText
        font.weight: Font.DemiBold
    }
    IconButton {
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.gap
        icon_: "close"
        label: "Close markups list"
        onClicked: panel.closeRequested()
    }
    Text {
        anchors.centerIn: parent
        visible: list.count === 0
        text: "No markups yet"
        color: Theme.soft
        font.pixelSize: Theme.bodyText
    }
    ListView {
        id: list
        anchors.fill: parent
        anchors.topMargin: 48
        anchors.bottomMargin: sums.height + Theme.gap
        anchors.leftMargin: Theme.gap
        anchors.rightMargin: Theme.gap
        clip: true
        model: backend.markupRows
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { }
        Accessible.role: Accessible.List
        Accessible.name: "Markups"
        delegate: AbstractButton {
            id: row
            required property int page
            required property int xref
            required property string name
            required property string value
            required property var color
            required property string status
            width: list.width
            height: 46
            focusPolicy: Qt.TabFocus
            hoverEnabled: true
            Accessible.role: Accessible.ListItem
            Accessible.name: name + " " + value + " page " + (page + 1)
            Keys.onReturnPressed: clicked()
            onClicked: {
                const p = page, x = xref
                row.forceActiveFocus()      // an inspector field still being edited commits to its own markup first
                backend.goToMarkup(p, x)
            }
            background: Rectangle {
                radius: Theme.rowRadius
                color: row.hovered || row.down ? Theme.hover : "transparent"
                FocusRing { control: row }
            }
            contentItem: Item {
                Rectangle {
                    x: 10
                    anchors.verticalCenter: parent.verticalCenter
                    width: 8
                    height: 8
                    radius: 4
                    color: row.color && row.color.length >= 3 ? Qt.rgba(row.color[0], row.color[1], row.color[2], 1) : Theme.soft
                }
                Column {
                    x: 28
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - 36 - amount.width
                    Text {
                        width: parent.width
                        text: row.name
                        color: Theme.ink
                        font.pixelSize: Theme.bodyText
                        elide: Text.ElideRight
                    }
                    Text {
                        text: "Page " + (row.page + 1) + (row.status ? " · " + row.status : "")
                        color: Theme.soft
                        font.pixelSize: Theme.smallText
                    }
                }
                Text {
                    id: amount
                    anchors.right: parent.right
                    anchors.rightMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    text: row.value
                    color: Theme.ink
                    font.pixelSize: Theme.noteText
                }
            }
            Tip { visible: row.visualFocus; text: "Go to this markup" }
        }
    }
    Column {
        id: sums
        x: 18
        width: parent.width - 36
        anchors.bottom: parent.bottom
        anchors.bottomMargin: Theme.gap
        Rectangle { width: parent.width; height: 1; color: Theme.line; visible: totals.count > 0 }
        Repeater {
            id: totals
            model: backend.markupTotals
            delegate: Item {
                required property string name
                required property string value
                width: sums.width
                height: 28
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Total " + name.toLowerCase()
                    color: Theme.soft
                    font.pixelSize: Theme.noteText
                }
                Text {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    text: value
                    color: Theme.ink
                    font.pixelSize: Theme.bodyText
                    font.weight: Font.DemiBold
                }
            }
        }
    }
}
