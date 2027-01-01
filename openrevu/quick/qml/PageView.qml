import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Effects
import QtQuick.Shapes
import QtQuick.Window
import "."

Item {
    id: root
    readonly property var view: backend.pageView
    readonly property var over: backend.overlay
    readonly property var edit: backend.textEdit
    property bool spaceHeld: false
    // room taken by what floats over the drawing
    property real topSpace: 0
    property real leftSpace: 0
    property real rightSpace: 0
    clip: true
    activeFocusOnTab: true
    Accessible.role: Accessible.Canvas
    Accessible.name: "Drawing"

    function resized() { view.set_viewport(width, height, Screen.devicePixelRatio) }
    onWidthChanged: resized()
    onHeightChanged: resized()
    Component.onCompleted: resized()
    Screen.onDevicePixelRatioChanged: resized()

    function points(list) { return list.map(p => Qt.point(p[0], p[1])) }

    component Outline: Shape {
        id: outline
        property var path: []
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: Theme.accent
            strokeWidth: 1.5 / root.view.zoom
            fillColor: "transparent"
            joinStyle: ShapePath.RoundJoin
            PathPolyline { path: root.points(outline.path) }
        }
    }

    Item {
        id: world
        x: -root.view.sx
        y: -root.view.sy
        scale: root.view.zoom
        transformOrigin: Item.TopLeft

        Repeater {
            model: backend.sheetModel
            delegate: Item {
                required property real px
                required property real py
                required property real pw
                required property real ph
                x: px
                y: py
                width: pw
                height: ph
                RectangularShadow {
                    anchors.fill: parent
                    blur: 28 / root.view.zoom
                    offset.y: 8 / root.view.zoom
                    color: Theme.shadow
                }
                Rectangle { anchors.fill: parent; color: Theme.paper }
            }
        }
        Repeater {
            model: backend.tileModel
            delegate: Image {
                required property real px
                required property real py
                required property real pw
                required property real ph
                required property int level
                required source
                x: px
                y: py
                z: level
                width: pw
                height: ph
                cache: false
                asynchronous: false
            }
        }
        Image {
            z: 5
            readonly property var held: root.view.floating
            visible: held.source !== ""
            source: held.source
            opacity: held.opacity
            x: held.px + root.over.dx
            y: held.py + root.over.dy
            width: held.pw
            height: held.ph
            cache: false
        }
        // the chosen stamp, under the pointer before it is placed
        Image {
            objectName: "stampGhost"
            readonly property var held: backend.stamps.ghost
            z: 8
            visible: held.source !== undefined
            source: held.source || ""
            x: held.x || 0
            y: held.y || 0
            width: held.w || 0
            height: held.h || 0
            opacity: 0.6
            cache: false
        }
        Item {
            z: 10
            x: root.over.dx
            y: root.over.dy
            Repeater {
                model: root.over.outlines
                delegate: Outline { required property var modelData; path: modelData }
            }
        }
        Outline {
            z: 11
            visible: root.over.preview.length > 1
            path: root.over.preview
        }
        // One shape for every selected line: an item each made a full page of text crawl.
        Shape {
            z: 9
            visible: root.over.highlights.length > 0
            ShapePath {
                strokeColor: "transparent"
                fillColor: Theme.textSelection
                fillRule: ShapePath.WindingFill
                PathMultiline {
                    paths: root.over.highlights.map(r => [Qt.point(r[0], r[1]), Qt.point(r[0] + r[2], r[1]),
                        Qt.point(r[0] + r[2], r[1] + r[3]), Qt.point(r[0], r[1] + r[3]), Qt.point(r[0], r[1])])
                }
            }
        }
        Shape {
            z: 7
            visible: backend.forms.boxes.length > 0
            ShapePath {
                strokeColor: "transparent"
                fillColor: Theme.formField
                fillRule: ShapePath.WindingFill
                PathMultiline {
                    paths: backend.forms.boxes.map(r => [Qt.point(r[0], r[1]), Qt.point(r[0] + r[2], r[1]),
                        Qt.point(r[0] + r[2], r[1] + r[3]), Qt.point(r[0], r[1] + r[3]), Qt.point(r[0], r[1])])
                }
            }
        }
        Rectangle {
            z: 11
            visible: root.over.marquee.length === 4
            x: visible ? root.over.marquee[0] : 0
            y: visible ? root.over.marquee[1] : 0
            width: visible ? root.over.marquee[2] : 0
            height: visible ? root.over.marquee[3] : 0
            color: Theme.marquee
            border.color: Theme.accent
            border.width: 1 / root.view.zoom
        }
        Repeater {
            id: handles
            // off a small text box, so that its words can be read (backend._handles_out has the same rule)
            readonly property var at: root.over.handles
            readonly property real out: at.length === 8 && at[0].length === 4
                && Math.min(at[4][0] - at[0][0], at[4][1] - at[0][1]) * root.view.zoom < 44 ? 7 / root.view.zoom : 0
            model: root.over.handles
            delegate: Rectangle {
                required property var modelData
                z: 12
                width: Theme.handleSize / root.view.zoom
                height: width
                radius: width / 4
                x: modelData[0] - width / 2 + (handles.out ? modelData[2] * handles.out : 0)
                y: modelData[1] - height / 2 + (handles.out ? modelData[3] * handles.out : 0)
                color: Theme.paper
                border.color: Theme.accent
                border.width: 1.5 / root.view.zoom
            }
        }
        // What the pointer snapped to, the same size at any zoom. The shape says what kind of point it is.
        Item {
            id: cue
            objectName: "snapCue"
            readonly property var at: backend.snapCue
            z: 13
            visible: at.kind !== ""
            x: at.x
            y: at.y
            scale: 1 / root.view.zoom
            transformOrigin: Item.TopLeft
            readonly property string mark: at.kind === "end" ? "M -6 -6 H 6 V 6 H -6 Z"
                : at.kind === "mid" ? "M 0 -7 L 7 6 H -7 Z"
                : at.kind === "cross" ? "M -6 -6 L 6 6 M 6 -6 L -6 6"
                : "M -4 0 A 4 4 0 1 0 4 0 A 4 4 0 1 0 -4 0 M -10 0 H -4 M 4 0 H 10"
            Shape {
                preferredRendererType: Shape.CurveRenderer
                ShapePath {                         // a light edge, so that it shows on black lines
                    strokeColor: Theme.paper
                    strokeWidth: 4.5
                    fillColor: "transparent"
                    PathSvg { path: cue.mark }
                }
                ShapePath {
                    strokeColor: Theme.snap
                    strokeWidth: 2
                    fillColor: "transparent"
                    PathSvg { path: cue.mark }
                }
            }
        }
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
        hoverEnabled: true
        property bool panning: false
        property bool boxing: false       // the right button is drawing a box round markups
        property bool zooming: false      // the second click of a double-click is held
        property real lastX: 0
        property real lastY: 0
        cursorShape: backend.dropper.active && !panning && !root.spaceHeld ? Qt.CrossCursor : boxing ? Qt.CrossCursor : zooming ? Qt.SizeVerCursor : panning || (backend.tool === "pan" && pressed) ? Qt.ClosedHandCursor
                     : backend.movable && !root.spaceHeld ? Qt.SizeAllCursor
                     : !root.spaceHeld && backend.forms.hover === "text" ? Qt.IBeamCursor
                     : !root.spaceHeld && backend.forms.hover === "press" ? Qt.PointingHandCursor
                     : !root.spaceHeld && backend.forms.hover === "move" ? Qt.SizeAllCursor
                     : root.spaceHeld || backend.tool === "pan" ? Qt.OpenHandCursor
                     : backend.tool === "textSelect" ? Qt.IBeamCursor
                     : backend.tool === "select" ? Qt.ArrowCursor : Qt.CrossCursor
        onPressed: (e) => {
            root.forceActiveFocus()
            if (e.button === Qt.RightButton) {
                if (e.buttons === Qt.RightButton && !root.spaceHeld)
                    boxing = backend.pressRight(e.x, e.y, e.modifiers)
            } else if (boxing) {
                return
            } else if (e.button === Qt.MiddleButton || root.spaceHeld) {
                panning = true
                backend.edgeSlide.stop()
                lastX = e.x
                lastY = e.y
            } else {
                backend.press(e.x, e.y, e.modifiers)
            }
        }
        onPositionChanged: (e) => {
            if (panning) {
                root.view.scroll_by(lastX - e.x, lastY - e.y)
                lastX = e.x
                lastY = e.y
            } else {
                backend.pointerMoved(e.x, e.y, e.modifiers)
            }
        }
        onExited: backend.pointerLeft()
        onReleased: (e) => {
            if (boxing !== (e.button === Qt.RightButton))      // the other button, pressed meanwhile
                return
            zooming = boxing = false
            if (panning)
                panning = false
            else
                backend.release(e.x, e.y)
        }
        onDoubleClicked: (e) => {
            if (e.button === Qt.RightButton)
                boxing = !root.spaceHeld && backend.pressRight(e.x, e.y, e.modifiers)
            else if (e.button === Qt.MiddleButton)
                backend.middleDoubleClick(e.x, e.y)
            else if (!root.spaceHeld) {
                zooming = backend.tool === "pan"
                backend.doubleClick(e.x, e.y, e.modifiers)
            }
        }
        onCanceled: { zooming = panning = boxing = false }
    }
    WheelHandler {
        target: null
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: (e) => {
            if (e.modifiers & (Qt.ControlModifier | Qt.MetaModifier))
                root.view.zoom_at(Math.pow(1.0015, e.angleDelta.y || e.pixelDelta.y), e.x, e.y)
            else if (e.pixelDelta.x !== 0 || e.pixelDelta.y !== 0)
                root.view.scroll_by(-e.pixelDelta.x, -e.pixelDelta.y)
            else if (e.modifiers & Qt.ShiftModifier)
                root.view.smooth_scroll(-e.angleDelta.y, -e.angleDelta.x)
            else
                root.view.smooth_scroll(-e.angleDelta.x, -e.angleDelta.y)
        }
    }
    PinchHandler {
        target: null
        onScaleChanged: (delta) => root.view.zoom_at(delta, centroid.position.x, centroid.position.y)
    }

    ScaleWindows { view: root.view }

    // The color under the pointer while one is being picked.
    Panel {
        objectName: "dropperColor"
        readonly property var drop: backend.dropper
        visible: drop.shown
        fill: Theme.panelSolid
        width: 112
        height: 40
        // beside the pointer, on the side where there is room
        x: drop.x + 20 + width > root.width - root.rightSpace ? drop.x - 20 - width : drop.x + 20
        y: drop.y + 20 + height > root.height ? drop.y - 20 - height : drop.y + 20
        Rectangle {
            x: Theme.gap
            anchors.verticalCenter: parent.verticalCenter
            width: 24
            height: 24
            radius: 12
            color: backend.dropper.color
            border.color: Theme.soft
        }
        Text {
            x: 40
            anchors.verticalCenter: parent.verticalCenter
            text: backend.dropper.color
            color: Theme.ink
            font.pixelSize: Theme.bodyText
        }
    }

    // Opened by a double-click with Pan: drag in it, or click + and -, to zoom about its point.
    Item {
        id: zoomBox
        objectName: "zoomBox"
        readonly property var box: backend.zoomBox
        // the point of the drawing it zooms about, on screen
        readonly property real atX: box.x * root.view.zoom - root.view.sx
        readonly property real atY: box.y * root.view.zoom - root.view.sy
        function held(centre, size, low, high) { return Math.round(Math.max(low, Math.min(high - size, centre - size / 2))) }
        visible: box.active
        width: Theme.zoomBoxWidth
        height: Theme.zoomBoxHeight
        x: held(atX, width, root.leftSpace + Theme.gap, root.width - root.rightSpace - Theme.gap)
        y: held(atY, height, root.topSpace + Theme.gap, root.height - Theme.gap)

        Shape {
            anchors.fill: parent
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                fillColor: Theme.zoomFill
                strokeColor: Theme.zoomInk
                strokeWidth: 2
                strokeStyle: ShapePath.DashLine
                dashPattern: [1, 1.5]
                PathRectangle { x: 1; y: 1; width: zoomBox.width - 2; height: zoomBox.height - 2; radius: Theme.zoomBoxRadius }
            }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.SizeVerCursor
            property real last: 0
            function at(e) { return mapToItem(root, e.x, e.y).y }     // the box may shift as the page does
            onPressed: (e) => last = at(e)
            onPositionChanged: (e) => {
                backend.zoomBoxDrag(last - at(e))
                last = at(e)
            }
            onDoubleClicked: {}         // or it would reach the drawing underneath
        }
        // on the point itself as far as the buttons allow, also when the box had to be moved to stay in view
        Item {
            x: Math.max(38, Math.min(zoomBox.width - 38, zoomBox.atX - zoomBox.x))
            y: Math.max(80, Math.min(zoomBox.height - 80, zoomBox.atY - zoomBox.y))
            Repeater {
                model: [[-36, -2, 24, 4], [12, -2, 24, 4], [-2, -36, 4, 24], [-2, 12, 4, 24]]
                delegate: Rectangle {
                    required property var modelData
                    x: modelData[0]
                    y: modelData[1]
                    width: modelData[2]
                    height: modelData[3]
                    color: Theme.zoomInk
                }
            }
        }
        component Step: AbstractButton {
            id: step
            required property int direction
            width: 34
            height: 34
            anchors.horizontalCenter: parent.horizontalCenter
            focusPolicy: Qt.NoFocus
            Accessible.name: direction > 0 ? "Zoom in" : "Zoom out"
            onClicked: backend.zoomBoxStep(direction)
            background: Rectangle {
                radius: width / 2
                color: Theme.zoomInk
                opacity: step.down ? 0.75 : 1
                Rectangle { anchors.centerIn: parent; width: 14; height: 2; color: Theme.zoomGlyph }
                Rectangle { visible: step.direction > 0; anchors.centerIn: parent; width: 2; height: 14; color: Theme.zoomGlyph }
            }
        }
        Step { objectName: "zoomIn"; direction: 1; y: 8 }
        Step { objectName: "zoomOut"; direction: -1; y: parent.height - height - 8 }
    }

    // What can be done with selected text, over the selection (under it when there is no room above).
    Panel {
        id: textBar
        objectName: "textBar"
        readonly property var at: root.over.textBar
        readonly property bool shown: at.length === 4
        readonly property real above: shown ? at[1] * root.view.zoom - root.view.sy - height - Theme.gap : 0
        readonly property real below: shown ? at[3] * root.view.zoom - root.view.sy + Theme.gap : 0
        // gone while the selection is off screen, not left stuck at an edge
        visible: shown && at[3] * root.view.zoom - root.view.sy > root.topSpace
                 && at[1] * root.view.zoom - root.view.sy < root.height
                 && at[2] * root.view.zoom - root.view.sx > 0 && at[0] * root.view.zoom - root.view.sx < root.width
        width: textActions.width + 2 * 5
        height: Theme.barHeight
        x: shown ? Math.round(Math.max(root.leftSpace + Theme.gap, Math.min(root.width - root.rightSpace - width - Theme.gap,
                   (at[0] + at[2]) / 2 * root.view.zoom - root.view.sx - width / 2))) : 0
        y: Math.round(Math.max(root.topSpace + Theme.gap, Math.min(root.height - height - Theme.gap, above >= root.topSpace ? above : below)))
        fill: Theme.panelSolid
        Row {
            id: textActions
            x: 5
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            TextButton { flat: true; text: "Copy"; hint: Qt.platform.os === "osx" ? "Cmd+C" : "Ctrl+C"; onClicked: backend.copy() }
            TextButton { flat: true; text: "Highlight"; onClicked: backend.markText("highlight") }
            TextButton { flat: true; text: "Underline"; onClicked: backend.markText("underline") }
            TextButton { flat: true; text: "Strikeout"; onClicked: backend.markText("strikeout") }
        }
    }

    // The running measurement beside the pointer.
    Rectangle {
        visible: root.over.label !== ""
        x: Math.min(root.over.labelX, root.width - width - Theme.gap)
        y: Math.min(root.over.labelY, root.height - height - Theme.gap)
        width: readout.implicitWidth + 2 * Theme.gap
        height: readout.implicitHeight + Theme.gap
        radius: Theme.buttonRadius
        color: Theme.panelSolid
        border.color: Theme.line
        Text {
            id: readout
            anchors.centerIn: parent
            text: root.over.label
            color: Theme.ink
            font.pixelSize: Theme.noteText
            font.weight: Font.DemiBold
        }
    }

    FormLayer {
        anchors.fill: parent
        pages: root
        view: root.view
        topSpace: root.topSpace
        leftSpace: root.leftSpace
        rightSpace: root.rightSpace
    }

    // Text is typed where it will appear, at the size, in the colour and with the wrapping it will have. It is
    // laid out large and scaled down, because a font size on screen can only be a whole number.
    Loader {
        active: root.edit.active
        sourceComponent: TextArea {
            id: typed
            readonly property real letters: backend.draftSize[2]
            readonly property real fine: Math.min(8, 800 / letters)        // screen units per point before scaling
            readonly property real em: letters * fine
            onEmChanged: backend.setLineHeight(textDocument, 1.2 * em)
            x: root.edit.px * root.view.zoom - root.view.sx
            y: root.edit.py * root.view.zoom - root.view.sy
            width: backend.draftSize[0] * fine
            height: Math.max(contentHeight + topPadding + bottomPadding, backend.draftSize[1] * fine)
            scale: root.view.zoom / fine
            transformOrigin: Item.TopLeft
            text: root.edit.text || ""
            font.family: Qt.platform.os === "osx" ? "Helvetica" : "Arial"
            font.pixelSize: Math.round(em)
            font.kerning: false
            font.hintingPreference: Font.PreferNoHinting
            wrapMode: TextEdit.Wrap
            leftPadding: root.edit.pad * fine
            // the last letter of a line may reach past its width (an f in Arial): without room for it the word wraps
            rightPadding: root.edit.pad * fine - 0.04 * em
            bottomPadding: root.edit.pad * fine
            // the page's first line sits higher than the screen font's at this line spacing
            topPadding: root.edit.pad * fine - 0.125 * em
            color: root.edit.color || Theme.paperInk
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentInk
            placeholderText: "Type, then click outside"
            placeholderTextColor: Theme.paperSoft
            Accessible.name: "Markup text"
            background: Rectangle {
                color: root.edit.fill || Theme.paper
                border.color: Theme.accent
                border.width: 1.5 / typed.scale
            }
            onTextChanged: backend.setDraftText(text)
            Component.onCompleted: {
                backend.setLineHeight(textDocument, 1.2 * em)
                forceActiveFocus()
                cursorPosition = length
            }
            Keys.onEscapePressed: backend.cancelText()
            Keys.onPressed: (e) => {
                if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && !(e.modifiers & Qt.ShiftModifier)) {
                    backend.commitText(text)
                    root.forceActiveFocus()
                    e.accepted = true
                }
            }
        }
    }
}
