#!/bin/sh
# BrkRaw @VERSION@ for Linux x86_64: one file with everything inside. Run it with sh; --help says more.
# This text only unpacks what follows it and starts install.sh from there.
set -u

say() { printf '%s\n' "$@"; }
stop() { say "$@" >&2; exit 1; }

usage() {
  say "BrkRaw @VERSION@ for Linux (x86_64, glibc @GLIBC@ or newer)" \
    "" \
    "  sh $0              install BrkRaw, or replace an installed one" \
    "  sh $0 --check      test the installed BrkRaw: the viewer's command, a hidden window, smooth fonts" \
    "  sh $0 --uninstall  remove BrkRaw; your settings and kept work stay" \
    "" \
    "  --no-menu      with an installation: no entry in the menu, no link in ~/.local/bin" \
    "  --unpack DIR   only unpack the content into the new folder DIR" \
    "  --version      print the version" \
    "  --help         print this text" \
    "" \
    "BrkRaw is installed for you alone, in \${XDG_DATA_HOME:-~/.local/share}/BrkRaw. It needs no administrator" \
    "rights and no network. A window needs an X11 display (a Wayland desktop has one, XWayland)."
}

# @MACHINE@
action=install
menu=
target=
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --version) say "@VERSION@"; exit 0 ;;
    --check) action=check ;;
    --uninstall) action=uninstall ;;
    --no-menu) menu=--no-menu ;;
    --unpack)
      [ $# -ge 2 ] || stop "--unpack needs the name of a new folder."
      action=unpack; target=$2; shift ;;
    *) say "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

check_machine
find_app

if [ "$action" = check ]; then
  [ -x "$app/bin/brkraw-viewer" ] || stop "BrkRaw is not installed in $app."
  exec "$app/bin/brkraw-viewer" --check
fi
if [ "$action" = uninstall ] && [ ! -e "$app" ]; then
  stop "BrkRaw is not installed in $app."
fi

[ -f "$0" ] || stop "Save this file first, then run it with: sh BrkRaw-@VERSION@-linux-x86_64.run"
payload() { tail -n +@LINE@ -- "$0"; }
say "BrkRaw @VERSION@: checking the file ..."
[ "$(payload | sha256sum | cut -d ' ' -f 1)" = "@SHA256@" ] ||
  stop "This file is damaged or was not downloaded completely. Please download it again. Nothing was changed."

# Beside the installation, because /tmp may be small. Needs room for the content twice: here and installed.
if [ "$action" = unpack ]; then
  [ ! -e "$target" ] || stop "$target exists already. Please name a new folder."
  mkdir -p -- "$target" || stop "The folder $target cannot be made."
  work=$target
  needed=@KILOBYTES@
else
  mkdir -p -- "$data" || stop "The folder $data cannot be made. Nothing was changed."
  work=$(mktemp -d "$data/.BrkRaw-setup.XXXXXX") || stop "Nothing can be written in $data. Nothing was changed."
  needed=$((@KILOBYTES@ * 2))
fi
done=
clean() { [ -n "$done" ] || rm -rf -- "$work"; }
trap clean EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM

free=$(df -Pk -- "$work" 2>/dev/null | tail -n 1 | sed 's/.* \([0-9][0-9]*\)  *[0-9]*%.*/\1/')
case "$free" in
  ''|*[!0-9]*) ;;
  *) [ "$free" -ge "$needed" ] || [ "$action" = uninstall ] ||
    stop "The disk of $work is too full: BrkRaw needs $((needed / 1024)) MB, $((free / 1024)) MB are free. Nothing was changed." ;;
esac

say "Unpacking ..."
if ! reason=$( { payload | gzip -dc | tar -xf - -C "$work"; } 2>&1 ) || [ ! -f "$work/about.json" ]; then
  if [ "$action" = install ] && mkdir -p -- "$app" && say "unpacking failed: $reason" >> "$app/install.log"; then
    reason="$reason
Log: $app/install.log"
  fi
  stop "The content could not be unpacked. Nothing was changed; an earlier BrkRaw is as it was." "$reason"
fi

case "$action" in
  unpack) done=1; say "The content of BrkRaw @VERSION@ is in $target. Install it with: sh $target/install.sh" ;;
  install) sh "$work/install.sh" "$work" $menu ;;
  uninstall) "$work/python/bin/python3.12" -I -B -X utf8 "$work/setup.py" uninstall "$app" ;;
esac
exit $?
