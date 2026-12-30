import QtQuick
import QtQuick.Controls.Basic
import "."

// The questions about pages.
Item {
    id: sheets
    readonly property bool busy: remove.visible

    function count(n, word) { return n + " " + word + (n === 1 ? "" : "s") }

    Sheet {
        id: remove
        objectName: "deleteSheet"
        property var about: ({})
        title: "Delete " + (about.picked === 1 ? "this page" : about.picked + " pages") + "?"
        message: (about.picked === 1 ? "It holds " : "They hold ") + sheets.count(about.markups, "markup")
                 + ". Undo brings them back."
        onClosed: backend.pageTools.cancel("delete")
        buttons: [
            TextButton { text: "Cancel"; onClicked: remove.close() },
            TextButton {
                objectName: "confirmDelete"
                text: "Delete"
                textColor: Theme.danger
                focus: true
                onClicked: { backend.pageTools.confirmDelete(); remove.close() }
            }
        ]
    }

    Connections {
        target: backend.pageTools
        function onAsked(sheet, about) {
            if (sheet === "delete") { remove.about = about; remove.open() }
        }
    }
}
