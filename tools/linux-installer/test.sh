#!/usr/bin/env bash
# Uses BrkRaw-<version>-linux-x86_64.run as a user does, in home folders of its own. Usage: test.sh FILE
#
# It installs, starts the viewer, fails on purpose at every step, is killed, installs again and removes everything.
# Needs Xvfb (xvfb-run). The network is cut off where the system allows it (unshare); it says so where it does not.
# The home folder of the caller is not touched.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -eq 1 ] && [ -f "$1" ] || { echo "usage: test.sh FILE" >&2; exit 2; }
FILE="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"

if [ -z "${BRKRAW_TEST_INSIDE:-}" ]; then
  export BRKRAW_TEST_INSIDE=1
  # Use the process ID because two concurrent automatic searches can pick the same display.
  start=(xvfb-run -n "$((100 + $$))" -s "-screen 0 1500x1000x24 -nolisten tcp" bash "${BASH_SOURCE[0]}" "$FILE")
  if ! grep -qv '^ *lo:' <(tail -n +3 /proc/net/dev); then
    echo "test: there is no network here already"
  elif unshare --net --map-current-user true 2>/dev/null; then
    echo "test: the network is cut off"
    start=(unshare --net --map-current-user "${start[@]}")
  else
    echo "test: NOTE: this system does not let the test cut off the network"
  fi
  exec "${start[@]}"
fi

W="$(mktemp -d "${TMPDIR:-/tmp}/brkraw-test.XXXXXX")"
viewer=
finish() {
  code=$?
  [ -z "$viewer" ] || kill "$viewer" 2>/dev/null || true
  if [ $code -ne 0 ]; then
    echo "test: FAILED (details below, the reason last)"
    [ ! -f "$APP/install.log" ] || { echo "--- install.log"; tail -n 15 "$APP/install.log"; }
    if [ -f "$W/out" ]; then
      echo "--- command output"
      cat "$W/out"
    fi
    printf '\ntest: FAILED: %s\n' "$reason"
  fi
  chmod -R u+w "$W"
  rm -rf "$W"
}
trap finish EXIT
reason="stopped without a reason"
fail() { reason="$*"; exit 1; }
part() { echo "== $* (${SECONDS} s)"; }

# Characters that break careless scripts: a space, an accented e, quotes and signs with a meaning in shells and in XML.
HOME="$W/home of Andr$(printf '\303\251') & 'co' \$x %d"
export HOME
unset XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME BRKRAW_CONFIG_HOME BRKRAW_UV PYTHONPATH PYTHONHOME LD_LIBRARY_PATH
export UV_CACHE_DIR="$W/uv-cache-that-must-stay-unused"
DATA="$HOME/.local/share"
APP="$DATA/BrkRaw"
ENTRY="$DATA/applications/org.brkraw.viewer.desktop"
LINK="$HOME/.local/bin/brkraw"
mkdir -p "$HOME"

run() { "$@" > "$W/out" 2>&1; }
works() { run "$@" || fail "failed: $* (exit $?)"; }
refused() {  # refused TEXT COMMAND...: the command must fail and say TEXT
  local text="$1"; shift
  ! run "$@" || fail "should have failed: $*"
  grep -qF -- "$text" "$W/out" || fail "did not say '$text': $*"
}
# Every file with its rights and content, every link and folder; without the log and what Python writes by itself.
listing() {
  (cd "$1" && find . -name __pycache__ -prune -o ! -name install.log -printf '%y %m %p %l\n' | LC_ALL=C sort &&
    find . -name __pycache__ -prune -o -type f ! -name install.log -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum)
}
unchanged() {  # the installation is what it was in $W/before, and it runs
  listing "$HOME/.local" > "$W/after"
  diff "$W/before" "$W/after" > "$W/difference" || { head -20 "$W/difference"; fail "$1 changed the installation"; }
  works "$APP/bin/brkraw" --version
}

part "help, version"
works sh "$FILE" --help
grep -q -- --uninstall "$W/out" || fail "--help is incomplete"
version="$(sh "$FILE" --version)"
[ "$(basename "$FILE")" = "BrkRaw-$version-linux-x86_64.run" ] || fail "the name and the version $version differ"
glibc="$(sed -n 's/.*"glibc": "\(.*\)".*/\1/p' "$HERE/lock.json")"

