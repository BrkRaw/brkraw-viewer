#!/bin/sh
# The brkraw command of the installed BrkRaw. It may be called through a link.
app=$(dirname -- "$(dirname -- "$(readlink -f -- "$0")")")
# Set for another Python or Tk (by a module system, for example), these would break this one.
unset PYTHONHOME PYTHONPATH TCL_LIBRARY TK_LIBRARY
[ -n "${BRKRAW_UV:-}" ] || export BRKRAW_UV="$app/uv"
exec "$app/tools/brkraw/bin/brkraw" "$@"
