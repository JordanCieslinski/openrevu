import QtQuick
import "."

// The blue strip under the tabs: offers a new version, asks, then shows how far it is.
Rectangle {
    id: banner
    objectName: "updateBanner"
    readonly property var updates: backend.updates
    property bool asking: false
    readonly property bool wanted: updates.offered || updates.working || updates.ready
    readonly property bool resting: !updates.working && !updates.ready && !updates.failed
    visible: wanted
    height: wanted ? Theme.bannerHeight : 0
    color: Theme.accentFill
    onWantedChanged: asking = false

    MouseArea { anchors.fill: parent }          // a click on it is not one on the drawing below
    Text {
        objectName: "updateText"
        anchors.left: parent.left
        anchors.leftMargin: Theme.edge
        anchors.right: buttons.left
        anchors.rightMargin: Theme.gap
        anchors.verticalCenter: parent.verticalCenter
        elide: Text.ElideRight
        text: !banner.resting ? banner.updates.status
              : banner.asking ? "Download and install " + banner.updates.available + "? OpenRevu restarts by itself, and asks about unsaved changes first."
              : "Update available: OpenRevu " + banner.updates.available
        color: Theme.accentInk
        font.pixelSize: Theme.bodyText
        font.weight: Font.DemiBold
        Accessible.role: Accessible.AlertMessage
        Accessible.name: text
    }
    Row {
        id: buttons
        anchors.right: parent.right
        anchors.rightMargin: Theme.edge
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.gap
        TextButton {
            objectName: "updateLater"
            height: 28
            visible: !banner.updates.working && !banner.updates.ready && (banner.asking || banner.updates.failed)
            flat: true
            textColor: Theme.accentInk
            text: "Later"
            onClicked: { banner.asking = false; banner.updates.later() }
        }
        TextButton {
            objectName: "updateGo"
            height: 28
            visible: !banner.updates.working
            onColor: true
            text: banner.updates.ready ? "Restart" : banner.updates.failed ? "Try Again" : banner.asking ? "Download" : "Update"
            onClicked: {
                if (banner.resting && !banner.asking) banner.asking = true
                else banner.updates.install()
            }
        }
    }
    Rectangle {                                 // how far the download is
        anchors.bottom: parent.bottom
        height: 3
        width: parent.width * banner.updates.progress / 100
        visible: banner.updates.working
        color: Theme.accentInk
        opacity: 0.7
    }
}
