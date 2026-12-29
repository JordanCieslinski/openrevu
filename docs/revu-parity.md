# OpenRevu and Bluebeam Revu 21

A working checklist, started 2026-12-28. The Revu side comes from Bluebeam's public help pages. Not every page was
read, and some only as summaries, so this list can miss features or details.

- **Yes**: a user can reach it in the window today.
- **Partly**: reachable, but does less than Revu.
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
| Hatch fills | Yes | Preset patterns and your own (with `.pat` import), on rectangles, ellipses and polygons |
| Format painter | Yes | |
| Font, size, colour, bold, lists, spacing | Yes | Per word, in text boxes, callouts and Cloud+. Helvetica, Times and Courier only |
| Line styles and line ends | Yes | Right-click menu |
| Group, align, distribute, edit vertices | Yes | |
| Bring to front, send to back, lock | Yes | Order is among the markups of one page |
| Copy highlights, stamps and measurements | Yes | One or several, also saved to the Tool Chest |
| Edit several markups at once, paste in place | Yes | Takeoff properties are edited one markup at a time in the panel, several from the right-click menu |
| Multiply, offset, same size, numbered sequences | Yes | Offset is not for arcs or clouds |
| Rotate markups | Yes | Any angle: handle, Rotation in Properties, or Rotate. Shapes, text boxes, stamps and pictures. Not notes, text highlighting, legends, Cloud+, count marks or other programs' callouts |
| Images, snapshot | Yes | Paste from the clipboard, crop, restore, replace. Image from camera or scanner: Later |
| File attachments, page flags | Yes | Attached programs are never opened |
| Links | Yes | Pages, saved views, web addresses and other PDFs; edit, move, delete. Programs are never started |
| Flip | Yes | Highlights cannot be flipped, and text only moves |
| Lasso select | Yes | Shift-drag also selects by window or crossing |
| Spelling check | Yes | While typing and for the whole document. Uses the spelling service of Windows or macOS, a word list on Linux. Notes and replies are only checked with the document |

## Markups List

| Feature | State | Notes |
| --- | --- | --- |
| List, text search, status, replies, custom columns | Yes | Text, number, choice, checkmark and date columns; formulas have rounding, min, max and if |
| Filter, sort, group, hide markups, choose and reorder columns | Yes | Hidden markups still print; the print window says so |
| Custom statuses | Yes | Stored in the PDF |
| Import and export markups between files | Yes | OpenRevu's own file keeps everything. XFDF leaves out measurements and stamps, and is not checked against Revu |
| Summary report | Yes | PDF, Excel, CSV and XML, with chosen columns, order, groups and pictures |

## Tool Chest

| Feature | State | Notes |
| --- | --- | --- |
| Saved tools, .btx import | Yes | .btx import is not checked against a file from Revu |
| Tool sets: create, order, share, scale to the drawing | Yes | A saved callout keeps only its text box |
| Use a saved tool to draw, recent tools, number keys | Yes | Stamps and grouped tools are placed as copies only |

## Forms

| Feature | State | Notes |
| --- | --- | --- |
| Fill a form | Yes | Typed on the page; Tab moves between fields. Dynamic XFA forms are not supported |
| Create text, checkbox, radio, dropdown, list, button and signature fields | Yes | Document > Forms. Buttons do nothing when clicked |
| Edit, move, delete and order fields | Yes | Properties open in a small window |
| Highlight fields, reset form | Yes | |
| Import and export form data | Yes | |
| Detect fields automatically | Yes | One page at a time, with a preview. Not on scans or in tables drawn as separate lines |
| Form JavaScript and calculated fields | No | Scripts in a PDF are never run |

## Views

| Feature | State | Notes |
| --- | --- | --- |
| Tabs, thumbnails | Yes | |
| Bookmarks | Yes | Nested, renamed, moved, with saved views; import and export |
| Layers | Yes | Show, add, rename, nest, order, lock, print setting, assign markups or page content, flatten |
| Search | Yes | Text and markups; page, document, open files or a folder; match case, whole words; mark the results |
| Dim the drawing, grid, rulers, snapping | Yes | Lines can be shown thicker, not thinner |
| Split view | Yes | Two editable panes, side by side or top and bottom, with their own tabs; synced pan and zoom keeps a page offset |
| Sync pan and zoom | Yes | |
| More than two splits, detached windows | Yes | Up to 16 panes, nested; a tab can move to its own window for a second monitor. Kept in the session and in profiles. Not tried on a Mac or on a real second monitor |
| Side-by-side pages, full screen, presentation | Yes | Not yet tried on a Mac display |

