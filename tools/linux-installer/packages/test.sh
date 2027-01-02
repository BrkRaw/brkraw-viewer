#!/usr/bin/env bash
# Looks into the .deb and the .rpm and uses what they hold as a user does. Usage: test.sh [--with-network] DEB RPM
#
# No administrator rights: both are unpacked into a folder, and BRKRAW_PACKAGE_CONTENT names it for the starter in place
# of /opt/brkraw. The installations go into home folders of their own, under Xvfb (xvfb-run), without network: cut off
# here (unshare), or by the caller. Where that is not possible the test ends with an error, unless --with-network allows
# the network; the last line then says so. Needs ar, tar, rpm, rpm2cpio and cpio.
set -euo pipefail
with_network=
[ "${1:-}" != --with-network ] || { with_network=1; shift; }
[ $# -eq 2 ] && [ -f "$1" ] && [ -f "$2" ] || { echo "usage: test.sh [--with-network] DEB RPM" >&2; exit 2; }
DEB="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
RPM="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"

if [ -z "${BRKRAW_TEST_INSIDE:-}" ]; then
  export BRKRAW_TEST_INSIDE=1 BRKRAW_TEST_NETWORK=
  start=(xvfb-run -a -s "-screen 0 1500x1000x24 -nolisten tcp" bash "${BASH_SOURCE[0]}" "$DEB" "$RPM")
  if ! grep -qv '^ *lo:' <(tail -n +3 /proc/net/dev); then
    echo "test: there is no network here already"
  elif unshare --net --map-current-user true 2>/dev/null; then
    echo "test: the network is cut off"
    start=(unshare --net --map-current-user "${start[@]}")
  elif [ -n "$with_network" ]; then
    echo "test: NOTE: this system does not let the test cut off the network; going on with it (--with-network)"
    export BRKRAW_TEST_NETWORK=1
  else
    echo "test: FAILED: this system does not let the test cut off the network (--with-network runs it with the network)" >&2
    exit 1
  fi
  exec "${start[@]}"
fi

W="$(mktemp -d "${TMPDIR:-/tmp}/brkraw-package-test.XXXXXX")"
viewer=
reason="stopped without a reason"
finish() {
  code=$?
  [ -z "$viewer" ] || { pkill -P "$viewer" 2>/dev/null; kill "$viewer" 2>/dev/null; } || true
  if [ $code -ne 0 ]; then
    [ ! -f "$W/out" ] || { echo "--- the last output"; tail -n 30 "$W/out"; }
    echo "test: FAILED: $reason"
  fi
  chmod -R u+w "$W"
  rm -rf "$W"
}
trap finish EXIT
fail() { reason="$*"; exit 1; }
part() { echo "== $* (${SECONDS} s)"; }
run() { "$@" > "$W/out" 2>&1; }
works() { run "$@" || fail "failed: $*"; }
said() { grep -qF -- "$1" "$W/out" || fail "did not say '$1'"; }

part "names and unpacking"
name="$(basename "$DEB")"
[[ "$name" =~ ^brkraw-viewer_([A-Za-z0-9.+~]+)_amd64\.deb$ ]] || fail "the name of the .deb: $name"
version="${BASH_REMATCH[1]}"
[ "$(basename "$RPM")" = "brkraw-viewer-$version-1.x86_64.rpm" ] || fail "the name of the .rpm: $(basename "$RPM")"
mkdir "$W/ar" "$W/control" "$W/deb" "$W/rpm"
(cd "$W/ar" && ar x "$DEB")
[ "$(ar t "$DEB" | tr '\n' ' ')" = "debian-binary control.tar.gz data.tar.gz " ] || fail "the members of the .deb"
[ "$(cat "$W/ar/debian-binary")" = 2.0 ] || fail "debian-binary"
tar -xzf "$W/ar/control.tar.gz" -C "$W/control"
tar -xzpf "$W/ar/data.tar.gz" -C "$W/deb"
(cd "$W/rpm" && rpm2cpio "$RPM" | cpio -idm --quiet)

part "owners, modes, names and dependencies"
[ "$(ls "$W/control" | tr '\n' ' ')" = "control md5sums " ] || fail "the .deb has maintainer scripts: $(ls "$W/control")"
tar -tvzf "$W/ar/data.tar.gz" --numeric-owner > "$W/list"
# A line with another owner, with write rights for others than root, or with a setuid or sticky bit is wrong.
bad='substr($1,1,1) != "l" && (substr($1,6,1) == "w" || substr($1,9,1) == "w")'
awk "\$2 != \"0/0\" || ($bad) || \$1 ~ /[sStT]/" "$W/list" > "$W/out"
[ ! -s "$W/out" ] || fail "owner or modes in the .deb"
allowed='^\./(opt/brkraw/|usr/bin/brkraw-viewer$|usr/share/(applications/org\.brkraw\.viewer\.desktop|icons/hicolor/[0-9x]+/apps/org\.brkraw\.viewer\.png|doc/brkraw-viewer/copyright)$)'
tar -tzf "$W/ar/data.tar.gz" > "$W/list"
grep -v '/$' "$W/list" | grep -vE "$allowed" > "$W/out" || true
[ ! -s "$W/out" ] || fail "files in other places"
(cd "$W/deb" && md5sum -c --quiet "$W/control/md5sums") || fail "md5sums"
cp "$W/control/control" "$W/out"
grep -qx "Package: brkraw-viewer" "$W/out" && grep -qx "Version: $version" "$W/out" &&
  grep -qx "Architecture: amd64" "$W/out" || fail "control"
glibc="$(sed -n 's/.*"glibc": "\([0-9.]*\)".*/\1/p' "$W/deb/opt/brkraw/about.json")"
[ "$(grep -E '^(Depends|Pre-Depends|Recommends|Conflicts|Replaces|Provides):' "$W/out")" = \
  "Depends: libc6 (>= $glibc)" ] || fail "the dependencies of the .deb"
[ "$(rpm -qp --qf '%{NAME} %{VERSION} %{RELEASE} %{ARCH}' "$RPM")" = "brkraw-viewer $version 1 x86_64" ] ||
  fail "the header of the .rpm"
rpm -qp --requires "$RPM" > "$W/out"
[ "$(grep -v '^rpmlib(' "$W/out")" = "glibc >= $glibc" ] || fail "the dependencies of the .rpm"
[ -z "$(rpm -qp --scripts --triggers "$RPM")" ] || fail "the .rpm has scripts"
rpm -qp --qf '[%{FILEMODES:perms} %{FILEUSERNAME} %{FILEGROUPNAME} %{FILENAMES}\n]' "$RPM" > "$W/list"
awk "\$2 != \"root\" || \$3 != \"root\" || ($bad) || \$1 ~ /[sStT]/" "$W/list" > "$W/out"
[ ! -s "$W/out" ] || fail "owner or modes in the .rpm"
listing() {
  (cd "$1" && find opt usr ! -type d -printf '%y %m %p %l\n' | LC_ALL=C sort &&
    find opt usr -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum)
}
listing "$W/deb" > "$W/of-deb"; listing "$W/rpm" > "$W/of-rpm"
diff "$W/of-deb" "$W/of-rpm" > "$W/out" || fail "the two packages do not hold the same"
! command -v desktop-file-validate >/dev/null ||
  works desktop-file-validate "$W/deb/usr/share/applications/org.brkraw.viewer.desktop"

# From here on: the content of the .rpm and the starter of the .deb, which are the same.
CONTENT="$W/rpm/opt/brkraw"
START="$W/deb/usr/bin/brkraw-viewer"
export BRKRAW_PACKAGE_CONTENT="$CONTENT"
chmod -R a-w "$CONTENT"  # as for a user: root owns it
unset XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME BRKRAW_CONFIG_HOME BRKRAW_UV PYTHONPATH PYTHONHOME LD_LIBRARY_PATH
home() {
  export HOME="$W/home $1"
  mkdir -p "$HOME"
  DATA="$HOME/.local/share"
  APP="$DATA/BrkRaw"
}
pythons() { ls "$APP/python" | tr '\n' ' '; }
package() { sed -n 's/.*"package": "\([^"]*\)".*/\1/p' "$APP/installed.json"; }
about="$(sed -n 's/.*"version": "\([^"]*\)".*/\1/p' "$CONTENT/about.json")"

part "root is refused, with sudo or without, and nothing is written"
mkdir "$W/fake"; printf '#!/bin/sh\necho 0\n' > "$W/fake/id"; chmod +x "$W/fake/id"
as_root() {  # SUDO_USER=NAME, or "-u SUDO_USER" for none; then the arguments of the starter
  local sudo="$1"; shift
  # shellcheck disable=SC2086
  ! run env $sudo PATH="$W/fake:$PATH" sh "$START" "$@" || fail "root was not refused: env $sudo brkraw-viewer $*"
  said "as an ordinary user"
  said "Nothing was installed or changed."
}
state() { find "$HOME" -printf '%p %y %m %s %T@\n' | LC_ALL=C sort; }
for of in empty installed; do
  home "root $of"
  # Something that --uninstall would remove.
  [ $of = empty ] || { mkdir -p "$APP/tools/brkraw" "$APP/bin"; echo "{}" > "$APP/installed.json"; }
  state > "$W/before"
  for sudo in "-u SUDO_USER" SUDO_USER=root SUDO_USER=someone; do
    as_root "$sudo"
    as_root "$sudo" --check
    as_root "$sudo" --uninstall
  done
  state > "$W/after"
  diff "$W/before" "$W/after" > "$W/out" || fail "root changed something ($of)"
done

part "the first start shows a window, installs, and tests; no menu entry of its own"
home one
# Asks the display for the window of the first start.
cat > "$W/seen.py" <<'END'
import sys, tkinter
root = tkinter.Tk()
root.withdraw()
names = root.tk.splitlist(root.tk.call("winfo", "interps"))
print("windows of:", names, flush=True)
sys.exit(0 if "brkraw-setup" in names else 1)
END
asked=0
seen() {
  asked=$((asked + 1))
  echo "--- question $asked at ${SECONDS} s" >> "$W/seen.out"
  env TCL_LIBRARY="$CONTENT/python/lib/tcl8.6" TK_LIBRARY="$CONTENT/python/lib/tk8.6" \
    "$CONTENT/python/bin/python3.12" -I -B "$W/seen.py" >> "$W/seen.out" 2>&1
}
began=$SECONDS
sh "$START" --check > "$W/out" 2>&1 &
pid=$!
shown=
while kill -0 $pid 2>/dev/null; do
  ! seen || { shown=1; break; }
  sleep 0.2
done
wait $pid || fail "the first start with --check"
if [ -z "$shown" ]; then
  echo "--- the first lines of the first start"; head -n 8 "$W/out"
  echo "--- the last answers to the question for its window"; tail -n 16 "$W/seen.out" || true
  fail "no window was shown while it installed (asked $asked times; the start took $((SECONDS - began)) s)"
fi
! grep -qF "Fontconfig error" "$W/out" || { head -n 8 "$W/out"; fail "the window of the first start found no fonts"; }
said "window ok, font system xft"
[ "$(package)" = "$about" ] || fail "the installation does not say which package made it: '$(package)'"
[ ! -e "$DATA/applications" ] && [ ! -e "$HOME/.local/bin" ] || fail "a menu entry or a link was made"
first="$(pythons)"
works sh "$START" --check
[ "$(pythons)" = "$first" ] || fail "installed once more"

part "another package version is installed over it; a newer viewer is left alone"
cp -a "$CONTENT" "$W/other"
chmod -R u+w "$W/other"
sed -i 's/"version": "[^"]*"/"version": "99.0-test"/' "$W/other/about.json"
claim() {  # the installed viewer says it has the version $1
  local info
  info="$(echo "$APP"/tools/brkraw/lib/python3.12/site-packages/brkraw_viewer-*.dist-info)"
  mv "$info" "$(dirname "$info")/brkraw_viewer-$1.dist-info"
}
claim 99.0
works env BRKRAW_PACKAGE_CONTENT="$W/other" sh "$START" --check
[ "$(pythons)" = "$first" ] && [ "$(package)" = "$about" ] || fail "a newer viewer was put back"
claim 0.0.1
works env BRKRAW_PACKAGE_CONTENT="$W/other" sh "$START" --check
[ "$(pythons)" != "$first" ] && [ "$(package)" = 99.0-test ] || fail "the new package version was not installed"

part "a package update that fails keeps and starts the installed one; one without a package mark stays"
second="$(pythons)"
works env BRKRAW_SETUP_TEST="fail trial" sh "$START" --check
said "The installed one is started."
[ "$(pythons)" = "$second" ] && [ "$(package)" = 99.0-test ] || fail "the failed update changed the installation"
sed -i 's/"package":/"was":/' "$APP/installed.json"
works sh "$START" --check
[ "$(pythons)" = "$second" ] || fail "an installation not made by a package was replaced"

part "a first start that fails says so; without a display it works in the terminal"
home failed
! run env -u DISPLAY BRKRAW_SETUP_TEST="fail trial" sh "$START" || fail "it did not fail"
said "could not be prepared"
[ ! -e "$APP/tools/brkraw" ] || fail "a failed installation left an environment"
code=0; run env -u DISPLAY sh "$START" --check || code=$?
[ "$code" = 3 ] || fail "without a display --check ended with $code"

part "two first starts at once"
home two
sh "$START" --check > "$W/a" 2>&1 & a=$!
sh "$START" --check > "$W/b" 2>&1 & b=$!
x=0; wait $a || x=$?; y=0; wait $b || y=$?
cat "$W/a" "$W/b" > "$W/out"
[ "$x" = 0 ] && [ "$y" = 0 ] || fail "two starts ended with $x and $y"
said "Waiting until it has ended"
[ "$(grep -c '^Preparing BrkRaw Viewer' "$W/out")" = 1 ] && [ "$(ls "$APP/python" | wc -l)" = 1 ] || fail "installed twice"

part "the entry of the menu starts the viewer"
sh "$START" --from-menu > "$W/out" 2>&1 &
viewer=$!
cat > "$W/answers.py" <<'END'
import sys, tkinter
root = tkinter.Tk()
root.withdraw()
me = root.tk.call("tk", "appname")
others = [n for n in root.tk.splitlist(root.tk.call("winfo", "interps")) if n != me]
sys.exit(0 if others and root.tk.getboolean(root.tk.call("send", others[0], "winfo ismapped .")) else 1)
END
shown=
for _ in $(seq 300); do
  sleep 1
  kill -0 $viewer 2>/dev/null || { cp "$APP/viewer.log" "$W/out"; fail "the viewer ended by itself"; }
  ! "$APP/tools/brkraw/bin/python" "$W/answers.py" >/dev/null 2>&1 || { shown=1; break; }
done
[ -n "$shown" ] || { cp "$APP/viewer.log" "$W/out"; fail "the viewer showed no window"; }
pkill -P $viewer || true
wait $viewer 2>/dev/null || true
viewer=

part "--uninstall removes the installation of the user; settings stay"
mkdir -p "$HOME/.brkraw"; echo "a setting" > "$HOME/.brkraw/of-the-test"
rm -f "$APP/viewer.log"
works sh "$START" --uninstall
[ ! -e "$APP" ] && [ ! -e "$DATA/.BrkRaw-package.lock" ] || fail "left: $(find "$DATA")"
[ -f "$HOME/.brkraw/of-the-test" ] || fail "a setting is gone"

part "after the package was removed the installation still starts and can be removed"
home one
chmod -R u+w "$W/rpm" "$W/other"
rm -rf "$W/rpm" "$W/deb" "$W/other"
works "$APP/bin/brkraw-viewer" --check
works sh "$APP/uninstall.sh"
[ ! -e "$APP" ] || fail "uninstall.sh left $(find "$APP" | head)"
echo "test: all passed after ${SECONDS} s${BRKRAW_TEST_NETWORK:+, WITH the network (--with-network)}"
