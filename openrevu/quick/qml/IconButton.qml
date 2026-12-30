import QtQuick
import QtQuick.Controls.Basic
import "."

AbstractButton {
    id: button
    property string icon_
    property string label
    property string hint: ""
    property bool on: false
    property bool toggle: false     // a setting that is on, not the tool in hand: marked more quietly
    property bool locked: false     // the tool stays after placing something
    property string note: ""        // a second line in the tooltip
    implicitWidth: Theme.buttonWidth
    implicitHeight: Theme.buttonHeight
    focusPolicy: Qt.TabFocus
    hoverEnabled: true
    Accessible.role: Accessible.Button
    Accessible.name: label
    Accessible.description: note
    Accessible.checkable: toggle
    Accessible.checked: toggle && on
    Accessible.onPressAction: button.clicked()
    Keys.onReturnPressed: button.clicked()
    Keys.onEnterPressed: button.clicked()
    background: Rectangle {
        radius: Theme.buttonRadius
        color: button.on && !button.toggle ? Theme.accent : button.down ? Theme.press
               : button.hovered || button.on ? Theme.hover : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.fast } }
        FocusRing { control: button }
    }
    contentItem: Item {
        Icon {
            anchors.centerIn: parent
            name: button.icon_
            color: !button.on ? Theme.ink : button.toggle ? Theme.accentText : Theme.accentInk
            opacity: button.enabled ? 1 : 0.35
        }
        Rectangle {
            visible: button.locked
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 2
            width: 4
            height: 4
            radius: 2
            color: Theme.accentInk
        }
    }
    Tip {
        visible: button.hovered || button.visualFocus
        text: (button.hint ? button.label + "  " + button.hint : button.label) + (button.note ? "\n" + button.note : "")
        y: button.height + Theme.gap
    }
}
