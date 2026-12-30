import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

Item {
    id: dialogs
    readonly property bool busy: unsaved.visible || replace.visible || password.visible || scale.visible || blank.visible || claude.visible

    function claudeConnection() { claude.open() }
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
        id: scale
        objectName: "scaleSheet"
        property string measured: ""
        property string problem: ""
        title: measured ? "Calibrate scale" : "Set scale"
        message: measured ? "The line is " + measured + ". How long is it really?" : "Choose the scale of this page."
        onOpened: { problem = ""; if (measured) { real.text = ""; real.forceActiveFocus() } }
        function accept() {
            problem = backend.calibrate(real.text, unit.currentText)
            if (!problem) close()
        }
        Row {
            visible: scale.measured !== ""
            width: parent.width
            spacing: Theme.gap
            Field {
                id: real
                width: parent.width - unit.width - Theme.gap
                label: "Real length"
                placeholderText: "For example 12' 6\""
                onAccepted: scale.accept()
            }
            Picker {
                id: unit
                width: 80
                height: Theme.buttonHeight
                model: ["ft", "in", "yd", "m", "cm", "mm"]
                Accessible.name: "Unit"
                Tip { visible: unit.hovered; text: "Unit" }
            }
        }
        Picker {
            id: preset
            visible: scale.measured === ""
            width: parent.width
            height: Theme.buttonHeight
            model: backend.scalePresets
            Accessible.name: "Scale"
            Tip { visible: preset.hovered; text: "Scale" }
        }
        Text {
            visible: text !== ""
            width: parent.width
            text: scale.problem
            wrapMode: Text.Wrap
            color: Theme.danger
            font.pixelSize: Theme.noteText
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: scale.close() },
            TextButton {
                text: "Set"
                primary: true
                onClicked: {
                    if (scale.measured) scale.accept()
                    else { backend.usePreset(preset.currentText); scale.close() }
                }
            }
        ]
    }

    Sheet {
        id: blank
        objectName: "newSheet"
        title: "New blank PDF"
        property bool landscape: false
        onOpened: {
            const last = backend.newChoice()
            paperSize.currentIndex = last.size
            landscape = last.landscape
            pageTotal.text = "1"
            create.forceActiveFocus()
        }
        function accept() {
            backend.newDocument(paperSize.currentIndex, landscape, parseInt(pageTotal.text) || 1)
            close()
        }
        component Way: TextButton {
            id: way
            property bool chosen: false
            flat: true
            width: (blank.availableWidth - Theme.gap) / 2
            Accessible.checkable: true
            Accessible.checked: chosen
            Keys.onReturnPressed: blank.accept()
            Keys.onEnterPressed: blank.accept()
            background: Rectangle {
                radius: Theme.buttonRadius
                color: way.chosen || way.hovered ? Theme.hover : "transparent"
                border.width: way.chosen ? 2 : 1
                border.color: way.chosen ? Theme.accent : Theme.line
                FocusRing { control: way }
            }
        }
        Picker {
            id: paperSize
            objectName: "paperSize"
            width: parent.width
            model: backend.pageSizes
            Accessible.name: "Page size"
            // an open list takes Enter for itself
            Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else blank.accept() }
            Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else blank.accept() }
            Tip { visible: paperSize.hovered && !paperSize.popup.visible; text: "Page size" }
        }
        Row {
            width: parent.width
            spacing: Theme.gap
            Way { objectName: "portrait"; text: "Portrait"; chosen: !blank.landscape; onClicked: blank.landscape = false }
            Way { objectName: "landscape"; text: "Landscape"; chosen: blank.landscape; onClicked: blank.landscape = true }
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

    Connections {
        target: backend
        function onUnsavedQuestion(name) { unsaved.title = "Save changes to " + name + "?"; unsaved.open() }
        function onReplaceQuestion(text) { replace.message = text; replace.open() }
        function onPasswordNeeded(name, wrong) { password.title = "Password for " + name; password.wrong = wrong; password.open() }
        function onScaleRequested(measured) { scale.measured = measured; scale.open() }
        function onAboutToSwitch() { scale.close() }
    }
}
