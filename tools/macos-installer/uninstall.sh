#!/bin/bash
# Removes the BrkRaw support directory and logs. Delete BrkRaw.app yourself.
set -eu
for d in "$HOME/Library/Application Support/BrkRaw" "$HOME/Library/Logs/BrkRaw"; do
  if [ -e "$d" ]; then
    rm -rf "$d"
    echo "removed $d"
  fi
done
echo "Now delete BrkRaw.app from Applications."
