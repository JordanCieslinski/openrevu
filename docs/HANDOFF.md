# OpenRevu handoff (31 December 2026)

Read [NEXT.md](NEXT.md) first: what is being worked on now. Then this. Dates and numbers were true when written; check the code before relying on them.

## Goal, in the owner's words
An open-source Bluebeam Revu alternative that is **fast, efficient and native on Mac and Windows**: a general PDF viewer with Revu-like markup, flatten, grayscale, custom stamps, fillable forms, split view, page delete/extract/cut, printing, and an MCP connector so Claude can do takeoffs inside the app. "All the features that Bluebeam Revu has."
Look: "very clean, minimalist, like Apple's design system". Earlier versions were called "bubbly", then "clunky".

## How the owner works
- Plain, short explanations and screenshots. They test on an M3 Pro Mac; there is also a Windows PC.
- Commit and push only when they ask.

## Two interfaces, one engine
| | Classic (PyQt5) | New (Qt Quick, PySide6) |
|---|---|---|
| Branch | `feature/glass-mcp` = GitHub `main` | `feature/quick`, built on top of it |
| Code | `openrevu/*.py` | `openrevu/quick/` |
| State | Feature complete, released to the owner for testing | Main screen; being tried on the Mac |
| Start | `openrevu` | `python -m openrevu.quick [file.pdf]` |

On 29 December the owner chose Qt Quick with the Python engine kept. Agreed plan: main screen first, the owner tries it on the Mac, and only then do the other features move over. The classic app keeps working meanwhile.
The approved design is in `docs/design/` (three pictures and `mockup.html`).

