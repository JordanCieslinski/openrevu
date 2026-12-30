import QtQuick
import QtQuick.Controls.Basic
import "."

Panel {
    id: side
    property real headerHeight: 40
    signal hideRequested()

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
        delegate: AbstractButton {
            id: row
            required property int index
            required property string number
            required property string title
            required property string thumb
            width: list.width
            height: 66
            focusPolicy: Qt.TabFocus
            hoverEnabled: true
            Accessible.role: Accessible.ListItem
            Accessible.name: (/^\d+$/.test(number) ? "Page " + number : number) + " " + title
            Component.onCompleted: backend.pageView.want_thumb(index)
            onThumbChanged: if (thumb === "") backend.pageView.want_thumb(index)
            onClicked: backend.pageView.go_to(index)
            Keys.onReturnPressed: clicked()
            TapHandler {
                acceptedButtons: Qt.RightButton
                onTapped: (point) => {
                    const at = row.mapToItem(side, point.position.x, point.position.y)
                    pageMenu.page = row.index
                    pageMenu.x = at.x
                    pageMenu.y = at.y
                    pageMenu.open()
                }
            }
            background: Rectangle {
                radius: Theme.rowRadius
                color: row.ListView.isCurrentItem || row.down ? Theme.hover : row.hovered ? Theme.hover : "transparent"
                FocusRing { control: row }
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
            Tip { visible: (row.visualFocus || row.hovered) && !pageMenu.visible; text: "Go to " + row.Accessible.name; x: row.width }
        }
    }

    // What can be done to the page that was right-clicked.
    Popup {
        id: pageMenu
        objectName: "pageMenu"
        property int page: 0
        width: 230
        padding: Theme.half
        margins: Theme.gap              // kept inside the window
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: Panel { fill: Theme.panelSolid }
        function turn(page, degrees) { close(); backend.rotatePages(page, degrees) }
        contentItem: Column {
            MenuRow { width: parent.width; text: "Rotate this page left"; onClicked: pageMenu.turn(pageMenu.page, -90) }
            MenuRow { width: parent.width; text: "Rotate this page right"; onClicked: pageMenu.turn(pageMenu.page, 90) }
            MenuRow { width: parent.width; text: "Turn this page upside down"; onClicked: pageMenu.turn(pageMenu.page, 180) }
            Item {
                width: parent.width
                height: Theme.gap + 1
                Rectangle { y: Theme.half; x: Theme.gap; width: parent.width - 2 * Theme.gap; height: 1; color: Theme.line }
            }
            MenuRow { width: parent.width; text: "Rotate all pages left"; onClicked: pageMenu.turn(-1, -90) }
            MenuRow { width: parent.width; text: "Rotate all pages right"; onClicked: pageMenu.turn(-1, 90) }
        }
    }
    Connections {
        target: backend
        function onSwitched() { pageMenu.close() }       // it was about the other document's page
    }
}
