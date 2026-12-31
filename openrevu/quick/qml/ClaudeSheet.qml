import QtQuick
import QtQuick.Controls.Basic
import "."

Sheet {
    id: sheet
    objectName: "claudeSheet"
    property bool chatgpt: false        // which of the two is explained
    width: 520
    title: "AI can connect"
    message: "Claude or ChatGPT can work on the drawing that is open here while the connection is on. Set yours up once."
    onOpened: { chatgpt = backend.claude.client === "ChatGPT"; copy.copied = false }
    onChatgptChanged: copy.copied = false
    Row {
        spacing: Theme.gap
        TextButton { objectName: "chooseClaude"; text: "Claude"; primary: !sheet.chatgpt; onClicked: sheet.chatgpt = false }
        TextButton { objectName: "chooseChatgpt"; text: "ChatGPT"; primary: sheet.chatgpt; onClicked: sheet.chatgpt = true }
    }
    Text {
        objectName: "claudeSteps"
        width: parent.width
        wrapMode: Text.Wrap
        color: Theme.soft
        font.pixelSize: Theme.noteText
        text: sheet.chatgpt
              ? "In the ChatGPT desktop app, open Settings, then MCP servers, and choose Add server.\n"
                + "1.  Name: openrevu\n2.  Type: STDIO\n3.  Command: paste the line below\n4.  Save, then choose Restart.\n"
                + "The ChatGPT website and phone app cannot reach a program on your computer."
              : "Paste this line into Terminal and press Return, then start a new Claude chat. It replaces the line of an "
                + "older OpenRevu; if there was none, a message that nothing was found is fine."
    }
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
            text: sheet.chatgpt ? backend.claude.chatgptCommand : backend.claude.command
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
            onClicked: { backend.claude.copy(line.text); copied = true }
        },
        TextButton { objectName: "claudeDone"; text: "Done"; primary: true; focus: true; onClicked: sheet.close() }
    ]
}
