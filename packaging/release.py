"""Builds, tests and publishes OpenRevu for the computer it runs on. GitHub starts it (.github/workflows/app.yml).

python packaging/release.py 7      makes version X.Y.7. Without GITHUB_TOKEN it stops before publishing.
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAC = sys.platform == "darwin"
spec = importlib.util.spec_from_file_location("product", ROOT / "openrevu" / "quick" / "product.py")
product = importlib.util.module_from_spec(spec)
spec.loader.exec_module(product)


def run(*command, **more):
    print(">", *command, flush=True)
    return subprocess.run([str(part) for part in command], **{"cwd": ROOT, "check": True, **more})


def set_version(build: int) -> str:
    """Only in this checkout: the number is not committed."""
    path = ROOT / "openrevu" / "__init__.py"
    text = path.read_text(encoding="utf-8")
    major, minor = re.search(r'__version__ = "(\d+)\.(\d+)\.\d+"', text).groups()
    version = f"{major}.{minor}.{build}"
    path.write_text(re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', text), encoding="utf-8")
    return version


def selftest(program: Path, **env):
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder, "report.txt")
        try:
            run(program, "--selftest", timeout=180, env={**os.environ, "OPENREVU_SELFTEST_REPORT": str(report), **env})
        finally:
            if not MAC or not report.exists():               # a Mac program has printed it already
                print(report.read_text(encoding="utf-8") if report.exists() else "The app wrote no report", flush=True)


def build(version: str) -> Path:
    run_tests()
    return pack(version)


def run_tests():
    """Each file in a process of its own, two at a time: GitHub's computers have little memory. All of them always run."""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "OPENREVU_NO_SETTINGS": "1"}
    # the largest first, so that no long one is left for the end
    files = sorted((ROOT / "tests" / "quick").glob("test_*.py"), key=lambda f: -f.stat().st_size)

    def one(file):
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", str(file)], cwd=ROOT, env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        lines = [line for line in done.stdout.splitlines() if "TypeError: Cannot" not in line]    # QML at closing time
        result = next((line for line in reversed(lines) if re.search(r" in [\d.]+s", line)), "no result")
        print("\n".join(lines) if done.returncode else f"{file.name}: {result}", flush=True)
        return file.name if done.returncode else None
    with ThreadPoolExecutor(2) as pool:
        failed = [name for name in pool.map(one, files) if name]
    if failed:
        raise SystemExit("Tests failed in " + ", ".join(failed))


def pack(version: str) -> Path:
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "packaging/openrevu-quick.spec")
    dist = ROOT / "dist"
    packed = dist / product.FILE
    packed.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:    # tested as the updater will unpack it
        if MAC:
            run("ditto", "-c", "-k", "--norsrc", "--noextattr", "--keepParent", dist / f"{product.NAME}.app", packed)
            run("ditto", "-x", "-k", packed, folder)
            app = Path(folder, f"{product.NAME}.app")
            run("codesign", "--verify", "--deep", "--strict", app)
            program = app / "Contents" / "MacOS" / product.NAME
        else:
            built = dist / product.NAME
            (built / "version.txt").write_text(version, encoding="utf-8")
            with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as z:
                for file in sorted(f for f in built.rglob("*") if f.is_file()):
                    z.write(file, Path(product.NAME) / file.relative_to(built))
            with zipfile.ZipFile(packed) as z:
                z.extractall(folder)
            program = Path(folder, product.NAME, f"{product.NAME}.exe")
        selftest(program)
    return packed


def publish(version: str, packed: Path):
    """Mac and Windows each add their file to the same release; whichever is first makes it."""
    tag, repo = product.TAG_PREFIX + version, ("--repo", os.environ["GITHUB_REPOSITORY"])
    notes = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=ROOT, check=True, capture_output=True,
                           text=True, encoding="utf-8").stdout.strip()
    notes += (f"\n\nSource code of this version: {product.SOURCE}/tree/{tag} (GNU AGPL, version 3 or later).\n"
              f"A modified version of the original OpenRevu: {product.ORIGINAL}")
    made = run("gh", "release", "create", tag, *repo, "--target", os.environ["GITHUB_SHA"], "--latest=false",
               "--title", f"{product.NAME} {version}", "--notes", notes, check=False)
    if made.returncode:
        run("gh", "release", "view", tag, *repo)                               # the other computer was first
    run("gh", "release", "upload", tag, packed, *repo, "--clobber")
    there = run("gh", "release", "view", tag, *repo, "--json", "assets", "--jq", ".assets[].name",
                capture_output=True, text=True).stdout.split()
    if set(product.FILES.values()) <= set(there):                              # the README's links lead to the latest
        run("gh", "release", "edit", tag, *repo, "--latest")
    print("Released", tag, packed.name)


if __name__ == "__main__":
    number = set_version(int(sys.argv[1]))
    file = build(number)
    if os.environ.get("GITHUB_TOKEN"):
        publish(number, file)
    else:
        print("Built", file, "but did not publish it")
