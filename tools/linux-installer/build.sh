#!/usr/bin/env bash
# Builds BrkRaw-<version>-linux-x86_64.run into OUTDIR. Usage: build.sh OUTDIR [WHEELS]
#
# WHEELS   a folder with the finished wheels of brkraw and brkraw-viewer (with the 3D engine). Without it the viewer and
#          its engine are built from this checkout, and brkraw comes from PyPI in the version of lock.json.
# Needs Linux x86_64, Python 3.8 or newer and the network; no compiler, no administrator rights. Every download is
# fixed by address and sha256 in lock.json and Cargo.lock (make_lock.py chooses newer ones).
# BRKRAW_DOWNLOADS     a folder that keeps the downloads for the next build (they are checked every time)
# BRKRAW_APP_VERSION   the version in the file name (default: the version of the viewer)
# BRKRAW_KEEP_CONTENT  a new or empty folder that gets the content as well, as install.sh reads it (packages/build.sh)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -ge 1 ] && [ $# -le 2 ] || { echo "usage: build.sh OUTDIR [WHEELS]" >&2; exit 2; }
KEEP="${BRKRAW_KEEP_CONTENT:-}"
if [ -n "$KEEP" ] && [ -e "$KEEP" ] && { [ ! -d "$KEEP" ] || [ -n "$(ls -A "$KEEP")" ]; }; then
  echo "BRKRAW_KEEP_CONTENT must name a new or empty folder: $KEEP" >&2; exit 2
fi
WORK="$(mktemp -d "${TMPDIR:-/tmp}/brkraw-linux.XXXXXX")"
trap 'chmod -R u+w "$WORK"; rm -rf "$WORK"' EXIT
python3 -I -B "$HERE/build.py" content "$WORK" ${2:+"$2"}
# Packed with the Python of the installer itself, so that every machine writes the same bytes.
"$WORK/content/python/bin/python3.12" -I -B "$HERE/build.py" pack "$WORK" "$1"
if [ -n "$KEEP" ]; then
  mkdir -p "$KEEP"
  cp -a "$WORK/content/." "$KEEP/"
  echo "build: the content is in $KEEP"
fi
