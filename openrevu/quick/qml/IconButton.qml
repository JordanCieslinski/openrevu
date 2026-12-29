import QtQuick
import QtQuick.Controls.Basic
import "."

AbstractButton {
    id: button
    property string icon_
    property string label
    property string hint: ""
    property bool on: false
    implicitWidth: Theme.buttonWidth
    implicitHeight: Theme.buttonHeight
    focusPolicy: Qt.TabFocus
    hoverEnabled: true
    Accessible.role: Accessible.Button
    Accessible.name: label
    Accessible.onPressAction: button.clicked()
    Keys.onReturnPressed: button.clicked()
    Keys.onEnterPressed: button.clicked()
    background: Rectangle {
        radius: Theme.buttonRadius
        color: button.on ? Theme.accent : button.down ? Theme.press : button.hovered ? Theme.hover : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.fast } }
        FocusRing { control: button }
    }
    contentItem: Item {
        Icon {
            anchors.centerIn: parent
            name: button.icon_
            color: button.on ? Theme.accentInk : Theme.ink
            opacity: button.enabled ? 1 : 0.35
        }
    }
    Tip {
        visible: button.hovered || button.visualFocus
        text: button.hint ? button.label + "  " + button.hint : button.label
        y: button.height + Theme.gap
    }
}
