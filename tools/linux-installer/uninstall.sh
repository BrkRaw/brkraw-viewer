#!/bin/sh
# Removes the BrkRaw this file is in. Settings, caches and kept work of the user stay.
app=$(dirname -- "$(readlink -f -- "$0")")
for python in "$app"/python/*/bin/python3.12; do
  # The Python that removes everything else goes last, when nothing runs from it any more.
  if [ -x "$python" ]; then
    "$python" -I -B -X utf8 "$app/setup.py" uninstall "$app" --keep-python || exit 1
    break
  fi
done
# A new shell, because this file is removed too.
exec /bin/sh -c '
  for folder in "$1"/python/*/; do
    [ ! -f "$folder.brkraw-installer" ] || rm -rf -- "$folder"
  done
  rm -f -- "$1/setup.py" "$1/uninstall.sh"
  rmdir -- "$1/python" "$1" 2>/dev/null
  [ ! -e "$1" ] || echo "Files that the installer did not make stay in $1."
' sh "$app"