### New interface: what works
Open/save/save as, several documents in tabs, pictures opened as PDFs (saving never writes over the picture), continuous scroll and zoom, thumbnails, selecting and editing, undo, an inspector that appears only on selection, markups list, Ctrl+K search, share, light/dark/follow system (remembered).
- Every tool is on the bar, one click each; groups fold into a list only when the window is too narrow. A double-click on a tool keeps it. Undo and redo are at the bottom left.
- Every tool goes back to Pan once its markup is placed, with the markup selected. Only Count stays, until Enter or Esc; a double-click on a tool keeps it on.
- Pan (Shift+V, the starting tool and the last stop of Esc): drag pans, a click picks a markup, a double-click opens the zoom box the owner drew from Bluebeam (drag up or down in it, + and -, closes on a click outside or Esc); holding the second press and dragging zooms at once; middle double-click fits the page.
- Snapping (F8 or the magnet, on by default, Alt/Option bypasses): ends, crossings, midpoints, then lines, of the drawing and of markups. The lines are read by a second helper process (`snapping.py`), so scans, which have none, do not snap.
- New blank PDF (Ctrl+N) and rotating one or all pages (sidebar buttons, right-click on a thumbnail, Page menu). `view.renew()` must follow anything that changes the pages themselves.
- In Pan, dragging a selected markup moves it, and dragging with the right button picks every markup the box touches (Shift adds). With a tool in hand and the page zoomed in, resting the pointer near the edge slides the page (`edgeslide.py`).
- Measurements: each has its own format (feet and inches by default for new ones), label font, size, colour and box (`measure_style.py`, `measure_label.py`); a length's line can be pulled away from its points (`measure_extend.py`, PDF /LL). Fill can be None everywhere.
- Set Scale on the bar: this page, all pages or a detail window, which can be changed or deleted (`scale_ops.py`, `quick/scaleflow.py`).
- Bottom bar: pages, slider, zoom. Sidebar: several pages (Shift, Ctrl/Cmd), right-click for cut, copy, paste, delete, insert blank, insert from a PDF, rotate, flatten, grayscale, labels, print; PDFs and pictures dropped on it are added after a chosen page (`quick/page_ops.py` has no Qt, `quick/page_tools.py`).
- Flatten is Ctrl/Cmd+Shift+M; the markups list moved to Ctrl+Alt+L. Print (Ctrl/Cmd+P) renders in a helper process (`print_job.py`, `print_worker.py`).
- Stamps are read from an ordinary folder the owner picks, plus five built-in ones (`quick/stamps.py`, `quick/stamp_art.py`). Apply Stamp to Pages (right-click on the picked thumbnails, Page menu) puts one in any of nine places on all of them, as one undo step with the artwork in the file once (`page_ops.stamp_pages`).
- A protected PDF asks "Unlock?" when it is opened (`Document.lock`/`unlock`); the file changes only when it is saved. One that needs a password asks for that first. A PDF opened by an AI assistant stays locked.
- Walkthrough (`qml/Tour.qml`) on the first start, on `quick/sample.pdf`; again with Help > Take the Tour. Not shown to someone who has opened a file with an earlier version.
- Claude and ChatGPT connection (File > Allow AI to Connect; ChatGPT not yet tried with its own app): `mcp_tools.Tools` serves both apps through a host (`ClassicHost`, `quick/claude.py` QuickHost). 35 tools, listed in `docs/mcp.md`. Print only opens the sheet; nothing is saved until the owner saves. Shared Qt code imports from `openrevu/_qt.py`.
- Select (V). Select Text (Shift+T): words and lines like an editor, copy, highlight, underline, strikeout; the page's characters come from the helper process.
- Text boxes and callouts: text typed into a dragged area grows to fill it (`textbox.filling`), a click gives 12 pt; a corner handle scales box and text together, a side rewraps; the box fits its text as it is typed (`textbox.hug`) until it is made larger by hand; font size in the inspector; Set as Default per markup type, kept in QSettings under `quick/` (memory only with `OPENREVU_NO_SETTINGS`).
- Color dropper (`quick/dropper.py`): Pick from drawing in every color menu of the inspector, then a click on the page. It reads the pictures on screen, markups included; on a thin line or a letter it takes the unmixed color beside the pointer. Esc, a right-click, another tool, tab or selection ends it.
- Cut, copy and paste of markups between pages and open files (`quick/clip.py`), under the pointer or with Ctrl/Cmd+Shift+V in the same place; Duplicate goes the same way, so stamps can be duplicated.
- Forms (`quick/fillin.py`, `qml/FormLayer.qml`, on top of `forms.py`): with Pan or Select a click fills in a field, Tab goes to the next; the form button places text fields, check boxes and drop-down lists, which can be moved, resized, renamed and deleted. Flatten and Save a Flattened Copy take the fields too. Fields with one name are filled in together.
Pages are drawn without markups in a helper process (`worker.py`, `render.py`); markups are drawn over them from the live document (`compose.py`). The interface thread never waits for a page.

The first Mac build ran on the owner's M3 Pro, built there with `bash packaging/build-quick-mac.sh` (no GitHub needed). A second build was checked there on 30 December (see known gaps).

### New interface: known gaps
- **Checked on the owner's Mac on 30 December** (sample files, real mouse and keys): icon, tabs beside the traffic lights, menu bar shortcuts, zoom box, snapping and Option, right-click on thumbnails, blank page, a stamp, Open and Save As dialogs, the print dialog (cancelled), opening files through macOS, and measuring over the Claude connection from the packaged app.
- **Still unchecked on a Mac**: the feel of a trackpad (pinch too), printing on paper, a double-click in Finder itself, and cut/paste/delete pages, flatten, grayscale, labels and inserting from a PDF.
- Area labels are drawn over the room's name when it stands in the middle of the room. Room fill read 295.6 for a true 300 sq ft (1.5% low) with 1.5 pt walls at 1/4" = 1'.
- Text selection stays on one page. Only the first frame of a GIF opens. Rich-text boxes from other programs resize as plain boxes and their text does not scale.
- Text columns that the PDF stores row by row are selected across, not down. On slanted text the selection shows as an upright box.
- After more than three crashes of the helper process, pages stop being drawn until the app is restarted (`render.py`, `_restart`).
- Snapping: curves only at their ends; pen, text boxes, notes, highlights and moving a whole markup do not snap. The first pointer move after an edit takes 17-54 ms with 300 markups.
- Markups made before a page is turned turn with it, so their text reads sideways. A turned page is blank for a moment until it is drawn again. Turning a page of a 400-page file holds the interface about 0.6 s (the undo snapshot).
- Turned markups cannot be resized. Form fields: option buttons, lists that stay open and signature fields cannot be placed, nothing can be signed, and form scripts do not run.
- Never tried: printing on a real printer.
- Grayscale holds the window while it works. Extension lines are as thick as the line. Labels made by the classic app keep their white box. A slow network stamp folder can stall the stamp list.
- `arrange.py` imports `toolchest.py` -> `tool_look.py` -> PyQt5, so the new interface cannot use it yet. Never load PyQt5 and PySide6 in one process.

