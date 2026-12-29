import QtQuick
import QtQuick.Controls.Basic
import "."

Panel {
    id: bar
    signal moreRequested(Item from)
    width: row.width + 2 * 5
    height: Theme.barHeight

    readonly property var groups: [
        { "label": "Pan", "icon": "pan", "tools": [["pan", "Pan", "Shift+V"]] },
        { "label": "Select", "icon": "select", "tools": [["select", "Select", "V"]] },
        { "label": "Select Text", "icon": "textSelect", "tools": [["textSelect", "Select Text", "Shift+T"]] },
        { "label": "Pen", "icon": "pen", "tools": [["pen", "Pen", "P"]] },
        { "label": "Shapes", "icon": "rect", "tools": [["rectangle", "Rectangle", "R", "rect"], ["ellipse", "Ellipse", "E"],
            ["line", "Line", "L"], ["arrow", "Arrow", "A"], ["cloud", "Cloud", "C"], ["polygon", "Polygon", "G"]] },
        { "label": "Text", "icon": "text", "tools": [["text", "Text box", "T"], ["callout", "Callout", "O"],
            ["note", "Note", "N"], ["highlight", "Highlight", "H"]] },
        { "label": "Measure", "icon": "measure", "tools": [["length", "Length", "M"], ["area", "Area", "Shift+A"],
            ["perimeter", "Perimeter", "Shift+P"], ["count", "Count", "K"], ["calibrate", "Calibrate scale", "S"]] }
    ]

    Row {
        id: row
        x: 5
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
        Repeater {
            model: bar.groups
            delegate: IconButton {
                id: group
                required property var modelData
                readonly property var current: modelData.tools.find(t => t[0] === backend.tool)
                readonly property bool single: modelData.tools.length === 1
                icon_: current ? (current[3] || (single ? modelData.icon : current[0])) : modelData.icon
                label: current ? current[1] : modelData.label
                hint: single ? modelData.tools[0][2] : ""
                on: current !== undefined
                enabled: backend.hasDocument
                // a hairline between the tools that point and those that draw
                Rectangle {
                    visible: group.modelData.label === "Pen"
                    x: -(row.spacing + width) / 2       // in the middle of the gap
                    anchors.verticalCenter: parent.verticalCenter
                    width: visible ? 1 : 0
                    height: 20
                    color: Theme.line
                }

                onClicked: {
                    if (single)
                        backend.setTool(modelData.tools[0][0])
                    else
                        popover.visible ? popover.close() : popover.open()
                }
                Popup {
                    id: popover
                    x: (group.width - width) / 2
                    y: group.height + Theme.edge
                    padding: Theme.half
                    focus: true
                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.fast; easing.type: Easing.OutCubic } }
                    exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.fast } }
                    background: Panel { fill: Theme.panelSolid }
                    contentItem: Column {
                        Repeater {
                            model: group.modelData.tools
                            delegate: MenuRow {
                                required property var modelData
                                width: 184
                                text: modelData[1]
                                detail: modelData[2]
                                iconName: modelData[3] || modelData[0]
                                checked_: backend.tool === modelData[0]
                                onClicked: { popover.close(); backend.setTool(modelData[0]) }
                            }
                        }
                    }
                }
            }
        }
        IconButton {
            id: more
            icon_: "more"
            label: "More"
            onClicked: bar.moreRequested(more)
        }
    }
}
