"""Tells Claude or ChatGPT (Codex) on this computer where OpenRevu's AI server is.

Usage:  python connect_ai.py claude|chatgpt|both     (the setup scripts do this)
        python connect_ai.py check                   what is connected; changes nothing
        python connect_ai.py renamed                 whatever was connected to "OpenRevu Quick", its earlier name, follows
Standard library only, Python 3.11 or later. A settings file is copied to <name>.openrevu-backup before it is changed;
everything else in it stays as it is."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

CHOICES = ("claude", "chatgpt", "both")
NAME = "openrevu"
TOOL_SECONDS = 330              # as in mcp_server.TIMEOUT: a symbol search on a heavy sheet takes minutes


class Problem(Exception):
    pass


def default_program() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OpenRevu App" / "OpenRevuMCP.exe"
    return Path.home() / "Applications" / "OpenRevu.app" / "Contents" / "MacOS" / "OpenRevuMCP"


def earlier_program() -> Path:
    """Where the server was while the app was called OpenRevu Quick."""
    now = default_program()
    if sys.platform == "win32":
        return now.parent.with_name("OpenRevu Quick") / now.name
    return Path.home() / "Applications" / "OpenRevu Quick.app" / "Contents" / "MacOS" / now.name


# ---------- settings files ----------
def write(path: Path, text: str):
    """Replace the file in one step, with a copy of the earlier one beside it."""
    path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".openrevu-new")
    new.write_text(text, encoding="utf-8", newline="\n")
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".openrevu-backup"))
        shutil.copymode(path, new)
    os.replace(new, path)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def claude_desktop_files() -> list[Path]:
    """The settings of the Claude desktop app, where it is installed. Its Code tab uses them too."""
    if sys.platform == "win32":
        folders = [Path(os.environ["APPDATA"]) / "Claude"]
        folders += (Path(os.environ["LOCALAPPDATA"]) / "Packages").glob("Claude_*/LocalCache/Roaming/Claude")
    else:
        folders = [Path.home() / "Library" / "Application Support" / "Claude"]
    return [f / "claude_desktop_config.json" for f in folders if f.is_dir()]


def codex_file() -> Path:
    """Shared by the ChatGPT desktop app, the Codex command line and its editor extension."""
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def with_desktop_entry(text: str, program: Path) -> str:
    try:
        settings = json.loads(text) if text.strip() else {}
        servers = settings.setdefault("mcpServers", {})
        servers[NAME] = {"command": str(program)}
    except (ValueError, AttributeError, TypeError) as e:
        raise Problem(f"it is not valid ({e})") from e
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def with_codex_entry(text: str, program: Path) -> str:
    try:
        before = tomllib.loads(text)
        kept, skipping = [], False
        for line in text.splitlines():
            if re.match(r"\s*\[", line):
                skipping = re.match(rf"""\s*\[\s*mcp_servers\s*\.\s*["']?{NAME}["']?\s*[\].]""", line) is not None
            if not skipping:
                kept.append(line)
        kept = "\n".join(kept).rstrip()
        # a JSON string is a valid TOML string: it doubles the backslashes of Windows
        result = (kept + "\n\n" if kept else "") + (f"[mcp_servers.{NAME}]\ncommand = "
                  f"{json.dumps(str(program), ensure_ascii=False)}\ntool_timeout_sec = {TOOL_SECONDS}\n")
        after = tomllib.loads(result)
        before.setdefault("mcp_servers", {})[NAME] = {"command": str(program), "tool_timeout_sec": TOOL_SECONDS}
    except (tomllib.TOMLDecodeError, AttributeError, TypeError) as e:
        raise Problem(f"it is not valid ({e})") from e
    if after != before:                     # an unusual layout: leave it to a person
        raise Problem("its layout is unusual")
    return result


def update(path: Path, change, program: Path):
    try:
        text = read(path)
        new = change(text, program)
        if new != text:
            write(path, new)
    except (Problem, ValueError) as e:
        raise Problem(f"{path} was left as it is: {e}. Add the server {NAME} by hand; its command is {program}") from e
    print(f"Connected in {path}")


# ---------- connecting ----------
def connect_claude(program: Path):
    files = claude_desktop_files()
    for path in files:
        update(path, with_desktop_entry, program)
    command = shutil.which("claude")
    if not command and not files:
        command = os.environ.get("CLAUDE_CODE_EXECPATH")        # Claude Code sets this for what it runs
    if command:
        subprocess.run([command, "mcp", "remove", "--scope", "user", NAME], capture_output=True)    # none: no matter
        done = subprocess.run([command, "mcp", "add", "--scope", "user", NAME, "--", str(program)],
                              capture_output=True, text=True, errors="replace")
        if done.returncode:
            raise Problem(f"Claude Code did not accept the server: {(done.stderr or done.stdout).strip()}")
        print("Connected in Claude Code")
    elif not files:
        raise Problem("Neither the Claude desktop app nor Claude Code was found on this computer.")


def connect(which: str, program: Path):
    if not program.is_file():
        raise Problem(f"OpenRevu is not installed: {program} is missing.")
    problems = []
    for name, action in (("claude", connect_claude), ("chatgpt", lambda p: update(codex_file(), with_codex_entry, p))):
        if which in (name, "both"):
            try:
                action(program)
            except Problem as e:
                problems.append(str(e))
    if problems:
        raise Problem("OpenRevu is installed, but not everything is connected. " + " ".join(problems))
    print("Quit the assistant completely and open it again: it reads this only when it starts.")


def follow_rename(program: Path):
    """Move only the connections that led to the app under its earlier name."""
    before = str(earlier_program())
    for path in claude_desktop_files():
        try:
            entry = (json.loads(read(path) or "{}").get("mcpServers") or {}).get(NAME) or {}
        except (ValueError, AttributeError):
            continue
        if entry.get("command") == before:
            update(path, with_desktop_entry, program)
    try:
        entry = tomllib.loads(read(codex_file())).get("mcp_servers", {}).get(NAME, {})
    except (tomllib.TOMLDecodeError, AttributeError):
        entry = {}
    if entry.get("command") == before:
        update(codex_file(), with_codex_entry, program)
    command = shutil.which("claude")
    if command:
        found = subprocess.run([command, "mcp", "get", NAME], capture_output=True, text=True, errors="replace")
        if before in found.stdout:
            subprocess.run([command, "mcp", "remove", "--scope", "user", NAME], capture_output=True)
            subprocess.run([command, "mcp", "add", "--scope", "user", NAME, "--", str(program)], capture_output=True)
            print("Connected in Claude Code")


# ---------- checking ----------
def ask(program: Path):
    """(names of the tools, the running app's answer or the reason there is none) from the server program."""
    messages = [{"id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "openrevu-setup", "version": "1"}}},
                {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
                {"id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {}}}]
    server = subprocess.Popen([str(program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        limit = threading.Timer(60, server.kill)
        limit.start()
        server.stdin.write("".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages))
        server.stdin.flush()
        answers = {}
        while len(answers) < 3:
            line = server.stdout.readline()
            if not line:
                raise Problem(f"{program} did not answer.")
            answer = json.loads(line)
            if "id" in answer:
                answers[answer["id"]] = answer
        limit.cancel()
        return ([t["name"] for t in answers[2]["result"]["tools"]], answers[3]["result"]["content"][0]["text"])
    finally:
        limit.cancel()
        server.kill()
        server.communicate()


def check(program: Path) -> int:
    if not program.is_file():
        print(f"OpenRevu is not installed: {program} is missing.")
        return 1
    tools, status = ask(program)
    print(f"Installed: {program}\nIts AI server works and offers {len(tools)} tools.\nThe app says: {status}")
    for path in claude_desktop_files():
        try:
            entry = (json.loads(read(path) or "{}").get("mcpServers") or {}).get(NAME)
        except ValueError:
            entry = None
        print(f"Claude desktop app: {'connected' if entry == {'command': str(program)} else 'not connected'} ({path})")
    command = shutil.which("claude")
    if command:
        found = subprocess.run([command, "mcp", "get", NAME], capture_output=True, text=True, errors="replace")
        print(f"Claude Code: {'connected' if str(program) in found.stdout else 'not connected'}")
    try:
        entry = tomllib.loads(read(codex_file())).get("mcp_servers", {}).get(NAME, {})
    except (tomllib.TOMLDecodeError, AttributeError):
        entry = {}
    print(f"ChatGPT and Codex: {'connected' if entry.get('command') == str(program) else 'not connected'}")
    return 0


def main(argv) -> int:
    if len(argv) != 1 or argv[0] not in (*CHOICES, "check", "renamed"):
        print(__doc__)
        return 2
    if argv[0] == "check":
        return check(default_program())
    if argv[0] == "renamed":
        follow_rename(default_program())
        return 0
    connect(argv[0], default_program())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (Problem, OSError) as e:
        sys.exit(str(e))
