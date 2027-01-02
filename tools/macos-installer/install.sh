#!/bin/bash
# Installs Python 3.12 and the two bundled wheels, brkraw and brkraw-viewer (with the 3D engine), for the current user.
# Over an installation that was updated from inside the viewer, the new environment replaces the updated one.
set -euo pipefail
RES="${BRKRAW_RES:?}"
SUPPORT="${BRKRAW_SUPPORT:?}"
LOGS="${BRKRAW_LOGS:?}"
UV="${BRKRAW_UV:?}"
VERSION="${BRKRAW_VERSION:?}"
LOG="$LOGS/install.log"
mkdir -p "$SUPPORT" "$LOGS"
echo "=== install $(date) version $VERSION ===" >> "$LOG"

. "$RES/repair.sh"
ASIDE="$PREFIX.before-install"
rc=0
put_right "$LOG" || rc=$?
if [ "$rc" = 1 ]; then
  echo "an update of BrkRaw is running or could not be put right yet; nothing was installed" >> "$LOG"
  exit 1
fi
if [ "$rc" = 2 ]; then
  echo "the repair of an unfinished update cannot be run; installing over it" >> "$LOG"
fi

"$UV" python install 3.12 >> "$LOG" 2>&1

BRKRAW_WHL="$(ls "$RES"/wheels/brkraw-*.whl | head -n 1)"
VIEWER_WHL="$(ls "$RES"/wheels/brkraw_viewer-"$(cat "$RES/VIEWER_VERSION")"-*.whl | head -n 1)"

# A tools folder that is a link was put elsewhere by someone: nothing is moved or removed below it.
LINKED=""
if [ -L "$SUPPORT/tools" ]; then
  LINKED=1
  echo "the tools folder is a link; the older environment was not set aside" >> "$LOG"
fi

# An environment that "uv tool" did not make (an update made it) is set aside, and comes back when this fails.
# The mark says that $ASIDE is that environment. Without the mark, $ASIDE is rubbish and is never put back.
MARK="$PREFIX.installing"
stop() {
  echo "$1; nothing was installed" >> "$LOG"
  exit 1
}
to_set_aside() {
  [ -L "$PREFIX" ] || { [ -e "$PREFIX" ] && [ ! -f "$PREFIX/uv-receipt.toml" ]; }
}
restore() {
  if [ -z "$LINKED" ] && exists "$MARK" && exists "$ASIDE"; then
    if rm -rf "$PREFIX" >> "$LOG" 2>&1 && mv "$ASIDE" "$PREFIX" >> "$LOG" 2>&1; then
      rm -f "$MARK" >> "$LOG" 2>&1 || echo "could not remove the mark $MARK" >> "$LOG"
    else
      echo "could not put the earlier environment back" >> "$LOG"
    fi
  fi
}
trap 'restore; exit 1' INT TERM
if [ -z "$LINKED" ]; then
  if exists "$MARK" && exists "$ASIDE"; then
    # an installation was stopped: its half made environment goes, the one set aside is kept
    rm -rf "$PREFIX" >> "$LOG" 2>&1 || stop "could not remove the half made environment"
  else
    if exists "$MARK"; then
      rm -f "$MARK" >> "$LOG" 2>&1 || stop "could not remove the mark $MARK"
    fi
    if exists "$ASIDE" && ! rm -rf "$ASIDE" >> "$LOG" 2>&1; then
      if to_set_aside; then stop "could not remove $ASIDE"; fi
      echo "could not remove $ASIDE" >> "$LOG"
    fi
    if to_set_aside; then
      echo "set aside" 2>> "$LOG" > "$MARK" || stop "could not write the mark $MARK"
      mv "$PREFIX" "$ASIDE" >> "$LOG" 2>&1 || stop "could not set the environment aside"
    fi
  fi
fi
# Not left to "set -e": the bash of macOS can lose the exit code of a failure on the way through a trap.
if ! "$UV" tool install "$BRKRAW_WHL" --with "$VIEWER_WHL" --python 3.12 --force >> "$LOG" 2>&1; then
  restore
  exit 1
fi
# First of all the mark goes: from here on the environment that was set aside is not put back.
if [ -z "$LINKED" ] && ! rm -f "$MARK" >> "$LOG" 2>&1; then
  echo "could not remove the mark $MARK" >> "$LOG"
  restore
  exit 1
fi
trap - INT TERM

# Installed: nothing of an earlier update may bring an earlier version back. The note goes first.
# Links are removed as links; nothing is removed through a folder that is a link.
if [ ! -L "$SUPPORT/update" ]; then rm -f "$NOTE"; fi
if [ -z "$LINKED" ]; then
  rm -rf "$PREFIX.old" "$PREFIX.next" "$ASIDE" >> "$LOG" 2>&1 || echo "could not remove all of an earlier version" >> "$LOG"
fi
rm -rf "$SUPPORT/uv.old" "$SUPPORT/uv.old.part" "$SUPPORT/uv.exe.old" >> "$LOG" 2>&1 || echo "could not remove the earlier uv" >> "$LOG"

rm -f "$SUPPORT/install.failed"
touch "$SUPPORT/installed-$VERSION"
echo "=== install ok ===" >> "$LOG"
