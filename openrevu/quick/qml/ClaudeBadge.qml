import QtQuick
import QtQuick.Controls.Basic
import "."

// Says that Claude can connect, for as long as it can. A click shows how, and turns it off.
Panel {
    id: badge
    objectName: "claudeBadge"
    signal clicked()
    visible: backend.claude.on
    width: button.implicitWidth + 10
    height: Theme.barHeight
    TextButton {
        id: button
        x: 5
        anchors.verticalCenter: parent.verticalCenter
        flat: true
        text: "●  " + (backend.claude.used ? "Claude connected" : "Claude can connect")
        hint: "The Claude connection is on"
        onClicked: badge.clicked()
    }
}
