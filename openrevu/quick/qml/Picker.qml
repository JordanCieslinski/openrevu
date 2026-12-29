import QtQuick
import QtQuick.Controls.Basic
import "."

// A drop-down list in the app's own colours.
ComboBox {
    id: picker
    height: Theme.buttonHeight
    leftPadding: Theme.gap + Theme.half
    rightPadding: 28
    font.pixelSize: Theme.bodyText
    background: Rectangle {
        radius: Theme.rowRadius
        color: picker.hovered ? Theme.hover : Theme.field
        border.width: 1
        border.color: Theme.line
        FocusRing { control: picker }
    }
    contentItem: Text {
        text: picker.displayText
        color: Theme.ink
        font: picker.font
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    indicator: Text {
        x: picker.width - width - Theme.gap
        anchors.verticalCenter: parent.verticalCenter
        text: "\u2304"
        color: Theme.soft
        font.pixelSize: Theme.titleText
    }
    delegate: MenuRow {
        required property var modelData
        required property int index
        width: picker.popup.availableWidth
        text: modelData
        checked_: picker.highlightedIndex === index
        onClicked: { picker.currentIndex = index; picker.activated(index); picker.popup.close() }
    }
    popup: Popup {
        y: picker.height + Theme.half
        width: Math.max(picker.width, 120)
        height: Math.min(contentHeight + 2 * padding, 280)
        padding: Theme.half
        background: Panel { fill: Theme.panelSolid }
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: picker.delegateModel
            currentIndex: picker.highlightedIndex
            ScrollBar.vertical: ScrollBar { }
        }
    }
}
