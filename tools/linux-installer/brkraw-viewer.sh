#!/bin/sh
# Starts the BrkRaw viewer. The entry in the menu calls it with --from-menu: then there is no terminal for messages.
# Other words (a dataset to open, --check) go on to the viewer.
app=$(dirname -- "$(dirname -- "$(readlink -f -- "$0")")")
# Set for another Python or Tk (by a module system, for example), these would break this one.
unset PYTHONHOME PYTHONPATH TCL_LIBRARY TK_LIBRARY
python=$app/tools/brkraw/bin/python
menu=
if [ "${1:-}" = --from-menu ]; then menu=1; shift; fi

notify() {
  if command -v notify-send >/dev/null 2>&1; then notify-send "BrkRaw Viewer" "$1"; fi
}
refuse() {
  echo "$1" >&2
  if [ -n "$menu" ]; then echo "$1" >> "$app/viewer.log"; notify "$1"; fi
  exit 1
}

# An update from inside the viewer that was not finished is put right first. The names are those of updater.py.
note=$app/update/switch.json
updater=$app/update/run/updater.py
exists() { [ -e "$1" ] || [ -L "$1" ]; }
unfinished() {
  exists "$note" ||
    { ! exists "$app/tools/brkraw" && [ -d "$app/tools/brkraw.old" ] && [ ! -L "$app/tools/brkraw.old" ]; }
}
repair() {
  # The updater never works through a link. Without it, or a Python for it, installing again is the remedy.
  if [ -L "$app/tools" ] || [ -L "$app/update" ] || ! unfinished || [ ! -f "$updater" ]; then return 0; fi
  for base in "$app"/python/*/bin/python3.12; do
    if [ -x "$base" ] && "$base" -I -c '' >/dev/null 2>&1; then
      if [ -n "$menu" ]; then
        "$base" -I -B "$updater" repair "$app" >> "$app/viewer.log" 2>&1
      else
        "$base" -I -B "$updater" repair "$app"
      fi
      # While an update runs the repair does nothing: then nothing is started twice.
      ! unfinished
      return
    fi
  done
  return 0
}
repair || refuse "BrkRaw is being updated, or an update could not be put right yet. Wait a few minutes, then start BrkRaw again."

if [ -z "$menu" ]; then
  [ -x "$python" ] || refuse "BrkRaw in $app is incomplete. Please install it again."
  exec "$python" "$app/launch-viewer.py" "$@"
fi
"$python" "$app/launch-viewer.py" "$@" >> "$app/viewer.log" 2>&1
code=$?
[ $code -eq 0 ] || notify "The viewer ended with an error. The messages are in $app/viewer.log"
exit $code