### New interface: speed on a very dense 36x24 in file (measured by the coder)
- Scrolling and zooming at 100/150/300%: interface thread worst 10 ms. Frames p95 17.5-20.5 ms; with 300 markups up to 28.7 ms at 300%.
- Dropping a moved markup: 147 ms, or 361 ms with 300 markups. Undo 148/197 ms. Cause: undo snapshots and the child lookup in `core.py`.
- Two unexplained single stalls (396 ms and about 296 ms) in earlier runs.
- Memory about 500-530 MB plus 105 MB for the drawing helper (the snapping helper, not measured, comes on top); an empty window about 180 MB.

## Name, releases and updates (31 December)
- The new app is called just **OpenRevu**. An earlier "OpenRevu Quick" is replaced by the setup scripts, which also move the Claude and ChatGPT entries along. Its app ID stays `org.openrevu.OpenRevu.quick`, so settings are kept.
- GitHub builds and publishes it (`.github/workflows/app.yml`, `packaging/release.py`); the app updates itself (`quick/updates.py`, `quick/installer.py`). See `packaging/README.md`.
- A whole update was tried on a copy of the Mac app with a stand-in for GitHub: a damaged download is refused, a good one is installed, the drawing opens again, and an AI connection from before still answers. **Never tried on a real Windows PC.**

## Next steps
1. The owner tries the new build on the Mac (quit the old app first; the build script waits for that).
2. Shorten the drop/undo pause on dense drawings.
3. After the owner approves the feel, move features over in batches: split view and windows, compare, takeoff tools and legends, tool chest, batch, signatures, settings. `docs/revu-parity.md` lists them all.

## Not planned
Studio sessions, AutoCAD/Revit/Office plugins, 3D PDF, a PDF printer, SharePoint/ProjectWise, forms that run scripts. Not built: camera or scanner pictures.

## Classic app: limits to remember
- Tested only with generated drawings: no real architect sets, no real Bluebeam `.btx` tool set, certified files not opened in Acrobat, OCR untested, no real printer, second monitor or hands-on Mac use.
- Room fill reads about 0.7% low for hairline rooms on 36x48; wide openings may be included without warning. Sloped volume is plan area x depth.
- Room fill and compare need checking against known dimensions before use on a bid.
- XFDF loses measurements and stamps. 5,000 markups: slow edits, import about 100 s.
- Notes, highlights, count marks, legends, cutouts and Cloud+ do not turn. Permission limits in a PDF are shown but not enforced while editing.
- Theme: View > Theme.

## Environment on the Windows PC
- Classic: `~/.venvs/openrevu` (Python 3.12, PyQt5 5.15, PyMuPDF 1.26.5). New: `~/.venvs/openrevu-quick` (PySide6-Essentials 6.12.1, no PyQt5).
- Classic tests: `QT_QPA_PLATFORM=offscreen OPENREVU_NO_SETTINGS=1 python -m pytest tests --ignore=tests/quick`. Split into four parts, two at a time (4-core PC). Last result: Windows 1,781 passed, 25 skipped (30 December); Mac 1,776; Linux 1,786; none failed.
- New tests: `python -m pytest tests/quick` with the second environment: 599 passed (two processes at a time, 6-8 minutes; three at once ran this PC out of memory). On the Mac (30 December): 599 passed in four parts at once, under 5 minutes.
- `../notes/checks/` holds one-off check scripts (paths inside point to an old temporary folder) and `heavy.pdf`; `../notes/screenshots/` shows the new screen.
- MuPDF caches decoded pictures: compare pixels from a freshly reopened copy. Offscreen text widths need `QT_QPA_FONTDIR=C:/Windows/Fonts`.
- Undo goes through `_util.undo_step`/`mutates`; annotation xrefs change on save.

