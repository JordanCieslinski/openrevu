import QtQuick
import QtQuick.Controls.Basic
import "."

// Says that Claude or ChatGPT can connect, for as long as they can. A click shows how, and turns it off.
Panel {
    id: badge
    objectName: "claudeBadge"
    signal clicked()
    property bool compact: false
    readonly property string label: backend.claude.used ? "AI Connected" : "AI Can Connect"
    readonly property real fullWidth: full.implicitWidth + 4 * Theme.gap + 10
    visible: backend.claude.on
    width: button.implicitWidth + 10
    height: Theme.barHeight
    Text { id: full; visible: false; text: "●  " + badge.label; font.pixelSize: Theme.bodyText }
    TextButton {
        id: button
        x: 5
        anchors.verticalCenter: parent.verticalCenter
        flat: true
        text: badge.compact ? "●  AI" : full.text
        hint: backend.claude.used ? backend.claude.client.replace(/^AI$/, "An AI") + " is connected" : "The AI connection is on"
        Accessible.name: badge.label
        onClicked: badge.clicked()
    }
}
