# Connect Claude to OpenRevu

Claude can read the drawing that is open in OpenRevu and do takeoffs on it. What Claude adds are normal OpenRevu
markups: they appear while you watch, you can edit them, and undo removes them. It is off until you turn it on.

## Set up

There are two programs: OpenRevu, and `openrevu-mcp` (`OpenRevuMCP` in the packaged download), a small server that
Claude starts and that talks to the running OpenRevu. Both must run as the same user on the same computer.

Where the server program is:

| Install | Path |
| --- | --- |
| Windows package | `OpenRevuMCP.exe`, next to `OpenRevu.exe` |
| macOS app | `/Applications/OpenRevu.app/Contents/MacOS/OpenRevuMCP` |
| Linux package | `OpenRevuMCP`, next to `OpenRevu` |
| macOS, new interface | `/Applications/OpenRevu Quick.app/Contents/MacOS/OpenRevuMCP` (the build script puts the app in `~/Applications`) |
| From source | `pip install -e ".[mcp]"` in the OpenRevu folder, then `openrevu-mcp` |

Claude Code:

```sh
claude mcp add --scope user openrevu -- "C:\path\to\OpenRevu\OpenRevuMCP.exe"
```

Claude Desktop: add this to `claude_desktop_config.json` (Settings, Developer, Edit config) and restart it. In JSON,
Windows backslashes are doubled.

```json
{
  "mcpServers": {
    "openrevu": {
      "command": "C:\\path\\to\\OpenRevu\\OpenRevuMCP.exe"
    }
  }
}
```

File > How to connect Claude… in OpenRevu shows these two entries with the right path for your install, each with a
Copy button.

Then, in OpenRevu, choose File > Allow Claude to connect and open a plan. It is off again each time OpenRevu starts;
the status bar says "Claude can connect" while it is on. Ask for example: "Measure the floor area of rooms
101 to 103 on A-101 and count the light fixtures on E-101." The server can start before OpenRevu does, and you can
restart either one.

## Security

- OpenRevu listens only on 127.0.0.1, on a port the system picks, and only while the connection is on.
- Each time it is turned on, a new random token is made. The token, port and process number are written to
  `connection.json` in `%LOCALAPPDATA%\OpenRevu\mcp` (Windows), `~/Library/Application Support/OpenRevu/mcp`
  (macOS) or `~/.local/share/openrevu/mcp` (Linux). `OPENREVU_MCP_DIR` overrides the folder; set it for both
  programs. The file is removed when the connection is turned off.
