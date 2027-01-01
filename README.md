# OpenRevu

**Open-source PDF markup, takeoff and review for construction drawings.** Measure a plan, count fixtures, mark up a sheet, fill in a form, or let Claude or ChatGPT help with the takeoff. OpenRevu runs on your own Mac or Windows computer. No account or subscription required.

[Download](#download) · [Install](#install) · [Set up with Claude or ChatGPT](#let-claude-or-chatgpt-set-it-up) · [Try the sample plan](#try-the-sample-plan) · [Report an issue](https://github.com/JordanCieslinski/openrevu/issues)

![Riverbend floor plan in OpenRevu with three rooms of carpet tile, base trim, three doors, a revision cloud, and the markups list with totals](docs/app/main-window.png)

## Download

| Computer | Download | Needs |
| --- | --- | --- |
| Mac with Apple silicon (M1 or later) | [OpenRevu-Mac.zip](https://github.com/JordanCieslinski/openrevu/releases/latest/download/OpenRevu-Mac.zip) | macOS 14 or later. Not for Intel Macs. |
| Windows PC | [OpenRevu-Windows.zip](https://github.com/JordanCieslinski/openrevu/releases/latest/download/OpenRevu-Windows.zip) | Windows 10 (1809) or 11, 64-bit |

Everything it needs is included. See [all releases](https://github.com/JordanCieslinski/openrevu/releases).

**Before bidding:** work on copies, and verify measurements before using them in a bid.

## Install

### Mac

1. Download **OpenRevu-Mac.zip** and double-click it.
2. Drag **OpenRevu** into your **Applications** folder. Do this before you open it, or it cannot update itself.
3. Open it. The app is not signed by a registered Apple developer, so macOS blocks it the first time. Click **Done**, not Move to Trash.
4. Open **System Settings > Privacy & Security**, scroll down, and click **Open Anyway** next to OpenRevu. You only do this once.

### Windows

1. Download **OpenRevu-Windows.zip**. Right-click it and choose **Extract All**.
2. Move the extracted **OpenRevu** folder somewhere it can stay, such as your Documents folder. Not Program Files: OpenRevu could not update itself there.
3. Open the folder and double-click **OpenRevu.exe**. Keep everything in the folder together.
4. If Windows says it protected your PC, click **More info**, then **Run anyway**. The app is not signed by a registered publisher.
5. To find it again easily, right-click its icon in the taskbar and choose **Pin to taskbar**.

If your company manages your computer, its rules may block unsigned apps. Ask whoever looks after it.

### Updates

OpenRevu looks for a new version when it starts and every half hour. A blue banner shows when there is one: click **Update**, then **Download**. It checks the download, installs it, and opens again with your drawings. It never restarts over unsaved work. To look yourself, choose **File > Settings**, then **Check**.

![Blue banner at the top of OpenRevu that says an update is available, with an Update button](docs/app/update.png)

## Let Claude or ChatGPT set it up

The assistant can install OpenRevu and connect itself to it. Use the **Claude** or **ChatGPT desktop app**, in the part that can run commands on your computer: **Code** in Claude, **Codex** in ChatGPT. Paste this message:

```text
Set up OpenRevu on this computer and connect it to you.
Download https://github.com/JordanCieslinski/openrevu/archive/refs/heads/main.zip
into a new folder in my home folder, unpack it, and follow docs/AI_README.md inside it.
I'm not a programmer, so do the work yourself and use plain words.
```

It builds the app on your computer, which takes 5 to 15 minutes and about 4 GB of free space.

### Already installed? Just connect it

1. In OpenRevu, choose **File > Allow AI to Connect**.
2. Pick **Claude** or **ChatGPT**, click **Copy**, and follow the short instruction there. This is done once.
3. Start a new chat in the assistant, with your drawing open in OpenRevu.

![The Allow AI to Connect window, with a choice of Claude or ChatGPT and a line to copy](docs/app/ai-connection.png)

### What to ask

- "What page am I on in OpenRevu, and is the scale set?"
- "Check the scale against a printed dimension, then measure the floor area of every room on this sheet."
- "Count the rectangular lights on E-101 and mark each one."
- "Do a takeoff of all the PDFs in this folder. Put the markups on the drawings, and save each one as a copy with _Markedup after its name."

What the assistant adds appears on the drawing as ordinary markups, signed with its name. You can change them or undo them. It cannot save over your original file. What it reads from a drawing is sent to its provider, so do not connect it to drawings you must not share. [How the connection works](docs/mcp.md)

## What it does

- **Measure:** length, perimeter, area and count, in feet and inches or metric. Set the scale for a page, for all pages or for one detail, from a list or from a known dimension. Points snap to the lines of the drawing.
- **Mark up:** pen, highlighter, shapes, clouds, arrows, text boxes, callouts, notes and stamps. **Pick from drawing** matches a color to anything on the PDF. Stamps can fill in today's date, and you can use your own folder of stamps. To stamp many pages at once, select them on the left, right-click and choose **Apply stamp to these pages**.
- **Work with many markups:** drag with the right mouse button to select several. Copy and paste between pages and files. The list on the right shows every markup with totals.
- **Fill in forms:** click a field and type, and Tab goes to the next one. Add text fields, check boxes and drop-down lists to any PDF. **Flatten** makes markups and forms permanent.
- **Arrange pages:** cut, copy, paste, delete, rotate and label pages, and insert them from another PDF or a picture.
- **Open protected PDFs:** OpenRevu offers to unlock a PDF that limits editing. If it needs a password to open, you have to know it.
- **Tabs, search, print and a dark theme:** press **Cmd+K** or **Ctrl+K** to search the drawing and every command.

![Room 101 selected in OpenRevu, showing its area of 208 square feet and the settings of its label](docs/app/measure.png)

<details>
<summary>Preview the dark theme</summary>

![OpenRevu in the dark theme, with the drawing in its own colors](docs/app/dark-theme.png)

</details>

## Try the sample plan

The first time it starts, OpenRevu offers a one-minute tour on a sample plan. It is also under **Help > Take the Tour**. To practise on the plan itself, download [Riverbend Studio](https://github.com/JordanCieslinski/openrevu/raw/main/docs/riverbend.pdf). Its scale is already set to **¼ inch = 1 foot**.

1. **Check the scale.** On A-101, pick **Length** and measure the top of room 101 from grid 1 to grid 2. It should read **16 ft**. On your own drawings, always check a known dimension first.
2. **Measure the floor.** Pick **Area**, click the four corners of room 101 along the middle of the walls, and double-click the last one. The room is 16 × 13 ft, or **208 ft²**. Type `Carpet tile` as its name in the panel on the right.
3. **Count the lights.** Go to E-101, pick **Count** and click each rectangular light. There are **18**. Press Enter when you are done.
4. **See the totals.** Open the markups list at the top right.

## Good to know

- OpenRevu has been tested mostly on a Mac, and much less on Windows. Please [report](https://github.com/JordanCieslinski/openrevu/issues) what does not work.
- Not there yet: comparing revisions side by side, estimating with prices, group review, text recognition and digital signatures.
- Those are in the **classic OpenRevu** by Vineet Padia, the original project that this one is built on. It is a separate app, with its own [downloads](https://github.com/vineetpadia/openrevu/releases) and [user guide](docs/guide.md).

## Run from source

Use Python 3.12 in a virtual environment without PyQt5. From the repository root:

```sh
python -m pip install pymupdf==1.26.5 PySide6-Essentials==6.12.1 numpy scipy "cryptography>=42" "mcp>=2.4,<3" pytest
python -m openrevu.quick docs/riverbend.pdf
python -m pytest -q tests/quick
```

[How the apps are built and released](packaging/README.md) · [Screenshot generator](docs/make_app_pictures.py)

## License and credit

OpenRevu was created by [Vineet Padia](https://github.com/vineetpadia/openrevu) and contributors. This is a modified version of it: since December 2026 it has a new interface, a Claude and ChatGPT connection, and automatic updates.

Licensed under [AGPL-3.0-or-later](LICENSE), with no warranty. You may use, share and change it. If you pass on a copy, changed or not, pass on its source code under the same license. [Third-party notices](THIRD_PARTY_NOTICES.md) · [Lucide icons](openrevu/icons_svg/LICENSE-lucide.txt)

OpenRevu is an independent alternative to Bluebeam Revu and is not affiliated with Bluebeam, Inc.
