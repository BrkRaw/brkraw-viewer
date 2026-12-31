#!/bin/sh
# Installs BrkRaw for the current user. Usage: sh install.sh [CONTENT] [--no-menu]
#
# CONTENT    the unpacked content (default: the folder of this file). It is only read, so several users can share it.
# --no-menu  no entry in the menu and no link in ~/.local/bin (a package of a distribution brings its own)
# Exit code 0: installed. Anything else: the reason was printed, and an earlier installation is as it was.
set -u
stop() { printf '%s\n' "$@" >&2; exit 1; }
# @MACHINE@
menu=
content=
for word in "$@"; do
  case "$word" in
    --no-menu) menu=--no-menu ;;
    -*) stop "Unknown option: $word" ;;
    *) content=$word ;;
  esac
done
[ -n "$content" ] || content=$(dirname -- "$0")
content=$(cd -- "$content" && pwd) || exit 1
[ -f "$content/about.json" ] || stop "$content is not the content of a BrkRaw installer."
check_machine
find_app
exec "$content/python/bin/python3.12" -I -B -X utf8 "$content/setup.py" install "$app" "$content" $menu