part "computers that are not supported, and a damaged file: refused before anything is written"
fake() {  # fake NAME SCRIPT: a stand-in for a program of the system
  mkdir -p "$W/fake"; printf '#!/bin/sh\n%s\n' "$2" > "$W/fake/$1"; chmod +x "$W/fake/$1"
}
fake uname 'case "$1" in -m) echo aarch64;; *) echo Linux;; esac'
refused "This computer is aarch64" env PATH="$W/fake:$PATH" sh "$FILE"
rm "$W/fake/uname"
fake getconf 'echo "glibc 2.12"'
refused "it has glibc 2.12, and BrkRaw needs glibc $glibc" env PATH="$W/fake:$PATH" sh "$FILE"
fake getconf 'exit 1'
fake ldd 'echo "musl libc (x86_64)" >&2; exit 1'
refused "uses musl" env PATH="$W/fake:$PATH" sh "$FILE"
refused "without sudo" env SUDO_USER=someone PATH="$W/fake:$PATH" sh -c \
  'printf "#!/bin/sh\necho 0\n" > "$1/id"; chmod +x "$1/id"; rm "$1/getconf"; exec sh "$2"' sh "$W/fake" "$FILE"
head -c 30000000 "$FILE" > "$W/short.run"
refused "damaged or was not downloaded completely" sh "$W/short.run"
refused "not installed" sh "$FILE" --check
refused "not installed" sh "$FILE" --uninstall
[ -z "$(ls -A "$HOME")" ] || fail "something was written: $(find "$HOME")"

part "a first installation that fails leaves nothing but its log"
refused "Nothing was installed." env BRKRAW_SETUP_TEST="fail last" sh "$FILE"
grep -qF "Log: $APP/install.log" "$W/out" || fail "it did not say where the log is"
[ "$(cd "$HOME" && find . -type f -o -type l | grep -v '^./.brkraw/\|^./.cache/')" = ./.local/share/BrkRaw/install.log ] ||
  fail "files are left: $(find "$HOME" -type f | head)"

part "installation; another brkraw in ~/.local/bin stays"
mkdir -p "$(dirname "$LINK")"
echo "another brkraw" > "$LINK"
works sh "$FILE"
[ "$(cat "$LINK")" = "another brkraw" ] || fail "the other brkraw was replaced"
grep -q "Another brkraw is in" "$W/out" || fail "it did not mention the other brkraw"
rm "$LINK"

part "installation over it"
echo "a note of the user" > "$APP/note.txt"
works sh "$FILE"
[ "$(readlink "$LINK")" = "$APP/bin/brkraw" ] || fail "no link in ~/.local/bin"
[ -f "$APP/note.txt" ] || fail "a file of the user is gone"
tools() { ls "$APP/tools" | tr '\n' ' '; }
[ "$(tools)" = "brkraw lib " ] || fail "left in tools: $(tools)"
[ "$(ls "$APP/python" | wc -l)" = 1 ] || fail "left in python: $(ls "$APP/python")"
[ -z "$(find "$DATA" -maxdepth 1 -name '.BrkRaw-setup*')" ] || fail "the unpacked content is left"
[ ! -e "$UV_CACHE_DIR" ] || fail "the uv cache of the user was used"

part "the parts of the installation"
for name in tools/brkraw/bin/python bin/brkraw bin/brkraw-viewer uv launch-viewer.py install.log uninstall.sh; do
  [ -f "$APP/$name" ] || fail "$name is missing"
done
grep -q '^relocatable = true' "$APP/tools/brkraw/pyvenv.cfg" || fail "the environment is not relocatable"
PY="$APP/tools/brkraw/bin/python"
base="$("$PY" -c 'import sys; print(sys.base_prefix)')"
[ "$(dirname "$base")" = "$APP/python" ] || fail "the base Python is $base"
works "$LINK" --version
works "$APP/bin/brkraw" viewer --help
works "$APP/uv" --version
works "$PY" -I "$HERE/../check_accel_engine.py"
for size in 16 24 32 48 64 128 256; do
  [ -f "$DATA/icons/hicolor/${size}x$size/apps/org.brkraw.viewer.png" ] || fail "no icon of $size"
done
if command -v desktop-file-validate >/dev/null; then
  works desktop-file-validate "$ENTRY"
  [ ! -s "$W/out" ] || fail "$(cat "$W/out")"
fi

part "--check: window and smooth fonts"
works sh "$FILE" --check
grep -q "window ok, font system xft" "$W/out" || fail "no word about the window and xft"
refused "no window could be tested" env -u DISPLAY sh "$FILE" --check
works env PYTHONHOME=/nonexistent TCL_LIBRARY=/nonexistent PYTHONPATH=/nonexistent sh "$FILE" --check

part "nothing is needed from the system but glibc"
libc='(linux-vdso|ld-linux-x86-64|libc|libm|libdl|libpthread|librt|libutil|libresolv|libcrypt|libnss_[a-z0-9]+)'
: > "$W/foreign"
# The search path stands for the rpath of python3.12, which also counts for the libraries it loads.
# The folders *.libs of numpy and Pillow are looked at through the modules that load them.
while IFS= read -r -d '' file; do
  [ "$(head -c 4 "$file" | tail -c 3)" = ELF ] || continue
  # A program that needs no library at all makes ldd fail.
  LD_LIBRARY_PATH="$base/lib" ldd "$file" 2>/dev/null | grep -vF "$APP/" | grep -vE "^\s*(/lib64/)?${libc}[-0-9.]*\.so" |
    grep -v 'statically linked' | sed "s|^|$(basename "$file"): |" >> "$W/foreign" || true
