"""Icons for tools and actions.

Almost all icons come from the Lucide set (ISC licence, bundled in icons_svg/ with its licence text).
Squiggly and Redact have no Lucide match, so they are drawn here with the same stroke style.
Icons are drawn from SVG text, so they stay sharp at any size and any colour."""
from __future__ import annotations

import os
import re

from PyQt5 import QtCore, QtGui, QtSvg

SVG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons_svg")
INK = "#2b2b2f"
BLUE = "#0b5cc4"
STROKE = 1.8  # a little lighter than Lucide's default of 2, so small icons look clean

# icon name -> Lucide file (without .svg). Tool names match the tool names used by the canvas.
FILES = {
    # tools
    "Select": "mouse-pointer-2", "Pan": "hand", "Rectangle": "rectangle-horizontal", "Ellipse": "circle",
    "Line": "slash", "Arrow": "move-up-right", "Polyline": "waypoints", "Cloud": "cloud", "Pen": "pen",
    "Highlight": "highlighter", "Underline": "underline", "Strikeout": "strikethrough", "Text": "type",
    "Callout": "message-square-text", "Note": "sticky-note", "Stamp": "stamp", "Signature": "signature",
    "Calibrate": "ruler", "Length": "ruler-dimension-line", "Perimeter": "hexagon", "Area": "pentagon",
    "Fill": "paint-bucket", "RectArea": "square-dashed", "EllipseArea": "circle-dashed", "Volume": "box",
    "Diameter": "diameter", "Angle": "triangle-right", "Count": "map-pin", "Viewport": "fullscreen", "Image": "image", "Snapshot": "camera", "Link": "link", "CopyText": "scan-text", "Attach": "paperclip", "Flag": "flag",
    # actions and panels
    "open": "folder-open", "save": "save", "undo": "undo-2", "redo": "redo-2", "zoom-in": "zoom-in",
    "zoom-out": "zoom-out", "fit-width": "move-horizontal", "fit-page": "maximize", "page-up": "chevron-up",
    "page-down": "chevron-down", "print": "printer", "search": "search", "delete": "trash", "copy": "copy",
    "duplicate": "copy-plus", "bookmark": "bookmark", "thumbnails": "gallery-thumbnails", "layers": "layers",
    "properties": "sliders-horizontal", "toolchest": "wrench", "measure": "ruler", "images": "images",
    "add": "plus", "close": "x", "keep": "pin", "reply": "reply", "auto": "wand-sparkles", "line-colour": "pen-line",
    "fill-colour": "paint-bucket", "sheets": "file-stack",
}
MEASURE_TOOLS = {"Calibrate", "Length", "Perimeter", "Area", "Fill", "RectArea", "EllipseArea", "Volume",
                 "Diameter", "Angle", "Count", "Viewport", "Radius", "Radius3", "CutPolygon", "CutRect", "CutEllipse",
                 "SketchRect", "SketchEllipse", "SketchLine", "SketchPolygon", "Polylength", "WallArea"}
_cache: dict = {}
ON_COLOURS: dict = {}       # icon colour -> the colour it takes on a checked button (filled by the themes)


def _svg_for(name: str, color: str) -> str | None:
    """SVG text for an icon, recoloured and with a uniform stroke width. None if the name is unknown."""
    file = FILES.get(name)
    if file is None:
        return None
    path = os.path.join(SVG_DIR, file + ".svg")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    text = text.replace("currentColor", color)
    return re.sub(r'stroke-width="[^"]*"', f'stroke-width="{STROKE}"', text, count=1)


