#!/usr/bin/env bash
# brkraw-viewer test suite inside the pinned Apptainer image (viewer-test.def).
# Usage (from a worktree): run_suite.sh SESSION...
#   SESSION: unit-PY-pytest7, unit-PY-pytest8 (PY: 3.9 3.10 3.11 3.12) or gui-3.11 (noxfile.py)
#   GILJOBY_SITE           brkraw is taken from $GILJOBY_SITE/modules/brkraw; unset: from PyPI
#   VIEWER_TEST_SIF        image to use (default: newest $GILJOBY_SITE/cache/test-env/viewer-test-*.sif)
#   VIEWER_TEST_JOBS       gui-3.11 test file groups run at once (default 1)
#   VIEWER_TEST_WHEELS     folder with one wheel that holds the 3D engine; needed for Python 3.10 and newer (README.md)
#   VIEWER_TEST_UV_CACHE   uv cache (default: $GILJOBY_SITE/cache/test-env/uv-cache, else a temp dir)
# Exit 3 with "ENVIRONMENT:" means the suite did not start: not a code result.
# The whole body is one brace block, so bash reads the file to the end before running it.
{
set -euo pipefail

envfail() { echo "ENVIRONMENT: node $(uname -n): $*; not a code result" >&2; exit 3; }
usage() { echo "usage: run_suite.sh unit-3.9|3.10|3.11|3.12-pytest7|8 or gui-3.11 ..." >&2; exit 2; }

[ "$#" -gt 0 ] || usage
for s in "$@"; do
  case "$s" in
    unit-3.9-pytest[78]|unit-3.1[012]-pytest[78]|gui-3.11) ;;
    *) usage ;;
  esac
done
jobs="${VIEWER_TEST_JOBS:-1}"
case "$jobs" in
  *[!0-9]*|0*) echo "run_suite.sh: VIEWER_TEST_JOBS must be a positive integer, not '$jobs'" >&2; exit 2 ;;
esac

site="${GILJOBY_SITE:-}"
if [ -n "$site" ] && [ ! -d "$site/modules/brkraw" ]; then envfail "$site/modules/brkraw is missing"; fi
# the engine: the sessions on Python 3.10 and newer take it from a given wheel, as the image has no Rust
wheels="${VIEWER_TEST_WHEELS:-}"
engine=
for s in "$@"; do
  case "$s" in unit-3.9-*) ;; *) engine=yes ;; esac
