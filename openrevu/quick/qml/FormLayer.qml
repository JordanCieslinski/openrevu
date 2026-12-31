import QtQuick
import QtQuick.Controls.Basic
import "."

// Over the drawing: the form field being filled in, and the one being placed or changed.
Item {
    id: sheet
    required property Item pages             // gets the keys back
    required property var view
    property real topSpace: 0
    property real leftSpace: 0
    property real rightSpace: 0
    readonly property var forms: backend ? backend.forms : null
    readonly property var held: forms ? forms.picked : ({ "shown": false, "panel": false })
    readonly property var filled: forms ? forms.active : ({ "active": false })

    function sx(x) { return x * view.zoom - view.sx }
    function sy(y) { return y * view.zoom - view.sy }
    function done() { forms.commit(); pages.forceActiveFocus() }
    function key(e) {
        if (e.key === Qt.Key_Tab) forms.step(1)
        else if (e.key === Qt.Key_Backtab) forms.step(-1)
        else if (e.key === Qt.Key_Escape) { forms.cancel(); pages.forceActiveFocus() }
        else return false
        return true
    }

    // --- filling in --- a new item for each field, so that nothing is left over from the last one
    Repeater {
        model: sheet.filled.active ? [sheet.filled] : []
        delegate: Item {
            id: filling
            required property var modelData
            readonly property int letters: Math.max(6, Math.round(modelData.size * sheet.view.zoom))
            readonly property int side: [TextInput.AlignLeft, TextInput.AlignHCenter, TextInput.AlignRight][modelData.align] || TextInput.AlignLeft
            x: sheet.sx(modelData.x)
            y: sheet.sy(modelData.y)
            width: modelData.w * sheet.view.zoom
            height: modelData.h * sheet.view.zoom
            Rectangle {
                anchors.fill: parent
                anchors.margins: -2
                color: filling.modelData.typed ? Theme.paper : "transparent"
                border.color: Theme.accent
                border.width: 2
                radius: 2
            }
            Loader {
                anchors.fill: parent
                sourceComponent: !filling.modelData.typed ? keys : filling.modelData.multiline ? many : one
            }
            Component {
                id: one
                TextInput {
                    objectName: "formText"
                    clip: true
                    leftPadding: 2 * sheet.view.zoom
                    rightPadding: 2 * sheet.view.zoom
                    verticalAlignment: TextInput.AlignVCenter
                    horizontalAlignment: filling.side
                    text: filling.modelData.text
                    maximumLength: filling.modelData.maxLength
                    echoMode: filling.modelData.password ? TextInput.Password : TextInput.Normal
                    font.family: Qt.platform.os === "osx" ? "Helvetica" : "Arial"
                    font.pixelSize: filling.letters
                    color: Theme.paperInk
                    selectionColor: Theme.accent
                    selectedTextColor: Theme.accentInk
                    selectByMouse: true
                    Accessible.name: filling.modelData.name
                    onTextChanged: sheet.forms.setText(text)
                    Component.onCompleted: { forceActiveFocus(); selectAll() }
                    Keys.onPressed: (e) => {
                        e.accepted = sheet.key(e)
                        if (!e.accepted && (e.key === Qt.Key_Return || e.key === Qt.Key_Enter)) { e.accepted = true; sheet.done() }
                    }
                }
            }
            Component {
                id: many
                TextArea {
                    objectName: "formText"
                    clip: true
                    padding: 2 * sheet.view.zoom
                    background: null
                    wrapMode: TextEdit.Wrap
                    horizontalAlignment: filling.side
                    text: filling.modelData.text
                    font.family: Qt.platform.os === "osx" ? "Helvetica" : "Arial"
                    font.pixelSize: filling.letters
                    color: Theme.paperInk
                    selectionColor: Theme.accent
                    selectedTextColor: Theme.accentInk
                    Accessible.name: filling.modelData.name
                    onTextChanged: sheet.forms.setText(text)
                    Component.onCompleted: { forceActiveFocus(); cursorPosition = length }
                    Keys.onPressed: (e) => { e.accepted = sheet.key(e) }
                }
            }
            Component {
                id: keys
                Item {
                    objectName: "formKeys"
                    Accessible.role: filling.modelData.toggle ? Accessible.CheckBox : Accessible.ComboBox
                    Accessible.name: filling.modelData.name
                    Component.onCompleted: forceActiveFocus()
                    Keys.onPressed: (e) => {
                        e.accepted = true
                        if (sheet.key(e))
                            return
                        const press = e.key === Qt.Key_Space || e.key === Qt.Key_Return || e.key === Qt.Key_Enter
                        if (filling.modelData.toggle && press) sheet.forms.toggle()
                        else if (!filling.modelData.toggle && press && rows.currentItem) rows.currentItem.clicked()
                        else if (!filling.modelData.toggle && e.key === Qt.Key_Down) rows.incrementCurrentIndex()
                        else if (!filling.modelData.toggle && e.key === Qt.Key_Up) rows.decrementCurrentIndex()
                        else e.accepted = false
                    }
                }
            }
            Panel {
                objectName: "formChoices"
                readonly property real below: sheet.height - (filling.y + filling.height) - 2 * Theme.gap
                visible: filling.modelData.choices.length > 0
                width: Math.max(180, filling.width)
                height: Math.min(rows.contentHeight + 2 * Theme.half, 280)
                y: height <= below || filling.y < height ? filling.height + Theme.half : -height - Theme.half
                fill: Theme.panelSolid
                ListView {
                    id: rows
                    anchors.fill: parent
                    anchors.margins: Theme.half
                    clip: true
                    model: filling.modelData.choices
                    currentIndex: Math.max(0, filling.modelData.choices.findIndex(c => c.on))
                    ScrollBar.vertical: ScrollBar { }
                    delegate: MenuRow {
                        required property var modelData
                        required property int index
                        width: ListView.view.width
                        text: modelData.label
                        detail: modelData.on ? "✓" : ""
                        checked_: ListView.isCurrentItem
                        onClicked: {
                            const forms = sheet.forms, pages = sheet.pages      // this row may be gone afterwards
                            forms.choose(modelData.value)
                            if (!forms.active.active) pages.forceActiveFocus()
                        }
                    }
                }
            }
        }
    }

    // --- placing and changing ---
    Rectangle {
        id: frame
        visible: sheet.held.shown
        x: visible ? sheet.sx(sheet.held.x) : 0
        y: visible ? sheet.sy(sheet.held.y) : 0
        width: visible ? sheet.held.w * sheet.view.zoom : 0
        height: visible ? sheet.held.h * sheet.view.zoom : 0
        color: Theme.marquee
        border.color: Theme.accent
        border.width: 1.5
        Repeater {
            model: sheet.held.panel ? [[0, 0], [.5, 0], [1, 0], [1, .5], [1, 1], [.5, 1], [0, 1], [0, .5]] : []
            delegate: Rectangle {
                required property var modelData
                x: modelData[0] * frame.width - width / 2
                y: modelData[1] * frame.height - height / 2
                width: Theme.handleSize
                height: width
                radius: 2
                color: Theme.paper
                border.color: Theme.accent
                border.width: 1.5
            }
        }
    }
    Panel {
        id: about
        objectName: "fieldPanel"
        visible: sheet.held.panel
        fill: Theme.panelSolid
        width: 260
        height: column.implicitHeight + 24
        readonly property real below: frame.y + frame.height + 12
        x: Math.round(Math.max(sheet.leftSpace + Theme.gap, Math.min(frame.x, sheet.width - sheet.rightSpace - width - Theme.gap)))
        y: Math.round(Math.max(sheet.topSpace + Theme.gap, below + height < sheet.height - 60 ? below : frame.y - height - 12))
        Column {
            id: column
            x: 12
            y: 12
            width: parent.width - 24
            spacing: Theme.gap
            Text { text: sheet.held.title || ""; color: Theme.ink; font.pixelSize: Theme.titleText; font.weight: Font.DemiBold }
            Text { text: "Name"; color: Theme.soft; font.pixelSize: Theme.noteText }
            Field {
                id: nameField
                objectName: "fieldName"
                property string value: sheet.held.name || ""
                width: parent.width
                label: "Field name"
                text: value
                onValueChanged: text = value
                onEditingFinished: if (text !== value) { sheet.forms.rename(text); text = Qt.binding(() => value) }
                onAccepted: sheet.pages.forceActiveFocus()
                Keys.onEscapePressed: { text = value; sheet.pages.forceActiveFocus() }
            }
            Text { visible: choicesField.visible; text: "Choices, with commas between"; color: Theme.soft; font.pixelSize: Theme.noteText }
            Field {
                id: choicesField
                objectName: "fieldChoices"
                property string value: sheet.held.choices || ""
                visible: sheet.held.choosing === true
                width: parent.width
                label: "Choices, with commas between"
                text: value
                onValueChanged: text = value
                onEditingFinished: if (text !== value) { sheet.forms.setChoices(text); text = Qt.binding(() => value) }
                onAccepted: sheet.pages.forceActiveFocus()
                Keys.onEscapePressed: { text = value; sheet.pages.forceActiveFocus() }
            }
            Row {
                spacing: Theme.gap
                TextButton {
                    objectName: "fieldLines"
                    visible: sheet.held.text === true
                    text: (sheet.held.multiline ? "✓ " : "") + "Several lines"
                    onClicked: sheet.forms.setMultiline(!sheet.held.multiline)
                }
                TextButton { objectName: "fieldDelete"; text: "Delete"; onClicked: { sheet.pages.forceActiveFocus(); sheet.forms.remove() } }
            }
        }
    }
}