done < <(find "$APP" -name "*.libs" -prune -o -type f \( -name "*.so*" -o -perm -100 \) -print0)
[ ! -s "$W/foreign" ] || { sort -u "$W/foreign" | head -20; fail "libraries of the system are needed"; }
cat > "$W/loaded.py" <<'END'
# Load what the viewer uses and list the libraries that then come from outside the installation.
import ctypes, curses, lzma, readline, re, sqlite3, ssl, sys, tkinter, zlib
import numpy.linalg, rpds, yaml
from PIL import Image, ImageFont, ImageTk
from brkraw_viewer import _accel
root = tkinter.Tk()
root.withdraw()
picture = ImageTk.PhotoImage(Image.new("RGB", (8, 8)))
tkinter.Label(root, text="text", image=picture, compound="left", font=("Helvetica", 12)).pack()
root.update()
paths = {line.split(None, 5)[5].strip() for line in open("/proc/self/maps") if len(line.split(None, 5)) == 6}
outside = [p for p in sorted(paths) if ".so" in p and not p.startswith(sys.argv[1])]
print("\n".join(p for p in outside if not re.match(sys.argv[2] + r"[-0-9.]*\.so", p.rsplit("/", 1)[-1])))
END
# Used when the system has them, not needed: mouse pointers of the desktop (libX11), right-to-left text (Pillow).
works "$PY" "$W/loaded.py" "$APP/" "($libc|libXcursor|libXfixes|libfribidi)"
[ -z "$(tr -d '\n' < "$W/out")" ] || fail "loaded from the system: $(cat "$W/out")"

part "an environment made as an update from inside makes it, renamed into place"
next="$APP/tools/brkraw.next"
works "$APP/uv" venv --offline --relocatable --python "$base/bin/python3.12" "$next"
[ "$("$next/bin/python" -c 'import tkinter as t; r = t.Tk(); r.withdraw(); print(r.tk.call("tk::pkgconfig", "get", "fontsystem"))')" = xft ] ||
  fail "an environment beside the present one has no window"
rm -rf "$next"

part "the entry in the menu starts the viewer; while it runs nothing is replaced or removed"
cat > "$W/entry.py" <<'END'
# Start the Exec line of a menu entry by the rules of the Desktop Entry Specification.
import os, re, sys
line, = [l[5:] for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l.startswith("Exec=")]
line = line.replace("\\\\", "\\")
words = [re.sub(r"\\(.)", r"\1", quoted) if quoted else word for quoted, word in re.findall(r'"((?:\\.|[^"\\])*)"|(\S+)', line)]
words = [w.replace("%%", "%") for w in words if w != "%f"]  # no file was given
os.execv(words[0], words)
END
"$PY" "$W/entry.py" "$ENTRY" &
viewer=$!
cat > "$W/answers.py" <<'END'
# Ask the other Tk program of this display whether its window is shown; it answers only when it is ready for the user.
import sys, tkinter
root = tkinter.Tk()
root.withdraw()
me = root.tk.call("tk", "appname")
others = [name for name in root.tk.splitlist(root.tk.call("winfo", "interps")) if name != me]
sys.exit(0 if others and root.tk.getboolean(root.tk.call("send", others[0], "winfo ismapped .")) else 1)
END
shown=
for _ in $(seq 300); do
  sleep 1
  kill -0 $viewer 2>/dev/null || { cat "$APP/viewer.log"; fail "the viewer ended by itself"; }
  ! run "$PY" "$W/answers.py" || { shown=1; break; }
done
[ -n "$shown" ] || { cat "$APP/viewer.log"; fail "the viewer showed no window"; }
kill -0 $viewer 2>/dev/null || { cat "$APP/viewer.log"; fail "the viewer ended by itself"; }
! grep -q Traceback "$APP/viewer.log" || { cat "$APP/viewer.log"; fail "the viewer had an error"; }
refused "BrkRaw is running" sh "$FILE"
refused "BrkRaw is running" sh "$FILE" --uninstall
refused "BrkRaw is running" sh "$APP/uninstall.sh"
pkill -P $viewer || true
wait $viewer 2>/dev/null || true
viewer=
rm -f "$APP/viewer.log"

part "a failure at each step leaves the installation as it was"
listing "$HOME/.local" > "$W/before"
for step in python packages trial switch between commands menu last; do
  refused "The earlier BrkRaw is as it was." env BRKRAW_SETUP_TEST="fail $step" sh "$FILE"
  unchanged "a failure at '$step'"
  echo "   $step (${SECONDS} s)"
