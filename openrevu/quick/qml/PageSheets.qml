import QtQuick
import QtQuick.Controls.Basic
import "."

// The questions about pages.
Item {
    id: sheets
    readonly property bool busy: remove.visible || blank.visible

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

    // "after page [N]": the number can be changed, 0 puts it at the start.
    component After: Row {
        id: after
        property alias text: number.text
        property alias fieldName: number.objectName
        property int pages: 1
        readonly property int value: parseInt(number.text) || 0
        signal accepted()
        spacing: Theme.gap
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "After page"
            color: Theme.ink
            font.pixelSize: Theme.bodyText
        }
        Field {
            id: number
            width: 64
            label: "After page"
            inputMethodHints: Qt.ImhDigitsOnly
            validator: IntValidator { bottom: 0; top: after.pages }
            selectByMouse: true
            onActiveFocusChanged: if (activeFocus) selectAll()
            Keys.onReturnPressed: after.accepted()
            Keys.onEnterPressed: after.accepted()
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "of " + after.pages + (after.value === 0 ? " (at the start)" : "")
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
    }
    component Problem: Text {
        visible: text !== ""
        width: parent.width
        wrapMode: Text.Wrap
        color: Theme.danger
        font.pixelSize: Theme.noteText
    }
    component Label_: Text {
        anchors.verticalCenter: parent.verticalCenter
        color: Theme.ink
        font.pixelSize: Theme.bodyText
    }

    Sheet {
        id: blank
        objectName: "blankSheet"
        property var about: ({})
        property string problem: ""
        readonly property var names: ["Same as page " + (about.after + 1)].concat(backend.pageSizes, ["Custom size"])
        readonly property bool typed: paper.index === names.length - 1
        title: "Insert blank page"
        onOpened: {
            problem = ""
            paper.index = 0
            paper.landscape = about.landscape === true
            position.text = String(about.after + 1)
            insert.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("blank")
        function accept() {
            problem = backend.pageTools.addBlank(position.value, paper.index, paper.landscape, wide.text, high.text)
            if (!problem) close()
        }
        PaperChoice {
            id: paper
            width: parent.width
            sizeName: "blankSize"
            wayName: "blank"
            ways: !blank.typed
            sizes: blank.names
            onAccepted: blank.accept()
        }
        Row {
            visible: blank.typed
            width: parent.width
            spacing: Theme.gap
            Field {
                id: wide
                objectName: "blankWidth"
                width: 90
                label: "Width in inches"
                placeholderText: "Width"
                onAccepted: blank.accept()
            }
            Label_ { text: "x" }
            Field {
                id: high
                objectName: "blankHeight"
                width: 90
                label: "Height in inches"
                placeholderText: "Height"
                onAccepted: blank.accept()
            }
            Label_ { text: "inches" }
        }
        After { id: position; fieldName: "blankAfter"; pages: blank.about.pages || 1; onAccepted: blank.accept() }
        Problem { text: blank.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: blank.close() },
            TextButton { id: insert; objectName: "insertPage"; text: "Insert"; primary: true; onClicked: blank.accept() }
        ]
    }

    Connections {
        target: backend.pageTools
        function onAsked(sheet, about) {
            if (sheet === "delete") { remove.about = about; remove.open() }
            else if (sheet === "blank") { blank.about = about; blank.open() }
        }
    }
}
