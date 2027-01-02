# Sourced by BrkRaw and install.sh: puts an update from inside the viewer that was not finished right.
# The caller sets SUPPORT. The names are those of updater.py (tools/installer-tests compares them).
NOTE="$SUPPORT/update/switch.json"
PREFIX="$SUPPORT/tools/brkraw"

exists() { [ -e "$1" ] || [ -L "$1" ]; }

unfinished() {
  exists "$NOTE" || { ! exists "$PREFIX" && [ -d "$PREFIX.old" ] && [ ! -L "$PREFIX.old" ]; }
}

base_python() {
  local py
  for py in "$SUPPORT"/python/*/bin/python3; do
    if [ -x "$py" ] && "$py" -I -c '' >/dev/null 2>&1; then
      printf '%s' "$py"
      return 0
    fi
  done
  return 1
}

# put_right <log>. 0: nothing is in the way. 1: still unfinished after the repair (an update is running,
# or a file is in use). 2: the repair cannot be run.
put_right() {
  local updater="$SUPPORT/update/run/updater.py" py
  if [ -L "$SUPPORT/tools" ] || [ -L "$SUPPORT/update" ]; then return 0; fi  # the updater never works through a link
  unfinished || return 0
  [ -f "$updater" ] || return 2
  py="$(base_python)" || return 2
  "$py" -I "$updater" repair "$SUPPORT" >> "$1" 2>&1
  if unfinished; then return 1; fi
  return 0
}
