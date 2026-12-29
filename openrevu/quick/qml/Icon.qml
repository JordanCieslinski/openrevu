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
        "callout": "M7 3h8v6H7zM7 9l-4 6M3 15v-3.5M3 15h3.500",
        "note": "M4 3h10v8l-4 4H4zM14 11h-4v4M6.500 6.500h5M6.500 9h3",
        "highlight": "M5 11l6-7 3 2.800-6 7H5.500zM3 15.500h12",
        "measure": "M2 12L12 2l4 4L6 16zM6 8l2 2M9 5l2 2",
        "length": "M3 9h12M3 5.500v7M15 5.500v7",
        "area": "M4 4h10v10H4zM4 9l5-5M4 14L14 4M9 14l5-5",
        "perimeter": "M4 4h10v10H4zM2.500 2.500h3v3h-3zM12.500 12.500h3v3h-3z",
        "count": "M5 3.500a1.800 1.800 0 1 0 .01 0zM13 3.500a1.800 1.800 0 1 0 .01 0zM5 11a1.800 1.800 0 1 0 .01 0zM13 11v4M11 13h4",
        "calibrate": "M3 12h12M3 9v6M15 9v6M9 3v5M7 5.500L9 3l2 2.500",
        "more": "M3.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0M8.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0M13.700 9a.3.3 0 1 0 .6 0a.3.3 0 1 0-.6 0",
        "search": "M8 3.500a4.500 4.500 0 1 0 .01 0zM11.500 11.500L15 15",
        "list": "M3 5h12M3 9h12M3 13h12",
        "share": "M9 11V2M6 5l3-3 3 3M4 9v6h10V9",
        "sidebar": "M3 4h12v10H3zM7 4v10",
        "close": "M5 5l8 8M13 5l-8 8",
        "plus": "M9 4v10M4 9h10",
        "pan": "M6 9.500V4.800a1.100 1.100 0 0 1 2.200 0V8.500M8.200 8V3.800a1.100 1.100 0 0 1 2.200 0V8.500M10.400 8.500V4.800a1.100 1.100 0 0 1 2.200 0v6.700c0 2.500-1.700 4-4 4-2 0-2.900-.8-3.9-2.500L3.200 10.200c-.5-1 .8-1.800 1.600-.8L6 11V9",
        "textSelect": "M6.500 3c1.500 0 2.500.700 2.500 2v8c0 1.300-1 2-2.500 2M11.500 3C10 3 9 3.700 9 5M9 13c0 1.300 1 2 2.500 2M7.500 9h3"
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
