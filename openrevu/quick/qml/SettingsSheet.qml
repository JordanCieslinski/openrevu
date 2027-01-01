import QtQuick
import QtQuick.Controls.Basic
import "."

Sheet {
    id: sheet
    objectName: "settingsSheet"
    width: 440
    title: "Settings"
    Text { text: "Appearance"; color: Theme.soft; font.pixelSize: Theme.noteText }
    Row {
        spacing: Theme.gap
        Repeater {
            model: [["system", "Follow System"], ["light", "Light"], ["dark", "Dark"]]
            delegate: TextButton {
                required property var modelData
                text: modelData[1]
                primary: backend.appearance === modelData[0]
                onClicked: backend.appearance = modelData[0]
            }
        }
    }
    Rectangle { width: parent.width; height: 1; color: Theme.line }
    Item {
        width: parent.width
        height: Math.max(words.height, check.height)
        Column {
            id: words
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - check.width - Theme.gap
            spacing: 2
            Text {
                objectName: "settingsVersion"
                text: "Version " + backend.updates.version
                color: Theme.ink
                font.pixelSize: Theme.bodyText
            }
            Text {
                objectName: "settingsStatus"
                width: parent.width
                wrapMode: Text.Wrap
                text: backend.updates.status
                color: Theme.soft
                font.pixelSize: Theme.noteText
            }
        }
        TextButton {
            id: check
            objectName: "settingsCheck"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            readonly property bool found: backend.updates.available !== ""
            enabled: !backend.updates.checking && !backend.updates.working
            opacity: enabled ? 1 : 0.5
            text: backend.updates.ready ? "Restart" : found ? "Install" : "Check"
            onClicked: {
                if (!found) { backend.updates.check(); return }
                sheet.close()                   // the banner shows the rest
                backend.updates.install()
            }
        }
    }
    Rectangle { width: parent.width; height: 1; color: Theme.line }
    Text {
        objectName: "settingsLicense"
        width: parent.width
        wrapMode: Text.Wrap
        color: Theme.soft
        font.pixelSize: Theme.smallText
        text: "Free software under the GNU AGPL, version 3 or later. You may share and change it under that license. It comes "
              + "with no warranty. Copyright © Vineet Padia and contributors. This is a modified version, "
              + "first changed in December 2026, of the original OpenRevu: " + backend.updates.original
    }
    TextButton { link: true; text: "Source code"; onClicked: backend.updates.openSource() }
    buttons: [ TextButton { objectName: "settingsDone"; text: "Done"; primary: true; focus: true; onClicked: sheet.close() } ]
}
