import QtQuick
import QtQuick.Controls.Basic
import "."

Popup {
    id: menu
    padding: Theme.half
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
    width: 260
    readonly property var shown: backend.commands.filter(c => c.menu !== "Tools" || c.id === "scale")
                                 .filter(c => c.id !== "delete" && c.id !== "duplicate" && c.id !== "selectAll")
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
    background: Panel { fill: Theme.panelSolid }
    contentItem: ListView {
        implicitHeight: Math.min(contentHeight, menu.parent ? menu.parent.Window.height - 90 : 600)
        clip: true
        model: menu.shown
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { }
        delegate: Item {
            required property var modelData
            required property int index
            readonly property bool divided: index > 0 && menu.shown[index - 1].menu !== modelData.menu
            width: ListView.view.width
            height: row.height + (divided ? Theme.gap + 1 : 0)
            Rectangle { visible: parent.divided; y: Theme.half; x: Theme.gap; width: parent.width - 2 * Theme.gap; height: 1; color: Theme.line }
            MenuRow {
                id: row
                anchors.bottom: parent.bottom
                width: parent.width
                height: 26
                text: modelData.title
                detail: Qt.platform.os === "osx" ? modelData.shortcut.replace("Ctrl", "Cmd").replace("Meta", "Ctrl")
                                                 : modelData.shortcut
                enabled: backend.hasDocument || !modelData.needsDocument
                onClicked: { menu.close(); backend.run(modelData.id) }
            }
        }
    }
}
