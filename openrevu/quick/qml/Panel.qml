import QtQuick
import QtQuick.Effects
import "."

// A floating surface. Near opaque rather than blurred: a blur would redraw every frame of a scroll.
Item {
    default property alias content: inner.data
    property color fill: Theme.panel

    RectangularShadow {
        anchors.fill: parent
        radius: Theme.panelRadius
        blur: Theme.shadowBlur
        offset.y: Theme.shadowOffset
        color: Theme.shadow
    }
    Rectangle {
        anchors.fill: parent
        radius: Theme.panelRadius
        color: parent.fill
        border.width: 1
        border.color: Theme.line
    }
    // Clicks and the wheel stop here instead of reaching the drawing below.
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        onWheel: (wheel) => wheel.accepted = true
    }
    Item {
        id: inner
        anchors.fill: parent
    }
}
