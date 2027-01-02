#!/usr/bin/env bash
# Makes the .deb and the .rpm of BrkRaw Viewer. Usage: build.sh OUTDIR CONTENT
#
# CONTENT  the content of the Linux installer: what build.sh of the installer leaves in BRKRAW_KEEP_CONTENT, or what
#          "sh BrkRaw-<version>-linux-x86_64.run --unpack DIR" writes. It is only read.
# Needs Linux x86_64 and rpmbuild; no dpkg, no network, no administrator rights.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -eq 2 ] || { echo "usage: build.sh OUTDIR CONTENT" >&2; exit 2; }
[ -f "$2/about.json" ] || { echo "$2 is not the content of a BrkRaw installer." >&2; exit 2; }
command -v rpmbuild >/dev/null || { echo "rpmbuild is needed (package rpm, or rpm-build)." >&2; exit 2; }
# The Python of the content, so that every machine writes the same .deb.
"$2/python/bin/python3.12" -I -B "$HERE/package.py" "$1" "$2"
