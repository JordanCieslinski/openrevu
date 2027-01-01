import QtQuick
import QtQuick.Shapes
import "."

// 1.5 px line icons on an 18 x 18 grid.
Item {
    id: icon
    property string name
    property color color: Theme.ink
    readonly property var paths: ({
        "select": "M4 3l10 5-4.5 1.5L8 14z",
        "pen": "M3 15l1-4L12.5 2.5l3 3L7 14z",
        "rect": "M4.5 4h9a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 3 12.5v-7A1.5 1.5 0 0 1 4.5 4z",
        "ellipse": "M9 4a6 5 0 1 0 .01 0z",
        "line": "M4 14L14 4",
        "arrow": "M4 14L14 4M8 4h6v6",
        "cloud": "M5 13a2.7 2.7 0 0 1-.6-5.3 3.6 3.6 0 0 1 6.8-1.5 2.9 2.9 0 0 1 3.6 2.9A2.2 2.2 0 0 1 13.5 13z",
        "polygon": "M9 3l6 4.5-2.3 7H5.3L3 7.500z",
        "text": "M4 4h10M9 4v11",
        "textField": "M2 5h14v8H2zM5 7.200v3.600",
        "checkField": "M3.500 3.500h11v11h-11zM6 9l2.300 2.300L12.200 6.800",
        "listField": "M2 5h14v8H2zM10.200 8l1.500 1.700L13.200 8",
        "callout": "M7 3h8v6H7zM7 9l-4 6M3 15v-3.5M3 15h3.500",
        "note": "M4 3h10v8l-4 4H4zM14 11h-4v4M6.500 6.500h5M6.500 9h3",
        "highlight": "M7 9L12 2.500L15.500 5.200L10.500 11.700zM7 9L5.500 12.200H9.500L10.500 11.700M2.500 14.300h13v2h-13z",
        "measure": "M2 12L12 2l4 4L6 16zM6 8l2 2M9 5l2 2",
        "length": "M2.500 4v10M15.500 4v10M2.500 9h13M5.500 6.500L3 9l2.500 2.500M12.500 6.500L15 9l-2.500 2.500",
        "area": "M4 4h10v10H4zM4 9l5-5M4 14L14 4M9 14l5-5",
        "perimeter": "M3 6V3h3M8 3h2M12 3h3v3M15 8v2M15 12v3h-3M10 15H8M6 15H3v-3M3 10V8",
        "count": "M3.500 3.500v11M7 3.500v11M10.500 3.500v11M14 3.500v11M1.500 12.500l14.500-7",
        "calibrate": "M2 9.500h14v6H2zM5.500 9.500V12M9 9.500v3.500M12.500 9.500V12M4 4.500h10M6 2.500l-2 2 2 2M12 2.500l2 2-2 2",
        "dropper": "M10.300 4.700l3 3M9 6l3 3-6.500 6.500H2.500v-3zM10.800 5.200l1.700-1.700a1.400 1.400 0 0 1 2 2l-1.700 1.700",
        "more": "M3.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0M8.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0M13.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0",
        "search": "M8 3.500a4.500 4.500 0 1 0 .01 0zM11.500 11.500L15 15",
        "list": "M3 5h12M3 9h12M3 13h12",
        "share": "M9 11V2M6 5l3-3 3 3M4 9v6h10V9",
        "sidebar": "M3 4h12v10H3zM7 4v10",
        "close": "M5 5l8 8M13 5l-8 8",
        "plus": "M9 4v10M4 9h10",
        "pan": "M6 9.500V4.800a1.100 1.100 0 0 1 2.200 0V8.500M8.200 8V3.800a1.100 1.100 0 0 1 2.200 0V8.500M10.400 8.500V4.800a1.100 1.100 0 0 1 2.200 0v6.700c0 2.500-1.700 4-4 4-2 0-2.900-.8-3.9-2.500L3.200 10.200c-.5-1 .8-1.800 1.600-.8L6 11V9",
        "textSelect": "M6.500 3c1.500 0 2.500.700 2.500 2v8c0 1.300-1 2-2.500 2M11.500 3C10 3 9 3.700 9 5M9 13c0 1.300 1 2 2.500 2M7.500 9h3",
        "snap": "M3.500 3h3.500v6a2 2 0 0 0 4 0V3h3.500v6a5.500 5.500 0 0 1-11 0zM3.500 6H7M11 6h3.500",
        "undo": "M6.500 3.500L3 7l3.500 3.500M3 7h8a4 4 0 0 1 0 8H7",
        "redo": "M11.500 3.500L15 7l-3.500 3.500M15 7H7a4 4 0 0 0 0 8h4",
        "rotateLeft": "M5.500 8h4.500l2.500 2.500V16h-7zM10 8v2.500h2.500M13.500 5.500C11.500 2.500 7.500 2 5 4.500M4.500 1.500V5H8",
        "rotateRight": "M5.500 8h4.500l2.500 2.500V16h-7zM10 8v2.500h2.500M4.500 5.500C6.500 2.500 10.500 2 13 4.500M13.500 1.500V5H10",
        "newFile": "M10.500 2.500H4v13h10V6zM10.500 2.500V6H14M9 8.500v5M6.500 11h5",
        "stamp": "M7 3.500a2 2 0 0 1 4 0c0 1.500-.8 2-.8 3.500V9h3.300a1.500 1.500 0 0 1 1.500 1.500V12H3v-1.500A1.500 1.500 0 0 1 4.500 9h3.300V7c0-1.500-.8-2-.8-3.500zM3 15h12",
        "chevron": "M6.500 7.800L9 10.300l2.500-2.500",
        "firstPage": "M5 4.500v9M12.500 5L8.500 9l4 4",
        "previousPage": "M11 5L7 9l4 4",
        "nextPage": "M7 5l4 4-4 4",
        "lastPage": "M13 4.500v9M5.500 5l4 4-4 4",
        "minus": "M4 9h10",
        "fitPage": "M3 6.500V3h3.500M11.500 3H15v3.500M15 11.500V15h-3.500M6.500 15H3v-3.500M6.500 6.500h5v5h-5z"
    })
    implicitWidth: Theme.iconSize
    implicitHeight: Theme.iconSize

    Shape {
        anchors.centerIn: parent
        width: 18
        height: 18
        scale: icon.width / 18
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: icon.color
            strokeWidth: Theme.iconStroke
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathSvg { path: icon.paths[icon.name] || "" }
        }
    }
}
