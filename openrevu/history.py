"""Names for the steps in Undo History. A step is named after the function that made it, unless it gave a label."""
from __future__ import annotations

NAMES = {
    "add_rect": "Add rectangle", "add_ellipse": "Add ellipse", "add_line": "Add line or arrow",
    "add_polyline": "Add polyline", "add_polygon": "Add polygon", "add_freehand": "Draw with pen",
    "add_cloud": "Add cloud", "add_cloud_polygon": "Add cloud polygon", "add_cloud_plus": "Add Cloud+",
    "add_highlighter": "Draw with highlighter", "add_highlight": "Highlight text", "add_underline": "Underline text",
    "add_strikeout": "Strike out text", "add_squiggly": "Squiggly underline", "add_text": "Add text box",
    "add_callout": "Add callout", "add_note": "Add note", "add_reply": "Add reply", "add_stamp": "Add stamp",
    "add_image_stamp": "Add picture", "add_from_dict": "Paste markup", "paste_xref": "Paste markup",
    "paste_many": "Paste markups", "add_length": "Measure length", "add_perimeter": "Measure perimeter",
    "add_area": "Measure area", "add_rect_area": "Measure area", "add_ellipse_area": "Measure area",
    "add_angle": "Measure angle", "add_diameter": "Measure diameter", "add_radius": "Measure radius",
    "add_radius_arc": "Measure radius", "add_count": "Count", "add_cutout": "Add cutout", "add_dimension": "Add dimension",
    "add_arc": "Add arc", "set_colors": "Change colour", "set_width": "Change line width",
    "set_opacity": "Change opacity", "set_subject": "Change subject", "set_comment": "Change comment",
    "set_status": "Set status", "set_custom": "Set column value", "set_scale": "Set scale",
    "add_viewport": "Add viewport scale", "remove_viewport": "Remove viewport", "set_unit_style": "Change units",
    "add_column": "Add column", "set_column": "Change column", "remove_column": "Remove column",
    "move": "Move markup", "resize": "Resize markup", "reshape": "Reshape markup", "delete": "Delete markup",
    "_delete_items": "Delete markups", "_edit_selection": "Change markups", "_prop": "Change properties",
    "_prop_many": "Change properties", "set_locked": "Lock or unlock", "erase": "Erase lines",
    "format_text": "Format text", "set_text": "Edit text", "set_hatch": "Change hatch",
    "paint_format": "Format painter", "rotate_pages": "Rotate pages", "move_page": "Move page",
    "reorder": "Reorder pages", "crop_page": "Crop page", "delete_pages": "Delete pages", "insert_pdf": "Insert pages",
    "insert_image_page": "Insert image page", "insert_blank": "Insert blank page", "set_toc": "Change bookmarks",
    "add_bookmark": "Add bookmark", "add_link_uri": "Add link", "add_link_goto": "Add link", "ocr": "OCR",
    "watermark": "Add watermark", "watermark_image": "Add image watermark", "header_footer": "Add header and footer",
    "bates": "Add Bates numbers", "mark_redaction": "Mark for redaction", "mark_redaction_text": "Mark text for redaction",
    "apply_redactions": "Apply redactions", "flatten": "Flatten", "unflatten": "Unflatten", "grayscale": "Grayscale",
    "set_metadata": "Change properties of the PDF", "set_layer": "Show or hide layer",
    "auto_bookmarks": "Make bookmarks", "auto_hyperlinks": "Make links", "place": "Add stamp",
    "add_signature_text": "Add signature", "set_page_labels": "Set page labels", "stamp_pages": "Stamp pages",
    "set_form_value": "Fill in a field", "set_value": "Fill in a field", "reset_form": "Reset form",
    "import_data": "Import form data", "add_field": "Add form field",
}


def describe(name: str) -> str:
    if name in NAMES:
        return NAMES[name]
    if " " in name:                                  # a label given as words
        return name
    words = name.strip("_<>").replace("_", " ")
    return words[:1].upper() + words[1:] if words and words not in ("wrapper", "lambda", "write") else "Change"


def steps(d) -> tuple[list[str], list[str]]:
    """(done steps oldest first, undone steps in the order they can be done again)."""
    return [describe(n) for n in d._undo_names], [describe(n) for n in reversed(d._redo_names)]
