import QtQuick
import QtQuick.Controls.Basic
import "."

TextField {
    id: field
    property string label
    implicitHeight: Theme.buttonHeight
    font.pixelSize: Theme.bodyText
    color: Theme.ink
    placeholderTextColor: Theme.soft
    selectionColor: Theme.accent
    selectedTextColor: Theme.accentInk
    leftPadding: Theme.gap
    rightPadding: Theme.gap
    Accessible.name: label
    background: Rectangle {
        radius: Theme.buttonRadius
        color: Theme.field
        border.width: field.activeFocus ? 2 : 1
        border.color: field.activeFocus ? Theme.accent : Theme.line
    }
    Tip { visible: field.hovered && !field.activeFocus; text: field.label }
    hoverEnabled: true
}
