import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "."

Panel {
    id: bar
    signal moreRequested(Item from)
    // The width the window can give the bar. It is set from outside and must not depend on the bar's own size.
    property real room: 10000
    width: row.width + 2 * pad
    height: Theme.barHeight

    // [tool, name, key, icon]
    readonly property var groups: [
        { "id": "point", "label": "", "tools": [["pan", "Pan", "Shift+V", "pan"], ["select", "Select", "V", "select"],
            ["textSelect", "Select Text", "Shift+T", "textSelect"]] },
        { "id": "draw", "label": "Pen and highlight", "tools": [["pen", "Pen", "P", "pen"],
            ["highlight", "Highlight", "H", "highlight"]] },
        { "id": "shapes", "label": "Shapes", "tools": [["rectangle", "Rectangle", "R", "rect"],
            ["ellipse", "Ellipse", "E", "ellipse"], ["line", "Line", "L", "line"], ["arrow", "Arrow", "A", "arrow"],
            ["cloud", "Cloud", "C", "cloud"], ["polygon", "Polygon", "G", "polygon"]] },
        { "id": "text", "label": "Text and form", "tools": [["text", "Text box", "T", "text"],
            ["callout", "Callout", "O", "callout"], ["note", "Note", "N", "note"]],
            // one button with a list, or the bar would push out the sheet's size and scale at 1440 px
            "more": [["textField", "Form text field", "", "textField"],
            ["checkField", "Form check box", "", "checkField"], ["listField", "Form drop-down list", "", "listField"]] },
        { "id": "measure", "label": "Measure", "tools": [["length", "Length", "M", "length"],
            ["area", "Area", "Shift+A", "area"], ["perimeter", "Perimeter", "Shift+P", "perimeter"],
            ["count", "Count", "K", "count"], ["calibrate", "Calibrate scale", "S", "calibrate"],
            ["scale", "Set scale", "", "measure"]] }
    ]

    // --- fitting --- whole groups fold into one button, in this order, only as far as needed
    readonly property var foldOrder: ["shapes", "text", "draw", "measure"]
    readonly property int pad: 5
    // The keys give up a little width only where the bar would not fit with every group folded (the smallest window).
    readonly property int keyWidth: widthWith(foldOrder.length, 32) > room ? 28 : 32
    readonly property int keyGap: 1
    readonly property int arrowWidth: 11
    function ruleWidth(folds) { return folds < foldOrder.length ? 9 : 7 }
    // Worked out from the constants alone, so that folding can never change what it is decided from.
    function widthWith(folds, key) {
        const folded = foldOrder.slice(0, folds)
        let total = 2 * pad + 3 * key + (groups.length + 2) * ruleWidth(folds)      // stamp, snap and More
        for (const g of groups)
            total += folded.indexOf(g.id) >= 0 ? key + arrowWidth : (g.tools.length + (g.more ? 1 : 0)) * (key + keyGap) - keyGap
        return total
    }
    readonly property int folds: {
        let n = 0
        while (n < foldOrder.length && widthWith(n, keyWidth) > room)
            ++n
        return n
    }

    // --- the tool each folded button stands for: the one last used from its group ---
    property var lastUsed: ({ "draw": "pen", "shapes": "rectangle", "text": "text", "measure": "length" })
    function allOf(group) { return group.tools.concat(group.more || []) }
    function remember() {
        const g = groups.find(g => g.id !== "point" && allOf(g).some(t => t[0] === backend.tool))
        if (g && lastUsed[g.id] !== backend.tool)
            lastUsed = Object.assign({}, lastUsed, { [g.id]: backend.tool })
    }
    Component.onCompleted: remember()
    Connections {
        target: backend
        function onToolChanged() { bar.remember() }
    }

    // Where some groups are in the window, as [x, y, width, height]. It reads what moves them, so bindings follow.
    function part(ids) {
        if (!visible)
            return null
        const shown = Array.from({ length: groupRow.count }, (_, i) => groupRow.itemAt(i))
                           .filter(g => g && ids.indexOf(g.modelData.id) >= 0)
        const left = Math.min(...shown.map(g => g.x)), right = Math.max(...shown.map(g => g.x + g.width))
        return [x + row.x + left + ruleWidth(folds), y, right - left - ruleWidth(folds), height]
    }
    function morePart() { return visible ? [x + row.x + more.x, y, more.width, height] : null }
    function openStamps() { stampList.open() }
    // tools that stay in hand anyway
    function pointing(tool) { return tool.endsWith("Field") || groups[0].tools.some(t => t[0] === tool) }
    function choose(tool) {
        if (tool === "scale")                // a sheet, not a tool to keep in hand
            backend.run("scale")
        // choosing the kept tool again must not let go of it
        else if (!(backend.toolLocked === true && backend.tool === tool))
            backend.setTool(tool)
    }
    function keep(tool) {
        choose(tool)
        if (!pointing(tool) && tool !== "scale" && backend.lockTool)
            backend.lockTool(tool)
    }

    component KeyButton: IconButton {
        property var tool: ["", "", "", ""]
        implicitWidth: bar.keyWidth
        icon_: tool[3]
        label: tool[1]
        hint: tool[2]
        on: backend.tool === tool[0] || (tool[0] === "scale" && backend.tool === "scaleWindow")
        locked: on && backend.toolLocked === true
        note: !backend.lockTool || bar.pointing(tool[0]) || tool[0] === "scale" ? ""
              : locked ? "Kept until you choose another" : "Double-click to keep"
        enabled: backend.hasDocument
        onClicked: bar.choose(tool[0])
        onDoubleClicked: bar.keep(tool[0])
    }
    component Rule: Item {
        width: bar.ruleWidth(bar.folds)
        height: Theme.buttonHeight
        Rectangle { anchors.centerIn: parent; width: 1; height: 20; color: Theme.line }
    }
    component ToolList: Popup {
        id: list
        property var tools: []
        x: (parent.width - width) / 2
        y: parent.height + Theme.edge
        margins: Theme.gap              // stays inside the window
        padding: Theme.half
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic } }
        exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
        background: Panel { fill: Theme.panelSolid }
        contentItem: Column {
            Repeater {
                model: list.tools
                delegate: MenuRow {
                    required property var modelData
                    width: 184
                    text: modelData[1]
                    detail: modelData[2]
                    iconName: modelData[3]
                    checked_: backend.tool === modelData[0]
                    onClicked: { list.close(); bar.choose(modelData[0]) }
                }
            }
        }
    }
    component ArrowButton: AbstractButton {
        id: arrow
        property string label
        property bool opened: false     // its list says more than the tip would
        implicitWidth: bar.arrowWidth
        implicitHeight: Theme.buttonHeight
        focusPolicy: Qt.TabFocus
        hoverEnabled: true
        Accessible.role: Accessible.ButtonMenu
        Accessible.name: label
        Accessible.onPressAction: arrow.clicked()
        Keys.onReturnPressed: arrow.clicked()
        Keys.onEnterPressed: arrow.clicked()
        background: Rectangle {
            radius: Theme.half
            color: arrow.down ? Theme.press : arrow.hovered ? Theme.hover : "transparent"
            FocusRing { control: arrow }
        }
        contentItem: Item {
            Icon {
                anchors.centerIn: parent
                name: "chevron"
                color: Theme.soft
            }
        }
        Tip {
            visible: (arrow.hovered || arrow.visualFocus) && !arrow.opened
            text: arrow.label
            y: arrow.height + Theme.gap
        }
    }

    Row {
        id: row
        x: bar.pad
        anchors.verticalCenter: parent.verticalCenter
        Repeater {
            id: groupRow
            model: bar.groups
            delegate: Row {
                id: group
                required property var modelData
                required property int index
                readonly property bool folded: bar.foldOrder.slice(0, bar.folds).indexOf(modelData.id) >= 0
                readonly property var last: bar.allOf(modelData).find(t => t[0] === bar.lastUsed[modelData.id])
                                            || modelData.tools[0]
                onFoldedChanged: folded ? fieldList.close() : popover.close()

                Rule { visible: group.index > 0 }
                Row {
                    spacing: bar.keyGap
                    visible: !group.folded
                    Repeater {
                        model: group.modelData.tools
                        delegate: KeyButton {
                            required property var modelData
                            tool: modelData
                        }
                    }
                    IconButton {
                        id: fields
                        objectName: "formButton"
                        visible: group.modelData.more !== undefined
                        implicitWidth: bar.keyWidth
                        icon_: "textField"
                        label: "Form fields"
                        on: backend.tool.endsWith("Field")
                        enabled: backend.hasDocument
                        onClicked: fieldList.visible ? fieldList.close() : fieldList.open()
                        ToolList { id: fieldList; tools: group.modelData.more || [] }
                    }
                }
                KeyButton {
                    visible: group.folded
                    tool: group.last
                    onPressAndHold: popover.open()
                }
                ArrowButton {
                    id: opener
                    visible: group.folded
                    label: group.modelData.label + " tools"
                    enabled: backend.hasDocument
                    opened: popover.visible
                    onClicked: popover.visible ? popover.close() : popover.open()
                    ToolList { id: popover; tools: bar.allOf(group.modelData) }
                }
            }
        }
        Rule { }
        IconButton {
            id: stampButton
            objectName: "stampButton"
            implicitWidth: bar.keyWidth
            icon_: "stamp"
            label: "Stamp"
            hint: "Shift+S"
            on: backend.tool === "stamp"
            enabled: backend.hasDocument
            onClicked: stampList.visible ? stampList.close() : stampList.open()
            StampPanel {
                id: stampList
                x: (stampButton.width - width) / 2
                y: stampButton.height + Theme.edge
                room: stampButton.Window.height - bar.y - bar.height - Theme.edge
            }
        }
        Rule { }
        IconButton {
            implicitWidth: bar.keyWidth
            icon_: "snap"
            label: "Snap to drawing"
            hint: "F8"
            toggle: true
            on: backend.snapping === true
            enabled: backend.hasDocument
            onClicked: backend.run("snap")
        }
        Rule { }
        IconButton {
            id: more
            implicitWidth: bar.keyWidth
            icon_: "more"
            label: "More"
            onClicked: bar.moreRequested(more)
        }
    }
}
