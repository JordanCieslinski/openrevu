import QtQuick
import QtQuick.Controls.Basic
import "."

AbstractButton {
    id: button
    property bool primary: false
    property bool link: false
    property bool onColor: false        // white, on the blue banner
    property bool flat: false           // no ground until the pointer is on it
    property color textColor: onColor ? Theme.accentFill : primary ? Theme.accentInk : link ? Theme.accentText : Theme.ink
    property string hint: text
    implicitHeight: Theme.buttonHeight
    implicitWidth: label.implicitWidth + (link ? 0 : 4 * Theme.gap)
    focusPolicy: Qt.TabFocus
    hoverEnabled: true
    Accessible.role: Accessible.Button
    Accessible.name: text
    Accessible.onPressAction: button.clicked()
    Keys.onReturnPressed: button.clicked()
    Keys.onEnterPressed: button.clicked()
    background: Rectangle {
        radius: Theme.buttonRadius
        color: button.onColor ? Theme.accentInk : button.primary ? Theme.accentFill : button.link ? "transparent"
               : button.down ? Theme.press : button.flat ? (button.hovered ? Theme.hover : "transparent")
               : button.hovered ? Theme.press : Theme.hover
        opacity: (button.primary || button.onColor) && button.hovered ? 0.9 : 1
        FocusRing { control: button }
    }
    contentItem: Text {
        id: label
        text: button.text
        font.pixelSize: Theme.bodyText
        color: button.textColor
        horizontalAlignment: button.link ? Text.AlignLeft : Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    Tip { visible: button.visualFocus || (button.hovered && button.hint !== button.text); text: button.hint }
}
