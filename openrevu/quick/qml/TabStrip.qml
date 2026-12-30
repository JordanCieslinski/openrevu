import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "."

// The strip along the top of the window: the system's buttons at one end, the open documents beside them.
Item {
    id: strip
    property real leftSpace: Theme.gap          // the traffic lights of macOS
    property real rightSpace: Theme.gap         // the caption buttons of Windows
    property real centre: height / 2
    signal openRequested()
    signal newRequested()
    signal moveRequested()                      // the window is being dragged by the bare strip
    onMoveRequested: strip.Window.window.startSystemMove()

    readonly property real room: width - leftSpace - rightSpace - 2 * Theme.tabHeight - Theme.half - 2 * Theme.gap
    readonly property real tabWidth: Math.floor(Math.max(Theme.tabMinWidth, Math.min(Theme.tabMaxWidth,
                                     room / Math.max(1, list.count) - Theme.half)))

    function reveal() { if (list.currentIndex >= 0) list.positionViewAtIndex(list.currentIndex, ListView.Contain) }
    onWidthChanged: Qt.callLater(reveal)

    Rectangle { anchors.fill: parent; color: Theme.strip }
    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }

    // Where there is no tab, the strip still moves and maximizes the window.
    MouseArea {
        id: bare
        anchors.fill: parent
        // started by the drag, not the press: a system move would swallow the double click
        // the handler also sees presses that land on a tab or a button above it
        DragHandler {
            target: null
            onActiveChanged: {
                const at = centroid.scenePressPosition
                if (active && strip.childAt(at.x, at.y) === bare) strip.moveRequested()
            }
        }
        onDoubleClicked: {
            const w = strip.Window.window
            w.visibility === Window.Maximized ? w.showNormal() : w.showMaximized()
        }
        onWheel: (wheel) => wheel.accepted = true
    }

    ListView {
        id: list
        objectName: "tabList"
        x: strip.leftSpace
        y: Math.max(0, Math.round(strip.centre - height / 2))
        width: Math.max(0, Math.min(strip.room, count * (strip.tabWidth + Theme.half) - Theme.half))
        height: Theme.tabHeight
        orientation: ListView.Horizontal
        spacing: Theme.half
        clip: true
        interactive: count * (strip.tabWidth + Theme.half) - Theme.half > width
        boundsBehavior: Flickable.StopAtBounds
        model: backend.tabRows
        currentIndex: backend.tabIndex
        highlightFollowsCurrentItem: false
        onCurrentIndexChanged: Qt.callLater(strip.reveal)
        onCountChanged: Qt.callLater(strip.reveal)
        Accessible.role: Accessible.PageTabList
        Accessible.name: "Open documents"

        delegate: AbstractButton {
            id: tab
            required property int index
            required property string name
            required property bool modified
            required property string path
            readonly property bool current: index === backend.tabIndex
            width: strip.tabWidth
            height: Theme.tabHeight
            focusPolicy: Qt.TabFocus
            hoverEnabled: true
            Accessible.role: Accessible.PageTab
            Accessible.name: name + (modified ? ", edited" : "")
            Keys.onReturnPressed: clicked()
            onClicked: backend.selectTab(index)
            TapHandler { acceptedButtons: Qt.MiddleButton; onTapped: backend.closeTab(tab.index) }
            background: Rectangle {
                radius: Theme.buttonRadius
                color: tab.current ? Theme.panelSolid : tab.hovered ? Theme.hover : "transparent"
                border.width: tab.current ? 1 : 0
                border.color: Theme.line
                FocusRing { control: tab }
            }
            contentItem: Item {
                Rectangle {
                    id: dot
                    objectName: "unsavedDot"
                    x: Theme.gap + 2
                    anchors.verticalCenter: parent.verticalCenter
                    visible: tab.modified
                    width: 6
                    height: 6
                    radius: 3
                    color: Theme.accent
                }
                Text {
                    anchors.left: parent.left
                    anchors.leftMargin: tab.modified ? dot.x + dot.width + Theme.half + 2 : Theme.gap + 2
                    anchors.right: shut.left
                    anchors.rightMargin: Theme.half
                    anchors.verticalCenter: parent.verticalCenter
                    text: tab.name
                    elide: Text.ElideRight
                    color: tab.current ? Theme.ink : Theme.soft
                    font.pixelSize: Theme.noteText
                    font.weight: tab.current ? Font.DemiBold : Font.Normal
                }
                AbstractButton {
                    id: shut
                    anchors.right: parent.right
                    anchors.rightMargin: Theme.half
                    anchors.verticalCenter: parent.verticalCenter
                    width: 18
                    height: 18
                    opacity: tab.current || tab.hovered || hovered || visualFocus ? 1 : 0
                    enabled: opacity > 0
                    focusPolicy: Qt.TabFocus
                    hoverEnabled: true
                    Accessible.role: Accessible.Button
                    Accessible.name: "Close " + tab.name
                    Keys.onReturnPressed: clicked()
                    onClicked: backend.closeTab(tab.index)
                    background: Rectangle {
                        radius: 5
                        color: shut.down ? Theme.press : shut.hovered ? Theme.hover : "transparent"
                        FocusRing { control: shut; radius: 5 }
                    }
                    contentItem: Item {
                        Icon { anchors.centerIn: parent; name: "close"; width: 12; height: 12; color: Theme.soft }
                    }
                }
            }
            Tip { visible: (tab.hovered && !shut.hovered) || tab.visualFocus; text: tab.path || tab.name; y: tab.height + Theme.gap }
        }
    }

    WheelHandler {
        target: null
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: (e) => {
            const d = e.pixelDelta.x || e.pixelDelta.y || (e.angleDelta.x || e.angleDelta.y) / 2
            list.contentX = Math.max(0, Math.min(list.contentX - d, list.contentWidth - list.width))
        }
    }

    IconButton {
        id: plus
        objectName: "newTab"
        x: list.count ? list.x + list.width + Theme.half : strip.leftSpace
        y: list.y
        width: Theme.tabHeight
        height: Theme.tabHeight
        icon_: "plus"
        label: "Open in a new tab"
        onClicked: strip.openRequested()
    }
    IconButton {
        objectName: "newBlank"
        x: plus.x + plus.width + Theme.half
        y: list.y
        width: Theme.tabHeight
        height: Theme.tabHeight
        icon_: "newFile"
        label: "New blank PDF"
        onClicked: strip.newRequested()
    }
}
