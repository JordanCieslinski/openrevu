import QtQuick
import QtQuick.Controls.Basic

// The native menu bar, loaded on macOS only.
MenuBar {
    id: bar
    property bool typing: false              // a text field has the keys: it keeps the single letters and Copy
    property bool busy: false                // a question is open: nothing else may change the document
    function keptForText(command) {
        return command.shortcut !== "" && (!/^(Ctrl|Meta)/.test(command.shortcut)
                                           || ["cut", "copy", "paste", "selectAll", "undo", "redo"].indexOf(command.id) >= 0)
    }
    Instantiator {
        model: ["File", "Edit", "View", "Page", "Tools", "Help"]
        delegate: Menu {
            id: menu
            required property string modelData
            title: modelData
            Instantiator {
                model: backend.commands.filter(c => c.menu === menu.modelData)
                delegate: Action {
                    required property var modelData
                    text: modelData.title
                    shortcut: modelData.shortcut
                    enabled: !bar.busy && (backend.hasDocument || !modelData.needsDocument)
                             && !(bar.typing && bar.keptForText(modelData))
                    checkable: modelData.id === "claude"
                    onTriggered: {
                        backend.run(modelData.id)
                        checked = Qt.binding(() => checkable && backend.claude.on)   // the switch may have failed
                    }
                    Component.onCompleted: checked = Qt.binding(() => checkable && backend.claude.on)
                }
                onObjectAdded: (index, object) => menu.insertAction(index, object)
                onObjectRemoved: (index, object) => menu.removeAction(object)
            }
        }
        onObjectAdded: (index, object) => bar.insertMenu(index, object)
        onObjectRemoved: (index, object) => bar.removeMenu(object)
    }
}
