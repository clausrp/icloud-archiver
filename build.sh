#!/usr/bin/env bash
# Build a standalone macOS binary for icloud-archiver.
# Run this on a Mac. The output is:  dist/icloud-archiver
#
# Usage:
#   chmod +x build.sh
#   ./build.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo "=== icloud-archiver macOS build ==="

# Create or reuse the venv
if [ ! -d ".venv" ]; then
  echo "[1/4] Creating virtual environment..."
  python3 -m venv .venv
fi

echo "[2/4] Installing dependencies..."
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
.venv/bin/pip install --quiet "pyinstaller==6.21.0"

echo "[3/4] Running PyInstaller..."
.venv/bin/pyinstaller icloud_archiver.spec --clean --noconfirm

echo "[4/4] Done."
echo ""
echo "Binary:  dist/icloud-archiver"
echo "Size:    $(du -sh dist/icloud-archiver | cut -f1)"
echo ""
echo "To distribute: copy  dist/icloud-archiver  and  config.yaml  to the target machine."
echo "The binary has no dependencies — Python does not need to be installed."
