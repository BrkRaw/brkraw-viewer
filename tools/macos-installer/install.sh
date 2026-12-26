#!/bin/bash
# Installs Python 3.12 and the bundled brkraw, brkraw-viewer and accelerator wheels for the current user.
set -euo pipefail
RES="${BRKRAW_RES:?}"
SUPPORT="${BRKRAW_SUPPORT:?}"
LOGS="${BRKRAW_LOGS:?}"
UV="${BRKRAW_UV:?}"
VERSION="${BRKRAW_VERSION:?}"
LOG="$LOGS/install.log"
mkdir -p "$SUPPORT" "$LOGS"
echo "=== install $(date) version $VERSION ===" >> "$LOG"

"$UV" python install 3.12 >> "$LOG" 2>&1

BRKRAW_WHL="$(ls "$RES"/wheels/brkraw-*.whl | head -n 1)"
VIEWER_WHL="$(ls "$RES"/wheels/brkraw_viewer-*.whl | head -n 1)"
ACCEL_WHL="$(ls "$RES"/wheels/brkraw_viewer_accel-*.whl | head -n 1)"
"$UV" tool install "$BRKRAW_WHL" --with "$VIEWER_WHL" --with "$ACCEL_WHL" --python 3.12 --force >> "$LOG" 2>&1

rm -f "$SUPPORT/install.failed"
touch "$SUPPORT/installed-$VERSION"
echo "=== install ok ===" >> "$LOG"
