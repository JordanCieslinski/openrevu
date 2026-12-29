import QtQuick
import QtQuick.Controls.Basic
import "."

Panel {
    id: side
    property real headerHeight: 40
    signal hideRequested()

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
            background: Rectangle {
                radius: Theme.rowRadius
                color: row.ListView.isCurrentItem || row.down ? Theme.hover : row.hovered ? Theme.hover : "transparent"
                FocusRing { control: row }
            }
            contentItem: Item {
                Rectangle {
                    id: frame
                    x: Theme.gap
                    anchors.verticalCenter: parent.verticalCenter
                    width: 74
                    height: 50
                    radius: Theme.thumbRadius
                    color: Theme.paper
                    border.color: Theme.paperEdge
                    border.width: 1
                    Image {
                        anchors.fill: parent
                        anchors.margins: Theme.half
                        source: row.thumb
                        fillMode: Image.PreserveAspectFit
                        mipmap: true
                        cache: false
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
            Tip { visible: row.visualFocus || row.hovered; text: "Go to " + row.Accessible.name; x: row.width }
        }
    }
}
