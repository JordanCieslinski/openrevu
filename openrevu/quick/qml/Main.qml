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

    readonly property bool mac: Qt.platform.os === "osx"         // the menu bar and the keys
    property bool macLayout: mac                                 // where the system's buttons are; tests force it
    property real forcedSafeTop: -1                              // and the height of its title bar
    property bool sidebarShown: true
    property bool listShown: false
    property bool searchShown: false
    property bool closing: false
    readonly property bool sidebarVisible: sidebarShown && backend.hasDocument
    readonly property real safeTop: forcedSafeTop >= 0 ? forcedSafeTop : SafeArea.margins.top
    readonly property real safeLeft: SafeArea.margins.left
    readonly property real safeRight: SafeArea.margins.right
    // Everything else starts below the strip that holds the tabs and the system's window buttons.
    readonly property real stripHeight: macLayout && safeTop > 0 ? safeTop + Theme.half
                                        : Math.max(Theme.stripHeight, safeTop)
    readonly property real contentTop: stripHeight + banner.height         // below the update banner, if it is there
    readonly property real barTop: contentTop + Theme.gap
    readonly property bool typing: activeFocusItem !== null && (activeFocusItem instanceof TextInput || activeFocusItem instanceof TextEdit)

    Binding { target: Theme; property: "mode"; value: backend.appearance }
    Binding { target: Theme; property: "reducedMotion"; value: backend.reducedMotion }

    Component { id: macMenu; MacMenu { } }
    Component.onCompleted: if (mac) menuBar = macMenu.createObject(window)
    Binding { target: window.menuBar; property: "typing"; value: window.typing; when: window.mac && window.menuBar !== null }
    Binding { target: window.menuBar; property: "busy"; value: dialogs.busy; when: window.mac && window.menuBar !== null }

    onClosing: (close) => {
        if (window.closing)
            return
        close.accepted = false
        backend.requestClose()
    }

    function insets() {
        const left = sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 3 * Theme.gap : 3 * Theme.gap
        const right = listShown ? Theme.listWidth + Theme.edge + 3 * Theme.gap : 3 * Theme.gap
        // room below, so the last page can be scrolled clear of undo and redo
        backend.pageView.set_insets(left, barTop + Theme.barHeight + 2 * Theme.gap, right,
                                    Theme.barHeight + Theme.edge + Theme.gap)
    }
    onSidebarVisibleChanged: { insets(); replaceInspector() }
    onListShownChanged: { insets(); backend.setMarkupsOpen(listShown); replaceInspector() }
    onBarTopChanged: { insets(); replaceInspector() }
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
        inspectorRoom = window.height - top - Theme.edge - window.barSpace
        const b = backend.selectionBounds
        if (b.length === 4 && backend.selectionPlaced) {
            // just placed: the page stays put; the inspector takes the clear side, or ends above the markup
            const x0 = b[0] * view.zoom - view.sx, x1 = x0 + b[2] * view.zoom
            const y0 = b[1] * view.zoom - view.sy
            const beside = (x) => x1 < x - gap || x0 > x + iw + gap
            inspectorX = beside(right) || !beside(left) ? right : left
            if (!beside(inspectorX) && y0 - top - gap >= 160)
                inspectorRoom = Math.min(inspectorRoom, y0 - top - gap)
            return
        }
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
        function onAboutToSwitch() { if (!sidebar.hasKeys) pages.forceActiveFocus() }   // the page list keeps them
        function onSwitched() { window.searchShown = false }       // its results were the other document's
        function onUiRequest(name) {
            if (name === "open") dialogs.open()
            else if (name === "new") dialogs.newBlank()
            else if (name === "saveAs") dialogs.saveAs()
            else if (name === "sidebar" && !backend.hasDocument) return
            else if (name === "saveCopy") dialogs.saveCopy(false)
            else if (name === "flattenCopy") dialogs.saveCopy(true)
            else if (name === "sidebar") window.sidebarShown = !window.sidebarShown
            else if (name === "markups") window.listShown = !window.listShown
            else if (name === "search") window.openSearch()
            else if (name === "claudeOn") dialogs.claudeConnection()
            else if (name === "settings") dialogs.showSettings()
            else if (name === "tour") window.tourWanted = true
            else if (name === "stamps") toolbar.openStamps()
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
        topSpace: window.barTop + Theme.barHeight
        leftSpace: window.sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth : 0
        rightSpace: window.listShown ? Theme.listWidth + Theme.edge : 0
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
        onDropped: (drop) => { if (drop.hasUrls) { backend.openFiles(drop.urls); drop.accept() } }
    }

    TabStrip {
        id: strip
        objectName: "tabStrip"
        z: 2
        width: parent.width
        height: window.stripHeight
        leftSpace: window.safeLeft + (window.macLayout && window.visibility !== Window.FullScreen ? 80 : Theme.gap)
        rightSpace: window.safeRight + (!window.macLayout && Qt.platform.os === "windows" ? 146 : Theme.gap)
        // level with the traffic lights, which sit in the middle of the title bar
        centre: window.macLayout && window.safeTop > 0 ? window.safeTop / 2 : height / 2
        onOpenRequested: dialogs.open()
        onNewRequested: backend.run("new")
    }
    UpdateBanner {
        id: banner
        z: 2
        y: window.stripHeight
        width: parent.width
    }
    // Traffic lights drawn for looking at the macOS layout on another system.
    Row {
        objectName: "fakeLights"
        visible: window.macLayout && !window.mac
        x: 13
        y: (window.safeTop > 0 ? window.safeTop : window.stripHeight) / 2 - 6
        z: 3
        spacing: 8
        Repeater {
            model: Theme.trafficLights
            delegate: Rectangle { required property string modelData; width: 12; height: 12; radius: 6; color: modelData }
        }
    }

    // --- nothing open ---
    Column {
        anchors.centerIn: parent
        visible: !backend.hasDocument
        spacing: 12
        Row {
            anchors.horizontalCenter: parent.horizontalCenter
            spacing: Theme.gap
            TextButton {
                text: "Open"
                hint: "Open a PDF or a picture"
                primary: true
                width: 120
                focus: !backend.hasDocument
                onClicked: dialogs.open()
            }
            TextButton {
                text: "New blank PDF"
                onClicked: backend.run("new")
            }
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "or drop PDFs and pictures here"
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
    }

    Sidebar {
        id: sidebar
        visible: x > -width
        x: window.sidebarVisible ? Theme.sidebarEdge : -width - Theme.shadowBlur
        y: window.contentTop + Theme.sidebarEdge
        width: Theme.sidebarWidth
        height: window.height - y - Theme.sidebarEdge
        headerHeight: 36
        onHideRequested: window.sidebarShown = false
        Behavior on x { NumberAnimation { duration: Theme.normal; easing.type: Easing.OutCubic } }
    }

    // --- where the reader is --- (the name is on the tab)
    Row {
        id: heading
        x: window.sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 2 * Theme.gap
                                 : window.safeLeft + Theme.edge
        y: window.barTop
        height: Theme.barHeight
        spacing: Theme.gap
        visible: backend.hasDocument
        readonly property real buttonSpace: window.sidebarShown ? 0 : Theme.buttonWidth + Theme.gap
        readonly property bool fits: Math.ceil(detailText.implicitWidth) + 2 * Theme.gap
                                     <= rightGroup.x - toolbar.width - 2 * Theme.gap - x - buttonSpace
        IconButton {
            anchors.verticalCenter: parent.verticalCenter
            visible: !window.sidebarShown
            icon_: "sidebar"
            label: "Show sidebar"
            onClicked: window.sidebarShown = true
        }
        Rectangle {
            anchors.verticalCenter: parent.verticalCenter
            visible: heading.fits
            width: Math.ceil(detailText.implicitWidth) + 2 * Theme.gap
            height: Theme.buttonHeight
            radius: Theme.rowRadius
            color: Qt.alpha(Theme.bg, 0.88)
            Text {
                id: detailText
                objectName: "detailText"
                anchors.centerIn: parent
                text: backend.subtitle
                color: Theme.soft
                font.pixelSize: Theme.noteText
            }
        }
    }

    ToolBar {
        id: toolbar
        objectName: "toolbar"
        visible: backend.hasDocument
        room: rightGroup.x - Theme.gap - heading.x - heading.buttonSpace
        x: Math.round(Math.max(heading.x + (window.sidebarShown && !heading.fits ? 0 : heading.width + Theme.gap),
                               Math.min((window.width - width) / 2 + (window.sidebarVisible ? 32 : 0),
                                        rightGroup.x - width - Theme.gap)))
        y: window.barTop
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
        objectName: "rightGroup"
        visible: backend.hasDocument
        width: rightRow.width + 10
        height: Theme.barHeight
        x: window.width - width - Theme.edge - window.safeRight
        y: window.barTop
        Row {
            id: rightRow
            x: 5
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            IconButton {
                icon_: "search"
                label: "Search"
                hint: window.macLayout ? "Cmd+K" : "Ctrl+K"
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

    // Undo and redo keep to their own corner, out of the way of the tools.
    Panel {
        id: history
        objectName: "history"
        visible: backend.hasDocument
        width: historyRow.width + 10
        height: Theme.barHeight
        x: window.sidebarVisible ? Theme.sidebarEdge + Theme.sidebarWidth + 2 * Theme.gap
                                 : window.safeLeft + Theme.edge
        y: window.height - height - Theme.edge
        Row {
            id: historyRow
            x: 5
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            IconButton {
                icon_: "undo"
                label: "Undo"
                hint: window.macLayout ? "Cmd+Z" : "Ctrl+Z"
                enabled: backend.canUndo
                onClicked: backend.run("undo")
            }
            IconButton {
                icon_: "redo"
                label: "Redo"
                hint: window.macLayout ? "Cmd+Shift+Z" : "Ctrl+Shift+Z"
                enabled: backend.canRedo
                onClicked: backend.run("redo")
            }
        }
    }

    ClaudeBadge {
        id: claudeBadge
        x: window.width - width - Theme.edge - window.safeRight
        y: window.height - height - Theme.edge
        // a narrow window needs the room for the pages and zoom
        compact: backend.hasDocument && window.width - Theme.edge - window.safeRight
                 - fullWidth - Theme.gap - bottomBar.least < bottomBar.fixed
        onClicked: dialogs.claudeConnection()
    }
    // Pages and zoom: centred under the drawing, or as near as Undo, Redo and the AI badge allow.
    BottomBar {
        id: bottomBar
        objectName: "bottomBar"
        visible: backend.hasDocument
        readonly property real least: history.x + history.width + Theme.gap
        readonly property real most: window.width - Theme.edge - window.safeRight
                                     - (claudeBadge.visible ? claudeBadge.width + Theme.gap : 0)
        room: most - least
        x: Math.round(Math.max(least, Math.min((window.width + (window.sidebarVisible ? history.x : 0)) / 2 - width / 2,
                                               most - width)))
        y: window.height - height - Theme.edge
        onFinished: pages.forceActiveFocus()
    }
    // How far the panels on the right must stop above the bottom for the bar.
    readonly property real barSpace: Theme.barHeight + Theme.edge

    MarkupsPanel {
        id: marks
        visible: x < window.width
        x: window.listShown ? window.width - width - Theme.edge : window.width + Theme.shadowBlur
        y: rightGroup.y + rightGroup.height + Theme.gap
        width: Theme.listWidth
        height: window.height - y - Theme.edge - window.barSpace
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
        y: window.height - height - window.barSpace - 24
        // out of the way of the color beside the pointer
        visible: toastTimer.running && !(backend.dropper.shown && backend.dropper.y + 64 > y)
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
        Connections {
            target: backend.dropper
            function onChanged() {
                if (!backend.dropper.active && toast.text === backend.dropper.hint)
                    toastTimer.stop()
            }
        }
    }

    Dialogs { id: dialogs }

    // --- the walkthrough --- it waits for a question that is open, such as a password
    property bool tourWanted: false
    readonly property bool tourReady: tourWanted && !dialogs.busy
    onTourReadyChanged: if (tourReady) Qt.callLater(window.startTour)
    function startTour() {
        if (!tourReady)
            return
        tourWanted = false
        searchShown = false
        moreMenu.close()
        dialogs.tour.begin()
    }
    function place(item) { return item.visible ? [item.x, item.y, item.width, item.height] : null }
    Binding {
        target: dialogs.tour
        property: "targets"
        value: ({
            "sidebar": () => window.place(sidebar), "bottomBar": () => window.place(bottomBar),
            "rightGroup": () => window.place(rightGroup), "history": () => window.place(history),
            "markup": () => toolbar.part(["draw", "shapes", "text"]), "measure": () => toolbar.part(["measure"]),
            "ai": () => window.mac ? (claudeBadge.visible ? window.place(claudeBadge) : null) : toolbar.morePart()
        })
    }
    Connections {
        target: dialogs.tour
        function onStarted() {
            window.sidebarShown = true
            window.listShown = false
            backend.openSample()
        }
    }

    // --- the page slides when the pointer rests near its edge; not under anything that floats over it ---
    readonly property var floating: [strip, banner, sidebar, toolbar, rightGroup, history, bottomBar, claudeBadge, marks, inspector, search]
        .filter(i => i.visible).map(i => [i.x, i.y, i.width, i.height])
    Binding { target: backend.edgeSlide; property: "panels"; value: window.floating }
    Binding { target: backend.edgeSlide; property: "covered"; value: [pages.leftSpace, pages.topSpace, pages.rightSpace] }
    Binding {
        target: backend.edgeSlide
        property: "blocked"
        value: dialogs.busy || moreMenu.visible || shareMenu.visible || !window.active
    }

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
            enabled: !dialogs.busy && (!window.typing || /^(Ctrl|Meta)/.test(modelData.shortcut))
            onActivated: backend.run(modelData.id)
        }
    }
    Shortcut { sequences: ["Ctrl+Y"]; enabled: !window.mac && !dialogs.busy; onActivated: backend.run("redo") }
}
