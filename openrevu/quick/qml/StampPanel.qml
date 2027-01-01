import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

// The stamps: the person's own folder, read again each time this opens, then the built-in ones.
Popup {
    id: panel
    objectName: "stampPanel"
    width: 300
    padding: Theme.half
    margins: Theme.gap
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
    background: Panel { fill: Theme.panelSolid }
    onAboutToShow: { backend.stamps.refresh(); list.positionViewAtBeginning() }

    property real room: 600          // the window's height below the panel

    FolderDialog {
        id: folderDialog
        title: "Choose the folder your stamps are in"
        currentFolder: backend.stamps.folderUrl
        onAccepted: { backend.stamps.setFolder(selectedFolder); panel.open() }
    }

    contentItem: Column {
        spacing: Theme.half
        StampList {
            id: list
            objectName: "stampList"
            width: parent.width
            implicitHeight: Math.min(contentHeight, panel.room - footer.height - 4 * Theme.gap)
            onPicked: (key) => { if (backend.stamps.choose(key)) panel.close() }
        }
        Column {
            id: footer
            width: parent.width
            spacing: Theme.half
            Rectangle { width: parent.width; height: 1; color: Theme.line }
            Text {
                x: Theme.gap
                width: parent.width - 2 * Theme.gap
                elide: Text.ElideMiddle
                text: backend.stamps.folder
                color: Theme.soft
                font.pixelSize: Theme.smallText
            }
            Row {
                spacing: Theme.gap
                x: Theme.gap
                TextButton { objectName: "chooseFolder"; text: "Choose folder…"; onClicked: { panel.close(); folderDialog.open() } }
                TextButton { text: "Open folder"; hint: "Show the folder, to put stamps in it"; onClicked: { panel.close(); backend.stamps.openFolder() } }
            }
        }
    }
}
