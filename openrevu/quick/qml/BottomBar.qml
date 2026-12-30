import QtQuick
import QtQuick.Controls.Basic
import "."

// Where the reader is among the pages, and how large the page is shown.
Panel {
    id: bar
    signal finished()                   // the keys go back to the drawing
    // The width the window can give the bar. It is set from outside and must not depend on the bar's own size.
    property real room: 10000
    readonly property var view: backend.pageView
    readonly property int count: backend.pageCount
    readonly property int current: view.currentPage
    readonly property string label: (backend.subtitle, backend.pageLabel(current))      // renamed pages too

    readonly property int key: 30
    readonly property real fixed: 10 + 5 * key + 48 + ofText.width + 52 + 4 + 11           // all but first, last, slider
    // the slider gives way first, then first and last
    readonly property bool ends: room >= fixed + 2 * key + 90
    readonly property real sliderWidth: Math.min(220, room - fixed - (ends ? 2 * key : 0) - 8)
    readonly property bool slides: sliderWidth >= 80 && count > 1
    width: row.width + 10
    height: Theme.barHeight

    component KeyButton: IconButton { implicitWidth: bar.key }

    Row {
        id: row
        x: 5
        anchors.verticalCenter: parent.verticalCenter
        spacing: 1
        KeyButton {
            visible: bar.ends
            icon_: "firstPage"
            label: "First page"
            enabled: bar.current > 0
            onClicked: bar.view.go_to(0)
        }
        KeyButton {
            icon_: "previousPage"
            label: "Previous page"
            enabled: bar.current > 0
            onClicked: backend.run("previousPage")
        }
        Field {
            id: number
            objectName: "pageNumber"
            anchors.verticalCenter: parent.verticalCenter
            width: 48
            label: "Go to page"
            horizontalAlignment: TextInput.AlignHCenter
            leftPadding: 4
            rightPadding: 4
            selectByMouse: true
            function show() { text = bar.label; cursorPosition = 0 }
            Component.onCompleted: show()
            onActiveFocusChanged: activeFocus ? selectAll() : show()
            onAccepted: {
                backend.goToPage(text)
                bar.finished()
                show()
            }
            Keys.onEscapePressed: { bar.finished(); show() }
            Connections {
                target: bar
                function onLabelChanged() { if (!number.activeFocus) number.show() }
            }
        }
        Text {
            id: ofText
            objectName: "pageTotalText"
            anchors.verticalCenter: parent.verticalCenter
            leftPadding: 5
            rightPadding: 3
            text: "of " + bar.count
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
        KeyButton {
            icon_: "nextPage"
            label: "Next page"
            enabled: bar.current < bar.count - 1
            onClicked: backend.run("nextPage")
        }
        KeyButton {
            visible: bar.ends
            icon_: "lastPage"
            label: "Last page"
            enabled: bar.current < bar.count - 1
            onClicked: bar.view.go_to(bar.count - 1)
        }
        Slider {
            id: slider
            objectName: "pageSlider"
            visible: bar.slides
            anchors.verticalCenter: parent.verticalCenter
            width: bar.sliderWidth
            height: Theme.buttonHeight
            leftPadding: Theme.gap
            rightPadding: Theme.gap
            from: 1
            to: Math.max(1, bar.count)
            stepSize: 1
            snapMode: Slider.SnapAlways
            live: false                     // the pages passed over are not drawn
            focusPolicy: Qt.TabFocus
            Accessible.name: "Page"
            // where the handle is now, which `value` only says once it is let go
            readonly property int aimed: Math.round(from + position * (to - from))
            onMoved: if (!pressed) bar.view.go_to(Math.round(value) - 1)
            onPressedChanged: if (!pressed) bar.view.go_to(Math.round(value) - 1)
            Binding {
                target: slider
                property: "value"
                value: bar.current + 1
                when: !slider.pressed
                restoreMode: Binding.RestoreNone
            }
            background: Rectangle {
                x: slider.leftPadding
                y: (slider.height - height) / 2
                width: slider.availableWidth
                height: 4
                radius: 2
                color: Theme.press
                Rectangle { width: slider.visualPosition * parent.width; height: parent.height; radius: 2; color: Theme.accent }
            }
            handle: Rectangle {
                x: slider.leftPadding + slider.visualPosition * slider.availableWidth - width / 2
                y: (slider.height - height) / 2
                width: 14
                height: 14
                radius: 7
                color: Theme.panelSolid
                border.width: slider.visualFocus ? 2 : 1
                border.color: slider.visualFocus ? Theme.accent : Theme.soft
            }
            Tip {
                objectName: "sliderTip"
                delay: 0
                visible: slider.pressed
                text: {
                    const name = backend.pageLabel(slider.aimed - 1)
                    return name === String(slider.aimed) ? "Page " + name : name
                }
                x: slider.leftPadding + slider.visualPosition * slider.availableWidth - width / 2
                y: -height - Theme.gap
            }
        }
        Item { width: 4; height: 1 }
        KeyButton {
            icon_: "minus"
            label: "Zoom out"
            onClicked: backend.run("zoomOut")
        }
        TextButton {
            objectName: "zoomPercent"
            anchors.verticalCenter: parent.verticalCenter
            width: 52
            flat: true
            text: Math.round(bar.view.zoom * 100) + "%"
            hint: "Actual size"
            onClicked: backend.run("actualSize")
        }
        KeyButton {
            icon_: "plus"
            label: "Zoom in"
            onClicked: backend.run("zoomIn")
        }
        KeyButton {
            icon_: "fitPage"
            label: "Fit page"
            onClicked: backend.run("fitPage")
        }
    }
}
