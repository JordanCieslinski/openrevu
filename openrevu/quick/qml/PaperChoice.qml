import QtQuick
import QtQuick.Controls.Basic
import "."

// A paper size, and which way round: used by New blank PDF and Insert Blank Page.
Column {
    id: paper
    property alias sizes: paperSize.model
    property alias index: paperSize.currentIndex
    property alias sizeName: paperSize.objectName
    property string wayName: ""                 // put before "portrait" and "landscape"
    property bool landscape: false
    property bool ways: true                    // false where the size says which way round it is
    signal accepted()
    spacing: Theme.gap

    component Way: TextButton {
        id: way
        property bool chosen: false
        flat: true
        width: (paper.width - Theme.gap) / 2
        Accessible.checkable: true
        Accessible.checked: chosen
        Keys.onReturnPressed: paper.accepted()
        Keys.onEnterPressed: paper.accepted()
        background: Rectangle {
            radius: Theme.buttonRadius
            color: way.chosen || way.hovered ? Theme.hover : "transparent"
            border.width: way.chosen ? 2 : 1
            border.color: way.chosen ? Theme.accent : Theme.line
            FocusRing { control: way }
        }
    }
    Picker {
        id: paperSize
        width: parent.width
        Accessible.name: "Page size"
        // an open list takes Enter for itself
        Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else paper.accepted() }
        Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else paper.accepted() }
        Tip { visible: paperSize.hovered && !paperSize.popup.visible; text: "Page size" }
    }
    Row {
        visible: paper.ways
        width: parent.width
        spacing: Theme.gap
        Way { objectName: paper.wayName + "portrait"; text: "Portrait"; chosen: !paper.landscape; onClicked: paper.landscape = false }
        Way { objectName: paper.wayName + "landscape"; text: "Landscape"; chosen: paper.landscape; onClicked: paper.landscape = true }
    }
}
