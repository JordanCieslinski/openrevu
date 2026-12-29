"""The named commands: the More menu, the search field and the Mac menu bar all read this list."""
import sys

# The Control key itself: on macOS Qt calls Command "Ctrl" and Control "Meta".
CONTROL = "Meta" if sys.platform == "darwin" else "Ctrl"

# (id, title, key sequence, menu)
COMMANDS = [
    ("open", "Open…", "Ctrl+O", "File"),
    ("save", "Save", "Ctrl+S", "File"),
    ("saveAs", "Save As…", "Ctrl+Shift+S", "File"),
    ("saveCopy", "Save a Copy…", "", "File"),
    ("flattenCopy", "Save a Flattened Copy…", "", "File"),
    ("closeTab", "Close Tab", "Ctrl+W", "File"),
    ("nextTab", "Show Next Tab", CONTROL + "+Tab", "View"),
    ("previousTab", "Show Previous Tab", CONTROL + "+Shift+Tab", "View"),
    ("undo", "Undo", "Ctrl+Z", "Edit"),
    ("redo", "Redo", "Ctrl+Shift+Z", "Edit"),
    ("duplicate", "Duplicate", "Ctrl+D", "Edit"),
    ("delete", "Delete", "", "Edit"),
    ("selectAll", "Select All on Page", "Ctrl+A", "Edit"),
    ("search", "Search", "Ctrl+K", "Edit"),
    ("fitWidth", "Fit Width", "Ctrl+0", "View"),
    ("fitPage", "Fit Page", "Ctrl+9", "View"),
    ("zoomIn", "Zoom In", "Ctrl+=", "View"),
    ("zoomOut", "Zoom Out", "Ctrl+-", "View"),
    ("actualSize", "Actual Size", "Ctrl+1", "View"),
    ("sidebar", "Show or Hide Sidebar", "Ctrl+Alt+S", "View"),
    ("markups", "Show or Hide Markups List", "Ctrl+Shift+M", "View"),
    ("appearanceSystem", "Appearance: Follow System", "", "View"),
    ("appearanceLight", "Appearance: Light", "", "View"),
    ("appearanceDark", "Appearance: Dark", "", "View"),
    ("tool:select", "Select", "V", "Tools"),
    ("tool:pen", "Pen", "P", "Tools"),
    ("tool:rectangle", "Rectangle", "R", "Tools"),
    ("tool:ellipse", "Ellipse", "E", "Tools"),
    ("tool:line", "Line", "L", "Tools"),
    ("tool:arrow", "Arrow", "A", "Tools"),
    ("tool:cloud", "Cloud", "C", "Tools"),
    ("tool:polygon", "Polygon", "G", "Tools"),
    ("tool:text", "Text Box", "T", "Tools"),
    ("tool:callout", "Callout", "O", "Tools"),
    ("tool:note", "Note", "N", "Tools"),
    ("tool:highlight", "Highlight", "H", "Tools"),
    ("tool:length", "Length", "M", "Tools"),
    ("tool:area", "Area", "Shift+A", "Tools"),
    ("tool:perimeter", "Perimeter", "Shift+P", "Tools"),
    ("tool:count", "Count", "K", "Tools"),
    ("tool:calibrate", "Calibrate Scale…", "S", "Tools"),
    ("scale", "Set Scale…", "", "Tools"),
]
NEEDS_DOCUMENT = {c[0] for c in COMMANDS} - {"open", "search", "sidebar", "appearanceSystem", "appearanceLight",
                                             "appearanceDark"}
