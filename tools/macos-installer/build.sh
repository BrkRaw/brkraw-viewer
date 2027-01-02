#!/bin/bash
# Builds BrkRaw.app and the .dmg on macOS. Usage: build.sh <app version> <viewer version> <prerelease> <arch: arm64|x86_64>
# Expects uv-<arch> and wheels/ in this directory (the workflow verifies and places them).
set -euo pipefail
APPVER="${1:?app version}"
VIEWERVER="${2:?viewer version}"
PRE="${3:-false}"
ARCH="${4:?arch (arm64|x86_64)}"
case "$ARCH" in arm64|x86_64) ;; *) echo "unknown arch: $ARCH" >&2; exit 2 ;; esac
cd "$(dirname "$0")"
SRC_ROOT="$(cd ../.. && pwd)"
APP="build/BrkRaw.app"
rm -rf build Output
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/wheels" Output

# Icon set from the viewer icon (16..1024 px).
ICONSET="build/BrkRaw.iconset"
mkdir -p "$ICONSET"
ICON="$SRC_ROOT/src/brkraw_viewer/assets/icon.png"
for s in 16 32 128 256 512; do
  sips -z $s $s "$ICON" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z $d $d "$ICON" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/BrkRaw.icns"

sed "s/@VERSION@/$APPVER/g" Info.plist.in > "$APP/Contents/Info.plist"
cp BrkRaw "$APP/Contents/MacOS/BrkRaw"
cp install.sh uninstall.sh repair.sh launch-viewer.py "$APP/Contents/Resources/"
cp "uv-$ARCH" "$APP/Contents/Resources/uv"
cp wheels/*.whl "$APP/Contents/Resources/wheels/"
printf '%s' "$APPVER" > "$APP/Contents/Resources/VERSION"
printf '%s' "$VIEWERVER" > "$APP/Contents/Resources/VIEWER_VERSION"
chmod +x "$APP/Contents/MacOS/BrkRaw" "$APP/Contents/Resources/install.sh" \
  "$APP/Contents/Resources/uninstall.sh" "$APP/Contents/Resources/uv"

# Ad-hoc signature only (no notarization).
codesign --force --deep -s - "$APP"
codesign --verify --deep --strict "$APP"

STAGE="build/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "BrkRaw" -srcfolder "$STAGE" -ov -format UDZO "Output/BrkRaw-${APPVER}-macos-${ARCH}.dmg"
ls -l Output
