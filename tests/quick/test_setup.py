"""The setup for other computers: the assistants' settings, and replacing an installed app (packaging/)."""
import json
import os
import pathlib
import subprocess
import sys
import tomllib
import zipfile

import pytest

ROOT = pathlib.Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "packaging"))
import connect_ai  # noqa: E402
import setup_windows  # noqa: E402

WINDOWS = pathlib.PureWindowsPath(r"C:\Users\Ann O'Hara\AppData\Local\Programs\OpenRevu App\OpenRevuMCP.exe")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty home folder: never the settings of the person who runs the tests."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    for name in ("CODEX_HOME", "CLAUDE_CODE_EXECPATH"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def installed(home):
    program = connect_ai.default_program()
    assert home in program.parents
    program.parent.mkdir(parents=True)
    program.write_text("")
    return program


def test_codex_settings_keep_the_rest():
    text = ('model = "x"  # mine\n\n[mcp_servers.openrevu]\ncommand = "old"\n\n[mcp_servers.openrevu.env]\nA = "1"\n\n'
            '[mcp_servers.other]\ncommand = "b"\n\n[[things]]\nn = 1\n')
    new = connect_ai.with_codex_entry(text, WINDOWS)
    data = tomllib.loads(new)
    assert data["mcp_servers"] == {"openrevu": {"command": str(WINDOWS), "tool_timeout_sec": 330},
                                   "other": {"command": "b"}}
    assert "# mine" in new and data["things"] == [{"n": 1}]
    assert connect_ai.with_codex_entry(new, WINDOWS) == new
    assert tomllib.loads(connect_ai.with_codex_entry("", WINDOWS))["mcp_servers"]["openrevu"]


@pytest.mark.parametrize("text", ["broken = ", 'mcp_servers = {openrevu = {command = "a"}}',
                                  'mcp_servers.openrevu.command = "a"', "mcp_servers = 3"])
def test_unusual_codex_settings_are_left_alone(home, text):
    path = connect_ai.codex_file()
    path.parent.mkdir()
    path.write_text(text)
    with pytest.raises(connect_ai.Problem, match="left as it is"):
        connect_ai.connect("chatgpt", installed(home))
    assert path.read_text() == text and [p.name for p in path.parent.iterdir()] == ["config.toml"]


@pytest.mark.parametrize("platform, folders", [
    ("darwin", ["Library/Application Support/Claude"]),
    ("win32", ["Roaming/Claude", "Local/Packages/Claude_abc/LocalCache/Roaming/Claude"])])
def test_both_are_connected(home, monkeypatch, platform, folders):
    monkeypatch.setattr(connect_ai.shutil, "which", lambda name: None)      # looks for Windows itself otherwise
    monkeypatch.setattr(connect_ai.sys, "platform", platform)
    program = installed(home)
    files = [home / f / "claude_desktop_config.json" for f in folders]
    for file in files:
        file.parent.mkdir(parents=True)
        file.write_text('\ufeff{"preferences": {"a": "é"}, "mcpServers": {"other": {"command": "b"}}}', "utf-8")
    connect_ai.connect("both", program)
    for file in files:
        assert json.loads(file.read_text("utf-8")) == {
            "preferences": {"a": "é"}, "mcpServers": {"other": {"command": "b"}, "openrevu": {"command": str(program)}}}
        assert file.with_name(file.name + ".openrevu-backup").exists()
    assert tomllib.loads((home / ".codex/config.toml").read_text("utf-8"))["mcp_servers"]["openrevu"]["command"] == str(program)


def test_broken_claude_settings_and_no_claude(home, monkeypatch):
    monkeypatch.setattr(connect_ai.sys, "platform", "darwin")
    program = installed(home)
    with pytest.raises(connect_ai.Problem, match="Neither"):
        connect_ai.connect("claude", program)
    file = home / "Library/Application Support/Claude/claude_desktop_config.json"
    file.parent.mkdir(parents=True)
    file.write_text("{oops")
    with pytest.raises(connect_ai.Problem, match="left as it is"):
        connect_ai.connect("both", program)
    assert file.read_text() == "{oops" and (home / ".codex/config.toml").exists()     # the other one still is


def test_the_server_program_is_asked(tmp_path):
    if os.name == "nt":
        pytest.skip("needs a script that starts by itself")
    script = tmp_path / "server"
    script.write_text(f'#!/bin/sh\ncd "{ROOT}"\nOPENREVU_MCP_DIR="{tmp_path}" exec "{sys.executable}" -m openrevu.mcp_server\n')
    script.chmod(0o755)
    tools, status = connect_ai.ask(script)
    assert len(tools) == 35 and "not reachable" in status


