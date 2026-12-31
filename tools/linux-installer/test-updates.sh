#!/usr/bin/env bash
# The installed BrkRaw and the updates from inside the viewer, in home folders of its own. Usage: test-updates.sh FILE
#
# Installs, updates from inside to a higher version, runs the installer again, breaks the installation as a stopped
# update does, opens a study and removes everything. Needs Xvfb (xvfb-run), setsid and flock.
# The test pins the two local wheels it passes to the viewer (brkraw and brkraw-viewer) with SHA-256.
# Only the update needs the network: as on Windows and macOS, the viewer fetches dependencies and any
# requested uv update from PyPI without SHA-256 pins from the test.
# The home folder of the caller is not touched.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -eq 1 ] && [ -f "$1" ] || { echo "usage: test-updates.sh FILE" >&2; exit 2; }
FILE="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"

if [ -z "${BRKRAW_TEST_INSIDE:-}" ]; then
  export BRKRAW_TEST_INSIDE=1
  echo "test: this needs the network (PyPI) for the update from inside the viewer"
  # Use the process ID because two concurrent automatic searches can pick the same display.
  exec xvfb-run -n "$((100 + $$))" -s "-screen 0 1500x1000x24 -nolisten tcp" bash "${BASH_SOURCE[0]}" "$FILE"
fi

W="$(mktemp -d "${TMPDIR:-/tmp}/brkraw-updates.XXXXXX")"
viewer=
stop_viewer() {
  [ -n "$viewer" ] || return 0
  # The menu starter has a child (the viewer) and a grandchild (its worker).
  # Signal only the session we started, including the worker if it was reparented.
  kill -TERM -- "-$viewer" 2>/dev/null || true
  wait "$viewer" 2>/dev/null || true
  viewer=
}
finish() {
  code=$?
  stop_viewer
  if [ $code -ne 0 ]; then
    echo "test: FAILED (details below, the reason last)"
    for f in "$APP/install.log" "$APP/viewer.log" "$APP/update/update.log" "$W/viewer-out"; do
      [ ! -f "$f" ] || { echo "--- ${f##*/}"; tail -n 20 "$f"; }
    done
    if [ -f "$W/out" ]; then
      echo "--- command output"
      cat "$W/out"
    fi
    echo "test: FAILED: $reason"
  fi
  chmod -R u+w "$W"
  rm -rf "$W"
}
trap finish EXIT
reason="stopped without a reason"
fail() { reason="$*"; exit 1; }
part() { echo "== $* (${SECONDS} s)"; }

# The same difficult home folder as in test.sh.
HOME="$W/home of Andr$(printf '\303\251') & 'co' \$x %d"
export HOME
unset XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME BRKRAW_CONFIG_HOME BRKRAW_UV BRKRAW_PATH PYTHONPATH PYTHONHOME LD_LIBRARY_PATH
DATA="$HOME/.local/share"
APP="$DATA/BrkRaw"
ENTRY="$DATA/applications/org.brkraw.viewer.desktop"
NOTE="$APP/update/switch.json"
TOOLS="$APP/tools"
CONTENT="$W/content"
CPY="$CONTENT/python/bin/python3.12"
INSIDE="$HERE/../installer-tests/update_from_inside.py"
mkdir -p "$HOME"

run() { "$@" > "$W/out" 2>&1; }
works() { run "$@" || fail "failed: $* (exit $?)"; }
refused() {  # refused TEXT COMMAND...: the command must fail and say TEXT
  local text="$1"; shift
  ! run "$@" || fail "should have failed: $*"
  grep -qF -- "$text" "$W/out" || fail "did not say '$text': $*"
}
checks() {
  works sh "$FILE" --check
  grep -q "window ok, font system xft" "$W/out" || fail "--check did not look at a window"
}
uv_of() { "$1" --version | cut -d ' ' -f 2; }
left() {  # nothing of an update or an installation is left beside the environment
  local name
  for name in update/switch.json update/switch.json.part tools/brkraw.old tools/brkraw.old2 tools/brkraw.next \
              tools/brkraw.new uv.old uv.old.part; do
    [ ! -e "$APP/$name" ] && [ ! -L "$APP/$name" ] || fail "$1: $name is left"
  done
}

part "install"
works sh "$FILE"
works sh "$FILE" --unpack "$CONTENT"
bundled="$(uv_of "$CONTENT/uv")"
checks

part "update from inside to a higher version, with a newer uv (network)"
"$CPY" -B "$INSIDE" update --app "$APP" --resources "$CONTENT" --newer-uv || fail "the update from inside failed"
updated="$(uv_of "$APP/uv")"
[ "$updated" != "$bundled" ] || fail "the uv was not updated"
echo "   uv $bundled -> $updated"
left "after the update"
checks

part "the same installer again"
works sh "$FILE"
[ "$(uv_of "$APP/uv")" = "$bundled" ] || fail "the installer did not put its own uv in place"
left "after the installer"
checks
"$CPY" -B "$INSIDE" again --app "$APP" --resources "$CONTENT" || fail "the installation over the update is not right"
[ -f "$APP/update/run/updater.py" ] || fail "the updater of the update is gone"

# An environment kept by an update that was stopped: a copy with a mark, so that it can be told apart.
keep_earlier() {
  cp -a "$TOOLS/brkraw" "$TOOLS/brkraw.old"
  : > "$TOOLS/brkraw.old/earlier"
}
write_note() { echo '{"schema": 1, "uv_added": false}' > "$NOTE"; }
repaired() {  # the environment with the mark is back and nothing of the update is left
  [ -f "$TOOLS/brkraw/earlier" ] || fail "$1: the version before is not back"
  left "$1"
  rm "$TOOLS/brkraw/earlier"
}

