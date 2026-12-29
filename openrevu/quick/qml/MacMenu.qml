import QtQuick
import QtQuick.Controls.Basic

// The native menu bar, loaded on macOS only.
MenuBar {
    id: bar
    Instantiator {
        model: ["File", "Edit", "View", "Tools"]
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
                    enabled: backend.hasDocument || !modelData.needsDocument
                    onTriggered: backend.run(modelData.id)
                }
                onObjectAdded: (index, object) => menu.insertAction(index, object)
                onObjectRemoved: (index, object) => menu.removeAction(object)
            }
        }
        onObjectAdded: (index, object) => bar.insertMenu(index, object)
        onObjectRemoved: (index, object) => bar.removeMenu(object)
    }
}
