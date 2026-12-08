#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd "$IOS_DIR/.." && pwd)"
PAN_DIR="$ROOT_DIR/pan"
WORK_DIR="$IOS_DIR/Generated/pan_build"
OUT_XCFW="$IOS_DIR/Vendor/PanEngine.xcframework"

chmod +x "$SCRIPT_DIR/cc-ios.sh" "$SCRIPT_DIR/cc-iossim.sh" "$SCRIPT_DIR/cc-iossim-x64.sh"

rm -rf "$WORK_DIR" "$OUT_XCFW"
mkdir -p "$WORK_DIR/device/headers" "$WORK_DIR/sim/headers" "$IOS_DIR/Vendor"

echo "==> Building Go pan-ios c-archive for iphoneos (arm64)..."
(
  cd "$PAN_DIR"
  GOOS=ios GOARCH=arm64 CGO_ENABLED=1 \
    CC="$SCRIPT_DIR/cc-ios.sh" \
    CGO_CFLAGS="-target arm64-apple-ios16.0 -mios-version-min=16.0" \
    CGO_LDFLAGS="-target arm64-apple-ios16.0 -mios-version-min=16.0" \
    go build -buildmode=c-archive -tags nowebtorrent,purego_utp -trimpath -ldflags "-s -w" \
      -o "$WORK_DIR/device/libpanengine.a" ./cmd/pan-ios
)
cp "$WORK_DIR/device/libpanengine.h" "$WORK_DIR/device/headers/libpanengine.h"
cat > "$WORK_DIR/device/headers/module.modulemap" <<'EOF'
module PanEngine {
    header "libpanengine.h"
    export *
}
EOF

patch_sim_archive() {
  local archive="$1"
  local obj_dir="$2"
  rm -rf "$obj_dir"
  mkdir -p "$obj_dir"
  (
    cd "$obj_dir"
    ar -x "$archive"
    rm -f __.SYMDEF*
    patched=0
    for obj in *.o; do
      [ -f "$obj" ] || continue
      info=$(xcrun vtool -show-build "$obj" 2>/dev/null || true)
      if echo "$info" | grep -q "platform IOS$" || echo "$info" | grep -q "platform 2$"; then
        xcrun vtool -set-build-version iossim 16.0 16.0 -replace -output "$obj.patched" "$obj"
        mv "$obj.patched" "$obj"
        patched=$((patched + 1))
      fi
    done
    echo "Patched $patched object(s) in $(basename "$archive") to IOSSIMULATOR"
    rm -f "$archive"
    ar -rcs "$archive" *.o
    ranlib "$archive"
  )
}

echo "==> Building Go pan-ios c-archive for iphonesimulator (arm64)..."
(
  cd "$PAN_DIR"
  GOOS=ios GOARCH=arm64 CGO_ENABLED=1 \
    CC="$SCRIPT_DIR/cc-iossim.sh" \
    CGO_CFLAGS="-target arm64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    CGO_LDFLAGS="-target arm64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    go build -buildmode=c-archive -tags nowebtorrent,purego_utp -trimpath -ldflags "-s -w" \
      -o "$WORK_DIR/sim/libpanengine-arm64.a" ./cmd/pan-ios
)
patch_sim_archive "$WORK_DIR/sim/libpanengine-arm64.a" "$WORK_DIR/sim/objs-arm64"

echo "==> Building Go pan-ios c-archive for iphonesimulator (x86_64)..."
(
  cd "$PAN_DIR"
  GOOS=ios GOARCH=amd64 CGO_ENABLED=1 \
    CC="$SCRIPT_DIR/cc-iossim-x64.sh" \
    CGO_CFLAGS="-target x86_64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    CGO_LDFLAGS="-target x86_64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    go build -buildmode=c-archive -tags nowebtorrent,purego_utp -trimpath -ldflags "-s -w" \
      -o "$WORK_DIR/sim/libpanengine-x86_64.a" ./cmd/pan-ios
)
patch_sim_archive "$WORK_DIR/sim/libpanengine-x86_64.a" "$WORK_DIR/sim/objs-x86_64"

echo "==> Creating universal iphonesimulator (arm64 + x86_64) static archive..."
lipo -create \
  "$WORK_DIR/sim/libpanengine-arm64.a" \
  "$WORK_DIR/sim/libpanengine-x86_64.a" \
  -output "$WORK_DIR/sim/libpanengine.a"
cp "$WORK_DIR/sim/libpanengine-arm64.h" "$WORK_DIR/sim/headers/libpanengine.h"
cat > "$WORK_DIR/sim/headers/module.modulemap" <<'EOF'
module PanEngine {
    header "libpanengine.h"
    export *
}
EOF

echo "==> Creating PanEngine.xcframework..."
xcodebuild -create-xcframework \
  -library "$WORK_DIR/device/libpanengine.a" -headers "$WORK_DIR/device/headers" \
  -library "$WORK_DIR/sim/libpanengine.a" -headers "$WORK_DIR/sim/headers" \
  -output "$OUT_XCFW"

echo "==> Done: $OUT_XCFW"
ls -la "$OUT_XCFW"
