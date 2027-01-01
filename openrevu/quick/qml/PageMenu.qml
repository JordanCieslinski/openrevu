import QtQuick
import QtQuick.Controls.Basic
import "."

// What can be done to the pages that were right-clicked.
Popup {
    id: menu
    property int page: 0                // the one under the pointer
    readonly property bool several: backend.pageTools.selected.length > 1
    readonly property string these: several ? "these pages" : "this page"
    width: 250
    padding: Theme.half
    margins: Theme.gap                  // kept inside the window
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: Panel { fill: Theme.panelSolid }

    function run(command) { close(); backend.run(command) }
    function turn(degrees) {
        close()
        backend.run(degrees < 0 ? "rotateLeft" : degrees === 90 ? "rotateRight" : "rotateHalf")
    }
    function turnAll(degrees) { close(); backend.rotatePages(-1, degrees) }
    function keys(k) { return Qt.platform.os === "osx" ? "Cmd+" + k : "Ctrl+" + k }

    component Rule: Item {
        width: parent.width
        height: Theme.gap + 1
        Rectangle { y: Theme.half; x: Theme.gap; width: parent.width - 2 * Theme.gap; height: 1; color: Theme.line }
    }
    component Line_: MenuRow { width: parent.width; implicitHeight: 28 }

    contentItem: Column {
        Line_ { text: "Cut"; detail: menu.keys("X"); onClicked: menu.run("cutPages") }
        Line_ { text: "Copy"; detail: menu.keys("C"); onClicked: menu.run("copyPages") }
        Line_ { text: "Paste after this page"; detail: menu.keys("V"); onClicked: { menu.close(); backend.pageTools.paste(menu.page) } }
        Line_ { text: "Delete"; onClicked: menu.run("deletePages") }
        Rule { }
        Line_ { text: "Insert Blank Page…"; onClicked: { menu.close(); backend.pageTools.insertBlank(menu.page) } }
        Line_ { text: "Insert Pages from a PDF…"; onClicked: { menu.close(); backend.pageTools.insertPdf(menu.page) } }
        Rule { }
        Line_ { text: "Rotate " + menu.these + " left"; onClicked: menu.turn(-90) }
        Line_ { text: "Rotate " + menu.these + " right"; onClicked: menu.turn(90) }
        Line_ { text: "Turn " + menu.these + " upside down"; onClicked: menu.turn(180) }
        Line_ { text: "Rotate all pages left"; onClicked: menu.turnAll(-90) }
        Line_ { text: "Rotate all pages right"; onClicked: menu.turnAll(90) }
        Rule { }
        Line_ { text: "Apply stamp to " + menu.these + "…"; onClicked: menu.run("stampPages") }
        Line_ { text: "Flatten…"; onClicked: menu.run("flatten") }
        Line_ { text: "Grayscale…"; onClicked: menu.run("grayscale") }
        Line_ { text: "Page Labels…"; onClicked: menu.run("pageLabels") }
        Line_ { text: "Print…"; onClicked: { menu.close(); backend.pageTools.printPicked() } }
    }
}
