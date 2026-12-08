#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd "$IOS_DIR/.." && pwd)"
PAN_DIR="$ROOT_DIR/pan"
WORK_DIR="$IOS_DIR/Generated/pan_build"
OUT_XCFW="$IOS_DIR/Vendor/PanEngine.xcframework"

chmod +x "$SCRIPT_DIR/cc-ios.sh" "$SCRIPT_DIR/cc-iossim.sh"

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

echo "==> Building Go pan-ios c-archive for iphonesimulator (arm64)..."
(
  cd "$PAN_DIR"
  GOOS=ios GOARCH=arm64 CGO_ENABLED=1 \
    CC="$SCRIPT_DIR/cc-iossim.sh" \
    CGO_CFLAGS="-target arm64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    CGO_LDFLAGS="-target arm64-apple-ios16.0-simulator -mios-simulator-version-min=16.0" \
    go build -buildmode=c-archive -tags nowebtorrent,purego_utp -trimpath -ldflags "-s -w" \
      -o "$WORK_DIR/sim/libpanengine.a" ./cmd/pan-ios
)

# Go #57442: GOOS=ios marks go.o with Mach-O platform IOS instead of IOSSIMULATOR.
# Patch any IOS objects in the simulator archive so Xcode linker links cleanly.
echo "==> Verifying/patching simulator object Mach-O platform tags..."
SIM_OBJ_DIR="$WORK_DIR/sim/objs"
mkdir -p "$SIM_OBJ_DIR"
(
  cd "$SIM_OBJ_DIR"
  ar -x "$WORK_DIR/sim/libpanengine.a"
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
  echo "Patched $patched simulator object(s) to IOSSIMULATOR"
  rm -f "$WORK_DIR/sim/libpanengine.a"
  ar -rcs "$WORK_DIR/sim/libpanengine.a" *.o
  ranlib "$WORK_DIR/sim/libpanengine.a"
)

cp "$WORK_DIR/sim/libpanengine.h" "$WORK_DIR/sim/headers/libpanengine.h"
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
