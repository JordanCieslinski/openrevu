import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "."

Panel {
    id: side
    property real headerHeight: 40
    signal hideRequested()
    signal pageFocusLeft()              // the keys go back to the drawing
    onVisibleChanged: if (!visible) backend.pageTools.clear()

    // Ctrl+C, Ctrl+A and Delete are about pages only while the list itself has the keys.
    readonly property bool hasKeys: {
        let item = Window.activeFocusItem
        if (item === null || item instanceof TextInput)
            return false
        while (item !== null && item !== list)
            item = item.parent
        return item === list
    }
    onHasKeysChanged: backend.pageTools.focused = hasKeys

    Row {
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.margins: Theme.gap
        spacing: 2
        IconButton {
            icon_: "rotateLeft"
            label: "Rotate page left"
            hint: Qt.platform.os === "osx" ? "Cmd+L" : "Ctrl+L"
            onClicked: backend.run("rotateLeft")
        }
        IconButton {
            icon_: "rotateRight"
            label: "Rotate page right"
            hint: Qt.platform.os === "osx" ? "Cmd+R" : "Ctrl+R"
            onClicked: backend.run("rotateRight")
        }
    }
    IconButton {
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.gap
        icon_: "sidebar"
        label: "Hide sidebar"
        onClicked: side.hideRequested()
    }
    ListView {
        id: list
        anchors.fill: parent
        anchors.margins: Theme.edge
        anchors.topMargin: side.headerHeight + Theme.gap
        clip: true
        spacing: Theme.half
        cacheBuffer: 200
        boundsBehavior: Flickable.StopAtBounds
        model: backend.sheetModel
        currentIndex: backend.pageView.currentPage
        highlightFollowsCurrentItem: false
        onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
        ScrollBar.vertical: ScrollBar { }
        Accessible.role: Accessible.List
        Accessible.name: "Pages"
        keyNavigationEnabled: false
        Keys.onPressed: (e) => {
            if (!side.hasKeys)              // left over from the name being typed
                return
            const view = backend.pageView
            if (e.key === Qt.Key_Down || e.key === Qt.Key_Up)
                view.page_step(e.key === Qt.Key_Down ? 1 : -1)
            else if (e.key === Qt.Key_PageDown || e.key === Qt.Key_PageUp)
                view.page_step(e.key === Qt.Key_PageDown ? 1 : -1)
            else if (e.key === Qt.Key_Delete || e.key === Qt.Key_Backspace)
                backend.run("deletePages")
            else if (e.key === Qt.Key_X && (e.modifiers & Qt.ControlModifier))
                backend.run("cutPages")
            else if (e.key === Qt.Key_V && (e.modifiers & Qt.ControlModifier))
                backend.run("pastePages")
            else return
            e.accepted = true
        }
        delegate: AbstractButton {
            id: row
            required property int index
            required property string number
            required property string title
            required property string thumb
            readonly property bool picked: backend.pageTools.selected.indexOf(index) >= 0
            property bool renaming: false
            function finishRename(keep) {
                if (!renaming)
                    return
                const text = rename.text, page = index
                renaming = false
                list.forceActiveFocus()
                if (keep)
                    backend.pageTools.rename(page, text)
            }
            width: list.width
            height: 66
            focusPolicy: Qt.TabFocus
            hoverEnabled: true
            Accessible.role: Accessible.ListItem
            Accessible.selected: picked
            Accessible.name: (/^\d+$/.test(number) ? "Page " + number : number) + " " + title
            Component.onCompleted: backend.pageView.want_thumb(index)
            onThumbChanged: if (thumb === "") backend.pageView.want_thumb(index)
            onClicked: backend.pageTools.click(index, 0)
            Keys.onReturnPressed: clicked()
            background: Rectangle {
                radius: Theme.rowRadius
                color: row.picked ? Theme.marquee
                       : row.ListView.isCurrentItem || row.down || row.hovered ? Theme.hover : "transparent"
                border.width: row.picked ? 1.5 : 0
                border.color: Theme.accent
                FocusRing { control: row }
            }
            // over the button, which does not say which keys were held
            MouseArea {
                z: 1
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                // twice on the name: type another one in its place
                onDoubleClicked: (mouse) => {
                    if (mouse.button !== Qt.LeftButton || mouse.x < names.x + row.leftPadding)
                        return
                    row.renaming = true
                    rename.text = row.number
                    rename.forceActiveFocus()
                    rename.selectAll()
                }
                onClicked: (mouse) => {
                    list.forceActiveFocus()
                    if (mouse.button === Qt.RightButton) {
                        backend.pageTools.rightClick(row.index)
                        const at = mapToItem(side, mouse.x, mouse.y)
                        pageMenu.page = row.index
                        pageMenu.x = at.x
                        pageMenu.y = at.y
                        pageMenu.open()
                    } else {
                        backend.pageTools.click(row.index, mouse.modifiers)
                    }
                }
            }
            contentItem: Item {
                Item {
                    id: frame
                    x: Theme.gap
                    anchors.verticalCenter: parent.verticalCenter
                    width: 74
                    height: 50
                    // the paper has the shape of the page, so that a turned one is seen to be turned
                    Rectangle {
                        anchors.centerIn: parent
                        readonly property real shape: picture.implicitHeight > 1 ? picture.implicitWidth / picture.implicitHeight
                                                      : frame.width / frame.height
                        width: Math.round(Math.min(frame.width, frame.height * shape))
                        height: Math.round(Math.min(frame.height, frame.width / shape))
                        radius: Theme.thumbRadius
                        color: Theme.paper
                        border.color: Theme.paperEdge
                        border.width: 1
                        Image {
                            id: picture
                            anchors.fill: parent
                            anchors.margins: 1
                            source: row.thumb
                            fillMode: Image.PreserveAspectFit
                            mipmap: true
                            cache: false
                        }
                    }
                }
                Column {
                    id: names
                    visible: !row.renaming
                    anchors.left: frame.right
                    anchors.leftMargin: Theme.edge - 2
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    Text {
                        width: parent.width
                        text: /^\d+$/.test(row.number) ? "Page " + row.number : row.number
                        color: Theme.ink
                        font.pixelSize: Theme.bodyText
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                    }
                    Text {
                        width: parent.width
                        visible: text !== ""
                        text: row.title
                        color: Theme.soft
                        font.pixelSize: Theme.noteText
                        elide: Text.ElideRight
                    }
                }
            }
            Field {
                id: rename
                objectName: "rename"
                z: 2
                visible: row.renaming
                x: names.x + row.leftPadding
                anchors.verticalCenter: parent.verticalCenter
                width: row.width - x - Theme.gap
                label: "Page name"
                onAccepted: row.finishRename(true)
                onActiveFocusChanged: if (!activeFocus) row.finishRename(true)
                Keys.onEscapePressed: row.finishRename(false)
                Keys.onReturnPressed: row.finishRename(true)
                Keys.onEnterPressed: row.finishRename(true)
            }
            Tip { visible: (row.visualFocus || row.hovered) && !pageMenu.visible; text: "Go to " + row.Accessible.name; x: row.width }
        }
    }

    // Files let go of here are added to this document; anywhere else in the window opens them.
    DropArea {
        id: dropArea
        objectName: "pageDrop"
        anchors.fill: parent
        onEntered: (drag) => drag.accepted = drag.hasUrls
        onDropped: (drop) => {
            if (drop.hasUrls) {
                backend.pageTools.prepare(drop.urls, -1)
                drop.accept()
            }
        }
    }
    Rectangle {
        objectName: "dropHighlight"
        anchors.fill: parent
        visible: dropArea.containsDrag
        radius: Theme.panelRadius
        color: Theme.marquee
        border.color: Theme.accent
        border.width: 2
        Rectangle {
            anchors.centerIn: parent
            width: hint.width + 2 * Theme.edge
            height: hint.height + Theme.edge
            radius: Theme.rowRadius
            color: Theme.panelSolid
            Text {
                id: hint
                anchors.centerIn: parent
                text: "Add to this document"
                color: Theme.ink
                font.pixelSize: Theme.bodyText
                font.weight: Font.DemiBold
            }
        }
    }

    PageMenu {
        id: pageMenu
        objectName: "pageMenu"
    }
    Connections {
        target: backend
        function onSwitched() { pageMenu.close() }       // it was about the other document's page
    }
}
