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
        ListView {
            id: list
            objectName: "stampList"
            width: parent.width
            implicitHeight: Math.min(contentHeight, panel.room - footer.height - 4 * Theme.gap)
            clip: true
            model: backend.stamps.model
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { }
            delegate: Item {
                id: entry
                required property string key
                required property string heading
                required property string name
                required property string source
                required property string problem
                required property string note
                readonly property bool isHeading: heading !== ""
                width: ListView.view.width
                height: isHeading ? 24 + (note ? noteText.implicitHeight + Theme.gap : 0) : 52

                Text {
                    visible: entry.isHeading
                    x: Theme.gap
                    y: 6
                    width: parent.width - 2 * Theme.gap
                    elide: Text.ElideRight
                    text: entry.heading
                    color: Theme.soft
                    font.pixelSize: Theme.smallText
                    font.weight: Font.DemiBold
                    Accessible.role: Accessible.Heading
                    Accessible.name: text
                }
                Text {
                    id: noteText
                    visible: entry.note !== ""
                    x: Theme.gap
                    y: 26
                    width: parent.width - 2 * Theme.gap
                    wrapMode: Text.Wrap
                    text: entry.note
                    color: Theme.soft
                    font.pixelSize: Theme.noteText
                }
                AbstractButton {
                    id: row
                    objectName: entry.key
                    visible: !entry.isHeading
                    enabled: entry.source !== ""
                    anchors.fill: parent
                    focusPolicy: Qt.TabFocus
                    hoverEnabled: true
                    Accessible.role: Accessible.Button
                    Accessible.name: entry.name
                    Accessible.onPressAction: row.clicked()
                    Keys.onReturnPressed: row.clicked()
                    Keys.onEnterPressed: row.clicked()
                    onClicked: if (backend.stamps.choose(entry.key)) panel.close()
                    background: Rectangle {
                        radius: Theme.rowRadius
                        color: row.down ? Theme.press : row.hovered ? Theme.hover : "transparent"
                        FocusRing { control: row }
                    }
                    contentItem: Item {
                        Rectangle {
                            id: sheet
                            x: Theme.gap
                            anchors.verticalCenter: parent.verticalCenter
                            width: 88
                            height: 42
                            radius: Theme.half
                            color: Theme.paper
                            border.color: Theme.line
                            Image {
                                anchors.fill: parent
                                anchors.margins: 3
                                source: entry.source
                                fillMode: Image.PreserveAspectFit
                                cache: false
                            }
                        }
                        Column {
                            anchors.left: sheet.right
                            anchors.leftMargin: Theme.gap
                            anchors.right: parent.right
                            anchors.rightMargin: Theme.gap
                            anchors.verticalCenter: parent.verticalCenter
                            Text {
                                width: parent.width
                                elide: Text.ElideMiddle
                                text: entry.name
                                color: entry.problem ? Theme.soft : Theme.ink
                                font.pixelSize: Theme.bodyText
                            }
                            Text {
                                visible: entry.source === ""
                                width: parent.width
                                elide: Text.ElideRight
                                text: entry.problem ? "Unreadable file" : "Reading…"
                                color: entry.problem ? Theme.danger : Theme.soft
                                font.pixelSize: Theme.smallText
                            }
                        }
                    }
                    Tip { visible: row.hovered && entry.problem !== ""; text: entry.problem }
                }
            }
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