## Stamps and signatures

| Feature | State | Notes |
| --- | --- | --- |
| Stamps, dynamic stamp, visual signature | Yes | |
| Custom stamps | Yes | Sign > Manage stamps, and the stamp list |
| Digital signing and checking | Yes | PKCS#12 signing, certifying (no changes, forms and signing, also comments) and checking. Later comments cannot be judged |
| Apply a stamp to many pages or files | Yes | File > Batch for many files |

## Measuring and takeoff

| Feature | State | Notes |
| --- | --- | --- |
| Calibrate, presets, ratio, page scales, viewports | Yes | |
| Length, polylength, perimeter, area, volume, diameter, angle | Yes | Units for each quantity, depth edited later, wall area with openings, slope, rise and drop. Volume of a sloped area is plan area times depth |
| Count | Yes | Eight symbols or a stamp or picture from the library, size, colour, remove by clicking, resume |
| Dynamic Fill | Yes | Preview, close gaps, edge offset, temporary boundaries, encircle, leak warning; makes area, perimeter, length, volume, wall area, polygon or space |
| Count matching symbols | Yes | Also turned by quarter turns, mirrored, or within a region |
| Radius (center and three-point), cutout tools, sketch to scale | Yes | Cutouts can be deleted, not moved on their own |
| Rates, Excel export | Yes | The workbook is independent, with no live link |
| Legends, spaces | Yes | Legends are tables that follow the markups. Spaces are outlines that nest. A space includes its columns |
| Takeoff by Claude in the open app | Yes | File > Allow Claude to connect; off at every start. Not a Revu feature |

## Documents

| Feature | State | Notes |
| --- | --- | --- |
| Insert, delete, rotate, move, extract, split, crop, label | Yes | |
| Page panel: cut, copy, paste, extract, replace, drag to reorder | Yes | Right-click a thumbnail |
| Printing | Yes | Preview, fit, actual size or percent, grayscale, page ranges and selected pages |
| Headers, footers, watermarks, Bates numbers | Yes | Edited or removed later when made with OpenRevu; Bates numbers can run across files |
| Flatten and unflatten | Yes | All or some pages, kinds or the selection. Form fields cannot be unflattened |
| Grayscale | Yes | Document > Grayscale. Hatched areas get a gray overlay, and scanned pages can grow |
| Redaction, OCR, compression, PDF/A | Yes | OCR and PDF/A need extra programs |
| Passwords and permissions | Yes | Open and owner passwords, allowed actions. OpenRevu shows the limits but does not enforce them while you work |
| Repair a damaged PDF, undo history, save all, export pages as pictures | Yes | A repair is always saved as a new file |
| Compare documents | Yes | Changes become clouds in the Markups List. Automatic or three-point alignment. Not yet tried on real scanned sets |
| Overlay pages | Yes | Each sheet has a colour and its own layer. Hidden layers of a source file show up |
| Automatic bookmarks and sheet links | Yes | Automatic bookmarks replace the old ones. Links also go to sheets in other files |
| Slip-sheeting | Yes | Lines up sheets that were shifted, not turned or resized |
| Erase content, edit page text and pictures | Yes | Text one line at a time, without reflow. Gradient fills cannot be erased |
| Batch work in the window | Yes | Flatten, stamp, number, grayscale, reduce, rotate, crop, export, combine, split. OCR in a batch is not tested |
| Sets | Yes | Stored as a small file with the paths of the PDFs |
| Keyboard shortcuts, profiles | Yes | Can be saved to a file and shared |

## Out of scope

| Feature | Why |
| --- | --- |
| Studio Sessions and Projects | Bluebeam's own cloud service. OpenRevu has direct peer review (beta) |
| AutoCAD, Revit, SolidWorks and Office plugins | Depend on those programs |
| 3D PDF models | Not supported by the PDF engine used here |
| PDF printer driver | A separate system component |
| SharePoint and ProjectWise links | Need company accounts and servers |
