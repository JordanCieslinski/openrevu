import QtQuick
import QtQuick.Controls.Basic
import "."

Sheet {
    id: sheet
    objectName: "claudeSheet"
    width: 520
    title: "Claude can connect"
    message: "Set this up once: paste this line into Terminal and press Return, then start a new Claude chat. Claude "
             + "can work on the drawing that is open here while the connection is on. It replaces the line of an older "
             + "OpenRevu; if there was none, a message that nothing was found is fine."
    onOpened: copy.copied = false
    Rectangle {
        width: parent.width
        height: line.implicitHeight + 2 * Theme.gap
        radius: Theme.buttonRadius
        color: Theme.field
        border.color: Theme.line
        TextEdit {
            id: line
            objectName: "claudeCommand"
            x: Theme.gap
            y: Theme.gap
            width: parent.width - 2 * Theme.gap
            text: backend.claude.command
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.WrapAnywhere
            color: Theme.ink
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentInk
            font.pixelSize: Theme.noteText
            Accessible.name: "Setup line"
        }
    }
    buttons: [
        TextButton { text: "Turn off"; visible: backend.claude.on; onClicked: { sheet.close(); backend.run("claude") } },
        TextButton {
            id: copy
            objectName: "claudeCopy"
            property bool copied: false
            text: copied ? "Copied" : "Copy"
            onClicked: { backend.claude.copyCommand(); copied = true }
        },
        TextButton { objectName: "claudeDone"; text: "Done"; primary: true; focus: true; onClicked: sheet.close() }
    ]
}
