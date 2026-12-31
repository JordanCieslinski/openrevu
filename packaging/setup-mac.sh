#!/bin/bash
# Sets up OpenRevu Quick on this Mac and connects an AI assistant. No administrator rights are needed.
# Usage:  bash packaging/setup-mac.sh claude|chatgpt|both      (without a word: only installs or updates the app)
set -euo pipefail
which="${1:-}"
case "$which" in ""|claude|chatgpt|both) ;; *) echo "Usage: bash packaging/setup-mac.sh claude|chatgpt|both"; exit 2 ;; esac
[ "$(uname -s)" = Darwin ] || { echo "This is for macOS. On Windows: packaging\\setup-windows.cmd"; exit 1; }
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "OpenRevu needs macOS 14 or later."; exit 1; }
source="$(cd "$(dirname "$0")/.." && pwd)"
work="$HOME/Library/Caches/OpenRevuSetup"      # iCloud and Dropbox folders add marks to files that break the app's signature
mkdir -p "$work"
[ "$(df -k "$work" | awk 'NR==2 {print $4}')" -gt 4000000 ] || { echo "About 4 GB of free disk space is needed."; exit 1; }
rm -rf "$work/openrevu" "$work/packaging"      # copies from an earlier run of this script
cp -R "$source/openrevu" "$source/packaging" "$source/LICENSE" "$source/THIRD_PARTY_NOTICES.md" "$work/"
OPENREVU_SETUP=1 bash "$work/packaging/build-quick-mac.sh" < /dev/null
[ -z "$which" ] || "$work/build/mac-tools/venv/bin/python" "$work/packaging/connect_ai.py" "$which"
echo "In OpenRevu, choose File > Allow AI to Connect."
