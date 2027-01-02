#!/bin/bash
# Removes the BrkRaw support directory (with everything updates left in it) and logs. Delete BrkRaw.app yourself.
# A link is removed as a link; what it points to stays.
set -eu
for d in "$HOME/Library/Application Support/BrkRaw" "$HOME/Library/Logs/BrkRaw"; do
  if [ -e "$d" ] || [ -L "$d" ]; then
    rm -rf "$d"
    echo "removed $d"
  fi
done
echo "Now delete BrkRaw.app from Applications."
