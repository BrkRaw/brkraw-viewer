#!/bin/sh
# brkraw-viewer of the Linux package. The first start installs BrkRaw for the user from /opt/brkraw, without network;
# then the installed viewer is started. packages/package.py puts machine.sh of the installer in here.
set -u
from_menu=
for word in "$@"; do
  [ "$word" != --from-menu ] || from_menu=1
done
stop() {
  printf '%s\n' "$@" >&2
  # From the menu there is no terminal that shows this.
  if [ -n "$from_menu" ] && command -v notify-send >/dev/null 2>&1; then notify-send "BrkRaw Viewer" "$*"; fi
  exit 1
}
# Never as root, however it became root (find_app below refuses only the sudo of another user).
[ "$(id -u)" != 0 ] ||
  stop "Please start BrkRaw Viewer as an ordinary user, not as root and without sudo. Nothing was installed or changed."
# @MACHINE@
# The variable is for test.sh only, which unpacks the package into a folder of its own.
content=${BRKRAW_PACKAGE_CONTENT:-/opt/brkraw}
check_machine
find_app
[ -f "$content/package-start.py" ] || stop "The package is incomplete: $content/package-start.py is missing."
exec "$content/python/bin/python3.12" -I -B -X utf8 "$content/package-start.py" "$data" "$app" "$content" "$@"