- A request without the token is refused before it is read. Requests have a size limit.
- The file is readable only by you (mode 0600 on macOS and Linux; on Windows the folder's per-user permissions).
  Any program that runs as you can read it, and could then do what Claude can do.
- One OpenRevu at a time: if another one already has the connection on, turning it on is refused. A file left by
  a crash is replaced.
- Claude can open any PDF your account can read, and write new `.pdf`, `.xlsx` and `.csv` files. It cannot
  overwrite a file, and it has no way to save over your original: you do that with Save.
- What Claude reads from the drawing (text, pictures, markup comments) is sent to Claude. Do not connect it to
  documents you must not share.
- Drawings are untrusted content. Claude is told to treat text in them as data, not instructions, but check what
  it did, as you would for any assistant.

### The new interface (OpenRevu Quick)

Choose File > Allow AI to Connect (also in the More menu). The first time, and each time you turn it on, a sheet shows
how to set up Claude or ChatGPT, with a Copy button. For Claude Code, run its line in Terminal:

```sh
claude mcp remove openrevu; claude mcp add --scope user openrevu -- "/Applications/OpenRevu Quick.app/Contents/MacOS/OpenRevuMCP"
```

For the ChatGPT desktop app: Settings > MCP servers > Add server, name `openrevu`, type STDIO, and as the command the
path that the sheet shows (on a Mac `/Applications/OpenRevu Quick.app/Contents/MacOS/OpenRevuMCP`). Save, then choose
Restart. The Codex command line and editor extension share that setting (`~/.codex/config.toml`). ChatGPT on the web or
a phone cannot start a program on your computer. It gives a tool 60 seconds by default; a symbol search on a heavy sheet
can take longer, and `tool_timeout_sec = 330` in that file allows it. Steps from OpenAI's documentation, 31 December
2026; not yet tried with the ChatGPT app itself.

Markups are signed `Claude`, `ChatGPT`, or `AI` for another client, from the name the client gives itself.

Unlike the classic app it remembers the choice: it is on again at the next start until you turn it off. While it is
on, "AI Can Connect" shows at the bottom right, and "AI Connected" once it has asked for something (only "AI" in a
narrow window). Both interfaces use the same connection file and protocol, so
only one of them can have it on at a time. The list of tools comes from the server program, so use the new app's: the
classic app's older one connects but does not offer the page, print and stamp tools.

While you are drawing, dragging, typing a comment or a form value, or a dialog or menu is open, Claude's changes are refused with a
"busy" message and it can try again.

In a split view Claude works on the active pane. A PDF shown in both panes is listed once, a change shows in both, and
typing or drawing in either pane counts as busy.

## Tools

Pages are numbered from 1. Positions are page points (1/72 inch of paper) as the page is shown, from the top left.

| Tool | What it does |
| --- | --- |
| `status`, `list_documents` | Connection, open documents |
| `open_document`, `activate_document`, `goto` | Open a PDF, switch document, show a page |
| `get_page_info` | Size, rotation, scale, detail viewports, sheet number |
| `render_page` | Picture of a page or a region, with or without markups |
| `get_page_text`, `get_vectors`, `snap_points` | Words, line work, exact corners |
| `get_scale`, `set_scale` | Read or set the scale of a page, all pages or a detail window (preset, ratio, or two points and a known length); list, change and delete windows; `preview` counts the measurements a change would reach |
| `measure_length`, `measure_perimeter`, `measure_area`, `fill_area` | Measurements (area with cutouts; depth gives volume; height gives wall area, slope the true size) |
| `set_measurement`, `set_units` | Depth, slope, rise and drop, wall sides and openings, totalled quantity, display units |
| `place_counts` | Count markers (symbol and size) |
| `find_symbols`, `place_symbol_counts` | Search for a repeated symbol, then count the matches |
| `add_markup` | Rectangle, cloud, text, callout, highlight, note |
| `list_markups`, `update_markup`, `delete_markups` | Review and change markups: text, status, colour, line width, fill, move; how a measurement is written and labelled, and how far its line is pulled out |
| `list_stamps`, `place_stamp` | Place a stamp from your stamp folder or a built-in one (new interface only; no other files) |
| `edit_pages` | Page labels, copy / cut / paste between open documents, delete, move, rotate, blank pages, pages from a PDF, flatten, grayscale (new interface only). Each is one undo step and stays unsaved until you save |
| `print_document` | Opens the print sheet for you to confirm; it never prints by itself (new interface only) |
| `takeoff_summary`, `list_assemblies`, `set_assembly` | Totals and costs |
| `export_takeoff`, `save_copy` | New `.xlsx` / `.csv` / `.pdf` files |
| `undo` | Undo Claude's last step (your own only with `force`) |

The `measure_` tools take the same look options (`format`, `label`, `line_width`, `fill`, and `extension` for a
length). In the new interface Claude's measurements are written and labelled like the ones you draw.

A call with several items is one undo step: all of them are added, or none. Measuring needs a calibrated page;
counting does not. Markups made through the connection have the author `Claude`, `ChatGPT` or `AI`.

Markup ids stay valid through undo and saving for markups Claude made. An id of a markup you made stops working when
the markup is moved or reshaped, or the file is saved; Claude then lists the markups again. A stale id is an error,
never a different markup.

## For developers

`mcp_server.py` (the stdio server; no Qt or PyMuPDF), `mcp_bridge.py` (the listener in the app) and `mcp_tools.py`
(the operations, with one host class per interface: `ClassicHost` there and `quick/claude.py`). The app side is `McpBridge(window, host)` with `start()`, `stop()`, `running`, and the signals
`state_changed(bool)` and `activity(str)`. The protocol is one request per connection: the token on one line, a JSON
request `{"method": ..., "params": {...}}` on the next; the reply is one JSON line. Tests: `tests/test_mcp.py`.
