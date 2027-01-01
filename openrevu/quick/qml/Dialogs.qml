import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

Item {
    id: dialogs
    readonly property bool busy: unsaved.visible || replace.visible || password.visible || unlock.visible || tour.visible || scale.visible || update.visible || blank.visible || claude.visible || settings.visible || pageSheets.busy

    function claudeConnection() { claude.open() }
    function showSettings() { settings.open() }
    property alias tour: tour
    function open() { openFile.open() }
    function newBlank() { blank.open() }
    function saveAs() {
        // a picture is offered its own name with .pdf, in its own folder
        if (backend.savePath !== "") {
            saveFile.currentFolder = backend.saveFolder
            saveFile.selectedFile = backend.saveUrl
        }
        saveFile.open()
    }
    function saveCopy(flatten) { copyFile.flatten = flatten; copyFile.open() }

    readonly property string pictures: "*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp *.heic *.heif"

    FileDialog {
        id: openFile
        title: "Open"
        fileMode: FileDialog.OpenFiles
        nameFilters: ["PDF files and pictures (*.pdf " + dialogs.pictures + ")", "PDF files (*.pdf)",
                      "Pictures (" + dialogs.pictures + ")"]
        onAccepted: backend.openFiles(selectedFiles)
    }
    FileDialog {
        id: saveFile
        title: "Save As"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "pdf"
        nameFilters: ["PDF files (*.pdf)"]
        onAccepted: backend.saveAs(selectedFile)
        onRejected: backend.cancelSaveAs()
    }
    FileDialog {
        id: copyFile
        property bool flatten: false
        title: flatten ? "Save a Flattened Copy" : "Save a Copy"
        fileMode: FileDialog.SaveFile
        defaultSuffix: "pdf"
        nameFilters: ["PDF files (*.pdf)"]
        onAccepted: backend.saveCopy(selectedFile, flatten)
    }

    Sheet {
        id: unsaved
        objectName: "unsavedSheet"
        closePolicy: Popup.NoAutoClose
        message: "Your changes will be lost if you do not save them."
        buttons: [
            TextButton { text: "Don't Save"; textColor: Theme.danger; onClicked: { unsaved.close(); backend.answerUnsaved("discard") } },
            TextButton { text: "Cancel"; onClicked: { unsaved.close(); backend.answerUnsaved("cancel") } },
            TextButton { text: "Save"; primary: true; focus: true; onClicked: { unsaved.close(); backend.answerUnsaved("save") } }
        ]
    }
    Sheet {
        id: replace
        title: "Replace this file?"
        closePolicy: Popup.NoAutoClose
        buttons: [
            TextButton { text: "Cancel"; focus: true; onClicked: { replace.close(); backend.answerReplace(false) } },
            TextButton { text: "Replace"; textColor: Theme.danger; onClicked: { replace.close(); backend.answerReplace(true) } }
        ]
    }
    Sheet {
        id: password
        property bool wrong: false
        closePolicy: Popup.NoAutoClose
        function cancel() { close(); backend.cancelPassword() }
        message: wrong ? "That password did not work." : "This file is protected."
        onOpened: { secret.text = ""; secret.forceActiveFocus() }
        function accept() { const value = secret.text; close(); backend.openWithPassword(value) }
        Field {
            id: secret
            width: parent.width
            label: "Password"
            placeholderText: "Password"
            echoMode: TextInput.Password
            onAccepted: password.accept()
            Keys.onEscapePressed: password.cancel()
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: password.cancel(); Keys.onEscapePressed: password.cancel() },
            TextButton { text: "Open"; primary: true; onClicked: password.accept() }
        ]
    }
    Sheet {
        id: unlock
        objectName: "unlockSheet"
        closePolicy: Popup.NoAutoClose
        function answer(yes) { close(); backend.answerUnlock(yes) }
        buttons: [
            TextButton { objectName: "keepLocked"; text: "Keep Locked"; onClicked: unlock.answer(false) },
            TextButton { objectName: "unlock"; text: "Unlock"; primary: true; focus: true; onClicked: unlock.answer(true) }
        ]
    }
    ScaleSheet { id: scale }
    Sheet {
        id: update
        objectName: "updateSheet"
        property int count: 0
        title: "Update measurements?"
        message: count === 1 ? "1 measurement was taken where the scale changes. Work it out again with the new scale?"
                 : count + " measurements were taken where the scale changes. Work them out again with the new scale?"
        closePolicy: Popup.NoAutoClose
        function answer(how) { close(); backend.scaling.answer(how) }
        buttons: [
            TextButton { text: "Cancel"; onClicked: update.answer("cancel") },
            TextButton { objectName: "keepValues"; text: "Keep values"; onClicked: update.answer("keep") },
            TextButton { objectName: "updateValues"; text: "Update"; primary: true; focus: true; onClicked: update.answer("update") }
        ]
    }

    Sheet {
        id: blank
        objectName: "newSheet"
        title: "New blank PDF"
        onOpened: {
            const last = backend.newChoice()
            paper.index = last.size
            paper.landscape = last.landscape
            pageTotal.text = "1"
            create.forceActiveFocus()
        }
        function accept() {
            backend.newDocument(paper.index, paper.landscape, parseInt(pageTotal.text) || 1)
            close()
        }
        PaperChoice {
            id: paper
            width: parent.width
            sizeName: "paperSize"
            sizes: backend.pageSizes
            onAccepted: blank.accept()
        }
        Row {
            width: parent.width
            spacing: Theme.gap
            Text {
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - pageTotal.width - Theme.gap
                text: "Number of pages"
                color: Theme.ink
                font.pixelSize: Theme.bodyText
            }
            Field {
                id: pageTotal
                objectName: "pageTotal"
                width: 80
                label: "Number of pages"
                inputMethodHints: Qt.ImhDigitsOnly
                validator: IntValidator { bottom: 1; top: 500 }
                selectByMouse: true
                onActiveFocusChanged: if (activeFocus) selectAll()
                // Enter must create even with the box left empty, which the validator would not report
                Keys.onReturnPressed: blank.accept()
                Keys.onEnterPressed: blank.accept()
            }
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: blank.close() },
            TextButton { id: create; objectName: "create"; text: "Create"; primary: true; onClicked: blank.accept() }
        ]
    }

    ClaudeSheet { id: claude }
    SettingsSheet { id: settings }
    Tour { id: tour }
    PageSheets { id: pageSheets }

    Connections {
        target: backend
        function onUnsavedQuestion(name) { unsaved.title = "Save changes to " + name + "?"; unsaved.open() }
        function onReplaceQuestion(text) { replace.message = text; replace.open() }
        function onPasswordNeeded(name, wrong) { password.title = "Password for " + name; password.wrong = wrong; password.open() }
        function onUnlockQuestion(name, text) { unlock.title = "Unlock " + name + "?"; unlock.message = text; unlock.open() }
        function onScaleRequested(measured) { scale.start(measured) }
        function onAboutToSwitch() { scale.close(); update.close() }
    }
    Connections {
        target: backend.scaling
        function onEditRequested() { scale.start("") }
        function onUpdateQuestion(count) { update.count = count; update.open() }
    }
}
