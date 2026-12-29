import QtQuick
import QtQuick.Controls.Basic
import "."

// One field for text on the pages, markups, and commands.
Panel {
    id: panel
    signal closeRequested()
    height: 52 + (list.count ? Math.min(list.contentHeight, 360) + Theme.gap : 36)

    function start() {
        field.text = ""
        field.forceActiveFocus()
        backend.search("")
        list.currentIndex = 0
    }
    function choose(key) {
        closeRequested()
        backend.activateResult(key)
    }

    Icon { x: 18; y: 17; name: "search"; color: Theme.soft }
    TextInput {
        id: field
        x: 46
        y: 8
        width: parent.width - 64
        height: 36
        verticalAlignment: TextInput.AlignVCenter
        color: Theme.ink
        selectionColor: Theme.accent
        selectedTextColor: Theme.accentInk
        font.pixelSize: Theme.titleText
        clip: true
        selectByMouse: true
        Accessible.name: "Search pages, markups and commands"
        Accessible.role: Accessible.EditableText
        onTextEdited: { backend.search(text); list.currentIndex = 0 }
        Text {
            anchors.fill: parent
            visible: field.text === ""
            text: "Search text, markups and commands"
            color: Theme.soft
            font: field.font
            verticalAlignment: Text.AlignVCenter
        }
        Keys.onEscapePressed: panel.closeRequested()
        Keys.onDownPressed: list.incrementCurrentIndex()
        Keys.onUpPressed: list.decrementCurrentIndex()
        Keys.onReturnPressed: if (list.currentItem) panel.choose(list.currentItem.key)
        Keys.onEnterPressed: if (list.currentItem) panel.choose(list.currentItem.key)
    }
    Text {
        visible: list.count === 0
        x: 18
        y: 56
        text: "No results"
        color: Theme.soft
        font.pixelSize: Theme.bodyText
    }
    ListView {
        id: list
        x: Theme.gap
        y: 52
        width: parent.width - 2 * Theme.gap
        height: Math.min(contentHeight, 360)
        clip: true
        model: backend.searchResults
        boundsBehavior: Flickable.StopAtBounds
        section.property: "section"
        section.delegate: Text {
            required property string section
            leftPadding: Theme.gap
            topPadding: Theme.gap
            bottomPadding: Theme.half
            text: section
            color: Theme.soft
            font.pixelSize: Theme.smallText
        }
        ScrollBar.vertical: ScrollBar { }
        delegate: MenuRow {
            required property string key
            required property string title
            required property var model
            required property int index
            width: list.width
            text: title
            detail: model.detail
            checked_: ListView.isCurrentItem
            onClicked: panel.choose(key)
        }
    }
}
