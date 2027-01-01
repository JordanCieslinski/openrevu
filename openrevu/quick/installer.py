"""Puts a downloaded version in the place of this one, or leaves this one as it was. No Qt here.

Everything is unpacked in a folder beside the app, on the same disk, so that moving it is quick and cannot run out of
room. Nothing in the app itself is touched before the app has closed (see app.main)."""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .product import BUNDLE, NAME

MAC = sys.platform == "darwin"
WORK = ".openrevu-update-"                 # the folder beside the app
OLD = ".openrevu-old-"                     # on Windows: files that were in use while they were replaced


class Problem(Exception):
    """Something the person can read. This version stays."""


def installed_at() -> Path | None:
    """The app this is (a folder on both systems), or None when it runs from source."""
    if not getattr(sys, "frozen", False):
        return None
    here = Path(sys.executable)
    if MAC:
        return next((folder for folder in here.parents if folder.suffix == ".app"), None)
    return here.parent


def workplace(target: Path) -> Path:
    """An empty folder beside the app."""
    if "/AppTranslocation/" in str(target):
        raise Problem(f"Move {NAME} to your Applications folder first")
    try:
        return Path(tempfile.mkdtemp(prefix=WORK, dir=target.parent))
    except OSError as error:
        raise Problem("The folder that holds the app cannot be written to") from error


def unpack(archive: Path, version: str, mac=MAC) -> Path:
    """The new app, unpacked and checked."""
    folder = archive.parent / "new"
    try:
        if mac:
            subprocess.run(["/usr/bin/ditto", "-x", "-k", str(archive), str(folder)], check=True, capture_output=True)
            fresh = folder / f"{NAME}.app"
            subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(fresh)], check=True,
                           capture_output=True)
            with open(fresh / "Contents" / "Info.plist", "rb") as f:
                info = plistlib.load(f)
            if (info.get("CFBundleIdentifier"), info.get("CFBundleShortVersionString")) != (BUNDLE, version):
                raise OSError("the download is not the expected version")
        else:
            with zipfile.ZipFile(archive) as z:
                z.extractall(folder)
            fresh = folder / NAME
            if (fresh / "version.txt").read_text(encoding="utf-8").strip() != version:
                raise OSError("the download is not the expected version")
            if not (fresh / f"{NAME}.exe").is_file():
                raise OSError("the download holds no program")
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile, plistlib.InvalidFileException) as error:
        raise Problem("The update could not be unpacked. This version stays") from error
    archive.unlink(missing_ok=True)
    return fresh


# the program to start again gets --updated or --update-failed, then the files that were open
_MAC = """
target="$1"; fresh="$2"; work="$3"; pid="$4"; shift 4
for _ in $(seq 600); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
kill -0 "$pid" 2>/dev/null && exit 1
result=--update-failed
if mv "$target" "$work/previous.app"; then
  if mv "$fresh" "$target"; then result=--updated
  else rm -rf "$target"; mv "$work/previous.app" "$target"; fi
fi
open -n "$target" --args "$result" "$@"
[ -d "$target" ] && rm -rf "$work"
"""


def swap_mac(target: Path, fresh: Path, work: Path, files=()):
    """A small script waits until this app has ended. If it does not end within a minute, nothing is changed."""
    subprocess.Popen(["/bin/sh", "-c", _MAC, "swap", str(target), str(fresh), str(work), str(os.getpid()), *files],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, cwd="/")


def _move_files(source: Path, goal: Path, done: list):
    for folder, _, names in os.walk(source):
        there = goal / os.path.relpath(folder, source)
        there.mkdir(parents=True, exist_ok=True)
        for name in names:
            before, after = Path(folder, name), there / name
            os.rename(before, after)
            done.append((before, after))


def swap_files(target: Path, fresh: Path) -> bool:
    """For Windows, where a folder with a running program cannot be moved, nor its files overwritten. They can be
    renamed, one by one: this app is still running, and Claude or ChatGPT may be running OpenRevuMCP. If one file
    refuses, all of them go back."""
    old = Path(tempfile.mkdtemp(prefix=OLD, dir=target.parent))
    done: list = []
    try:
        _move_files(target, old, done)
        _move_files(fresh, target, done)
        return True
    except OSError as error:
        print("update failed:", error, file=sys.stderr)
        for before, after in reversed(done):
            before.parent.mkdir(parents=True, exist_ok=True)
            os.rename(after, before)
        return False


def swap_windows(target: Path, fresh: Path, work: Path, files=()):
    result = "--updated" if swap_files(target, fresh) else "--update-failed"
    shutil.rmtree(work, ignore_errors=True)
    subprocess.Popen([str(target / f"{NAME}.exe"), result, *files], close_fds=True, cwd=str(Path.home()),
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def clean_up(target: Path | None):
    """What an earlier update left. Files that a program still uses stay until a later start."""
    if target is None:
        return
    for prefix in (WORK, OLD):
        for folder in target.parent.glob(prefix + "*"):
            shutil.rmtree(folder, ignore_errors=True)
