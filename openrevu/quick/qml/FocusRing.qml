import QtQuick
import "."

Rectangle {
    property Item control
    anchors.fill: parent
    anchors.margins: -2
    radius: Theme.buttonRadius + 2
    color: "transparent"
    border.width: 2
    border.color: Theme.accent
    visible: control ? control.visualFocus : false
}
