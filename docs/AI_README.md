# Set up OpenRevu: instructions for the AI assistant

You are Claude Code, or Codex in the ChatGPT desktop app, and the person asked you to set up OpenRevu from this
folder or ZIP. OpenRevu is a PDF markup and takeoff app for construction drawings. The person is probably not a
programmer: do the work yourself, use plain words, and ask only what is asked for below.

You need to run commands on the person's own computer. If you run in a cloud or web session, stop and tell them to open
this ZIP in the Claude or ChatGPT **desktop app** on that computer.

## What setup does

One script does everything. It downloads Python and open-source packages from their official sources (GitHub and
PyPI), builds the app on this computer, tests it, installs it for this user only, and adds one entry named `openrevu`
to the assistant's settings. It needs no administrator rights, and no Python, Git or developer tools beforehand.

| | Mac | Windows |
| --- | --- | --- |
| Needs | macOS 14 or later | Windows 10 (1809) or 11, 64-bit |
| App | `~/Applications/OpenRevu.app` | `%LOCALAPPDATA%\Programs\OpenRevu App`, and the Start menu |
| Downloads and build | `~/Library/Caches/OpenRevuSetup` | `%LOCALAPPDATA%\OpenRevuSetup` |

Allow about 4 GB of free space, an internet connection and 5 to 15 minutes.

## Steps

**1. Unpack.** If you were given a ZIP or its web address, extract it into a new folder in the person's home folder, such
as `OpenRevu-setup`. Work in the folder inside it that holds `packaging` and `openrevu`.

**2. Ask one question.** "Which assistant should work with OpenRevu: Claude, ChatGPT, or both?" Skip it if they already
said. In the commands below use `claude`, `chatgpt` or `both`. Tell them that setup takes a few minutes, and that a test
window opens and closes by itself.

**3. Run setup.** Allow it 20 minutes, or run it in the background and wait: a shorter time limit stops it halfway. It
needs the network and writes outside this folder, so ask for that permission if your sandbox blocks it.

Mac:

```sh
bash packaging/setup-mac.sh claude
```

Windows, in PowerShell:

```powershell
& .\packaging\setup-windows.cmd claude
```

Windows, in Git Bash:

```sh
cmd //c "packaging\\setup-windows.cmd claude"
```

It succeeded only if it ends with exit code 0 and the last lines include `Done:`. It can be run again safely. OpenRevu
updates itself later: a blue banner at its top offers each new version.

**4. Check.** This changes nothing. It should say that OpenRevu is installed, that its AI server works, and that the
chosen assistant is connected. "OpenRevu is not reachable" is normal until step 5.

Mac:

```sh
~/Library/Caches/OpenRevuSetup/build/mac-tools/venv/bin/python packaging/connect_ai.py check
```

Windows, in PowerShell:

```powershell
& "$env:LOCALAPPDATA\OpenRevuSetup\venv\Scripts\python.exe" packaging\connect_ai.py check
```

**5. Hand over.** OpenRevu is now open and offers a new user a one-minute tour, which they can take or skip. Then ask the person to do these three things, which you cannot do for them:

1. In OpenRevu, choose **File > Allow AI to Connect**, then **Done**. OpenRevu remembers it.
2. Quit the assistant completely and open it again (Mac: Cmd+Q. Windows: right-click its icon near the clock and
   choose Quit; closing the window is not enough). This chat ends or pauses there, so give them all the steps first.
3. Open a drawing in OpenRevu, start a new chat and ask: "What page am I on in OpenRevu?" The label at the bottom right
   of OpenRevu then says **AI Connected**.

`docs/riverbend.pdf` is a sample drawing to practise on. Say plainly if any step did not work; do not report success
from a partial run.

## If something goes wrong

- **"OpenRevu is open" or "in use"**: ask the person to save their work and quit OpenRevu, then run setup again.
  Never end it for them: unsaved markups would be lost. On Windows, an update may also need the assistant itself to be
  quit: they then double-click `packaging\setup-windows.cmd` in File Explorer. That keeps the existing connection.
- **A download fails**: check the internet connection and run setup again. On a company network the firewall may block
  `github.com`, `astral.sh`, `pypi.org` or `files.pythonhosted.org`.
- **Windows Security, Smart App Control, antivirus or a company policy blocks something**: stop and tell the person
  what was blocked. The app is not signed by a known publisher. Do not turn protection off or add an exception
  yourself; that is for whoever looks after the computer.
- **A settings file "was left as it is"**: the script did not understand its layout. Show the person the entry to add,
  and change the file only with their OK. A changed file has a copy beside it that ends in `.openrevu-backup`.
- **The assistant does not see OpenRevu after a restart**: run the check in step 4. If it says "not connected", run
  `connect_ai.py claude` (or `chatgpt`) in place of `check` and restart the assistant again.
- **Anything else**: show the person the last lines of the output to send to whoever gave them this ZIP. Do not edit
  the app's code or install other versions of the packages to get past an error, and do not install OpenRevu from
  another project: the original one by vineetpadia is a different app.

## Remove it

Only when the person asks: quit OpenRevu, then delete the app and the downloads folder from the table (and on Windows
the "OpenRevu" Start menu shortcut). Take the `openrevu` entry out of the assistant's settings. The person's
drawings are not in any of these places; look before you delete.

## For later

How the connection works and what the assistant can do is in `docs/mcp.md`. The app only answers while it is open and
**Allow AI to Connect** is on. Drawings stay on this computer, except what the assistant reads: that goes to its
provider, like anything else in a chat. Measurements must be checked by a person before they are used in a bid.
