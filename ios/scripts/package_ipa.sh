#!/bin/bash
set -euo pipefail

# Packages a built Release iphoneos .app into an ad-hoc signed, verified .ipa

APP_PATH="${1:?Usage: package_ipa.sh <path/to/LinkDownloader.app> <output.ipa>}"
OUT_IPA="${2:?Usage: package_ipa.sh <path/to/LinkDownloader.app> <output.ipa>}"

if [ ! -d "$APP_PATH" ]; then
  echo "ERROR: App bundle not found at $APP_PATH" >&2
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

PAYLOAD="$WORK/Payload"
mkdir -p "$PAYLOAD"
cp -R "$APP_PATH" "$PAYLOAD/LinkDownloader.app"
BUNDLE="$PAYLOAD/LinkDownloader.app"

echo "==> Verifying bundle contents..."
test -f "$BUNDLE/LinkDownloader"
test -f "$BUNDLE/Info.plist"
test -f "$BUNDLE/Frameworks/Python.framework/Python"
test -d "$BUNDLE/python/lib/python3.13"
test -f "$BUNDLE/pycore/app/core/__init__.py"
test -f "$BUNDLE/ios_python/ios_bridge.py"
test -f "$BUNDLE/app_packages/yt_dlp/__init__.py"
test -f "$BUNDLE/app_packages/certifi/cacert.pem"
test -f "$BUNDLE/VDSans-Regular.ttf"
test -f "$BUNDLE/Assets.car"

echo "==> Verifying all Mach-O binaries are iOS arm64 device binaries..."
verify_device_macho() {
  local bin="$1"
  local ftype
  ftype=$(file -b "$bin")
  if ! echo "$ftype" | grep -q "arm64"; then
    echo "ERROR: $bin is not arm64: $ftype" >&2
    exit 1
  fi
  local vinfo
  vinfo=$(xcrun vtool -show-build "$bin" 2>/dev/null || true)
  if echo "$vinfo" | grep -qiE "IOSSIMULATOR|MACOS"; then
    echo "ERROR: $bin targets simulator/macOS instead of iOS device: $vinfo" >&2
    exit 1
  fi
}

verify_device_macho "$BUNDLE/LinkDownloader"
verify_device_macho "$BUNDLE/Frameworks/Python.framework/Python"
for fw in "$BUNDLE/Frameworks/"*.framework; do
  [ -d "$fw" ] || continue
  name="$(basename "$fw" .framework)"
  if [ -f "$fw/$name" ]; then
    verify_device_macho "$fw/$name"
  fi
done

echo "==> Applying clean ad-hoc signatures (frameworks first, then main bundle)..."
for fw in "$BUNDLE/Frameworks/"*.framework; do
  [ -d "$fw" ] || continue
  /usr/bin/codesign --force --sign - --timestamp=none "$fw"
done
/usr/bin/codesign --force --sign - --timestamp=none "$BUNDLE"

echo "==> Creating IPA archive -> $OUT_IPA"
mkdir -p "$(dirname "$OUT_IPA")"
rm -f "$OUT_IPA"
ABS_OUT="$(cd "$(dirname "$OUT_IPA")" && pwd)/$(basename "$OUT_IPA")"
(
  cd "$WORK"
  zip -qr "$ABS_OUT" Payload
)

ls -lh "$ABS_OUT"
echo "==> IPA verification summary:"
unzip -l "$ABS_OUT" | tail -n 15
