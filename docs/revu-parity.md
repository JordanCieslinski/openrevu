# OpenRevu and Bluebeam Revu 21

A working checklist, started 2026-12-28. The Revu side comes from Bluebeam's public help pages. Not every page was
read, so this list can miss features: the detail pages for the Markups List, Tool Chest, Sets, Links, Spaces and
Compare are still to be checked.

- **Yes**: a user can reach it in the window today.
- **Partly**: reachable, but does less than Revu.
- **Building**: being written now.
- **Next**: planned after that.
- **Later**: not scheduled.
- **No**: out of scope.

"Yes" means it is reachable. It does not claim identical behavior.

## Markups

| Feature | State | Notes |
| --- | --- | --- |
| Rectangle, ellipse, line, arrow, polyline, pen | Yes | Shapes group |
| Text box, callout, note | Yes | Text formatting is below |
| Highlight, underline, strikeout, squiggly | Yes | |
| Cloud | Yes | Rectangle and polygon. A moved corner redraws the scallops |
| Cloud+ (cloud with a callout) | Yes | One item in the list and CSV. The text box has a fixed leader; its elbow cannot be dragged |
| Polygon, arc, dimension | Yes | Dimension text is typed, not measured. An arc is reshaped by its three points |
| Freehand highlighter, eraser | Yes | The eraser works on pen and highlighter lines only |
| Hatch fills | Yes | Preset patterns, on rectangles, ellipses and polygons. Custom pattern sets: Later |
| Format painter | Yes | |
| Font, bold, italic, alignment | Partly | Helvetica, Times and Courier only. Whole box, not single words |
| Line styles and line ends | Yes | Right-click menu |
| Group, align, distribute, edit vertices | Yes | |
| Bring to front, send to back, lock | Yes | Order is among the markups of one page |
| Copy highlights, stamps and measurements | Yes | Also saved to the Tool Chest |
| Images, snapshot, links | Yes | Image from camera or scanner: Later |
| Flip, lasso select, spelling check | Later | |

## Forms

| Feature | State | Notes |
| --- | --- | --- |
| Fill a form | Partly | Name picker and text prompt. Building: fill on the page |
| Create text, checkbox, radio, dropdown, list, button and signature fields | Building | |
| Edit, move, delete and order fields | Building | |
| Highlight fields, reset form | Building | |
| Import and export form data | Building | |
| Detect fields automatically | Later | |
| Form JavaScript and calculated fields | No | Scripts in a PDF are never run |

## Views

| Feature | State | Notes |
| --- | --- | --- |
| Tabs, thumbnails, bookmarks, layers, search | Yes | |
| Split view | Yes | Two editable panes, side by side or top and bottom, with their own tabs; synced pan and zoom keeps a page offset |
| Sync pan and zoom | Yes | |
| More than two splits, detached windows | Later | Revu allows 16 |
| Side-by-side pages, full screen, presentation | Later | |

## Stamps and signatures

| Feature | State | Notes |
| --- | --- | --- |
| Stamps, dynamic stamp, visual signature | Yes | |
| Custom stamps | Next | Finished and tested. The menu item is still to be added |
| Digital signing and checking | Yes | |
| Apply a stamp to many pages or files | Later | |

## Measuring and takeoff

| Feature | State | Notes |
| --- | --- | --- |
| Calibrate, presets, ratio, page scales, viewports | Yes | |
| Length, perimeter, area, volume, diameter, angle, count | Yes | |
| Room fill | Yes | Needs a closed outline. Revu's Dynamic Fill also has temporary boundaries |
| Count matching symbols | Yes | |
| Radius (center and three-point), cutout tools, sketch to scale | Next | Cutouts exist in files and in fill, not as tools |
| Rates, legends, spaces, Excel export | Yes | The workbook is independent, with no live link |
| Takeoff by Claude in the open app | Next | Finished and tested with a stand-in client. The switch is still to be added |

## Documents

| Feature | State | Notes |
| --- | --- | --- |
| Insert, delete, rotate, move, extract, split, crop, label | Yes | |
| Page panel: cut, copy, paste, extract, replace, drag to reorder | Building | Rotate, delete, insert blank and move one page work there today |
| Printing | Partly | Fits each page to the paper. Building: preview, actual size, grayscale, selected pages |
| Headers, footers, watermarks, Bates numbers | Yes | |
| Flatten | Partly | Whole document, undo only until closed. Next: chosen pages, and unflatten |
| Grayscale | Next | Finished and tested. The menu item is still to be added |
| Redaction, OCR, compression, PDF/A, encryption | Yes | OCR and PDF/A need extra programs |
| Compare documents | Yes | |
| Automatic bookmarks and sheet links, slip-sheeting | Yes | |
| Erase content, edit page text | Later | |
| Batch work in the window | Later | Many batch commands exist in `openrevu-cli` |
| Sets | Partly | Local project catalogs, not Revu sets |

## Out of scope

| Feature | Why |
| --- | --- |
| Studio Sessions and Projects | Bluebeam's own cloud service. OpenRevu has direct peer review (beta) |
| AutoCAD, Revit, SolidWorks and Office plugins | Depend on those programs |
| 3D PDF models | Not supported by the PDF engine used here |
| PDF printer driver | A separate system component |
| SharePoint and ProjectWise links | Need company accounts and servers |
