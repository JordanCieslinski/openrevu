import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Window
import "."

ApplicationWindow {
    id: window
    width: 1440
    height: 900
    minimumWidth: 800
    minimumHeight: 560
    visible: true
    // Content runs under the title bar; the system keeps drawing its own window buttons.
    // On Windows the title text and icon would be drawn over the sidebar, so only the three buttons are asked for.
    flags: Qt.Window | Qt.ExpandedClientAreaHint | Qt.NoTitleBarBackgroundHint
           | (Qt.platform.os === "windows" ? Qt.CustomizeWindowHint | Qt.WindowMinimizeButtonHint
                                             | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint : 0)
    title: backend.hasDocument ? backend.title + (backend.modified ? " — Edited" : "") : "OpenRevu"
    color: Theme.bg
    topPadding: 0
    leftPadding: 0
    rightPadding: 0
    bottomPadding: 0

    readonly property bool mac: Qt.platform.os === "osx"
    property bool sidebarShown: true
    property bool listShown: false
    property bool searchShown: false
    property bool closing: false
    readonly property bool sidebarVisible: sidebarShown && backend.hasDocument
    readonly property real safeTop: SafeArea.margins.top
    readonly property real safeLeft: SafeArea.margins.left
    readonly property real safeRight: SafeArea.margins.right
    // Windows draws its caption buttons at the top right, so our buttons start below them there.
    readonly property real rightTop: mac ? Math.max(Theme.edge, safeTop) : Math.max(Theme.edge, safeTop + Theme.half)
    readonly property bool typing: activeFocusItem !== null && (activeFocusItem instanceof TextInput || activeFocusItem instanceof TextEdit)

    Binding { target: Theme; property: "mode"; value: backend.appearance }
    Binding { target: Theme; property: "reducedMotion"; value: backend.reducedMotion }

    Component { id: macMenu; MacMenu { } }
    Component.onCompleted: if (mac) menuBar = macMenu.createObject(window)

    onClosing: (close) => {
        if (window.closing)
            return
        close.accepted = false
        backend.requestClose()
    }

    function insets() {
        const left = sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 3 * Theme.gap : 3 * Theme.gap
        const right = listShown ? Theme.listWidth + Theme.edge + 3 * Theme.gap : 3 * Theme.gap
        backend.pageView.set_insets(left, Math.max(78, rightTop + Theme.barHeight + 2 * Theme.gap), right, 3 * Theme.gap)
    }
    onSidebarVisibleChanged: { insets(); replaceInspector() }
    onListShownChanged: { insets(); backend.setMarkupsOpen(listShown); replaceInspector() }
    onRightTopChanged: insets()
    Timer { interval: 0; running: true; onTriggered: window.insets() }

    // The inspector goes where it does not cover the selection: its usual place, else the other side, else the
    // drawing moves over, and a selection too wide for that is moved down below a shortened inspector.
    property real inspectorX: width - Theme.inspectorWidth - Theme.edge
    property real inspectorRoom: 600
    function placeInspector() {
        const view = backend.pageView
        const iw = Theme.inspectorWidth, gap = Theme.gap
        const top = rightGroup.y + rightGroup.height + gap
        const right = window.width - iw - Theme.edge - (listShown ? Theme.listWidth + Theme.edge : window.safeRight)
        const left = (sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth : 0) + Theme.edge
        inspectorRoom = window.height - top - Theme.edge
        const b = backend.selectionBounds
        if (b.length !== 4) {
            inspectorX = right
            view.set_reserve(0)
            view.set_headroom(0)
            return
        }
        const x0 = b[0] * view.zoom - view.sx, x1 = x0 + b[2] * view.zoom
        const y0 = b[1] * view.zoom - view.sy, y1 = y0 + b[3] * view.zoom
        const height = Math.min(inspector.wanted, inspectorRoom)
        function clear(x) { return y1 < top - gap || y0 > top + height + gap || x1 < x - gap || x0 > x + iw + gap }
        if (clear(right)) {
            inspectorX = right
        } else if (clear(left)) {
            inspectorX = left
        } else if (x1 - x0 <= right - left - 2 * gap) {
            inspectorX = right
            view.set_reserve(window.width - right)
            view.scroll_by(x1 - right + 2 * gap, 0)
        } else {
            inspectorX = right
            const shortened = Math.max(160, Math.min(height, window.height - top - (y1 - y0) - 3 * gap))
            inspectorRoom = shortened
            view.set_headroom(window.height)
            view.scroll_by(0, y0 - (top + shortened + 2 * gap))
        }
    }
    function replaceInspector() { Qt.callLater(window.placeInspector) }
    onWidthChanged: replaceInspector()
    onHeightChanged: replaceInspector()
    Connections {
        target: backend
        function onSelectionChanged() { window.replaceInspector() }
        function onToolChanged() { window.searchShown = false }
        function onStateChanged() { if (!backend.hasDocument) window.listShown = false }
        function onMessage(text) { toast.text = text; toastTimer.restart() }
        function onUiRequest(name) {
            if (name === "open") dialogs.open()
            else if (name === "saveAs") dialogs.saveAs()
            else if (name === "saveCopy") dialogs.saveCopy(false)
            else if (name === "flattenCopy") dialogs.saveCopy(true)
            else if (name === "sidebar") window.sidebarShown = !window.sidebarShown
            else if (name === "markups") window.listShown = !window.listShown
            else if (name === "search") window.openSearch()
            else if (name === "close") { window.closing = true; Qt.callLater(window.close) }
        }
    }
    function openSearch() {
        searchShown = true
        search.start()
    }

    PageView {
        id: pages
        anchors.fill: parent
        focus: true
        visible: backend.hasDocument
        Keys.onPressed: (e) => {
            const view = backend.pageView
            if (e.key === Qt.Key_Space && !e.isAutoRepeat) spaceHeld = true
            else if (e.key === Qt.Key_PageDown) view.page_step(1)
            else if (e.key === Qt.Key_PageUp) view.page_step(-1)
            else if (e.key === Qt.Key_Down) view.smooth_scroll(0, 80)
            else if (e.key === Qt.Key_Up) view.smooth_scroll(0, -80)
            else if (e.key === Qt.Key_Right) view.smooth_scroll(80, 0)
            else if (e.key === Qt.Key_Left) view.smooth_scroll(-80, 0)
            else if (e.key === Qt.Key_Home) view.go_to(0)
            else if (e.key === Qt.Key_End) view.go_to(backend.pageCount - 1)
            else if (e.key === Qt.Key_Delete || e.key === Qt.Key_Backspace) backend.deleteSelection()
            else if (e.key === Qt.Key_Return || e.key === Qt.Key_Enter) backend.finish()
            else return
            e.accepted = true
        }
        Keys.onReleased: (e) => { if (e.key === Qt.Key_Space && !e.isAutoRepeat) spaceHeld = false }
        onActiveFocusChanged: if (!activeFocus) spaceHeld = false
    }

    DropArea {
        anchors.fill: parent
        onDropped: (drop) => { if (drop.hasUrls) { backend.openFile(drop.urls[0]); drop.accept() } }
    }

    // The strip where the title bar was still moves and maximizes the window.
    MouseArea {
        width: parent.width
        height: window.safeTop
        // started by the drag, not the press: a system move would swallow the double click
        DragHandler { target: null; onActiveChanged: if (active) window.startSystemMove() }
        onDoubleClicked: window.visibility === Window.Maximized ? window.showNormal() : window.showMaximized()
    }

    // --- nothing open ---
    Column {
        anchors.centerIn: parent
        visible: !backend.hasDocument
        spacing: 12
        TextButton {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Open"
            hint: "Open a PDF"
            primary: true
            width: 120
            focus: !backend.hasDocument
            onClicked: dialogs.open()
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "or drop a PDF here"
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
    }

    Sidebar {
        id: sidebar
        visible: x > -width
        x: window.sidebarVisible ? Theme.sidebarEdge : -width - Theme.shadowBlur
        y: Theme.sidebarEdge
        width: Theme.sidebarWidth
        height: window.height - 2 * Theme.sidebarEdge
        // room for the window buttons of macOS
        headerHeight: window.mac ? Math.max(40, window.safeTop + Theme.gap) : 36
        onHideRequested: window.sidebarShown = false
        Behavior on x { NumberAnimation { duration: Theme.normal; easing.type: Easing.OutCubic } }
    }

    // --- title ---
    Row {
        id: heading
        x: window.sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 2 * Theme.gap
                                 : Math.max(Theme.edge, window.safeLeft + (window.mac ? 80 : 0))
        y: window.rightTop
        height: Theme.barHeight
        spacing: Theme.gap
        visible: backend.hasDocument
        IconButton {
            anchors.verticalCenter: parent.verticalCenter
            visible: !window.sidebarShown
            icon_: "sidebar"
            label: "Show sidebar"
            onClicked: window.sidebarShown = true
        }
        Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            width: names.width + 2 * Theme.gap
            height: Theme.barHeight
            radius: Theme.rowRadius
            color: Qt.alpha(Theme.bg, 0.88)
            Column {
                id: names
                anchors.centerIn: parent
                width: Math.min(Math.ceil(Math.max(nameText.implicitWidth, detailText.implicitWidth)),
                                Math.max(80, toolbar.x - heading.x - 4 * Theme.gap))
                Text {
                    id: nameText
                    width: parent.width
                    text: backend.title + (backend.modified ? " •" : "")
                    color: Theme.ink
                    font.pixelSize: Theme.titleText
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Text {
                    id: detailText
                    width: parent.width
                    text: backend.subtitle
                    color: Theme.soft
                    font.pixelSize: Theme.smallText
                    elide: Text.ElideRight
                }
            }
        }
    }

    ToolBar {
        id: toolbar
        visible: backend.hasDocument
        x: Math.round(Math.max(window.sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 150 : 170,
                               Math.min((window.width - width) / 2 + (window.sidebarVisible ? 32 : 0),
                                        rightGroup.x - width - Theme.edge)))
        y: window.rightTop
        onMoreRequested: (from) => {
            moreMenu.parent = from
            moreMenu.x = (from.width - moreMenu.width) / 2
            moreMenu.y = from.height + Theme.edge
            moreMenu.visible ? moreMenu.close() : moreMenu.open()
        }
    }
    MoreMenu { id: moreMenu }

    Panel {
        id: rightGroup
        visible: backend.hasDocument
        width: rightRow.width + 10
        height: Theme.barHeight
        x: window.width - width - Theme.edge - window.safeRight
        y: window.rightTop
        Row {
            id: rightRow
            x: 5
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            IconButton {
                icon_: "search"
                label: "Search"
                hint: window.mac ? "Cmd+K" : "Ctrl+K"
                onClicked: window.searchShown ? window.searchShown = false : window.openSearch()
            }
            IconButton {
                icon_: "list"
                label: "Markups list"
                on: window.listShown
                onClicked: window.listShown = !window.listShown
            }
            IconButton {
                id: share
                icon_: "share"
                label: "Share"
                onClicked: shareMenu.visible ? shareMenu.close() : shareMenu.open()
                Popup {
                    id: shareMenu
                    x: share.width - width
                    y: share.height + Theme.edge
                    padding: Theme.half
                    focus: true
                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                    background: Panel { fill: Theme.panelSolid }
                    contentItem: Column {
                        MenuRow { width: 220; text: "Save a copy…"; onClicked: { shareMenu.close(); backend.run("saveCopy") } }
                        MenuRow { width: 220; text: "Save a flattened copy…"; onClicked: { shareMenu.close(); backend.run("flattenCopy") } }
                    }
                }
            }
        }
    }

    MarkupsPanel {
        id: marks
        visible: x < window.width
        x: window.listShown ? window.width - width - Theme.edge : window.width + Theme.shadowBlur
        y: rightGroup.y + rightGroup.height + Theme.gap
        width: Theme.listWidth
        height: window.height - y - Theme.edge
        onCloseRequested: window.listShown = false
        Behavior on x { NumberAnimation { duration: Theme.normal; easing.type: Easing.OutCubic } }
    }

    Inspector {
        id: inspector
        objectName: "inspector"
        visible: opacity > 0
        opacity: shown ? 1 : 0
        x: window.inspectorX
        y: rightGroup.y + rightGroup.height + Theme.gap
        maxHeight: window.inspectorRoom
        onWantedChanged: window.replaceInspector()
        Behavior on opacity { NumberAnimation { duration: Theme.fast; easing.type: Easing.OutCubic } }
    }

    SearchPanel {
        id: search
        visible: window.searchShown
        width: 480
        x: Math.round((window.width - width) / 2)
        y: toolbar.y + toolbar.height + Theme.gap
        z: 20
        onCloseRequested: { window.searchShown = false; pages.forceActiveFocus() }
    }

    Panel {
        width: toastText.width + 32
        height: toastText.height + 20
        x: Math.round((window.width - width) / 2)
        y: window.height - height - 24
        visible: toastTimer.running
        fill: Theme.panelSolid
        Text {
            id: toast
            visible: false
        }
        Text {
            id: toastText
            anchors.centerIn: parent
            width: Math.min(implicitWidth, 420)
            wrapMode: Text.Wrap
            text: toast.text
            color: Theme.ink
            font.pixelSize: Theme.bodyText
            Accessible.role: Accessible.AlertMessage
            Accessible.name: text
        }
        Timer { id: toastTimer; interval: Theme.toastTime }
    }

    Dialogs { id: dialogs }

    // --- keys ---
    Shortcut { sequences: ["Escape"]; enabled: !dialogs.busy && !window.typing; onActivated: {
            if (window.searchShown) window.searchShown = false
            else backend.escape()
        }
    }
    Instantiator {
        // macOS gets these from its menu bar.
        model: window.mac ? [] : backend.commands.filter(c => c.shortcut !== "")
        delegate: Shortcut {
            required property var modelData
            sequence: modelData.shortcut
            enabled: !dialogs.busy && (!window.typing || modelData.shortcut.indexOf("Ctrl") === 0)
            onActivated: backend.run(modelData.id)
        }
    }
    Shortcut { sequences: ["Ctrl+Y"]; enabled: !window.mac && !dialogs.busy; onActivated: backend.run("redo") }
}
