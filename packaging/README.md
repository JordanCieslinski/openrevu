# Desktop packages

Build on each target OS using the release workflow's `pip install ".[fill,mcp]" pyinstaller`
and `pyinstaller --noconfirm packaging/openrevu.spec`. The desktop build includes cryptography and pyHanko. Run the built executable with `--selftest`.

## Windows Setup

Extract the Windows release archive, then compile `packaging/windows.nsi` with NSIS 3. Example on Linux:

```sh
makensis -DVERSION=0.5.0 -DSOURCE=/absolute/path/to/OpenRevu packaging/windows.nsi
```

This creates a per-user Setup executable with a Start menu shortcut and uninstall entry in Windows Settings. Use either Setup or the ZIP installer, not both. The installer is unsigned unless separately signed before distribution.

## Supplementary downloads

Use trusted archives from the release job. On any host with Python 3.9+:

```sh
python packaging/make_installers.py -o installers downloads/
```

Pass a directory of `OpenRevu-{Linux,Windows,macOS}.zip` Actions artifacts or
versioned release archives, or specify individual files. Supply each build only
once. Outputs are created exclusively; use an empty output folder for a rebuild.
This tool repackages PyInstaller 6 onedir builds; it does not cross-compile, change
architecture, verify provenance, sign, notarize, or publish. Keep the originals.

* **Linux:** extract `*-Linux-Install.tar.gz` into a fresh directory and run
  `sh Install.sh` from there as your normal user. Requires GNU coreutils, a
  symlink-capable filesystem, compatible glibc and the system libraries needed by
  Qt (including the display driver). The app goes in `$XDG_DATA_HOME/OpenRevu/VERSION`
  and the launcher in `$XDG_DATA_HOME/applications/OpenRevu-VERSION.desktop`;
  `XDG_DATA_HOME` defaults to `~/.local/share`.
* **Windows:** Extract All from `*-Windows-Install.zip` into a short, fresh path,
  then double-click `Install.cmd`. Uses Windows PowerShell and WScript.Shell for
  a per-user Start menu shortcut. Installs in `%LOCALAPPDATA%\Programs\OpenRevu\VERSION`.
  If local policy blocks installation, consult your administrator. The extracted
  `OpenRevu` folder also contains the portable application.
* **macOS:** extract `*-macOS-app.zip` with Archive Utility. Move `OpenRevu.app`
  into `~/Applications` without replacing an existing app. This is a reconstructed
  bundle: the workflow archives the onedir folder, not PyInstaller's native `.app`.
  For distribution requiring signing/notarization use the original native `.app`
  from a macOS build. Test on matching hardware before distributing.

Linux and Windows installers don't launch the program or enable autostart. They
refuse existing version folders and shortcuts. To uninstall or retry a failed
install, inspect and remove only that version's files and shortcut. Do not
bypass platform warnings or protections for unsigned builds.

## Setup by an AI assistant (Mac and Windows)

`python3 packaging/make-setup-zip.py` makes `dist/OpenRevu Setup.zip`. Someone drops it into Claude Code or Codex on
their own computer, and the assistant follows `docs/AI_README.md`: `setup-mac.sh` or `setup-windows.cmd` builds, tests
and installs the new interface, and `connect_ai.py` adds the MCP server to Claude, ChatGPT or both. Make the ZIP again
after each change. The Windows script has not been run on Windows yet (31 December 2026).

## The new OpenRevu (Mac and Windows)

This app is built separately from the classic one: **OpenRevu.app** (`org.openrevu.OpenRevu.quick`) on a Mac, a folder
with `OpenRevu.exe` on Windows. Its name, file names, release tags (`openrevu-app-vX.Y.N`) and app ID are in
`openrevu/quick/product.py`.

**On GitHub:** `.github/workflows/app.yml` runs on every push to `main`, and with "Run workflow" in the Actions tab. A Mac
and a Windows computer each test, build, check and publish their own file, so one can fail without stopping the other.
Both go into one release. It becomes "latest" when both files are there. Put `[skip ci]` in the title of the last commit
to push without a build.

**On your own computer:** `bash packaging/build-quick-mac.sh` (macOS 14 or later) downloads Python and the packages into
`build/mac-tools`, builds and checks the app, puts it in `~/Applications` and opens it. On Windows use
`packaging\setup-windows.cmd`. By hand, in a Python 3.12 environment without PyQt5:

```sh
pip install pymupdf==1.26.5 PySide6-Essentials==6.12.1 numpy scipy "cryptography>=42" "mcp>=2.4,<3" pyinstaller
pyinstaller --noconfirm packaging/openrevu-quick.spec
```

Do not `pip install` the project there: its base dependencies include PyQt5. `--selftest [picture.png]` checks a build. It
also writes what it found to the file that `OPENREVU_SELFTEST_REPORT` names.

**Updates:** `openrevu/quick/updates.py` finds and downloads them, `openrevu/quick/installer.py` puts them in place. To try a
whole update on a Mac, without GitHub and without touching the installed app, build two versions with
`packaging/release.py` and run `python packaging/try_update.py OLD.zip NEW.zip NEWVERSION`.

The app is only signed ad hoc, so macOS refuses a downloaded copy the first time: allow it in System Settings >
Privacy & Security > Open Anyway.
