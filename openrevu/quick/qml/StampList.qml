import QtQuick
import QtQuick.Controls.Basic
import "."

// The stamps, with their pictures: the person's own, then the built-in ones.
ListView {
    id: list
    property string chosen: ""           // the key of the row shown as picked
    property string rowPrefix: ""        // for the names of the rows, where two lists exist
    signal picked(string key, string source, string name)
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
            objectName: list.rowPrefix + entry.key
            visible: !entry.isHeading
            enabled: entry.source !== ""
            anchors.fill: parent
            focusPolicy: Qt.TabFocus
            hoverEnabled: true
            Accessible.role: Accessible.Button
            Accessible.name: entry.name
            Accessible.selected: list.chosen === entry.key
            Accessible.onPressAction: row.clicked()
            Keys.onReturnPressed: row.clicked()
            Keys.onEnterPressed: row.clicked()
            onClicked: list.picked(entry.key, entry.source, entry.name)
            background: Rectangle {
                radius: Theme.rowRadius
                color: row.down ? Theme.press : list.chosen === entry.key ? Theme.marquee : row.hovered ? Theme.hover : "transparent"
                border.width: list.chosen === entry.key ? 1.5 : 0
                border.color: Theme.accent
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