done
refused "The earlier BrkRaw is as it was." env BRKRAW_SETUP_TEST="full between" sh "$FILE"
unchanged "a full disk after 'between'"
! env BRKRAW_SETUP_TEST="full between" sh "$FILE" > /dev/full 2>&1 || fail "a full disk did not stop the installation"
unchanged "a full disk after 'between', with no output"
interrupt() {  # interrupt SIGNAL STEP: the signal goes to all processes of the installation, as Ctrl-C in a terminal
  local pid
  : > "$W/out"
  set -m  # a process group of its own, in which INT is not ignored
  BRKRAW_SETUP_TEST="wait $2" sh "$FILE" > "$W/out" 2>&1 &
  pid=$!
  set +m
  until grep -q "^Waiting at $2 " "$W/out"; do
    kill -0 $pid 2>/dev/null || fail "the installation ended before it waited at '$2'"
    sleep 0.2
  done
  kill -s "$1" -- -$pid
  ! wait $pid || fail "$1 at '$2' did not stop the installation"
  grep -qF "It was interrupted." "$W/out" || fail "it did not say that it was interrupted ($1 at '$2')"
  grep -qF "The earlier BrkRaw is as it was." "$W/out" || fail "it did not say what is left ($1 at '$2')"
  unchanged "$1 at '$2'"
  [ -z "$(find "$DATA" -maxdepth 1 -name '.BrkRaw-setup*')" ] || fail "$1 at '$2' left the unpacked content"
  echo "   $1 at $2 (${SECONDS} s)"
}
interrupt TERM between
interrupt INT last
mv "$ENTRY" "$W/entry"; mkdir "$ENTRY"
refused "is in the way" sh "$FILE"
rmdir "$ENTRY"; mv "$W/entry" "$ENTRY"
unchanged "a folder in the way"

part "killed between the two renames: the next run repairs it"
! run env BRKRAW_SETUP_TEST="kill between" sh "$FILE" || fail "it was not killed"
[ ! -e "$APP/tools/brkraw" ] || fail "it was killed at another moment"
refused "The earlier BrkRaw is as it was." env BRKRAW_SETUP_TEST="fail python" sh "$FILE"
unchanged "a kill"
! run env BRKRAW_SETUP_TEST="kill between" sh "$FILE" || fail "it was not killed"
works sh "$FILE"
works sh "$FILE" --check
[ "$(tools)" = "brkraw lib " ] && [ "$(ls "$APP/python" | wc -l)" = 1 ] || fail "the killed installation left files"

part "removal: settings and files of the user stay"
mkdir -p "$HOME/.brkraw"
echo "a setting" > "$HOME/.brkraw/of-the-test"
rm -f "$APP/viewer.log"
mkdir "$APP/viewer.log"
echo "of the user" > "$APP/viewer.log/of-the-user"
works sh "$FILE" --uninstall
grep -qF "made no file there: $APP/viewer.log" "$W/out" || fail "it did not name the folder that stays"
grep -qF "stay in $HOME/.brkraw" "$W/out" || fail "it did not say what stays"
[ -f "$HOME/.brkraw/of-the-test" ] || fail "a setting is gone"
[ "$(cd "$HOME" && find .local -type f -o -type l | LC_ALL=C sort | tr '\n' ' ')" = \
  ".local/share/BrkRaw/note.txt .local/share/BrkRaw/viewer.log/of-the-user " ] ||
  fail "after the removal: $(find "$HOME/.local")"
rm "$APP/note.txt" "$APP/viewer.log/of-the-user"; rmdir "$APP/viewer.log" "$APP"

part "a read-only content shared by several users, another data folder, no menu"
works sh "$FILE" --unpack "$W/shared content"
chmod -R a-w "$W/shared content"
(cd "$W/shared content" && find . -printf '%p %s %T@\n' | LC_ALL=C sort) > "$W/before"
for user in one two; do
  export XDG_DATA_HOME="$W/data of $user"
  works sh "$W/shared content/install.sh" --no-menu
  APP="$XDG_DATA_HOME/BrkRaw"
  works "$APP/bin/brkraw-viewer" --check
  [ "$(ls "$XDG_DATA_HOME")" = BrkRaw ] && [ ! -e "$LINK" ] || fail "--no-menu made an entry or a link"
done
(cd "$W/shared content" && find . -printf '%p %s %T@\n' | LC_ALL=C sort) > "$W/after"
cmp "$W/before" "$W/after" || fail "something was written into the shared content"
works sh "$APP/uninstall.sh"
[ ! -e "$APP" ] || fail "uninstall.sh left $(find "$APP" | head)"
echo "test: all passed after ${SECONDS} s"