_DRAWN = {   # the shape tools
    "Polygon": '<path d="M4 9 L12 3 L21 9 L17 20 L6 18 Z"/>',
    "PolyCloud": ('<path d="M6 7 a3.4 3.4 0 0 1 6 -1.5 a3.4 3.4 0 0 1 6.5 2 a3.4 3.4 0 0 1 0.5 6.5'
                  ' a3.4 3.4 0 0 1 -3.5 5 a3.6 3.6 0 0 1 -6.500 0 a3.4 3.4 0 0 1 -5 -4.500 a3.600 3.600 0 0 1 2 -7.500 Z"/>'),
    "CloudPlus": ('<path d="M4 5 a2.5 2.5 0 0 1 4.500 -1 a2.500 2.500 0 0 1 4.500 1 a2.500 2.500 0 0 1 0 4.500'
                  ' a2.500 2.500 0 0 1 -4.500 1.500 a2.500 2.500 0 0 1 -4.500 -1.500 a2.500 2.500 0 0 1 0 -4.500 Z"/>'
                  '<path d="M11 11 L14 14"/><rect x="11" y="14" width="10" height="7" rx="1"/>'),
    "Arc": ('<path d="M4 18 A 13 13 0 0 1 20 9"/><circle cx="4" cy="19" r="1.500" fill="INK"/>'
            '<circle cx="20.500" cy="10" r="1.500" fill="INK"/>'),
    "Dimension": '<path d="M3 7 V21 M21 7 V21 M3 15 H21 M6 12 L3 15 L6 18 M18 12 L21 15 L18 18 M8 7 H16"/>',
    "Highlighter": ('<path d="M3.500 17 c3 -8 6 4 9 -3 s5 -5 8 -7" stroke-width="5.500" stroke-opacity="0.4"/>'
                    '<path d="M3.500 17 c3 -8 6 4 9 -3 s5 -5 8 -7"/>'),
    "Eraser": '<path d="M8 20 L3.500 15.500 L13.500 5.500 L20.500 12.500 L13 20 Z M8.500 10.500 L15.500 17.500 M8 20 H21"/>',
    "Painter": ('<rect x="4" y="3" width="13" height="6" rx="1.500"/><path d="M17 6 H20.500 V12 H11.500 V15"/>'
                '<rect x="10" y="15" width="3" height="6" rx="1"/>'),
}


_DRAWN["Erase"] = ('<path d="M3 8 V3 H8 M16 3 H21 V8 M21 16 V21 H16 M8 21 H3 V16"/><path d="M8.500 8.500 L15.500 15.500 '
                  'M15.500 8.500 L8.500 15.500"/>')
_DRAWN["ErasePolygon"] = ('<path d="M4 8 L11 3 L21 9 L17 21 L6 18 Z" stroke-dasharray="3 2.400"/>'
                          '<path d="M9.500 9.500 L14.500 14.500 M14.500 9.500 L9.500 14.500"/>')
_DRAWN["EditContent"] = ('<path d="M3 5 V4 H13 V5 M8 4 V14 M6 14 H10"/><path d="M13 20 L14 16.500 L19.500 11 '
                         'L22 13.500 L16.500 19 Z"/>')
_DRAWN["Lasso"] = ('<path d="M7 16.500 C3 15 2 12 3 9 C4.500 4.500 10 3 15 4 C20 5 22.500 9 20.500 12.500 '
                  'C18.500 16 12 17 8 15.500" stroke-dasharray="3 2.400"/><circle cx="7" cy="17" r="2"/>'
                  '<path d="M7 19 C7 21 5 21.500 3.500 21.500"/>')

_DRAWN["Sequence"] = ('<path d="M4 8 L6.500 6 V18 M4 18 H9 M13 9 a3.500 3.500 0 0 1 7 0 c0 3 -7 5 -7 9 H20"/>')

_DRAWN.update({   # the drawing aids on the status bar
    "SnapContent": '<path d="M5 3 H14 L19 8 V12 M5 3 V21 H11"/><path d="M14 15 H21 V21 H14 Z"/>',
    "SnapMarkups": '<path d="M4 13 L9 4 L19 8"/><path d="M14 15 H21 V21 H14 Z"/><path d="M4 13 L14 18"/>',
    "SnapGrid": '<path d="M4 9 H20 M9 4 V20 M4 16 H11 M16 4 V11"/><path d="M14 14 H21 V21 H14 Z"/>',
    "Grid": '<path d="M3 9 H21 M3 15 H21 M9 3 V21 M15 3 V21"/>',
    "Rulers": '<path d="M3 3 H21 V9 H9 V21 H3 Z M13 3 V6 M17 3 V6 M3 13 H6 M3 17 H6"/>',
})

