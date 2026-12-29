import QtQuick
import QtQuick.Controls.Basic
import "."

ToolTip {
    id: tip
    delay: Theme.tipDelay
    padding: Theme.gap
    font.pixelSize: Theme.noteText
    contentItem: Text { text: tip.text; font: tip.font; color: Theme.ink }
    background: Rectangle {
        color: Theme.panelSolid
        radius: Theme.buttonRadius
        border.width: 1
        border.color: Theme.line
    }
}