def test_the_installed_app_is_replaced_or_kept(tmp_path, monkeypatch):
    built, target = tmp_path / "built", tmp_path / "Programs" / "app"
    built.mkdir()
    (built / "a").write_text("new")
    setup_windows.replace(built, target)
    (target / "a").write_text("old")
    setup_windows.replace(built, target)
    assert (target / "a").read_text() == "new" and [p.name for p in target.parent.iterdir()] == ["app"]
    (target / "a").write_text("old")
    with monkeypatch.context() as m:
        m.setattr(setup_windows.shutil, "copytree", lambda *a: (_ for _ in ()).throw(OSError("full")))
        with pytest.raises(OSError):
            setup_windows.replace(built, target)
    assert (target / "a").read_text() == "old"
    with monkeypatch.context() as m:
        m.setattr(pathlib.Path, "rename", lambda *a: (_ for _ in ()).throw(PermissionError()))
        with pytest.raises(setup_windows.Stop, match="in use"):
            setup_windows.replace(built, target)
    assert (target / "a").read_text() == "old"


def test_the_whole_windows_setup_in_order(home, monkeypatch):
    """Everything but Windows itself: the commands are recorded, and the build is a stand-in."""
    ran = []

    def fake(command, **options):
        ran.append(command)
        if "PyInstaller" in command:
            built = pathlib.Path(command[command.index("--distpath") + 1]) / "OpenRevu"
            built.mkdir(parents=True)
            for name in ("OpenRevu.exe", "OpenRevuMCP.exe"):
                (built / name).write_text("")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "getwindowsversion", lambda: type("V", (), {"build": 22631})(), raising=False)
    monkeypatch.setenv("SystemRoot", "C:/Windows")
    monkeypatch.setattr(setup_windows.shutil, "disk_usage", lambda p: type("U", (), {"free": 1 << 40})())
    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr(subprocess, "Popen", lambda command, **o: ran.append(command))
    monkeypatch.setattr(connect_ai, "ask", lambda program: (["t"] * 35, ""))
    assert setup_windows.main(["chatgpt"]) == 0
    app = home / "Local/Programs/OpenRevu App"
    assert (app / "OpenRevuMCP.exe").exists() and ran[-1] == [str(app / "OpenRevu.exe")]
    assert tomllib.loads((home / ".codex/config.toml").read_text())["mcp_servers"]["openrevu"]["command"] == str(
        app / "OpenRevuMCP.exe")
    assert setup_windows.main(["wrong"]) == 2


def test_scripts_agree():
    mac = (ROOT / "packaging/build-quick-mac.sh").read_text()
    for package in setup_windows.PACKAGES:
        assert package in mac
    assert "--exclude-newer " + setup_windows.NEWEST in mac
    cmd = (ROOT / "packaging/setup-windows.cmd").read_bytes()
    assert cmd.count(b"\n") == cmd.count(b"\r\n") and cmd.isascii()


def test_the_zip(tmp_path):
    if not (ROOT / ".git").exists():
        pytest.skip("not a checkout")
    out = subprocess.run([sys.executable, str(ROOT / "packaging/make-setup-zip.py")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    with zipfile.ZipFile(ROOT / "dist" / "OpenRevu Setup.zip") as z:
        names = {n.removeprefix("OpenRevu Setup/") for n in z.namelist()}
        text = b"".join(z.read(n) for n in z.namelist() if n.endswith((".md", ".py", ".sh", ".cmd", ".txt"))).lower()
    assert {"AI_README.md", "CLAUDE.md", "AGENTS.md", "START HERE.txt", "packaging/setup-windows.cmd",
            "packaging/setup-mac.sh", "packaging/connect_ai.py", "openrevu/quick/qml/Main.qml"} <= names
    assert not any("HANDOFF" in n or n.startswith("tests/") for n in names)
    text = text.replace(b"jordancieslinski/openrevu", b"")             # where the releases are
    assert b"cieslinski" not in text and b"jordan" not in text


def test_connections_follow_the_new_name(home, monkeypatch):
    """Only what led to the app under its earlier name changes."""
    monkeypatch.setattr(connect_ai.shutil, "which", lambda name: None)
    now, before = connect_ai.default_program(), connect_ai.earlier_program()
    assert "OpenRevu Quick" in str(before) and "Quick" not in str(now)
    codex = home / ".codex/config.toml"
    codex.parent.mkdir(exist_ok=True)
    codex.write_text(connect_ai.with_codex_entry("", before), encoding="utf-8")
    connect_ai.follow_rename(now)
    assert tomllib.loads(codex.read_text())["mcp_servers"]["openrevu"]["command"] == str(now)
    codex.write_text(connect_ai.with_codex_entry("", pathlib.Path("/elsewhere/OpenRevuMCP")), encoding="utf-8")
    connect_ai.follow_rename(now)
    assert "/elsewhere" in codex.read_text()