## Working on the Mac
The owner plans to continue with Claude Code on the Mac. Work in one place at a time: pull before starting and push when a batch is finished.
- Build, check and open the app: `bash packaging/build-quick-mac.sh`. It makes `build/mac-tools/venv` (Python 3.12, no PyQt5); add pytest there with `build/mac-tools/uv pip install --python build/mac-tools/venv/bin/python pytest`.
- macOS draws the window title over the tabs unless told not to; `quick/mactitle.py` does that, and the self-test checks it.

## GitHub
- `JordanCieslinski/openrevu` is this project. `vineetpadia/openrevu` is the original: **never push there**.
- Every push to `main` builds and publishes an update that the installed apps offer to their users. Finish and test first. `[skip ci]` in the last commit's title pushes without a build.
- No pull request unless asked. Do not push `v*` tags: they start the classic app's release.
- `ci.yml` tests the classic app on three systems. Mac runners are sometimes unavailable ("not acquired by Runner"): rerun the failed job.

## License
AGPL-3.0, required by PyMuPDF and the original project.

## OpenTakeoff: code we may reuse
The owner asked on 29 December to pull features from https://github.com/Kentucky-ai/opentakeoff. A copy (commit 25e28c0) is in `../reference/opentakeoff`. **Nothing from it is in OpenRevu yet.** The table comes from reading file headers and imports, not from running the code.

**License:** it is AGPL-3.0-**only**, OpenRevu is AGPL-3.0-or-later, so they can be combined, and the combined app is then distributed under version 3 only. Keep their copyright and SPDX headers, add their NOTICE, and note the source commit in each ported file. `THIRD-PARTY-NOTICES.md` mentions section 7 additional terms for some earlier ports: read those before copying any file it lists.

**It cannot be merged whole:** it is a web app (FastAPI backend, React canvas, Tauri shell). Take single modules from `backend/`.

| Feature | Where | Effort |
|---|---|---|
| Better revision compare: what changed, in words | `revision_classify.py`, `revision_compare.py`, `revision_explain.py` | Medium: mostly self-contained; needs shapely, OpenCV, Pillow for scans |
| Carry markups to a re-issued sheet, re-fitted | `revision_refit.py` | Medium: self-contained; needs shapely |
| Room outlines from walls, to compare with our room fill | `wall_network.py`, `wall_boxes.py`, `wall_cells.py`, `wall_fills.py` | Low to medium: self-contained; `wall_fills` needs shapely |
| Split a room by finish; ceilings per room | `finish_zones.py`, `ceilings.py` | Low |
| Find and count a symbol across a sheet | `frontend/src/lib/symbolsweep.js`, `mcp/symbols.js` | Medium: JavaScript, must be translated to Python |
| Standard scale list | `scale_labels.py` | Low |
| Scale warnings, sheet number and title reading, title block | `scale_warn.py`, `sheet_index.py`, `title_block.py` | Medium: tied to their storage; port the logic only |
| Import a Bluebeam markups list (CSV/Excel; quantities, no shapes) | `bluebeam_import.py` | Medium: tied to their cost library |
| Read schedules as tables | `reading/text_tables.py`, `reading/pdfiumtext.py` | High |
| Built-in text recognition without Tesseract | `os_ocr.py` and `mcp/scripts/os_ocr_cli.mjs` | High: needs Node and model files |

**Leave out:** the Kentucky AI marketplace models (doors, walls, windows, plan indexer): they are paid, hosted, and send drawings to an outside service. Estimating, proposals, bid board and accounting are a different product; ask the owner before adding any.

**Suggested order**, after the new main screen is approved: symbol count, sheet names and scale warnings, revision compare with carry-forward, then a comparison of their room outlines with our room fill on real drawings, keeping whichever is more accurate.
