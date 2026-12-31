#!/bin/bash
# Builds OpenRevu Quick.app on this Mac, checks it, puts it in ~/Applications and opens it.
# Usage:  bash packaging/build-quick-mac.sh
# Python and the packages are downloaded into build/mac-tools here; nothing is installed on the system.
set -euo pipefail
[ "$(uname -s)" = Darwin ] || { echo "This script is for macOS."; exit 1; }
cd "$(dirname "$0")/.."
tools="$PWD/build/mac-tools"
mkdir -p "$tools"
export UV_CACHE_DIR="$tools/cache" UV_PYTHON_INSTALL_DIR="$tools/python" UV_PYTHON_PREFERENCE=only-managed
trap 'echo; echo "It stopped before the end. Copy the last lines above and send them to Claude."' ERR

echo "1/4  Getting Python and the packages"
if [ ! -x "$tools/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh -o "$tools/uv-install.sh"
  UV_UNMANAGED_INSTALL="$tools" sh "$tools/uv-install.sh"
fi
"$tools/uv" venv --clear --python 3.12 "$tools/venv"
"$tools/uv" pip install --python "$tools/venv/bin/python" --exclude-newer 2026-12-31 --only-binary :all: \
  pymupdf==1.26.5 PySide6-Essentials==6.12.1 numpy scipy "cryptography>=42" "mcp>=2.4,<3" pyinstaller

echo "2/4  Building the app"
"$tools/venv/bin/python" -m PyInstaller --noconfirm --log-level WARN packaging/openrevu-quick.spec
app="dist/OpenRevu Quick.app"
codesign --verify --deep --strict "$app"
# Finder must start the window program, not the server beside it
[ "$(/usr/libexec/PlistBuddy -c "Print :CFBundleExecutable" "$app/Contents/Info.plist")" = "OpenRevu Quick" ]
codesign --verify --strict "$app/Contents/MacOS/OpenRevuMCP"   # the program Claude starts

echo "3/4  Testing it (a window opens and closes by itself)"
QT_QPA_PLATFORM=offscreen "$app/Contents/MacOS/OpenRevu Quick" --selftest
"$app/Contents/MacOS/OpenRevu Quick" --selftest "$PWD/dist/selftest.png"
# It answers Claude's first message
answer="$(printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"build","version":"1"}}}' \
  | "$app/Contents/MacOS/OpenRevuMCP")"
[[ "$answer" == *'"serverInfo"'* ]]

echo "4/4  Putting it in your Applications folder"
target="$HOME/Applications/OpenRevu Quick.app"
mkdir -p "$HOME/Applications"
# Replacing a running app would lose unsaved work, so wait for the person to quit it. It is never ended for them.
# (the app only: a running OpenRevuMCP belongs to Claude and does no harm)
while pgrep -f "$target/Contents/MacOS/OpenRevu Quick" >/dev/null; do
  echo "OpenRevu Quick is open. Save your work, quit it (Cmd+Q), then press Return here."
  read -r _ || { echo "Quit OpenRevu Quick, then run this script again."; exit 1; }
done
rm -rf "$target"                       # only an earlier build of this same app
ditto "$app" "$target"
open "$target"
echo "Done: $target"
[ -z "${OPENREVU_SETUP:-}" ] || exit 0        # setup-mac.sh connects the assistant itself
echo "To connect Claude Code, run this once (also if you connected the older app), then choose File > Allow AI to Connect:"
echo "  claude mcp remove openrevu; claude mcp add --scope user openrevu -- \"$target/Contents/MacOS/OpenRevuMCP\""