done
if [ -n "$engine" ]; then
  version="$(git show HEAD:pyproject.toml | sed -n 's/^version = "\([^"]*\)".*/\1/p')" \
    || envfail "cannot read pyproject.toml of HEAD"
  [ -n "$version" ] || envfail "no version in pyproject.toml of HEAD"
  [ -n "$wheels" ] || envfail "VIEWER_TEST_WHEELS is not set; it names the folder with the engine (README.md)"
  # the same names as in noxfile.py: a wheel made from src/accel, or a platform wheel of brkraw-viewer
  found=0
  for f in "$wheels"/brkraw_viewer{,_accel}-"$version"-cp3*-abi3-*linux*_"$(uname -m)".whl; do
    if [ -f "$f" ]; then found=$((found + 1)); fi
  done
  [ "$found" = 1 ] || envfail "VIEWER_TEST_WHEELS $wheels has $found wheels with the engine of" \
    "brkraw-viewer $version for $(uname -m) Linux, expected one"
fi
# absolute, for the bind and the installation; a missing folder is left out (Python 3.9 only)
if [ -n "$wheels" ]; then
  if [ -d "$wheels" ]; then wheels="$(cd "$wheels" && pwd)"; else wheels=; fi
fi
script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/$(basename "${BASH_SOURCE[0]}")"
here="$(dirname "$script")"

# ---- on the host: enter the image ----
if [ -z "${VIEWER_TEST_IMAGE:-}" ]; then
  command -v apptainer >/dev/null 2>&1 || envfail "apptainer is not on PATH"
  sif="${VIEWER_TEST_SIF:-}"
  if [ -z "$sif" ] && [ -n "$site" ]; then
    for f in "$site"/cache/test-env/viewer-test-*.sif; do
      if [ -f "$f" ]; then sif="$f"; fi  # glob order: the newest date wins
    done
  fi
  [ -n "$sif" ] && [ -f "$sif" ] || envfail "no test image (build it: tools/test-env/README.md)"
  top="$(git rev-parse --show-toplevel)" || envfail "not run from a git worktree"
  # a linked worktree keeps its objects outside itself
  common="$(cd "$top" && cd "$(git rev-parse --git-common-dir)" && pwd -P)"
  cache="${VIEWER_TEST_UV_CACHE:-${site:+$site/cache/test-env/uv-cache}}"
  paths=("$top" "$common" "$here")
  if [ -n "$site" ]; then paths+=("$site"); fi
  if [ -n "$wheels" ]; then paths+=("$wheels"); fi
  if [ -n "$cache" ]; then
    mkdir -p "$cache" || envfail "cannot create $cache"
    paths+=("$cache")
  fi
  binds=()
  for p in "${paths[@]}"; do
    binds+=(--bind "$p")
    real="$(realpath "$p")"
    if [ "$real" != "$p" ]; then binds+=(--bind "$real"); fi
  done
  envs=(--env "VIEWER_TEST_UV_CACHE=$cache" --env "VIEWER_TEST_JOBS=$jobs")
  if [ -n "$site" ]; then envs+=(--env "GILJOBY_SITE=$site"); fi
  if [ -n "$wheels" ]; then envs+=(--env "VIEWER_TEST_WHEELS=$wheels"); fi
  echo "image: $sif"
  exec apptainer exec --cleanenv --no-home "${binds[@]}" --pwd "$top" "${envs[@]}" \
    "$sif" bash "$script" "$@"
fi

# ---- in the image: preflight ----
work="$(mktemp -d)" || envfail "cannot create a temp dir"
trap 'rm -rf "$work"' EXIT
export HOME="$work/home"
export UV_CACHE_DIR="${VIEWER_TEST_UV_CACHE:-$work/uv-cache}"
export UV_LINK_MODE=copy
mkdir -p "$HOME" "$work/src" "$UV_CACHE_DIR" || envfail "cannot create the work or cache dirs"

for tool in uv nox xvfb-run Xvfb xauth git timeout; do
  command -v "$tool" >/dev/null 2>&1 || envfail "$tool is missing from the image"
done
uv --version >/dev/null || envfail "uv does not run"
nox --version >/dev/null 2>&1 || envfail "nox does not run"
for s in "$@"; do
  version="${s#*-}"  # unit-3.9-pytest7 -> 3.9-pytest7
  py="/usr/bin/python${version%-pytest*}"
  [ -x "$py" ] || envfail "$s: $py is missing from the image"
  "$py" -c 'import tkinter' || envfail "$s: $py has no tkinter"
  timeout 120 xvfb-run -a "$py" "$here/tkprobe.py" --require-ci-fonts \
    || envfail "$s: $py cannot open a Tk window with the CI fonts under xvfb"
done
top="$(git rev-parse --show-toplevel)" || envfail "not run from a git worktree"
head="$(git -C "$top" rev-parse --short HEAD)" || envfail "cannot read HEAD"
git -C "$top" archive HEAD | tar -x -C "$work/src" || envfail "cannot copy HEAD"
[ -f "$work/src/tools/test-env/noxfile.py" ] || envfail "HEAD has no tools/test-env/noxfile.py"
echo "preflight ok: sessions $*, $(uv --version), head $head"

# ---- suite ----
status=0
nox -f "$work/src/tools/test-env/noxfile.py" --envdir "$work/nox" -s "$@" || status=$?
exit "$status"
}
