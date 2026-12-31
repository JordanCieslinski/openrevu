"""Makes dist/OpenRevu Setup.zip, to hand to someone who sets OpenRevu up with Claude Code or Codex.

Usage:  python3 packaging/make-setup-zip.py
It holds the tracked files that setup needs, as they are now, and none of the notes about the project."""
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP = ("openrevu/", "packaging/", "LICENSE", "THIRD_PARTY_NOTICES.md", "pyproject.toml", "docs/AI_README.md",
        "docs/mcp.md", "docs/riverbend.pdf")
LEAVE = ("packaging/README.md", "packaging/install-", "packaging/make_installers.py", "packaging/windows.nsi",
         "packaging/check_version.py")
POINTER = ("# OpenRevu setup\n\nWhen the person asks to set up, install, update or connect OpenRevu, read AI_README.md "
           "in this folder and follow it.\n")
PEOPLE = """Setting up OpenRevu
===================

1. Open Claude Code or Codex: the Claude or ChatGPT desktop app on this computer, not the website.
2. Drop this whole ZIP file into the chat.
3. Send this message:

   Set up OpenRevu on this computer from this ZIP. Follow AI_README.md inside it.

If the chat does not take a ZIP: unzip it, open the unzipped folder in Claude Code or Codex,
and send: Set up OpenRevu. Follow AI_README.md.

It asks which assistant you want to connect, and does the rest. That takes about 5 to 15 minutes.
"""


def main():
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                            check=True, capture_output=True, text=True).stdout.split("\0")
    files = sorted(f for f in set(listed) if f.startswith(KEEP) and not f.startswith(LEAVE) and (ROOT / f).is_file())
    target = ROOT / "dist" / "OpenRevu Setup.zip"
    target.parent.mkdir(exist_ok=True)
    top = "OpenRevu Setup/"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(top + "START HERE.txt", PEOPLE.replace("\n", "\r\n"))
        z.write(ROOT / "docs" / "AI_README.md", top + "AI_README.md")
        z.writestr(top + "CLAUDE.md", POINTER)
        z.writestr(top + "AGENTS.md", POINTER)
        for f in files:
            if f != "docs/AI_README.md":
                z.write(ROOT / f, top + f)
    print(f"{target}  ({target.stat().st_size / 1e6:.1f} MB, {len(files) + 3} files)")


if __name__ == "__main__":
    main()