part "the environment is missing, the one before is kept: the starter repairs it"
keep_earlier
rm -rf "$TOOLS/brkraw"
works "$APP/bin/brkraw-viewer" --check
repaired "a missing environment"

part "a note of a switch is left: the starter puts the version before back"
keep_earlier
write_note
works "$APP/bin/brkraw-viewer" --check
repaired "a note"

part "stopped in the middle of a switch, from the menu"
mv "$TOOLS/brkraw" "$TOOLS/brkraw.old"
: > "$TOOLS/brkraw.old/earlier"
cp "$APP/uv" "$APP/uv.old"
write_note
works "$APP/bin/brkraw-viewer" --from-menu --check
repaired "a stopped switch"

part "while an update runs nothing is started, moved or installed"
keep_earlier
write_note
refused "BrkRaw is being updated" flock "$APP/update/lock" "$APP/bin/brkraw-viewer" --check
refused "BrkRaw is being updated" flock "$APP/update/lock" sh "$FILE"
refused "BrkRaw is being updated" flock "$APP/update/lock" sh "$APP/uninstall.sh"
[ -f "$NOTE" ] && [ -f "$TOOLS/brkraw.old/earlier" ] && [ ! -e "$TOOLS/brkraw/earlier" ] || fail "something was moved"

part "the installer puts an unfinished update right first"
refused "The earlier BrkRaw is as it was." env BRKRAW_SETUP_TEST="fail python" sh "$FILE"
repaired "a failed installation after the repair"
keep_earlier
write_note
works sh "$FILE"
grep -q "'repair'" "$APP/install.log" || fail "the installer did not run the repair"
left "the installer over a note"
checks

part "a failed installation removes nothing of an update; where no repair can be run, the installer goes on"
keep_earlier
cp -a "$TOOLS/brkraw" "$TOOLS/brkraw.next"
cp "$APP/uv" "$APP/uv.old"
write_note
rm "$APP/update/run/updater.py"
cp "$NOTE" "$NOTE.part"
refused "The earlier BrkRaw is as it was." env BRKRAW_SETUP_TEST="fail switch" sh "$FILE"
[ -f "$NOTE" ] && [ -f "$TOOLS/brkraw.old/earlier" ] && [ -d "$TOOLS/brkraw.next" ] && [ -f "$APP/uv.old" ] ||
  fail "a failed installation removed something of the update"
[ -f "$NOTE.part" ] || fail "a failed installation removed the partial switch note"
works sh "$FILE"
left "the installer without a repair"
checks

part "a dataset given to the command and to the menu entry is opened"
STUDY="$W/study to open $(printf '\303\251')"
"$CPY" -B -c 'import pathlib, sys; sys.path.insert(0, sys.argv[1]); import synth_study
synth_study.make_study(pathlib.Path(sys.argv[2]), {1: ("FLASH", 1)})' "$HERE/../../tests" "$STUDY"
cat > "$W/shows.py" <<'END'
# Ask the other Tk programs of this display whether one of their entries holds the given text.
import os, sys, tkinter
root = tkinter.Tk()
root.withdraw()
me = root.tk.call("tk", "appname")

def shows(name, widget):
    try:
        text = str(root.tk.call("send", name, widget + " get"))
        if text and os.path.normpath(text) == os.path.normpath(sys.argv[1]):
            return True
    except tkinter.TclError:
        pass
    return any(shows(name, c) for c in root.tk.splitlist(root.tk.call("send", name, "winfo children " + widget)))

sys.exit(0 if any(shows(n, ".") for n in root.tk.splitlist(root.tk.call("winfo", "interps")) if n != me) else 1)
END
cat > "$W/entry.py" <<'END'
# Start the Exec line of a menu entry by the rules of the Desktop Entry Specification, %f being the given file.
import os, re, sys
line, = [l[5:] for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l.startswith("Exec=")]
line = line.replace("\\\\", "\\")
words = [re.sub(r"\\(.)", r"\1", quoted) if quoted else word for quoted, word in re.findall(r'"((?:\\.|[^"\\])*)"|(\S+)', line)]
assert words[-1] == "%f", words
words = [w.replace("%%", "%") for w in words[:-1]] + [sys.argv[2]]
os.execv(words[0], words)
END
opens() {  # opens NAME COMMAND...: start the viewer and wait until it shows the path of the study
  local name="$1" shown=
  shift
  setsid "$@" > "$W/viewer-out" 2>&1 &
  viewer=$!
  for _ in $(seq 120); do
    sleep 1
    kill -0 $viewer 2>/dev/null || fail "$name: the viewer ended by itself"
    ! "$TOOLS/brkraw/bin/python" "$W/shows.py" "$STUDY" >/dev/null 2>&1 || { shown=1; break; }
  done
  [ -n "$shown" ] || fail "$name: the study was not opened"
  refused "BrkRaw is running" sh "$APP/uninstall.sh"
  stop_viewer
  echo "   $name (${SECONDS} s)"
}
opens "bin/brkraw-viewer" "$APP/bin/brkraw-viewer" "$STUDY"
opens "the menu entry" "$TOOLS/brkraw/bin/python" "$W/entry.py" "$ENTRY" "$STUDY"

part "removal leaves nothing of the updates"
keep_earlier
cp -a "$TOOLS/brkraw" "$TOOLS/brkraw.next"
cp "$APP/uv" "$APP/uv.old"
write_note
[ -d "$APP/cache" ] && [ -d "$APP/update" ] || fail "the update made no cache or update folder"
works sh "$APP/uninstall.sh"
[ ! -e "$APP" ] || fail "left after the removal: $(find "$APP" | head)"
[ ! -e "$ENTRY" ] && [ ! -L "$HOME/.local/bin/brkraw" ] || fail "the menu entry or the link is left"
echo "test: all passed after ${SECONDS} s"
