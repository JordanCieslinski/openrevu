"""Builds OpenRevu on this Windows computer, checks it, installs it for this user and connects an AI assistant.

Started by setup-windows.cmd, with Python's standard library only. Downloads and the build stay in
%LOCALAPPDATA%\\OpenRevuSetup: a short path outside OneDrive. The app goes to %LOCALAPPDATA%\\Programs\\OpenRevu App."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import connect_ai

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["pymupdf==1.26.5", "PySide6-Essentials==6.12.1", "numpy", "scipy", "cryptography>=42", "mcp>=2.4,<3",
            "pyinstaller"]
NEWEST = "2026-12-31"           # the versions this was tested with, not later ones
SHORTCUT = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path "
            "([Environment]::GetFolderPath('Programs')) 'OpenRevu.lnk')); $s.TargetPath = $env:OPENREVU_EXE; "
            "$s.WorkingDirectory = [Environment]::GetFolderPath('MyDocuments'); $s.Save()")


class Stop(Exception):
    pass


def run(*command, **options):
    code = subprocess.run([str(c) for c in command], **options).returncode
    if code:
        raise Stop(f"{Path(str(command[0])).name} stopped with code {code}.")


def replace(built: Path, target: Path):
    """Put the new build in place. The earlier one is moved aside first, and comes back if that does not work."""
    old = target.with_name(target.name + ".old")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        if old.exists():
            if target.exists():
                shutil.rmtree(old)
            else:
                old.rename(target)          # an earlier run stopped halfway
        if target.exists():
            target.rename(old)              # Windows refuses while a program in it runs
    except OSError as e:
        raise Stop("The installed OpenRevu is in use. Save your work and quit OpenRevu, then quit the AI assistant "
                   "(it keeps OpenRevuMCP running), and double-click packaging\\setup-windows.cmd.") from e
    try:
        shutil.copytree(built, target)
    except OSError:
        shutil.rmtree(target, ignore_errors=True)
        if old.exists():
            old.rename(target)
        raise
    shutil.rmtree(old, ignore_errors=True)


def main(argv) -> int:
    if len(argv) > 1 or argv and argv[0] not in connect_ai.CHOICES:
        print("Usage: packaging\\setup-windows.cmd claude|chatgpt|both")
        return 2
    if sys.platform != "win32":
        print("This is for Windows. On a Mac: bash packaging/setup-mac.sh claude|chatgpt|both")
        return 1
    if sys.getwindowsversion().build < 17763:
        raise Stop("This needs Windows 10 version 1809 or later.")
    work = Path(os.environ["LOCALAPPDATA"]) / "OpenRevuSetup"
    if shutil.disk_usage(work).free < 4 * 1024 ** 3:
        raise Stop("About 4 GB of free disk space is needed.")
    uv, python, dist = work / "uv.exe", work / "venv" / "Scripts" / "python.exe", work / "dist"

    print("2/5  Getting Python and the packages", flush=True)
    run(uv, "venv", "--clear", "--python", "cpython-3.12-windows-x86_64-none", work / "venv")
    run(uv, "pip", "install", "--python", python, "--exclude-newer", NEWEST, "--only-binary", ":all:", *PACKAGES)

    print("3/5  Building the app", flush=True)
    run(python, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", dist,
        "--workpath", work / "build", ROOT / "packaging" / "openrevu-quick.spec")
    built = dist / "OpenRevu"

    print("4/5  Testing it (a window opens and closes by itself)", flush=True)
    try:
        run(built / "OpenRevu.exe", "--selftest")
    except Stop as e:
        # a windowed program prints nothing on Windows: the same test from source says what is wrong
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        subprocess.run([str(python), str(ROOT / "packaging" / "run_openrevu_quick.py"), "--selftest"], env=env)
        raise Stop("The self-test of the new app failed, so it was not installed.") from e
    tools = len(connect_ai.ask(built / "OpenRevuMCP.exe")[0])
    print(f"The app passed its self-test, and its AI server offers {tools} tools.", flush=True)

    print("5/5  Installing it", flush=True)
    program = connect_ai.default_program()
    replace(built, program.parent)
    app = program.with_name("OpenRevu.exe")
    shell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        run(shell, "-NoProfile", "-NonInteractive", "-Command", SHORTCUT, env=dict(os.environ, OPENREVU_EXE=str(app)))
    except (Stop, OSError):
        print(f"No Start menu shortcut could be made. Start the app from {app}")
    earlier = connect_ai.earlier_program().parent
    if earlier.exists():
        connect_ai.follow_rename(program)
        aside = earlier.with_name("OpenRevu Quick.old")
        try:
            earlier.rename(aside)                          # refused while a program in it runs: then it stays for now
            shutil.rmtree(aside, ignore_errors=True)
        except OSError:
            print("The earlier OpenRevu Quick is still open. It can be deleted later.")
        menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        (menu / "OpenRevu Quick.lnk").unlink(missing_ok=True)
    if argv:
        connect_ai.connect(argv[0], program)
    subprocess.Popen([str(app)], cwd=str(Path.home()), close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    print(f"Done: {app}\nIn OpenRevu, choose File > Allow AI to Connect.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (Stop, connect_ai.Problem, OSError) as e:
        sys.exit(f"Setup stopped: {e}")
