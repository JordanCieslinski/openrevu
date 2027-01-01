import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import "."

// The questions about pages.
Item {
    id: sheets
    readonly property bool busy: remove.visible || blank.visible || insertFiles.visible || secret.visible || labels.visible
                                  || stampSheet.visible || flat.visible || gray.visible || working.visible || notice.visible
                                  || printSheet.visible || progress.visible

    function count(n, word) { return n + " " + word + (n === 1 ? "" : "s") }

    Sheet {
        id: remove
        objectName: "deleteSheet"
        property var about: ({})
        title: "Delete " + (about.picked === 1 ? "this page" : about.picked + " pages") + "?"
        message: (about.picked === 1 ? "It holds " : "They hold ") + sheets.count(about.markups, "markup")
                 + ". Undo brings them back."
        onClosed: backend.pageTools.cancel("delete")
        buttons: [
            TextButton { text: "Cancel"; onClicked: remove.close() },
            TextButton {
                objectName: "confirmDelete"
                text: "Delete"
                textColor: Theme.danger
                focus: true
                onClicked: { backend.pageTools.confirmDelete(); remove.close() }
            }
        ]
    }

    // "after page [N]": the number can be changed, 0 puts it at the start.
    component After: Row {
        id: after
        property alias text: number.text
        property alias fieldName: number.objectName
        property int pages: 1
        readonly property int value: parseInt(number.text) || 0
        signal accepted()
        spacing: Theme.gap
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "After page"
            color: Theme.ink
            font.pixelSize: Theme.bodyText
        }
        Field {
            id: number
            width: 64
            label: "After page"
            inputMethodHints: Qt.ImhDigitsOnly
            validator: IntValidator { bottom: 0; top: after.pages }
            selectByMouse: true
            onActiveFocusChanged: if (activeFocus) selectAll()
            Keys.onReturnPressed: after.accepted()
            Keys.onEnterPressed: after.accepted()
        }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "of " + after.pages
            color: Theme.soft
            font.pixelSize: Theme.noteText
        }
        TextButton {
            objectName: after.fieldName + "Start"
            anchors.verticalCenter: parent.verticalCenter
            flat: true
            text: after.value === 0 ? "At the start \u2713" : "At the start"
            onClicked: number.text = "0"
        }
    }
    component Problem: Text {
        visible: text !== ""
        width: parent.width
        wrapMode: Text.Wrap
        color: Theme.danger
        font.pixelSize: Theme.noteText
    }
    component Tick: AbstractButton {
        id: tick
        implicitHeight: Theme.buttonHeight
        focusPolicy: Qt.TabFocus
        Accessible.role: Accessible.CheckBox
        Accessible.name: text
        Accessible.checkable: true
        Accessible.checked: checked
        contentItem: Row {
            spacing: Theme.gap
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: 18
                height: 18
                radius: 5
                color: tick.checked ? Theme.accentFill : Theme.field
                border.color: tick.checked ? Theme.accentFill : Theme.soft
                Text { anchors.centerIn: parent; visible: tick.checked; text: "\u2713"; color: Theme.accentInk; font.pixelSize: Theme.noteText }
                FocusRing { control: tick }
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: tick.text
                color: Theme.ink
                font.pixelSize: Theme.bodyText
            }
        }
    }
    component Label_: Text {
        anchors.verticalCenter: parent.verticalCenter
        color: Theme.ink
        font.pixelSize: Theme.bodyText
    }

    Sheet {
        id: blank
        objectName: "blankSheet"
        property var about: ({})
        property string problem: ""
        readonly property var names: ["Same as page " + (about.after + 1)].concat(backend.pageSizes, ["Custom size"])
        readonly property bool typed: paper.index === names.length - 1
        title: "Insert blank page"
        onOpened: {
            problem = ""
            paper.index = 0
            paper.landscape = about.landscape === true
            position.text = String(about.after + 1)
            insert.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("blank")
        function accept() {
            problem = backend.pageTools.addBlank(position.value, paper.index, paper.landscape, wide.text, high.text)
            if (!problem) close()
        }
        PaperChoice {
            id: paper
            width: parent.width
            sizeName: "blankSize"
            wayName: "blank"
            ways: !blank.typed
            sizes: blank.names
            onAccepted: blank.accept()
        }
        Row {
            visible: blank.typed
            width: parent.width
            spacing: Theme.gap
            Field {
                id: wide
                objectName: "blankWidth"
                width: 90
                label: "Width in inches"
                placeholderText: "Width"
                onAccepted: blank.accept()
            }
            Label_ { text: "x" }
            Field {
                id: high
                objectName: "blankHeight"
                width: 90
                label: "Height in inches"
                placeholderText: "Height"
                onAccepted: blank.accept()
            }
            Label_ { text: "inches" }
        }
        After { id: position; fieldName: "blankAfter"; pages: blank.about.pages || 1; onAccepted: blank.accept() }
        Problem { text: blank.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: blank.close() },
            TextButton { id: insert; objectName: "insertPage"; text: "Insert"; primary: true; onClicked: blank.accept() }
        ]
    }

    FileDialog {
        id: choose
        property int after: 0
        title: "Insert Pages from a PDF"
        fileMode: FileDialog.OpenFiles
        nameFilters: ["PDF files and pictures (*.pdf *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp *.heic *.heif)"]
        onAccepted: backend.pageTools.prepare(selectedFiles, after)
    }

    Sheet {
        id: insertFiles
        objectName: "insertSheet"
        property var about: ({})
        property string problem: ""
        title: "Add " + sheets.count(about.count || 0, "page") + " from " + about.name
        onOpened: {
            problem = ""
            place.text = String(about.after + 1)
            add.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("insert")
        function accept() {
            problem = backend.pageTools.addSources(place.value)
            if (!problem) close()
        }
        After { id: place; fieldName: "insertAfter"; pages: insertFiles.about.pages || 1; onAccepted: insertFiles.accept() }
        Problem { text: insertFiles.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: insertFiles.close() },
            TextButton { id: add; objectName: "addPages"; text: "Add"; primary: true; onClicked: insertFiles.accept() }
        ]
    }

    Sheet {
        id: secret
        objectName: "sourcePasswordSheet"
        property var about: ({})
        title: "Password for " + about.name
        message: about.wrong ? "That password did not work." : "This file is protected."
        closePolicy: Popup.NoAutoClose
        onOpened: { word.text = ""; word.forceActiveFocus() }
        function accept() { const value = word.text; close(); backend.pageTools.password(value) }
        function skip() { close(); backend.pageTools.skipFile() }
        Field {
            id: word
            objectName: "sourcePassword"
            width: parent.width
            label: "Password"
            placeholderText: "Password"
            echoMode: TextInput.Password
            onAccepted: secret.accept()
            Keys.onEscapePressed: secret.skip()
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: secret.skip(); Keys.onEscapePressed: secret.skip() },
            TextButton { text: "Add"; primary: true; onClicked: secret.accept() }
        ]
    }

    // Which pages a change is for: the picked ones, or all of them.
    component Scope: Picker {
        property var about: ({})
        readonly property bool everything: currentIndex === 1
        readonly property int chosen: everything ? (about.pages || 0) : (about.picked || 0)
        model: [about.picked === 1 ? "This page" : "The " + about.picked + " selected pages",
                "Whole document (" + sheets.count(about.pages || 0, "page") + ")"]
        Accessible.name: "Which pages"
    }

    Sheet {
        id: labels
        objectName: "labelSheet"
        property var about: ({})
        property string problem: ""
        readonly property string what: ["number", "name", "clear"][kind.currentIndex]
        title: "Page labels"
        message: "What each page is called in the sidebar and at the bottom of the window."
        onOpened: {
            problem = ""
            which.currentIndex = 0
            kind.currentIndex = about.picked === 1 ? 1 : 0
            prefix.text = ""
            first.text = "1"
            digits.currentIndex = 0
            name.text = about.label
            if (kind.currentIndex === 1) { name.forceActiveFocus(); name.selectAll() } else prefix.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("labels")
        function accept() {
            problem = backend.pageTools.labelPages(what, which.everything, what === "name" ? name.text : prefix.text,
                                                   first.text, digits.currentIndex === 0 ? 0 : digits.currentIndex + 1)
            if (!problem) close()
        }
        function example(n) {
            const text = String((parseInt(first.text) || 0) + n)
            return prefix.text + (digits.currentIndex === 0 ? text : text.padStart(digits.currentIndex + 1, "0"))
        }
        Scope { id: which; objectName: "labelScope"; width: parent.width; about: labels.about }
        Picker {
            id: kind
            objectName: "labelKind"
            width: parent.width
            model: ["Number them in order", "Give one page a name", "Use plain page numbers again"]
            Accessible.name: "What to do"
        }
        Row {
            visible: labels.what === "number"
            width: parent.width
            spacing: Theme.gap
            Field {
                id: prefix
                objectName: "labelPrefix"
                width: (parent.width - 2 * Theme.gap) * 0.36
                label: "Text before the number"
                placeholderText: "Prefix, A-"
                onAccepted: labels.accept()
            }
            Field {
                id: first
                objectName: "labelStart"
                width: (parent.width - 2 * Theme.gap) * 0.24
                label: "Start at"
                placeholderText: "Start"
                inputMethodHints: Qt.ImhDigitsOnly
                onAccepted: labels.accept()
            }
            Picker {
                id: digits
                objectName: "labelDigits"
                width: (parent.width - 2 * Theme.gap) * 0.4
                model: ["1, 2, 3", "01, 02, 03", "001, 002, 003"]
                Accessible.name: "Leading zeros"
            }
        }
        Label_ {
            objectName: "labelExample"
            anchors.verticalCenter: undefined
            visible: labels.what === "number"
            color: Theme.soft
            text: labels.example(0) + ", " + labels.example(1) + ", " + labels.example(2) + "…"
        }
        Field {
            id: name
            objectName: "labelName"
            visible: labels.what === "name"
            width: parent.width
            label: "Name of the page"
            onAccepted: labels.accept()
        }
        Problem { text: labels.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: labels.close() },
            TextButton { objectName: "applyLabels"; text: "Apply"; primary: true; onClicked: labels.accept() }
        ]
    }

    FolderDialog {
        id: stampFolder
        title: "Choose the folder your stamps are in"
        currentFolder: backend.stamps.folderUrl
        onAccepted: { stampSheet.forget(); backend.stamps.setFolder(selectedFolder) }
    }

    // Which stamp, and in which of nine places it goes on every page.
    Sheet {
        id: stampSheet
        objectName: "stampSheet"
        property var about: ({})
        property string key: ""
        property string source: ""
        property int column: 2              // kept for the next time
        property int row: 2
        readonly property var places: [["Top left", "Top middle", "Top right"],
                                       ["Middle left", "Center", "Middle right"],
                                       ["Bottom left", "Bottom middle", "Bottom right"]]
        function forget() { key = ""; source = "" }
        function accept() {
            if (key === "")
                return
            backend.pageTools.stamp(stampScope.everything, key, column, row)
            close()
        }
        width: 580
        title: "Apply stamp to pages"
        message: "Pick a stamp, then where it goes. It goes in the same place on every page, and one Undo takes them all off."
        onAboutToShow: { forget(); stampScope.currentIndex = 0; backend.stamps.refresh(); stampRows.positionViewAtBeginning() }
        onOpened: stampRows.forceActiveFocus()
        onClosed: backend.pageTools.cancel("stamp")
        Scope { id: stampScope; objectName: "stampScope"; width: parent.width; about: stampSheet.about }
        Row {
            width: parent.width
            spacing: 2 * Theme.gap
            Rectangle {
                width: parent.width - where.width - parent.spacing
                height: 300
                radius: Theme.rowRadius
                color: Theme.field
                border.color: Theme.line
                StampList {
                    id: stampRows
                    objectName: "stampRows"
                    rowPrefix: "pages:"
                    anchors.fill: parent
                    anchors.margins: Theme.half
                    chosen: stampSheet.key
                    onPicked: (key, source) => { stampSheet.key = key; stampSheet.source = source }
                }
            }
            Item {
                id: where
                width: 230
                height: 300
                Text {
                    id: placeName
                    objectName: "stampPlace"
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    text: stampSheet.places[stampSheet.row][stampSheet.column]
                    color: Theme.ink
                    font.pixelSize: Theme.bodyText
                    font.weight: Font.DemiBold
                }
                // a small page, as wide and high as the first of the pages
                Rectangle {
                    id: smallPage
                    readonly property real most: where.height - placeName.height - Theme.gap
                    // a very long page is drawn shorter: the squares have to be large enough to click
                    readonly property real shape: Math.max(0.6, Math.min(1.7, (stampSheet.about.wide || 1) / (stampSheet.about.high || 1)))
                    width: Math.min(where.width, most * shape)
                    height: width / shape
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: placeName.height + Theme.gap + (most - height) / 2
                    color: Theme.paper
                    border.color: Theme.paperSoft
                    Grid {
                        anchors.fill: parent
                        anchors.margins: Theme.half
                        columns: 3
                        spacing: Theme.half
                        Repeater {
                            model: 9
                            AbstractButton {
                                id: cell
                                required property int index
                                readonly property int column: index % 3
                                readonly property int row: Math.floor(index / 3)
                                readonly property bool on: stampSheet.column === column && stampSheet.row === row
                                objectName: "stampAt" + index
                                width: (parent.width - 2 * Theme.half) / 3
                                height: (parent.height - 2 * Theme.half) / 3
                                focusPolicy: Qt.TabFocus
                                hoverEnabled: true
                                Accessible.role: Accessible.RadioButton
                                Accessible.name: stampSheet.places[row][column]
                                Accessible.checkable: true
                                Accessible.checked: on
                                Accessible.onPressAction: cell.clicked()
                                Keys.onReturnPressed: cell.clicked()
                                Keys.onEnterPressed: cell.clicked()
                                onClicked: { stampSheet.column = column; stampSheet.row = row }
                                background: Rectangle {
                                    radius: Theme.half
                                    color: cell.on ? Theme.marquee : cell.hovered ? Theme.formField : "transparent"
                                    border.width: cell.on ? 2 : 1
                                    border.color: cell.on ? Theme.accentFill : Theme.paperEdge
                                    FocusRing { control: cell }
                                }
                                contentItem: Item {
                                    Image {
                                        visible: cell.on
                                        anchors.fill: parent
                                        anchors.margins: Theme.half
                                        source: cell.on ? stampSheet.source : ""
                                        fillMode: Image.PreserveAspectFit
                                        horizontalAlignment: [Image.AlignLeft, Image.AlignHCenter, Image.AlignRight][cell.column]
                                        verticalAlignment: [Image.AlignTop, Image.AlignVCenter, Image.AlignBottom][cell.row]
                                        cache: false
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        buttons: [
            TextButton { text: "Choose folder…"; hint: "Use the stamps in another folder"; onClicked: stampFolder.open() },
            TextButton { text: "Cancel"; onClicked: stampSheet.close() },
            TextButton {
                objectName: "applyStamp"
                text: "Apply to " + sheets.count(stampScope.chosen, "page")
                primary: true
                enabled: stampSheet.key !== ""
                opacity: enabled ? 1 : 0.4
                onClicked: stampSheet.accept()
            }
        ]
    }

    Sheet {
        id: flat
        objectName: "flattenSheet"
        property var about: ({})
        title: "Flatten markups and forms"
        message: "They become part of the page, and once you save they can no longer be changed; flattened "
                 + "measurements leave the markups list. "
                 + "Until then, Undo brings them back."
        onOpened: { flatScope.currentIndex = 0; flatten.forceActiveFocus() }
        onClosed: backend.pageTools.cancel("flatten")
        function accept() { backend.pageTools.flatten(flatScope.everything); close() }
        Scope {
            id: flatScope
            objectName: "flattenScope"
            width: parent.width
            about: flat.about
            Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else flat.accept() }
            Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else flat.accept() }
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: flat.close() },
            TextButton { id: flatten; objectName: "flattenNow"; text: "Flatten"; primary: true; onClicked: flat.accept() }
        ]
    }

    Sheet {
        id: gray
        objectName: "graySheet"
        property var about: ({})
        property bool markups: true
        title: "Convert to grayscale"
        message: "The drawing stays sharp. Undo brings the colour back, and nothing is written to the file until you save."
        onOpened: { grayScope.currentIndex = 0; markups = true; convert.forceActiveFocus() }
        onClosed: backend.pageTools.cancel("grayscale")
        function accept() { backend.pageTools.grayscale(grayScope.everything, markups); close() }
        Scope {
            id: grayScope
            objectName: "grayScope"
            width: parent.width
            about: gray.about
            Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else gray.accept() }
            Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else gray.accept() }
        }
        Tick {
            objectName: "grayMarkups"
            text: "Convert the markups too"
            checked: gray.markups
            onClicked: gray.markups = !gray.markups
        }
        buttons: [
            TextButton { text: "Cancel"; onClicked: gray.close() },
            TextButton { id: convert; objectName: "convertNow"; text: "Convert"; primary: true; onClicked: gray.accept() }
        ]
    }

    Sheet {
        id: working
        objectName: "workingSheet"
        property var about: ({})
        title: about.title || ""
        message: "A large drawing can take a while. The window waits until it is done."
        closePolicy: Popup.NoAutoClose
        enter: null                     // it has to be there before the work starts
        BusyIndicator { anchors.horizontalCenter: parent.horizontalCenter; running: working.visible }
    }

    Sheet {
        id: notice
        objectName: "noticeSheet"
        property var about: ({})
        title: about.title || ""
        message: about.message || ""
        onOpened: ok.forceActiveFocus()         // after a sheet that was still closing has let go
        onClosed: backend.pageTools.cancel("notice")
        buttons: [ TextButton { id: ok; text: "OK"; primary: true; onClicked: notice.close() } ]
    }

    Sheet {
        id: printSheet
        objectName: "printSheet"
        property var about: ({})
        property bool actual: false
        property bool markups: true
        property string problem: ""
        readonly property string what: ["all", "current", "picked", "range"][whichPages.currentIndex]
        title: "Print"
        onOpened: {
            problem = ""
            actual = false
            markups = true
            range.text = ""
            whichPages.currentIndex = about.picked > 1 || about.chosen === true ? 2 : 0
            next.forceActiveFocus()
        }
        onClosed: backend.pageTools.cancel("print")
        function accept() {
            problem = backend.pageTools.printPages(what, range.text, actual, markups)
            if (!problem) close()
        }
        Picker {
            id: whichPages
            objectName: "printWhat"
            width: parent.width
            model: ["Whole document (" + sheets.count(printSheet.about.pages || 0, "page") + ")",
                    "Current page (" + (printSheet.about.page + 1) + ")",
                    "Selected pages (" + printSheet.about.picked + ")", "Page numbers…"]
            Accessible.name: "What to print"
            onActivated: if (currentIndex === 3) range.forceActiveFocus()
            Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else printSheet.accept() }
            Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else printSheet.accept() }
        }
        Field {
            id: range
            objectName: "printRange"
            visible: printSheet.what === "range"
            width: parent.width
            label: "Pages to print"
            placeholderText: "For example 1-3, 7, 10-"
            onAccepted: printSheet.accept()
        }
        Picker {
            id: size
            objectName: "printSize"
            width: parent.width
            model: ["Fit to the paper", "Actual size (to scale)"]
            currentIndex: printSheet.actual ? 1 : 0
            onActivated: printSheet.actual = currentIndex === 1
            Accessible.name: "Size"
            Keys.onReturnPressed: (e) => { if (popup.visible) e.accepted = false; else printSheet.accept() }
            Keys.onEnterPressed: (e) => { if (popup.visible) e.accepted = false; else printSheet.accept() }
        }
        Tick {
            objectName: "printMarkups"
            text: "Print the markups"
            checked: printSheet.markups
            onClicked: printSheet.markups = !printSheet.markups
        }
        Problem { text: printSheet.problem }
        buttons: [
            TextButton { text: "Cancel"; onClicked: printSheet.close() },
            TextButton { id: next; objectName: "printNext"; text: "Print…"; primary: true; onClicked: printSheet.accept() }
        ]
    }

    Sheet {
        id: progress
        objectName: "printingSheet"
        property real done: 0
        property string words: ""
        title: "Printing…"
        message: words
        closePolicy: Popup.NoAutoClose
        onOpened: stop.forceActiveFocus()
        Rectangle {
            width: parent.width
            height: 6
            radius: 3
            color: Theme.press
            Rectangle { width: parent.width * progress.done; height: parent.height; radius: 3; color: Theme.accent }
        }
        buttons: [ TextButton { id: stop; objectName: "cancelPrint"; text: "Cancel"; onClicked: backend.pageTools.cancelPrint() } ]
    }

    Connections {
        target: backend.pageTools
        function onFinished(sheet) {
            if (sheet === "working") working.close()
            else progress.close()
        }
        function onPrintProgress(done, words) { progress.done = done; progress.words = words }
        function onFilesWanted(after) { choose.after = after; choose.open() }
        function onAsked(sheet, about) {
            if (sheet === "delete") { remove.about = about; remove.open() }
            else if (sheet === "blank") { blank.about = about; blank.open() }
            else if (sheet === "labels") { labels.about = about; labels.open() }
            else if (sheet === "stamp") { stampSheet.about = about; stampSheet.open() }
            else if (sheet === "flatten") { flat.about = about; flat.open() }
            else if (sheet === "grayscale") { gray.about = about; gray.open() }
            else if (sheet === "working") { working.about = about; working.open() }
            else if (sheet === "notice") { notice.about = about; notice.open() }
            else if (sheet === "print") { printSheet.about = about; printSheet.open() }
            else if (sheet === "printing") progress.open()
            else if (sheet === "insert") { insertFiles.about = about; insertFiles.open() }
            else if (sheet === "sourcePassword") { secret.about = about; secret.open() }
        }
    }
}
