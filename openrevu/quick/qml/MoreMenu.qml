import QtQuick
import QtQuick.Controls.Basic
import "."

Popup {
    id: menu
    padding: Theme.half
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
    width: 260
    // What is not already on screen. The search field lists every command.
    readonly property var sections: [
        ["File", ["new", "open", "save", "saveAs", "print", "closeTab", "claude", "settings"]],
        ["Page", ["insertBlank", "insertPdf", "cutPages", "copyPages", "pastePages", "deletePages", "pageLabels",
                  "stampPages", "flatten", "grayscale", "rotateLeft", "rotateRight", "rotateHalf", "rotateAllLeft",
                  "rotateAllRight", "scale"]],
        ["View", ["fitWidth", "fitPage", "actualSize", "zoomIn", "zoomOut"]],
        ["Appearance", ["appearanceSystem", "appearanceLight", "appearanceDark"]],
        ["Help", ["tour"]]
    ]
    readonly property var shown: {
        const rows = []
        for (const [section, ids] of sections) {
            rows.push({ "section": section })
            for (const id of ids)
                rows.push(backend.commands.find(c => c.id === id))
        }
        return rows
    }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic } }
    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
    background: Panel { fill: Theme.panelSolid }
    contentItem: ListView {
        // down to just above the window's edge, however far down the button is
        implicitHeight: Math.min(contentHeight, menu.parent ? menu.parent.Window.height - menu.y - 2 * menu.padding
                                                              - menu.parent.mapToItem(null, 0, 0).y - Theme.gap : 600)
        clip: true
        model: menu.shown
        cacheBuffer: 2000                      // every row: with rows of mixed height the end is otherwise a guess
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { }
        delegate: Item {
            id: entry
            required property var modelData
            required property int index
            readonly property bool heading: modelData.section !== undefined
            width: ListView.view.width
            height: !heading ? 26 : index > 0 ? 30 : 22
            Rectangle { visible: entry.heading && entry.index > 0; y: Theme.half; x: Theme.gap; width: parent.width - 2 * Theme.gap; height: 1; color: Theme.line }
            Text {
                visible: entry.heading
                x: Theme.gap
                anchors.bottom: parent.bottom
                anchors.bottomMargin: Theme.half
                text: entry.heading ? entry.modelData.section : ""
                color: Theme.soft
                font.pixelSize: Theme.smallText
                font.weight: Font.DemiBold
                Accessible.role: Accessible.Heading
                Accessible.name: text
            }
            Loader {
                anchors.fill: parent
                active: !entry.heading
                sourceComponent: MenuRow {
                    readonly property var command: entry.modelData
                    text: command.title.replace("Appearance: ", "")
                    detail: command.id === "claude" ? (backend.claude.on ? "✓" : "")
                            : command.id.startsWith("appearance")
                            ? (command.id.toLowerCase() === "appearance" + backend.appearance ? "✓" : "")
                            : Qt.platform.os === "osx" ? command.shortcut.replace("Ctrl", "Cmd").replace("Meta", "Ctrl")
                                                       : command.shortcut
                    enabled: backend.hasDocument || !command.needsDocument
                    onClicked: { menu.close(); backend.run(command.id) }
                }
            }
        }
    }
}
