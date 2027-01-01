import QtQuick
import QtQuick.Controls.Basic
import "."

// Shown only while something is selected.
Panel {
    id: insp
    readonly property var info: backend.selection
    readonly property bool shown: info.count !== undefined
    property bool more: false
    property real maxHeight: 600
    readonly property real wanted: column.implicitHeight + 36
    width: Theme.inspectorWidth
    height: Math.min(maxHeight, wanted)

    function pick(color) { return Qt.color(color) }
    function rgb(list) { return list.length >= 3 ? Qt.rgba(list[0], list[1], list[2], 1)
                                : list.length === 1 ? Qt.rgba(list[0], list[0], list[0], 1) : "transparent" }

    component Line_: Item {
        property alias name: caption.text
        default property alias content: holder.data
        property bool tall: false
        width: column.width
        height: Theme.rowHeight
        Rectangle { width: parent.width; height: 1; color: Theme.line }
        Text {
            id: caption
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.soft
            font.pixelSize: Theme.bodyText
        }
        Item {
            id: holder
            anchors.right: parent.right
            anchors.left: caption.right
            anchors.leftMargin: Theme.gap
            height: parent.height
        }
    }

    // A value edited where it is shown.
    component Value: TextInput {
        id: input
        property string value
        property string label
        signal committed(string text)
        anchors.fill: parent
        horizontalAlignment: TextInput.AlignRight
        verticalAlignment: TextInput.AlignVCenter
        clip: true
        text: value
        color: Theme.ink
        selectionColor: Theme.accent
        selectedTextColor: Theme.accentInk
        font.pixelSize: Theme.bodyText
        activeFocusOnTab: true
        selectByMouse: true
        Accessible.name: label
        Accessible.role: Accessible.EditableText
        onValueChanged: text = value
        onEditingFinished: if (text !== value) committed(text)
        Keys.onEscapePressed: { text = value; focus = false }
        onAccepted: focus = false
        Text {
            anchors.fill: parent
            visible: input.text === "" && !input.activeFocus
            text: "Add"
            color: Theme.soft
            font: input.font
            horizontalAlignment: Text.AlignRight
            verticalAlignment: Text.AlignVCenter
        }
        HoverHandler { id: hover; cursorShape: Qt.IBeamCursor }
        Tip { visible: hover.hovered && !input.activeFocus; text: "Edit " + input.label.toLowerCase() }
    }

    component Swatch: AbstractButton {
        id: swatch
        property color value
        property string label
        property string property_: "color"
        property string none                // the words for no colour at all, where that can be chosen
        anchors.right: parent ? parent.right : undefined
        anchors.verticalCenter: parent ? parent.verticalCenter : undefined
        implicitWidth: 20
        implicitHeight: 20
        focusPolicy: Qt.TabFocus
        Accessible.name: label
        Accessible.role: Accessible.Button
        Keys.onReturnPressed: clicked()
        onClicked: colors.open()
        hoverEnabled: true
        background: Rectangle {
            radius: width / 2
            color: swatch.value
            border.width: 1
            border.color: Theme.line
            FocusRing { control: swatch; radius: width / 2 }
            Rectangle {                     // struck through: there is no colour
                visible: swatch.value.a === 0
                anchors.centerIn: parent
                width: parent.width
                height: 1.5
                rotation: -45
                color: Theme.danger
            }
        }
        Tip { visible: swatch.hovered || swatch.visualFocus; text: "Change " + swatch.label.toLowerCase() }
        Popup {
            id: colors
            x: swatch.width - width
            y: swatch.height + Theme.gap
            padding: Theme.gap
            focus: true
            background: Panel { fill: Theme.panelSolid }
            contentItem: Column {
                spacing: Theme.gap
                TextButton {
                    objectName: "noColor"
                    visible: swatch.none !== ""
                    text: swatch.none
                    onClicked: { colors.close(); backend.setSelectionProperty(swatch.property_, []) }
                }
            Grid {
                columns: 4
                rowSpacing: Theme.gap
                columnSpacing: (156 - 4 * 22) / 3          // as wide as the row below
                Repeater {
                    model: Theme.swatches
                    delegate: AbstractButton {
                        id: chip
                        required property string modelData
                        implicitWidth: 22
                        implicitHeight: 22
                        focusPolicy: Qt.TabFocus
                        Accessible.name: swatch.label + " " + modelData
                        Accessible.role: Accessible.Button
                        Keys.onReturnPressed: clicked()
                        background: Rectangle {
                            radius: 11
                            color: chip.modelData
                            border.width: chip.visualFocus ? 2 : 1
                            border.color: chip.visualFocus ? Theme.accent : Theme.line
                        }
                        onClicked: {
                            const c = Qt.color(modelData)
                            colors.close()
                            backend.setSelectionProperty(swatch.property_, [c.r, c.g, c.b])
                        }
                        hoverEnabled: true
                        Tip { visible: chip.hovered; text: chip.modelData }
                    }
                }
            }
                MenuRow {
                    objectName: "dropper"
                    width: 156
                    iconName: "dropper"
                    text: "Pick from drawing"
                    onClicked: { colors.close(); backend.dropper.start(swatch.property_) }
                }
            }
        }
    }

    component Choice: AbstractButton {
        id: choice
        property var options: []
        property var labels: options
        property var value
        property string label
        property string property_
        property string shownText
        anchors.fill: parent
        focusPolicy: Qt.TabFocus
        hoverEnabled: true
        Accessible.name: label + " " + shownText
        Accessible.role: Accessible.ComboBox
        Keys.onReturnPressed: clicked()
        onClicked: menu.open()
        background: Item { FocusRing { control: choice } }
        contentItem: Text {
            text: choice.shownText
            color: Theme.ink
            font.pixelSize: Theme.bodyText
            horizontalAlignment: Text.AlignRight
            verticalAlignment: Text.AlignVCenter
        }
        Tip { visible: choice.hovered && !menu.visible; text: "Change " + choice.label.toLowerCase() }
        Popup {
            id: menu
            x: choice.width - width
            y: choice.height
            padding: Theme.half
            focus: true
            background: Panel { fill: Theme.panelSolid }
            contentItem: Column {
                Repeater {
                    model: choice.options.length
                    delegate: MenuRow {
                        required property int index
                        width: 170
                        text: choice.labels[index]
                        checked_: choice.value !== undefined && choice.value === choice.options[index]
                        onClicked: { menu.close(); backend.setSelectionProperty(choice.property_, choice.options[index]) }
                    }
                }
            }
        }
    }

    Flickable {
        id: scroller
        anchors.fill: parent
        anchors.margins: 18
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        // In the margin: over the rows it took the clicks meant for the right half of the color buttons.
        ScrollBar.vertical: ScrollBar {
            parent: scroller.parent
            anchors.left: scroller.right
            anchors.top: scroller.top
            anchors.bottom: scroller.bottom
        }

        Column {
            id: column
            width: parent.width
            Text {
                text: insp.info.kind || ""
                color: Theme.soft
                font.pixelSize: Theme.noteText
            }
            Text {
                visible: text !== ""
                width: parent.width
                text: insp.info.value || ""
                color: Theme.ink
                font.pixelSize: Theme.bigText
                font.weight: Font.DemiBold
                font.letterSpacing: -0.6
                fontSizeMode: Text.HorizontalFit
            }
            Text {
                visible: text !== ""
                text: insp.info.detail || ""
                color: Theme.soft
                font.pixelSize: Theme.noteText
            }
            Item { width: 1; height: 16 }
            Line_ {
                name: "Shown as"
                visible: (insp.info.formats || []).length > 0
                Choice {
                    objectName: "format"
                    label: "Shown as"
                    property_: "format"
                    options: (insp.info.formats || []).map(f => f.id)
                    labels: (insp.info.formats || []).map(f => f.text + (f.note ? "  (" + f.note + ")" : ""))
                    value: insp.info.format
                    shownText: ((insp.info.formats || []).find(f => f.id === insp.info.format) || {}).text
                               || insp.info.value || "Choose"
                }
            }
            Line_ {
                name: "Name"
                visible: insp.info.one === true
                Value {
                    label: "Name"
                    value: insp.info.subject || ""
                    onCommitted: (t) => backend.setSelectionProperty("subject", t)
                }
            }
            Line_ {
                name: "Color"
                Swatch { label: "Color"; value: insp.rgb(insp.info.color || []) }
            }
            readonly property var label_: insp.info.label || ({})
            Line_ {
                name: "Label color"
                visible: column.label_.font !== undefined
                Swatch {
                    objectName: "labelColor"
                    label: "Label color"; property_: "labelColor"; none: "Same as line"
                    value: insp.rgb(column.label_.color || [])
                }
            }
            Line_ {
                name: "Label font"
                visible: column.label_.font !== undefined
                Choice {
                    objectName: "labelFont"
                    label: "Label font"
                    property_: "labelFont"
                    options: ["helvetica", "times", "courier"]
                    labels: ["Helvetica", "Times", "Courier"]
                    value: column.label_.font
                    shownText: labels[options.indexOf(column.label_.font)] || ""
                }
            }
            Line_ {
                name: "Label size"
                visible: column.label_.font !== undefined
                Value {
                    objectName: "labelSize"
                    label: "Label size"
                    value: column.label_.size ? String(Math.round(column.label_.size * 100) / 100) + " pt" : ""
                    onCommitted: (t) => {
                        const v = parseFloat(t)
                        if (v >= 4 && v <= 288) backend.setSelectionProperty("labelSize", v)
                        else text = value
                    }
                }
            }
            Line_ {
                name: "Label bold"
                visible: column.label_.font !== undefined
                Choice {
                    objectName: "labelBold"
                    label: "Label bold"
                    property_: "labelBold"
                    options: [false, true]
                    labels: ["Off", "On"]
                    value: column.label_.bold
                    shownText: column.label_.bold ? "On" : "Off"
                }
            }
            Line_ {
                name: "Label box"
                visible: column.label_.font !== undefined
                Swatch {
                    objectName: "labelFill"
                    label: "Label box"; property_: "labelFill"; none: "None"
                    value: insp.rgb(column.label_.fill || [])
                }
            }
            Line_ {
                name: "Font size"
                visible: insp.info.fontSize > 0
                Item {
                    anchors.fill: parent
                    anchors.rightMargin: 24
                    Value {
                        objectName: "fontSize"
                        label: "Font size"
                        value: insp.shown && insp.info.fontSize > 0 ? String(Math.round(insp.info.fontSize * 100) / 100) + " pt" : ""
                        onCommitted: (t) => {
                            const v = parseFloat(t)
                            if (v >= 4 && v <= 288) backend.setSelectionProperty("fontsize", v)
                            else text = value
                        }
                    }
                }
                AbstractButton {
                    id: sizes
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 20
                    height: 24
                    focusPolicy: Qt.TabFocus
                    hoverEnabled: true
                    Accessible.role: Accessible.Button
                    Accessible.name: "Common font sizes"
                    Keys.onReturnPressed: clicked()
                    onClicked: sizeMenu.visible ? sizeMenu.close() : sizeMenu.open()
                    background: Rectangle {
                        radius: Theme.buttonRadius
                        color: sizes.hovered ? Theme.hover : "transparent"
                        FocusRing { control: sizes }
                    }
                    contentItem: Text {
                        text: "\u2304"
                        color: Theme.soft
                        font.pixelSize: Theme.titleText
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    Tip { visible: sizes.hovered && !sizeMenu.visible; text: "Common sizes" }
                    Popup {
                        id: sizeMenu
                        objectName: "fontSizeMenu"
                        x: sizes.width - width
                        y: sizes.height + Theme.half
                        padding: Theme.half
                        focus: true
                        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                        background: Panel { fill: Theme.panelSolid }
                        contentItem: Grid {
                            columns: 3
                            spacing: 2
                            Repeater {
                                model: insp.info.sizes || []
                                delegate: MenuRow {
                                    required property int modelData
                                    width: 52
                                    text: String(modelData)
                                    checked_: insp.info.fontSize === modelData
                                    onClicked: { sizeMenu.close(); backend.setSelectionProperty("fontsize", modelData) }
                                }
                            }
                        }
                    }
                }
            }
            Line_ {
                name: "Line width"
                visible: insp.info.hasWidth === true
                Value {
                    label: "Line width"
                    value: insp.shown ? String(Math.round(insp.info.width * 100) / 100) + " pt" : ""
                    onCommitted: (t) => {
                        const v = parseFloat(t)
                        if (v >= 0 && v <= 100) backend.setSelectionProperty("width", v)
                        else text = value
                    }
                }
            }
            Line_ {
                name: "Opacity"
                Value {
                    label: "Opacity"
                    value: insp.shown ? Math.round(insp.info.opacity * 100) + "%" : ""
                    onCommitted: (t) => {
                        const v = parseFloat(t)
                        if (v > 0 && v <= 100) backend.setSelectionProperty("opacity", v / 100)
                        else text = value
                    }
                }
            }
            Line_ {
                name: "Status"
                Choice {
                    label: "Status"
                    property_: "status"
                    options: insp.info.statuses || []
                    labels: (insp.info.statuses || []).map(s => s || "None")
                    shownText: insp.info.status || "None"
                }
            }
            Line_ {
                name: "Comment"
                visible: insp.more && insp.info.one === true
                Value {
                    label: "Comment"
                    value: insp.info.comment || ""
                    onCommitted: (t) => backend.setSelectionProperty("comment", t)
                }
            }
            Line_ {
                name: "Author"
                visible: insp.more && insp.info.one === true
                Value {
                    label: "Author"
                    value: insp.info.author || ""
                    onCommitted: (t) => backend.setSelectionProperty("author", t)
                }
            }
            Line_ {
                name: "Fill"
                visible: insp.more && insp.info.hasFill === true
                Swatch { objectName: "fill"; label: "Fill"; property_: "fill"; none: "None"; value: insp.rgb(insp.info.fill || []) }
            }
            Item {
                width: parent.width
                height: Theme.rowHeight
                Rectangle { width: parent.width; height: 1; color: Theme.line }
                TextButton {
                    anchors.verticalCenter: parent.verticalCenter
                    link: true
                    text: insp.more ? "Fewer options" : "More options"
                    onClicked: insp.more = !insp.more
                }
                TextButton {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    visible: insp.info.canDefault === true
                    link: true
                    text: "Set as Default"
                    hint: "New markups of this type will look like this one"
                    onClicked: backend.setAsDefault()
                }
            }
        }
    }
}
