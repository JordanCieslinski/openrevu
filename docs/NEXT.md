# Pick up here (1 January 2027)

Read this first, then `docs/HANDOFF.md` for how the app works. Where the two differ, this file is newer: `main` now holds both apps and is what GitHub builds. Check the code before relying on either.

## What the owner asked for, and where it stands

### In progress: a color dropper, on `feature/color-dropper`
In their words: "Lets add a new update and new branch as well. For text, shapes, etc, I want to be able to color pick with a dropper from things on the existing pdf. Please add that as an option for colors."

So: a dropper in the color choices, for lines, text, fills and labels, that takes its color from the drawing. It is meant to go out as the next update.

The code is written but **not finished**: in `tests/quick/test_dropper.py` the last run had 2 failures, and 7 errors when the window closed. The full test suite has not been run with it, and nobody has looked at it on screen. It is not in `main` and has not been published.

How it is built:
- `openrevu/quick/dropper.py`: `backend.dropper`. `start(property)`, then the next click on the page gives its color to the selected markups. Esc, a right-click, another tool, another tab or another selection ends it.
- `openrevu/quick/view.py`, `pixels()`: reads the color from the page pictures on screen, markups included. Nothing is drawn for it, so it does not hold up the window.
- `openrevu/quick/qml/Inspector.qml`: "Pick from drawing" in the color menu that all the swatches share. `PageView.qml`: the color and its code beside the pointer, and a cross cursor. `Icon.qml`: the dropper icon.
- `openrevu/quick/backend.py`: the mouse, Esc, tool, tab and selection hooks.
- `README.md` and `docs/HANDOFF.md` on this branch already mention it.

What is left:
1. **The 7 errors.** In `PageView.qml` (`dropperColor`) the circle and the text use `parent.drop.color`, but `Panel` moves its contents into an inner item, so `parent` is not the panel. Give the panel an id and use that.
2. **`test_which_color_is_meant`.** `ink()` takes the blended edge of a thin line for a solid area, because two blended columns are 10 of 25 pixels and the limit is a third. The rule needs to tell a blend from an area without taking a black outline for the color of the fill beside it; the test covers both.
3. **`test_the_button_is_in_the_color_menu...`** does not find the "Pick from drawing" row after clicking the swatch. The cause is not known yet: the menu may not be open, or the test may look in the wrong place.
4. Run `test_dropper.py` and then all the tests, look at it in the light and dark themes, and try thin lines and small text when zoomed out. A line thinner than a pixel on screen can only give a paler color; zooming in gives the true one.
5. Publish it (below), and check both downloads.

### Done
- Renamed to OpenRevu, public repository, built by GitHub, and it updates itself. The owner updated their Mac from 1.0.3 to 1.0.4 with the banner, and it worked.
- 1.0.4: Apply Stamp to Pages (select pages on the left, right-click; pick a stamp and one of nine places).

### Known, not done
- Installing and updating on a real Windows PC is untested. So is ChatGPT's own app with the AI connection.
- `tests/test_turn.py::test_window_field_handle_and_refusal`, of the classic app, failed on the owner's Mac before this work too. It may make the "tests" run on GitHub fail; it does not stop an update.
- The owner said "not now" to more plumbing, mechanical and electrical takeoffs.

## How the owner wants it
- They are a contractor, not a programmer: short, plain explanations, and pictures of what changed.
- New features get their own branch, which is then merged into `main`.
- "If public, build on every push to main. If private, build only when I press 'Run workflow' on GitHub, so I control the cost."
- "Ask me before the first push, before anything that costs money, and before making anything public." (Said when the builds were set up. The first push and making it public have since been approved and done.)
- "Never restart or replace OpenRevu while a document has unsaved changes. Ask me to save first, and let me cancel."
- "Check the download's SHA-256 before installing. If anything fails, keep the current version."
- "OpenRevu stays open for hours, so check for updates regularly, not only when it starts."
- Takeoffs through the AI connection: visible markups on the drawings, and the PDF saved with `_Markedup` after its name. They usually give a folder.
- They asked to stop using computer use (controlling their screen).
- Their email address stays out of commits and out of this repository, and so do client drawings.

## Working on it
- Remotes: `JordanCieslinski/openrevu`. The original project is `vineetpadia/openrevu`; nothing has been sent there.
- In a new clone, set the commit address first: `git config user.email 56612682+JordanCieslinski@users.noreply.github.com`
- Python 3.12 with the packages in `.github/workflows/app.yml` (not `pip install -e .`, which brings in PyQt5 for the classic app; never load both in one process).
- One test file: `QT_QPA_PLATFORM=offscreen python -m pytest -q tests/quick/test_dropper.py`. All of the new app, each file in its own process: `run_tests()` in `packaging/release.py`.
- The tests of the new app have been run on macOS and Windows, not on Linux, where fonts may make some of the text ones differ. The Mac app can only be built and tried on a Mac.
- Names in QML: an `id` anywhere in the same file hides a property of the same name. This has cost time twice.
- **Publishing:** a push to `main` that touches `openrevu/`, `packaging/` or `tests/quick/` builds both apps and releases `openrevu-app-v1.0.<run number>`, in about 12 minutes. Everyone with the app is then offered the update, so only finished work goes to `main`. Pushing any other branch releases nothing.