_PENCIL = '<path d="M13 19 L19.500 12.500 a1.700 1.700 0 0 1 2.500 2.500 L15.500 21.500 L12.500 22 Z"/>'
_DRAWN.update({   # radius, cut-outs (an area with a dashed hole) and sketch to scale (a shape with a pencil)
    "Radius": ('<circle cx="12" cy="12" r="9"/><path d="M12 12 L18.400 5.600"/>'
               '<circle cx="12" cy="12" r="1.500" fill="INK"/>'),
    "Radius3": ('<path d="M3 17 A 10.500 10.500 0 0 1 21 17"/><path d="M12 19 L17 9.500"/>'
                '<circle cx="3" cy="17.500" r="1.500" fill="INK"/><circle cx="12" cy="8" r="1.500" fill="INK"/>'
                '<circle cx="21" cy="17.500" r="1.500" fill="INK"/>'),
    "CutPolygon": '<path d="M3 4 H21 V20 H3 Z"/><path d="M8 15 L12 8 L16.500 15 Z" stroke-dasharray="2.500 2"/>',
    "CutRect": '<path d="M3 4 H21 V20 H3 Z"/><path d="M8 9 H16 V15 H8 Z" stroke-dasharray="2.500 2"/>',
    "CutEllipse": '<path d="M3 4 H21 V20 H3 Z"/><ellipse cx="12" cy="12" rx="5" ry="4" stroke-dasharray="2.500 2"/>',
    "SketchRect": '<path d="M10 16 H3 V4 H19 V9"/>' + _PENCIL,
    "SketchEllipse": '<path d="M9 17 C4 16 2 13 2 10 C2 6 6 3 11 3 C16 3 20 6 20 9"/>' + _PENCIL,
    "SketchLine": '<path d="M3 18 L7 5 L15 9"/>' + _PENCIL,
    "SketchPolygon": '<path d="M9 18 L3 14 L5 5 L15 3 L19 9"/>' + _PENCIL,
})


_DRAWN.update({   # an open run with its points, and a wall standing on a run
    "Polylength": ('<path d="M4 18 L9 7 L15 14 L20 5"/><circle cx="4" cy="18" r="1.500" fill="INK"/>'
                   '<circle cx="9" cy="7" r="1.500" fill="INK"/><circle cx="15" cy="14" r="1.500" fill="INK"/>'
                   '<circle cx="20" cy="5" r="1.500" fill="INK"/>'),
    "WallArea": '<path d="M3 9 L14 5 L21 9 V19 L14 15 L3 19 Z M14 5 V15"/>',
})


def _custom_svg(name: str, color: str) -> str | None:
    """Icons that Lucide does not have, in the same style."""
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">')
    if name == "Squiggly":  # the letter A with a wavy line below it
        return head + ('<path d="M7 15 L12 4 L17 15 M8.8 11 H15.2"/>'
                       '<path d="M3 20 q1.5 -2 3 0 t3 0 t3 0 t3 0 t3 0 t3 0"/></svg>')
    if name == "check":  # the tick in menus
        return head + '<path d="M5 12.5 L10 17.5 L19 7"/></svg>'
    if name in _DRAWN:
        return head + _DRAWN[name].replace("INK", color) + "</svg>"
    if name == "Redact":  # a black bar over two text lines
        return head + ('<path d="M4 6 H20 M4 18 H14"/><rect x="3" y="9.5" width="18" height="5" rx="1" '
                       f'fill="{color}"/></svg>')
    return None


def _render(svg: str, px: int) -> QtGui.QPixmap:
    pm = QtGui.QPixmap(px, px)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode("utf-8"))).render(p, QtCore.QRectF(0, 0, px, px))
    p.end()
    return pm


def tool_icon(name: str, size: int = 24, color: str | None = None) -> QtGui.QIcon:
    """Icon for a tool or action name. Measure tools are blue, everything else dark grey."""
    color = color or (BLUE if name in MEASURE_TOOLS else INK)
    key = (name, size, color)
    if key not in _cache:
        svg = _svg_for(name, color) or _custom_svg(name, color)
        icon = QtGui.QIcon()
        if svg is None:  # unknown name: a neutral dot, never an empty button
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3" '
                   f'fill="{color}"/></svg>')
        for scale in (1, 2):
            icon.addPixmap(_render(svg, size * scale))
            if color in ON_COLOURS:
                on = _render(svg.replace(color, ON_COLOURS[color]), size * scale)
                icon.addPixmap(on, QtGui.QIcon.Normal, QtGui.QIcon.On)
        _cache[key] = icon
    return _cache[key]


def has_icon(name: str) -> bool:
    return _svg_for(name, INK) is not None or _custom_svg(name, INK) is not None
