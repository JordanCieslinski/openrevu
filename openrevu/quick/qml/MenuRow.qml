import QtQuick
import QtQuick.Controls.Basic
import "."

AbstractButton {
    id: row
    property string detail: ""
    property string iconName: ""
    property bool checked_: false
    implicitHeight: 30
    focusPolicy: Qt.TabFocus
    hoverEnabled: true
    Accessible.role: Accessible.MenuItem
    Accessible.name: text
    Accessible.onPressAction: row.clicked()
    Keys.onReturnPressed: row.clicked()
    Keys.onEnterPressed: row.clicked()
    background: Rectangle {
        radius: Theme.buttonRadius
        color: row.checked_ ? Theme.accentFill : row.hovered || row.visualFocus ? Theme.hover : "transparent"
    }
    contentItem: Item {
        Icon {
            id: picture
            x: Theme.gap
            anchors.verticalCenter: parent.verticalCenter
            visible: row.iconName !== ""
            name: row.iconName
            color: row.checked_ ? Theme.accentInk : Theme.ink
        }
        Text {
            anchors.left: parent.left
            anchors.leftMargin: row.iconName ? Theme.iconSize + 2 * Theme.gap : Theme.gap
            anchors.right: key.left
            anchors.verticalCenter: parent.verticalCenter
            text: row.text
            elide: Text.ElideRight
            color: row.checked_ ? Theme.accentInk : Theme.ink
            opacity: row.enabled ? 1 : 0.4
            font.pixelSize: Theme.bodyText
        }
        Text {
            id: key
            anchors.right: parent.right
            anchors.rightMargin: Theme.gap
            anchors.verticalCenter: parent.verticalCenter
            text: row.detail
            color: row.checked_ ? Theme.accentInk : Theme.soft
            font.pixelSize: Theme.noteText
        }
    }
    Tip { visible: row.visualFocus; text: row.text }
}
