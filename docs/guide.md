# OpenRevu user guide: the classic app

> This guide is for the original OpenRevu by Vineet Padia. The app in the [README](../README.md) has a different interface.

[Overview and downloads](../README.md) · [Drawing shortcuts](#drawing-and-takeoff-shortcuts) · [Peer review](#peer-review-beta) · [Batch commands](#batch-commands) · [Known limits](#known-limits)

![OpenRevu start page with Open PDF and New from images buttons](start-page.png)

## Status

OpenRevu 1.0 focuses on local 2D drawings, review and estimating. It is not a full replacement for Bluebeam Revu. Group review is still beta.
Read the section "Known limits" before you use it for important work.

- The automatic tests pass on Linux, macOS, and Windows.
- The packaged program starts and passes a self-test on all three systems.
- Automated checks do not cover the full installation and desktop experience.
- Test the software on your own files before you depend on it.

## Install

### Packaged program (no Python needed)

Download the matching desktop package from the [latest release](https://github.com/vineetpadia/openrevu/releases/latest). You do not need Python. Don't download the source code ZIP to install the app.

- **Windows:** Run `*-Windows-Setup.exe` for a Start menu shortcut and uninstall entry. For portable use, extract the Windows ZIP and run `OpenRevu.exe` inside the extracted OpenRevu folder.
- **Linux:** Extract `*-Linux-Install.tar.gz` to a new folder. Run `sh Install.sh` there as your normal user. Or run `./OpenRevu/OpenRevu` from the extracted folder.
- **macOS:** Extract `*-macOS-app.zip` and move OpenRevu.app into Applications. Check the CPU architecture in the release notes first.

Keep the whole extracted folder for portable builds. Windows and macOS builds are unsigned and may be blocked by system policy. See [desktop package details](../packaging/README.md) for requirements and removal.

### From source

Use Python 3.12 (minimum 3.10).

```
python -m pip install -e ".[test]"
```

This command installs PyMuPDF and PyQt5. It also installs the optional packages for signatures and room fill.

Some functions need extra software:

| Function | What you need |
|---|---|
| OCR | The `tesseract` program on your PATH. Tested with version 5.5. |
| PDF/A export | The `gs` (Ghostscript) program on your PATH. Tested with version 10.07. |
| PDF/A check | The `verapdf` program on your PATH. Tested with version 1.31. |
| Room fill | `numpy` and `scipy`. Install them with `python -m pip install ".[fill]"` from the repository root. |
| Digital signatures | `pyhanko`. Install it with `python -m pip install ".[sign]"` from the repository root. |

## Start

Open the window:

```
openrevu drawing.pdf
```

You can open more than one file. Each file opens in its own tab.
You can also drag a PDF onto the window.

Run a batch command without the window:

```
openrevu-cli --help
```

Show the version, or check that the program works without a window:

```
openrevu --version
openrevu --selftest
```

Run the tests:

```
pytest
```

The tests do not open a visible window.

## Window layout

The window follows the Revu workflow.

| Part | What it does |
|---|---|
| **Start page** | Shows when no file is open. Use it to open a file or pick a recent file. |
| **Toolbar** | Open, save, undo, redo, Select, Pan, tool groups, zoom, and page buttons. |
| **Tool groups** | **Shapes**, **Text & Review**, **Stamp & Sign**, and **Measure**. Each button remembers the last tool that you used. Click the arrow to see all tools in the group. |
| **Properties toolbar** | Line colour, fill colour, width, and opacity. It changes the selected markup. If no markup is selected, it sets the values for new markups. |
| **Left panel** | Thumbnails, Bookmarks, Search, Layers, and Sheets. |
| **Right panel** | Properties, Tool Chest, and Measurements. |
| **Markups List** | A table of all markups, below the page. |
| **Status bar** | Shows the scale of the page, the page number, and the zoom. |

Point to an icon to see its name and shortcut.

## Split view

**View > Split view** has **Split side by side** (**Ctrl+2**), **Split top and bottom** (**Ctrl+H**, or **Ctrl+Shift+H** on a Mac) and **Open split / Close split** (**F6**). With a split open, choosing the other direction turns it.

- The new pane shows the current PDF at the same page. Each pane has its own tabs, zoom and page bar.
- Click in a pane to make it active: a blue line marks it, and the drawing tools move to it. Menus, shortcuts, panels, search, undo, save and print act on the active pane.
- Open a file while a pane is active to open it there. Right-click a tab to move it to the other pane or to show its document in both.
- Two views of one PDF are one document: one undo history and one saved state. A change made on one side shows on the other.
- With **Sync pan and zoom** ticked, both panes move together and keep their page offset, so page 1 beside page 3 stays that way. Going to a page (page bar, thumbnails, bookmarks) moves only that pane and sets a new offset. When a whole set nearly fits on screen, zoom in for the two panes to show different sheets.
- Tab titles name the sheet shown.
- Closing the split closes no file: tabs from the other panes move to the first. Closing a tab asks to save only when it is the last view of a changed document.

### More than two panes

- **View > Split view > Split this pane side by side** and **Split this pane top and bottom** divide the active pane. There can be up to 16. Drag a divider to size them. A pane that would become too small is not split.
- **Close this pane**, or the **x** at the right of a pane, moves its tabs to the pane beside it. **Close split** (**F6**) leaves one pane. No file is closed.
- Drag a tab onto another pane, or right-click it for **Move tab to next pane** or **Show in next pane too**.
- With more than two panes each has its own **Sync pan and zoom** box; the ticked panes move together. **View > Split view** has **Sync all panes** and **Sync no panes**.

### Detached windows

- Right-click a tab and choose **Move tab to a new window**, or drag the tab out of the window, for example onto a second monitor. The window has its own drawing tools and page bar, and can itself be split.
- The panels, menus, properties and Markups List of the main window follow the window or pane you used last. Keyboard shortcuts work in both. Clicking a panel or menu of the main window does not change which drawing they act on; clicking its drawing or a tab does.
- **Move back** (top right of the window, also in the tab menu) returns the tabs. Closing the window asks about unsaved changes as closing a tab does, unless the document is also open elsewhere. Quitting asks about every changed document first; **Cancel** leaves everything as it was.
- A detached window is independent: minimise the main window and it stays. Closing the main window closes it too, after asking about unsaved changes.
- On a Mac the menu bar at the top of the screen acts on the window you used last. Most dialogs open over the main window, and messages appear in its status bar.

### Coming back to an arrangement

- If you quit with more than one pane or with a detached window, starting OpenRevu without naming a file opens the same files in the same places. Files that have moved are left out and named in the status bar. A window from a monitor that is no longer connected opens on the main screen. PDFs that were never saved are not reopened.
- A profile keeps the shape of the panes and windows but no file names. Choosing it arranges the PDFs that are open and closes none.

## Page layout, full screen and presentation

- **View > Page layout** shows one page wide, two pages side by side, or two pages with the cover on its own. Each split pane keeps its own choice.
- **View > Full screen** (**F11**; also **Ctrl+Cmd+F** on a Mac). **Esc** leaves once nothing is being drawn or selected.
- **View > Presentation** (**F5**) shows one page at a time on black. Arrows, Space, Page Up/Down, the wheel and clicks turn pages; **Home**/**End** jump; **Esc** leaves. It is view only.

## Flip, flatten and stamp many pages

- **Flip horizontally / vertically** (right-click or **Edit**) mirrors the selected shapes, pen strokes and images; a group or selection flips as one. Text boxes, text stamps and notes only change place, so they stay readable. Measurements keep their value. Highlights and underlines cannot be flipped.
- **Document > Flatten markups** asks which pages and which kinds of markup, and whether to flatten form fields. Right-click has **Flatten selected…**. Locked markups and redaction marks stay.
- With **Allow unflatten**, **Document > Unflatten…** restores the markups later, even after saving. The originals stay inside the file, so do not use it to hide or permanently fix content. Without it nothing recoverable is kept. Form fields cannot be unflattened. A page rewritten since (for example by grayscale) cannot be restored.
- **Document > Stamp pages > Apply stamp to pages…** (also in the stamp list and **Manage stamps**) puts one stamp on a range of pages: a corner, the centre, or where the selected stamp sits on this page.

## Working with large drawings

Choose **View → Theme → Dark** or **Light**. OpenRevu remembers the choice without changing the PDF or its print colors. Use **Ctrl + mouse wheel** to zoom around the pointer. At high zoom the full page stays visible as a preview while the detailed area sharpens after you stop scrolling.

Use **View → Back** and **Forward** (Alt+Left / Alt+Right) to revisit page jumps with the previous zoom and scroll position. Each tab has its own history; reloading the drawing clears it.

![Dark interface with the same Riverbend sheet and a filtered Markups List](dark-theme.png)

**File → Print** fits the selected sheets to the printable area. Choose the current page, a page range or all pages. The app renders in strips to limit memory use. Fit-to-paper output is not a guaranteed scale print.

## Drawing and takeoff shortcuts

The main toolbar stays focused on drawing. These tools appear in menus or when you select a markup:

| Task | How |
|---|---|
| Snap to the drawing | **F8** toggles vector endpoints and line intersections for the active canvas. Hold **Alt** to bypass snapping; **Shift** constrains segments to 45° increments. Scanned pixels are not vectors. |
| Edit a selection | **Ctrl/Shift-click** to add or remove items, or drag from empty space with Shift held. **Ctrl+A** selects the current page. Nudge with arrows (Shift for a larger step). |
| Group or align | **Ctrl+G** groups on the page; **Ctrl+Shift+G** ungroups. Right-click a selection for alignment and distribution. Properties refer to the primary markup. |
| Reshape | Select a line or polygon and drag a vertex. Alt-click a segment to insert a vertex or a handle to remove one where supported. |
| Split view | **Ctrl+2** splits side by side, **Ctrl+H** top and bottom (**Ctrl+Shift+H** on a Mac); **F6** opens or closes the split. More panes and detached windows are under **View > Split view** and the tab menu. See [Split view](#split-view). |
| Count repeated symbols | **Measure → Find and count symbols**. Box one symbol, choose pages and sensitivity, review candidates and apply the checked counts in one undo step. Use symbols of the same size. Turned (90° steps) and mirrored symbols are found when ticked, and the search can be limited to a region you drag. |
| Estimate quantities | **Measure → Takeoff & estimates**, also available from the Measurements panel. |
| Organize projects | **File → Projects & revisions** opens or creates a local `.orproj` catalog. |

### Takeoff & estimates

- **Formula columns**: Add a numeric column such as `Unit price` from the Markups List header. Use `Value * [Unit price] * 1.1` for price with 10% waste. Missing inputs show `#ERR`. Formulas are read-only in Properties and included in exports.
- **Assemblies**: Give a measured subject material and labor rates per unit. Matching rates stack when subject, measurement kind and unit all match. These are simple cost assemblies, not bills of materials. Formula columns do not change assembly rates. Waste increases material only: 100 ft² at $2 material, 10% waste and $1 labor costs $320.
- **Cost review**: Switch from Measurements to By space or By subject. Check unpriced items before relying on the total. **Excel** creates an independent `.xlsx` with Summary, Takeoff and Rates sheets. Blue inputs include quantities and rates; formula totals update in the workbook. Assignments are fixed: do not reorder the rates. Changes do not flow back to the PDF. Re-export after editing drawings.
- **Spaces**: The **Spaces** panel on the right lists spaces nested (building, floor, room) with their areas and the markups in each. **Draw space** (click the corners, double-click to finish) or **Fill spaces** makes outlines of any shape; the name and number are read from text inside the room when there is any and stay editable. A markup belongs to the smallest space containing its center. Rectangular spaces drawn from the takeoff workspace keep working.
- **Legends**: **Measure > Legend…** (or **Table legend…** in the workspace) places a table of subjects with symbol, count and quantity, for this page, chosen pages or the whole document. Choose subjects, columns, title and font size; right-click it and pick **Edit legend…** to change them. It updates as markups change and moves, resizes and deletes like a markup. A locked legend is not updated. The older **Draw legend** text box still shows costs. Use **Export CSV** for itemized estimates.
- **Calibration**: When changing a scale with existing measurements, choose Recalculate, Keep values or Cancel. Recalculation updates affected quantities and labels in one undo step. Keeping values can mix calibrations. A measurement uses one scale at the mean of its vertices, not multiple partial scales. The most recently added matching viewport wins. Check boundaries and totals, especially after moving a markup or replacing a sheet.

### Local projects

Add saved PDFs, link a new revision as a separate file, search by sheet or text, and compare a revision with its predecessor. The SQLite catalog contains local paths and extracted text, **not PDF backups**. Protect the catalog like the drawings. Reindex changed files. Password-protected PDFs are not indexed.

Under **Project tools**, preview saved inputs before confirming. Choose a **new** destination folder. Save pending edits first.

- **Archive** includes complete PDFs for all revisions, not just visible content. Share `project.zip` privately. **Restore** validates SHA-256 checksums and builds a new `project.orproj` with numbered PDF filenames. Keep these files together. Checksums do not establish trust. Limits: 10,000 PDFs, 1 GiB each and 16 GiB total.
- **Slip-sheet** matches sheet numbers between the last two revisions of each eligible set, transferring older markups. Verify positions and scales, especially after rotation or size changes.
- **Links** adds internal links for matching sheet numbers in selectable text within each latest PDF, not between PDFs. Batch tools reject ambiguous numbers and signed or encrypted inputs.

## Basic use

1. Open a PDF.
2. Pick a tool in the toolbar or in the **Tool Chest** panel.
3. Click or drag on the page.
4. The tool returns to **Select** after each markup. Click the pin icon (**Keep tool**) to stay in the tool.
5. To change a markup, click it. Drag it to move it. Drag the square handle to resize it.
6. Right-click a markup to copy it, delete it, set its status, or reply to it.
7. Press **Ctrl+S** to save.

Use **View → Workspace** to switch between Reading, Review and Estimating or save a named arrangement of panels and toolbars. It does not change the drawing.

Right-click a shape for **Line style** (patterns and, on lines, endpoints), or plain FreeText for **Text size**. Right-click an empty area for **Dynamic stamp here**, or choose **Sign → Dynamic stamp**. Author, date and physical page number are fixed at placement. This is not a digital signature.

Press **Ctrl+Z** to undo and **Ctrl+Y** to redo. OpenRevu keeps the last 30 steps.

| Key | Tool | Key | Tool |
|---|---|---|---|
| V | Select | T | Text |
| H | Pan | O | Callout |
| R | Rectangle | N | Note |
| E | Ellipse | I | Highlight |
| L | Line | S | Stamp |
| A | Arrow | M | Length |
| Y | Polyline | K | Count |
| C | Cloud | F | Room fill |
| P | Pen | Shift+P | Polygon |
| Shift+C | Arc | Shift+K | Cloud+ |
| Shift+L | Dimension | Shift+I | Freehand highlighter |
| Shift+E | Eraser | Shift+F | Format painter |

**Cloud polygon** has no key. It is in the **Shapes** group.

### Shapes, text and order

- **Polygon** and **Cloud polygon**: click each corner. Double-click or press **Enter** to close.
- **Arc**: click the start, the end, then a point on the curve.
- **Dimension**: drag, or click both ends. Type the text and press **Enter**. The text is what you type. It is not measured.
- **Cloud+**: draw the outline like a cloud polygon, drag the text box, then type. **Ctrl+Enter** or a click elsewhere finishes. The Markups List and the CSV export show it as one item.
- **Freehand highlighter**: drag. **Eraser**: drag over pen or highlighter lines. It does not erase other markups.
- **Format painter**: click the markup to copy from, then each markup to change.
- **Esc** cancels a shape that you are drawing, and ends the eraser and the format painter.
- Double-click a text box, a dimension or a Cloud+ with **Select** to edit its text.
- A **Text box** or **Callout** is typed on the page: drag the box, type, then **Ctrl+Enter** or click elsewhere.
  The small bar gives the selected words **bold**, *italic*, underline, strikeout, colour, size and font, and the
  box bulleted or numbered lists, alignment, line spacing, vertical alignment and an inner margin. Other programs
  see the words as ordinary rich text. If the words are changed outside the editor, the formatting of single
  words is dropped. Rich text made by another program is shown, not edited.
- **Spelling**: unknown words get a red underline in the text box editor and in the **Comment** box; right-click
  one for suggestions, **Add to dictionary** or **Ignore**. **Edit > Check spelling…** (**F7**) walks through the
  comments, text boxes and replies of the whole document. Words with digits (A-101, 2x4) and short capitals are
  skipped. The spelling service of Windows or macOS is used (macOS is untested), on Linux a word list in
  `/usr/share/dict`. Without one the window says so and nothing is checked. **Add to dictionary** keeps a list of
  OpenRevu's own and does not change the system's.
- **Layers** panel: tick to show a layer (saved in the file); **New**, **Rename**, **Delete** (the content stays),
  **Up** and **Down**. **More** has: a layer inside another, **Locked**, **Printing** (as shown, always, never),
  putting the selected markups or whole pages' content on a layer, and **Flatten layers…**, which removes what is
  hidden and leaves no layers. Printing settings are used by OpenRevu's own printing and are stored in the PDF.
- **Erase content** (rectangle or polygon, next to **Redact**): removes what is in the area from the page itself.
  Lines are cut at the edge and filled shapes divided around it; a letter goes when its middle is inside; picture
  and scan pixels are blanked. Markups, links and fields stay. Gradient fills cannot be cut, which is said. One
  undo step; a signed PDF asks first. Undo and earlier saved copies still hold the content: use redaction and
  save for confidential text.
- **Edit page content** (same group): click a line of page text to change or delete it. Font, size, colour and
  place are kept; when the PDF's font lacks a letter, a similar one is used and the window says so before you
  accept. Click a page picture to drag it, size it by the corner, delete it (**Delete**) or replace it
  (right-click). One line at a time; text does not reflow.
- **Forms > Find fields automatically…**: proposes text fields, checkboxes and signature fields from
  underscores, lines and boxes near labels on the current page. Untick what you do not want, then **Create
  fields** (one undo step). Table cells drawn as separate lines, and scanned pages, are not recognised.
- **Own hatch patterns** (last entry of the **Hatch** list): write line families, or **Import .pat…** (files up to
  64 KB, 100 patterns, 16 families, 6 dashes). Patterns are kept per user; the markup stores a copy, so other
  people see it.
- Right-click a markup, or use the **Properties** panel, for **Hatch** (preset patterns on rectangles, ellipses and polygons), **Text format** (Helvetica, Times or Courier, bold, italic, alignment), **Bring to front**, **Send to back** and **Lock**. Which entries appear depends on the markup.
- A locked markup cannot be moved, changed or deleted until you unlock it. A lock is not a protection: other programs and people can remove it.

The **Insert** group has **Image**, **Snapshot** (copies a region to the clipboard as a picture),
**Copy text** (copies the text under a region), **Link**, **File attachment** (a paperclip on the page that
holds a file) and **Page flag** (a numbered flag; **F4** and **Shift+F4** step through them, and
**Document > Flags** lists them).
Click a link with **Select** or **Pan** to follow it. A link can go to a page (with a view), to a web or
e-mail address, or to another PDF. Web addresses (`http`, `https`, `mailto`) and other files are shown and
confirmed first. Programs and other kinds of file are never opened.
With the **Link** tool, click a link to move or resize it (**Delete** removes it) and double-click it to
change where it goes.

### Measure a drawing

1. Pick **Calibrate** (the ruler icon in the **Measure** group). Drag across a dimension that you know.
2. Enter the real length and the unit.
3. Pick **Length**, **Area**, or another measure tool.
4. For a polyline or a polygon, click each point. Double-click to finish.
5. Open **Measurement summary** to see the totals.

**Measure → Scale presets** offers architectural, engineering and metric scales for selected pages or a default. **Manage scales** lists page scales and lets you edit detail viewports. The uncalibrated indicator refers to the page outside detail viewports. In the status bar it is highlighted only while a measuring tool is active or when the document has measurements. Always check a known dimension before pricing work.

You can also set the scale as a ratio. Use the menu **Measure > Set scale by ratio**, or the **Measurements** panel.
The status bar always shows the scale of the current page.

To measure rooms, pick **Fill** (F) and click inside each room. The fill is a preview with a running total; a small bar floats over the drawing (drag it to move it). Click a filled area to remove it, drag to paint several, **Undo** to step back. **Apply** or **Enter** makes the results as one undo step; **Esc** or **Cancel** makes nothing. Set the scale first.

- **Close gaps up to** closes doors and breaks of that width or less (e.g. `3'6"`). **Edge offset** grows the area (`6"`) or shrinks it (`-6"`). **Skip islands under** leaves lettering and small symbols in the area; larger columns are cut out.
- **Line** and **Box** draw temporary boundaries that only the fill sees. Click one (or right-click in any mode) to delete it. **Existing markups also bound the fill** lets your lines and shapes close rooms too.
- **Encircle**: draw a rough outline around an object and it shrinks to what it encloses.
- **Make** any of Area, Perimeter, Polylength, Volume, Wall area, Polygon and Space. Volume and wall area need the depth or height.

If the fill would run out of a room, nothing is filled: the opening is marked in red with its width. Raise the gap or draw a Line across it. When OpenRevu is not sure it is a leak, **Fill anyway** keeps the area. If the area also takes in a smaller room through a door-sized opening, the opening is ringed in amber; openings much wider than a door are taken as part of the room without a warning. Walls are traced on pixels, so each edge is good to about a point or less on the sheet: well under 0.1% for a large room on a normal page, 1% or more for a small room on a very large sheet with hairline walls. Columns are cut out of Area and Volume, not out of Perimeter, Polylength, Wall area or the Space outline.

#### Radius

Pick **Radius (centre, edge)** (Shift+R), click the centre, then a point on the circle. For a curve whose centre you do not know, pick **Radius (three points)** and click three points along it, in order. Both are in **Measure > Radius**.

#### Cutouts

To take an opening out of an area or a volume, pick a tool from **Measure > Cut out of an area**: **Cutout polygon** (Shift+X; double-click or Enter to finish), **Cutout rectangle** or **Cutout ellipse**. The cutout goes into the selected area, or else into the topmost area under its first point. It must be inside the area and must not overlap another cutout.

To remove a cutout, select the area, click the cutout and press **Delete** (or right-click it and choose **Delete cutout**). The quantity is restored.

#### Sketch to scale

Pick a tool from **Measure > Sketch to scale** and click where the shape starts. If the page has no scale, OpenRevu asks for one.

- Rectangle (Shift+S) and ellipse: type width x height, for example `12'6" x 8'` or `3.5m x 800mm`, and press Enter. The click is the top left corner.
- Line and polygon: type each side as `length < angle`, for example `10' < 90`, and press Enter. Angles are in degrees, anticlockwise from the right: 0 is right, 90 is up. Press Enter on an empty line to draw.

Lengths can be `12'`, `12'-6"`, `6 1/2"`, `12ft 6in`, `3.5m`, `350cm`, `800mm` or `2yd`. A number with no unit is in the unit of the scale. Select **Record as a measurement** to get an area or a length instead of a plain shape. Esc cancels.

![Markups, bookmarks, and the page list](bookmarks-and-page2.png)

![Measurement summary](measurement-summary.png)

#### Quantities, units and properties

- **Measure > Units and precision** sets the units for length, area and volume, the number of decimals and SF/SY/CF/CY names for the document. A measurement can have its own units. Changing units never changes what was measured, and totals do not add different units together.
- Select a measurement to set depth or height, slope (`6:12`, `25%` or `30°`), rise, drop, openings, one or two wall sides, the quantity that is totalled, and what its label shows. The same settings are under **Measurement** in the right-click menu.
- A sloped area or length is the plan quantity times the square root of 1 + slope². Rise and drop are added to a length. Perimeter is not sloped.
- Wall area is (length or perimeter x height, less openings) x sides. Volume is plan area x depth. Openings larger than the wall are refused.
- **Polylength** measures an open run. **Wall area** measures a run and multiplies it by the height in the toolbar.
- With the **Count** tool, pick a symbol, size and colour in the toolbar. Click a mark to remove it. Right-click a count and choose **Resume count** to add to it.
- A stamp or picture from your stamp library can be the count symbol: it is listed under the built-in symbols.
  The drawing is stored in the file once, however many marks there are, and legends show it. **Size** is the
  longer side (48 pt when automatic, 72 pt at most). A text stamp with a date keeps the date of the moment you
  first click with it. **Resume count** works even when the stamp is no longer in the library. A live review
  does not send stamp marks.

## Editing and navigation

- **Search** (left panel): match case, whole words, page text, markups; this page, this document, all open
  documents or a folder of PDFs (cancel at any time; a file that cannot be read is listed). Tick results and
  use **With ticked** to highlight, underline, strike out, mark for redaction or add a link.
- **Bookmarks**: **Add** takes the view on screen; drag to nest and reorder; **F2** renames; **Delete**
  removes a bookmark and those under it; **More** changes the target, and exports or imports a file.
  **Auto** can add sheet bookmarks to the ones you have or replace them.
- **Edit, Arrange** (also on the right-click menu): **Multiply** in rows and columns, **Offset** a line or
  shape by a typed distance, **Rotate** by an angle, **Same width, height or size** (the last one clicked
  gives the size). Or drag the round handle above the selection to rotate (**Shift**: steps of 15 degrees).
- **Rotation**: rectangles, ellipses, lines and other shapes, text boxes, stamps and pictures turn to any
  angle. Type it (degrees clockwise) in **Rotation** in Properties, drag the round handle, or use **Rotate**.
  A turned markup stays what it was: resize it along its own sides, double-click a turned text box to type in it
  upright, and measurements stay those of the shape. 0 puts it back as it was. Other PDF viewers show the turn;
  a program that edits the markup may draw it upright again. Export to XFDF keeps the angle for OpenRevu only.
  A line or polygon counts its angle from how it was drawn. Not turned: notes, file attachments, highlighting
  and underlining, legends, count marks, cutouts, Cloud+, measurement labels and other programs' callouts.
  Turning several markups together turns them about their common middle. A live review does not send the angle:
  the others see the markup upright.
- **Selection**: Shift- or Ctrl-drag to the right selects what is fully inside, to the left what the box
  touches. The **Lasso** tool selects what you draw around.
- **Drawing aids** (View menu and status bar): snap to the drawing, to markups and to a grid, a grid
  (**View, Grid spacing**, in drawing units) and rulers. **Dim the page content** and **Thicken thin lines**
  change the screen only. MuPDF cannot draw lines thinner than they are.
- **Sequence** tool (Text & Review): each click places the next number, such as A-101. Set the prefix, first
  number, step and digits under **Edit, Sequence settings**; **Renumber selection** numbers the selected
  labels again in reading order. Copies of a label are plain text boxes.

## Features

### View

- Start page with recent files
- Tabs for many documents
- Continuous scroll, zoom, and fit to width
- Page thumbnails and bookmarks
- Text search with highlighted results
- Password-protected files
- Printing

### Markup

- Rectangle, ellipse, line, arrow, polyline, polygon, and arc
- Revision cloud (rectangle or polygon) and Cloud+ (cloud with a text box and leader)
- Dimension line with typed text
- Freehand pen, highlighter, and eraser
- Hatch fills and format painter
- Highlight, underline, strikeout, and squiggly underline
- Text box, callout, and note
- Stamps with name and date, and image stamps
- Visual signature
- Redaction marks
- Pictures (**Image** tool)
- Links to a page or a web address (**Link** tool)

A markup is a standard PDF annotation. Other PDF viewers can show it.
OpenRevu stores its own data (measurement values, scales, and review status) in custom keys.
Other viewers may ignore these keys. OpenRevu also reads supported rectilinear PDF page and detail scales, lengths and polygon areas from Revu-style PDFs. It writes standard measurement data for simple lengths and polygon areas where possible. OpenRevu’s own settings take precedence after saving. Existing third-party dictionaries are preserved rather than replaced, so recalibration may not appear in another reader. Check a known dimension after exchanging files. Do not rely on standard export for cutouts, volume, counts, geospatial or unequal-axis scales.

### Edit

- Select, move, resize, and delete a markup
- Cut, copy, paste, and duplicate (also highlights, stamps, and measurements)
- Bring to front, send to back, lock, and unlock
- Right-click menu
- Change color, fill, width, opacity, subject, and comment in the **Properties** panel
- Undo and redo. **Edit > Undo history** lists the steps; click one to go back or forward to it.
- **Paste** also takes a picture from the clipboard, including a **Snapshot**. Right-click a picture to
  **Crop** it, restore the whole picture or replace it. Cropped-off parts stay inside the file.

### Peer review (beta)

1. Everyone opens a byte-identical, saved PDF in OpenRevu 1.0. The host can invite seven guests on a trusted LAN or VPN. The host relays edits; no external service or account is required. Older review clients cannot join.
2. Choose **File → Peer review**. The host picks their reachable IPv4 address, starts hosting, then copies the invitation. Share it privately. The temporary TCP port must be reachable from each guest.
3. On each guest computer choose **Join**, paste the invitation, and click Join. Check the member count. Hide the dialog to draw; the status bar button reopens it.
4. New shapes, clouds, ink, notes and text boxes sync, including edits, deletion, comments, author, replies and statuses. Hatching, cloud scallops, dimension text drawing and text formatting are not shared: the others get the plain markup. Existing annotations, measurements, groups, custom fields, stamps, spaces, text highlights and document changes are not shared. Keep the review tab active and avoid changing the underlying pages. Save each copy separately.
5. During network loss keep the applications and review sessions open. A guest can **Reconnect** to merge offline changes. Concurrent edits to the same markup resolve as a whole by version counter, then writer ID (host wins ties); use Undo promptly to restore a replaced version. A full session (2,000 records including replies and deletions, or about 800 KB) requires starting over with one agreed saved copy. Disconnect before closing to invalidate the invitation.

Transport uses ephemeral X25519, pairing-code authentication and ChaCha20-Poly1305. Anyone with the invitation can act as a peer until hosting stops. This protocol has not had an independent security audit. The PDF itself is not transmitted. Protect the invitation and your local copies.

### Review

- Set a status: Accepted, Rejected, Cancelled, Completed, Reviewed, or your own. **Markups > Manage statuses**
  (above the list) adds, renames, colours, reorders and removes them. The list is stored in the PDF.
- Add replies to a markup
- Select several markups (Ctrl- or Shift-click in the list or on the page) and change them together in
  **Properties**. A field that differs shows "(mixed)"; only what you change is changed. Locked markups are
  skipped and reported. **Edit > Paste in place** (Ctrl+Shift+V) pastes at the original position.
- **Markups List**: right-click a column header to filter, sort, group, show, hide or move columns. The **Filters**
  menu saves and applies named filter sets. **View** groups and sorts, and hides markups on screen only (all, or
  those the filter leaves out); saving and printing always keep them. Number columns are totalled under the list.
- Add your own columns: text, number, choice (`Paint=1.5` gives a choice a number for formulas), checkmark, date,
  or formula. Each can have a default. Formulas have `round`, `roundup`, `rounddown`, `min`, `max`, `abs` and `if`.
- **Markups > Export markups** and **Import markups**: the OpenRevu format (`.ormk`) keeps everything except that
  a measurement is measured again with the page scale of the receiving document. XFDF is for other programs and
  does not keep measurement data, custom values, labels, checkmarks, layers, groups, hatches or stamp pictures.
- Export the list to a CSV file
- **Markups > Summary report**: choose columns, order, sorting and grouping, and save as PDF (with or without
  pictures), CSV, Excel or XML, or add the report to the end of the PDF
- **File > Export Markup Summary** makes the fixed PDF report as before

### Measure

- Scale by calibration or by ratio
- A separate scale for each page
- A separate scale for one area of a page (a viewport)
- Length, polyline length, perimeter, and area
- Area with cut-outs, rectangle area, and ellipse area
- Room area with the **Fill** tool
- Volume (area multiplied by depth)
- Diameter, radius (centre and edge, or three points on an arc) and angle
- Cutouts in existing areas and volumes; draw shapes to typed dimensions (sketch to scale)
- Counts, grouped by name
- Resize a measurement. OpenRevu measures it again. Cut-outs scale with their area.
- Lengths in feet and inches, for example `12' 6 1/2"` (**Measure > Show feet and inches**)
- Measurement summary and CSV export

### Tool Chest

The **Tool Chest** panel holds your own tool sets above the built-in tools. Click a set to fold it.

- **Add a tool:** right-click a markup, choose **Add to Tool Chest…** and pick a set, or a new one. With several markups selected they become one grouped tool. **My Tools** holds the tools saved by earlier versions.
- **Sets:** the **Sets** button, or a right-click on a set, creates, renames, deletes, moves and hides sets, shows a set as a grid, and imports or exports it. Drag tools within and between sets (hold **Ctrl** to copy). Right-click a tool to rename, move, copy or remove it.
- **Two modes:** a tool either places an exact copy (the copy mark) or draws a new markup with its look: color, fill, width, opacity, line style, hatch, font, subject, custom fields, depth and kind of measurement (the pen mark). Click the mark or double-click the tool to switch. Grouped tools and stamps can only be copied.
- **Recent Tools** fills itself with the last 12 looks you used. Turn it off in the **Sets** menu.
- **Keys 1–9** pick the first nine tools of the set marked **1–9** (**Pick with keys 1–9** in the set's menu) when the page has the focus.
- **Drawing scale:** give a set a scale and its placed copies are resized to the scale of the page. Measurements are computed again from the new shape.
- **Search** looks through every set by name and subject. Point at a tool to see both.
- **Set files** (`.ortools`) hold one set. An imported file is checked, and the tools that cannot be read are listed with the reason.

### Sheets

The **Sheets** panel keeps a record for each page: sheet number, title, discipline, and revision history.
The record is stored in the PDF, on the page. It stays with the page when you move, delete, or save pages.

- **Detect** finds the sheet numbers and titles from the text size. You can edit every value in the table.
- **Revision** adds a revision (name, date, description) to the selected sheets.
- **Index** inserts a sheet index page with a link to each sheet.
- **Slip** replaces sheets with a new version of the drawings. OpenRevu pairs the sheets by sheet number
  (or by page position). The markups, links, bookmarks, scales, and revision history stay with the new sheet.
  Sheets that are only in the new file are added at the end.
- Make a bookmark for each sheet, and a link from each sheet reference (for example "see A-102") to its page.

![The Sheets panel](sheets-panel.png)

The command `openrevu-cli sheets` makes the bookmarks and links in a batch.

### Pages

- Insert a blank page, a PDF, or an image
- Delete, rotate, move, and crop pages
- Extract pages, split a document, and merge documents
- Set page labels

The page commands are under **Document > Pages**.

### Document

- Header and footer. You can use `{page}`, `{pages}`, and `{date}`.
- Text watermark and image watermark
- Bates numbers

Header and footer, watermarks and Bates numbers are under **Document > Stamp pages**.
**Document > Edit headers and watermarks** changes or removes the ones that OpenRevu added, also after saving.
Those made by other programs or by earlier versions are not listed. Optimizing keeps them editable;
grayscale conversion and redaction can make them part of the page.

- **Document > Attachments** lists the files stored in the PDF: add, save out, open and delete. An attached file
  is never opened on its own, and OpenRevu warns before saving a program.
- **Document > Security and passwords**: a password to open, an owner password, and what people may do without
  the owner password (AES-256). Removing protection needs the owner password.
- **File > Export pages as images**: PNG, JPEG or TIFF, a page range and a resolution. A page is limited to
  120 million pixels.
- Flatten (put markups into the page). Flattened measurements are no longer in the takeoff.
- Grayscale: convert all or some pages to gray, with or without the markups. Text and line work stay vector.
  A page with hatch patterns gets a gray overlay instead, so its original colors are still in the file.
- Permanent redaction of text, images, and line art
- OCR text layer
- Document properties
- Form fields: create, list, and fill
- Show and hide layers
- Comparison of two versions of a drawing set (see below)
- PDF/A export (see below)
- File size optimization
- AES-256 encryption

### Slip sheets

**Document → Pages → Slip sheets…** replaces sheets in the open document from a newer file. Sheets are paired by sheet number, page label or page order, and every pair can be changed by hand in the table. Choose whether to keep markups, links, bookmarks and scales; whether old pages are removed, moved to the end or saved to a separate file; and whether to mark them as superseded. A shifted drawing can be lined up automatically (shifts only, not rotation or scale), and its markups move with it. Sheets with no match can be added. One Undo takes it all back. Locked markups are not moved.

### Batch link

**Document → Batch link sheet references…** finds sheet numbers in the text of one or several files and links them to the sheet they name. Tick off what you do not want before the links are added. You can limit the search to part of the page or give your own pattern (`#` a digit, `@` a letter, `?` any character, `*` up to any number of letters or digits). **Remove earlier links** takes away only the links an earlier batch link made. Links between files are relative, so keep the files together. With several files the results are written as copies unless you choose to change the originals.

### Batch

**File → Batch…** runs one job on many files: flatten, stamp, header/footer/page numbers, Bates numbers, grayscale, reduce file size, rotate, crop, OCR (needs Tesseract), markup summary, export, combine or split. Results are written beside each file with a suffix, or into a folder; an existing file is never written over. **Replace the original files** asks first. A damaged or locked file is reported and the others still run. Cancel stops after the file in progress, or after a few seconds.

### Sets

**File → Sets…** shows several PDFs as one list of sheets, grouped by category or file, with a filter and sorting. Sheets with the same number are stacked and the latest is on top: the newest revision date when all of them have one, otherwise the file added last. Add files or a whole project catalog. **View → Next sheet in set** and **Previous sheet in set** (Ctrl+PgDown, Ctrl+PgUp) move across files. **Print set** and **Export set as PDF** use the sheets shown. A set is a small `.orset` file with relative paths; a file that is missing stays in the set and is marked.

### Keyboard shortcuts

**Help → Keyboard shortcuts…** lists every command. Search, set, clear or reset keys; a key used twice must be resolved before OK. Import and Export move your keys to another computer. Keys used by the drawing itself (Esc, Enter, arrows, numbers 1 to 9 and a few others) cannot be assigned.

### Profiles

**View → Workspace** saves a profile: toolbars and panels, the colour, fill, width, opacity and Keep tool setting for new markups, your changed shortcuts and the hidden Tool Chest sets. Profiles can be renamed, exported and imported.

### Compare two versions

**Document > Compare documents** marks what changed as cloud markups on the new version.

1. Choose the old and the new file (open ones or from disk) and, if wanted, page ranges.
2. Sheets are paired by sheet number or page label, or by page order. Change a pair in its drop-down list.
3. Set the sensitivity, the smallest speck and change that count, how close changes are joined into one
   cloud, a margin or boxes to ignore, and whether markups are compared too.
4. Press **Compare**. It runs in a separate process and can be cancelled.

Each cloud has your colour and subject, and a comment that says added, removed or changed. The clouds are in the
Markups List, where they can be deleted and given a status. One Undo takes back the whole result. Running it again
replaces the clouds on the sheets compared, unless you untick that. Neither file changes until you save.

The **Changed sheets** window lists the pairs and the number of changes. Click a sheet to go there, step through
the changes, or show the old and new sheet side by side in the split view. It says which sheets could not be
compared. Look over the drawings yourself before you rely on a result: the comparison is of pixels, so a change
smaller than the limits above, or a change between two colours, can be missed.

**Alignment.** Scanned or shifted sheets are lined up automatically (move, turn, scale). If that is not
reliable the sheet is reported and left out. Press **3 points** in its row and click the same three places on
both sheets; points snap to lines. Comparing and overlaying need NumPy (`pip install openrevu[fill]`).

**Document > Compare to a difference PDF** makes a separate PDF (red = only in the old version, blue = only in
the new version) and a CSV report, as before. The command `openrevu-cli compare` does the same. It can shift
sheets but not turn or rescale them.

### Overlay pages

**Document > Overlay pages** puts two or more sheets, from one or several files, on one page. Each has its own
colour and its own PDF layer; lines that agree turn dark. Line the sheets up automatically, by three points, or
not at all. The result is a new document or a new page. It stays vector drawing.

Switch layers in the **Layers** panel. **Document > Overlay layers** changes colour, opacity, visibility and
order, and saves them in the file. Because the colours are multiplied, the order does not change how the page
looks. Source layers that were switched off appear in the overlay.

### PDF/A

**File > Export as PDF/A** makes a PDF/A-1b, 2b, or 3b copy with Ghostscript. If veraPDF is installed,
OpenRevu checks the copy and shows the result. OpenRevu never says that a file is PDF/A on its own.
It reports only what veraPDF says. Markups are flattened into the pages.
PDF/A-1 does not allow transparency. OpenRevu mixes semi-transparent markups with white. If a page
still loses its selectable text, the report says so. Use level 2b in that case.

### Tool Chest from Bluebeam

**File > Import Bluebeam tool set (.btx)** adds the tools of a Bluebeam tool set as a set of its own.
OpenRevu reads shapes, lines, arrows, clouds, pens, text boxes, callouts, and notes.
It lists the tools that it cannot read (for example stamps), with the reason.

> The `.btx` format is not documented by Bluebeam. OpenRevu reads it from the description of the Bluebeam
> community, and the tests use files built to match that description. It has not been checked against files
> from every Bluebeam version. If an import fails on a real file, please open an issue.

### Saving and recovery

Save and Save As check for changes to the original and warn about targets that appear digitally signed. Choose **Save As** with a new name to preserve the original. Rewriting a signed file invalidates signatures; the warning is not cryptographic verification. Normal saves preserve the existing encryption and permission settings. Separately generated reports and extracts cannot inherit passwords you have not supplied. Use a separate destination for exports.

OpenRevu saves a copy of each document that has unsaved changes every minute. If the program closes
unexpectedly, it offers to restore these documents the next time you start it. A copy of a
password-protected file is encrypted. OpenRevu removes the copy when you save or close the document.

**File > Save All** (**Ctrl+Alt+S**) saves every changed document. **File > Repair PDF** rebuilds a damaged
file into a new file and says what was recovered; the original is not changed. The same is offered when a
file cannot be opened.

### Signatures

- Sign a PDF with a PKCS#12 certificate
- **Sign, Certify (PKCS#12)** makes the first signature of a document a certifying one, which says what may
  still be changed: nothing; filling in forms and signing; or also comments. A document that is already signed
  cannot be certified. **Verify signatures** reports the level and whether later changes are of an allowed kind.
  At the comments level the checker cannot judge later changes and says so. When you sign a certified document,
  the signature goes into an empty signature field it already has, or else has no picture on the page, because
  a new field on the page would break the certification. Some programs fill in a form in a way the checker does
  not recognise; it then reports the changes as not allowed although only the form was filled in. Saving your own edits over a certified file rewrites
  it and breaks the signature; OpenRevu warns, as for any signed file.
- Check a signature against the trusted certificates that you supply

Use the field `verdict_ok` to decide if a signature is good.
It is true only when the signed data is unchanged, the signature is correct,
the certificate is trusted, and nobody changed the file after signing.

### Batch commands

`openrevu-cli` has these commands:

`merge`, `split`, `watermark`, `flatten`, `grayscale`, `optimize`, `redact`, `ocr`, `encrypt`, `csv`, `summary`,
`compare`, `numbering`, `footer`, `sheets`, `report`, `pdfa`, `run`

Use `--in-password` when the input file has a password.

### Scripts

You can write your own automation in Python. The command `run` opens the input file, runs your script, and saves the result to the output file.
The script gets a variable named `doc`.

```
openrevu-cli run input.pdf output.pdf add_counts.py
```

Example script `add_counts.py`:

```python
doc.add_count(0, (100, 200), group="Door")
doc.watermark("DRAFT")
```

You can also import the library:

```python
from openrevu.core import Document

doc = Document("input.pdf")
doc.add_length(0, [(0, 0), (100, 0)])
doc.save("output.pdf")
```

All coordinates are in points (1/72 inch). The origin is the top-left corner of the page as you see it.
This is also true for rotated and cropped pages.

## Known limits

OpenRevu does not have these functions:

- **Hosted sessions.** Direct review supports eight participants, not persistent Studio Sessions or shared cloud storage. Advanced line and font styling is not synchronized.
- **A full Bluebeam tool-set import.** Only the `.btx` tool sets are read (see above), not `.bpx` or `.bax` files.
- **Shared project hosting.** Project catalogs are local, not synchronized between users.

OpenRevu has these limits:

- Comparison works on rendered pixels and words. It does not understand the drawing. It is slow on very large sheets.
- The **Fill** tool needs a closed boundary, or gaps narrow enough for **Close gaps**. A curved wall becomes many short straight segments. It reads the drawing as pixels, so scans with broken or grey lines may need boundaries drawn.
- Set the size of a count mark before placing it. A placed mark cannot be resized.
- Redaction marks cannot be copied or saved as tools. A stamp that is saved as a tool keeps its picture, so a dynamic stamp does not update its date.
- Undo and redo retain up to 64 MiB of snapshot bytes per document in memory. Additional snapshots use private temporary files; large PDFs can still use significant disk space and transient memory. Protected documents retain encryption. Closing a tab releases the history.
- Signature checks use only the certificates that you supply. OpenRevu does not use the system trust store.
  It does not check for revoked certificates.
- The packaged programs do not include Tesseract, Ghostscript, or veraPDF.
- Windows Setup and the macOS app wrapper have not been manually verified on native desktops.

## Contribute

A person (or a computer-use agent) can test the window by hand with `docs/testing/MANUAL_TEST_PLAN.md`.
The script `docs/testing/make_samples.py` makes the sample files that the plan uses.

Run `pytest` before you send a change. Add a test for each fix or new function.
After an editable installation, run `python docs/make_screenshots.py` from the repository root to rebuild the screenshots and the [Riverbend sample](riverbend.pdf). The script uses offscreen Qt widgets and temporary settings.

## Credits

The PDF scale and viewport support, printing, large-sheet zoom, file safety and view controls incorporate or adapt work from [mdouglass95’s OpenRevu fork](https://github.com/mdouglass95/openrevu/tree/7fe0e47), under the project’s AGPL license.

The icons come from [Lucide](https://lucide.dev) (ISC licence). The licence text is in `openrevu/icons_svg/LICENSE-lucide.txt`.

## Licence

OpenRevu uses the AGPL-3.0-or-later licence. The PyMuPDF library requires this licence.
