import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

// The questions about pages.
Item {
    id: sheets
    readonly property bool busy: remove.visible || blank.visible || insertFiles.visible || secret.visible || labels.visible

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
            text: "of " + after.pages
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
        TextButton {
            objectName: after.fieldName + "Start"
            anchors.verticalCenter: parent.verticalCenter
            flat: true
            text: after.value === 0 ? "At the start \u2713" : "At the start"
            onClicked: number.text = "0"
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

    FileDialog {
        id: choose
        property int after: 0
        title: "Insert Pages from a PDF"
        fileMode: FileDialog.OpenFiles
        nameFilters: ["PDF files and pictures (*.pdf *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp *.heic *.heif)"]
        onAccepted: backend.pageTools.prepare(selectedFiles, after)
    }

    Sheet {
        id: insertFiles
        objectName: "insertSheet"
        property var about: ({})
        property string problem: ""
        title: "Add " + sheets.count(about.count || 0, "page") + " from " + about.name
        onOpened: {
            problem = ""
            place.text = String(about.after + 1)
            add.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("insert")
        function accept() {
            problem = backend.pageTools.addSources(place.value)
            if (!problem) close()
        }
        After { id: place; fieldName: "insertAfter"; pages: insertFiles.about.pages || 1; onAccepted: insertFiles.accept() }
        Problem { text: insertFiles.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: insertFiles.close() },
            TextButton { id: add; objectName: "addPages"; text: "Add"; primary: true; onClicked: insertFiles.accept() }
        ]
    }

    Sheet {
        id: secret
        objectName: "sourcePasswordSheet"
        property var about: ({})
        title: "Password for " + about.name
        message: about.wrong ? "That password did not work." : "This file is protected."
        closePolicy: Popup.NoAutoClose
        onOpened: { word.text = ""; word.forceActiveFocus() }
        function accept() { const value = word.text; close(); backend.pageTools.password(value) }
        function skip() { close(); backend.pageTools.skipFile() }
        Field {
            id: word
            objectName: "sourcePassword"
            width: parent.width
            label: "Password"
            placeholderText: "Password"
            echoMode: TextInput.Password
            onAccepted: secret.accept()
            Keys.onEscapePressed: secret.skip()
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: secret.skip(); Keys.onEscapePressed: secret.skip() },
            TextButton { text: "Add"; primary: true; onClicked: secret.accept() }
        ]
    }

    // Which pages a change is for: the picked ones, or all of them.
    component Scope: Picker {
        property var about: ({})
        readonly property bool everything: currentIndex === 1
        readonly property int chosen: everything ? (about.pages || 0) : (about.picked || 0)
        model: [about.picked === 1 ? "This page" : "The " + about.picked + " selected pages",
                "Whole document (" + sheets.count(about.pages || 0, "page") + ")"]
        Accessible.name: "Which pages"
    }

    Sheet {
        id: labels
        objectName: "labelSheet"
        property var about: ({})
        property string problem: ""
        readonly property string what: ["number", "name", "clear"][kind.currentIndex]
        title: "Page labels"
        message: "What each page is called in the sidebar and at the bottom of the window."
        onOpened: {
            problem = ""
            which.currentIndex = 0
            kind.currentIndex = about.picked === 1 ? 1 : 0
            prefix.text = ""
            first.text = "1"
            digits.currentIndex = 0
            name.text = about.label
            if (kind.currentIndex === 1) { name.forceActiveFocus(); name.selectAll() } else prefix.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("labels")
        function accept() {
            problem = backend.pageTools.labelPages(what, which.everything, what === "name" ? name.text : prefix.text,
                                                   first.text, digits.currentIndex === 0 ? 0 : digits.currentIndex + 1)
            if (!problem) close()
        }
        function example(n) {
            const text = String((parseInt(first.text) || 0) + n)
            return prefix.text + (digits.currentIndex === 0 ? text : text.padStart(digits.currentIndex + 1, "0"))
        }
        Scope { id: which; objectName: "labelScope"; width: parent.width; about: labels.about }
        Picker {
            id: kind
            objectName: "labelKind"
            width: parent.width
            model: ["Number them in order", "Give one page a name", "Use plain page numbers again"]
            Accessible.name: "What to do"
        }
        Row {
            visible: labels.what === "number"
            width: parent.width
            spacing: Theme.gap
            Field {
                id: prefix
                objectName: "labelPrefix"
                width: (parent.width - 2 * Theme.gap) * 0.36
                label: "Text before the number"
                placeholderText: "Prefix, A-"
                onAccepted: labels.accept()
            }
            Field {
                id: first
                objectName: "labelStart"
                width: (parent.width - 2 * Theme.gap) * 0.24
                label: "Start at"
                placeholderText: "Start"
                inputMethodHints: Qt.ImhDigitsOnly
                onAccepted: labels.accept()
            }
            Picker {
                id: digits
                objectName: "labelDigits"
                width: (parent.width - 2 * Theme.gap) * 0.4
                model: ["1, 2, 3", "01, 02, 03", "001, 002, 003"]
                Accessible.name: "Leading zeros"
            }
        }
        Label_ {
            objectName: "labelExample"
            anchors.verticalCenter: undefined
            visible: labels.what === "number"
            color: Theme.soft
            text: labels.example(0) + ", " + labels.example(1) + ", " + labels.example(2) + "…"
        }
        Field {
            id: name
            objectName: "labelName"
            visible: labels.what === "name"
            width: parent.width
            label: "Name of the page"
            onAccepted: labels.accept()
        }
        Problem { text: labels.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: labels.close() },
            TextButton { objectName: "applyLabels"; text: "Apply"; primary: true; onClicked: labels.accept() }
        ]
    }

    Connections {
        target: backend.pageTools
        function onFilesWanted(after) { choose.after = after; choose.open() }
        function onAsked(sheet, about) {
            if (sheet === "delete") { remove.about = about; remove.open() }
            else if (sheet === "blank") { blank.about = about; blank.open() }
            else if (sheet === "labels") { labels.about = about; labels.open() }
            else if (sheet === "insert") { insertFiles.about = about; insertFiles.open() }
            else if (sheet === "sourcePassword") { secret.about = about; secret.open() }
        }
    }
}
