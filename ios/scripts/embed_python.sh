#!/bin/bash
set -euo pipefail

# Embeds the target-specific Python 3.13 standard library into $CODESIGNING_FOLDER_PATH/python/lib/
# and converts every lib-dynload *.so extension module into an iOS framework bundle under Frameworks/
# with .fwork / .origin markers per CPython 3.13 AppleFrameworkLoader (PEP 730).

XCFW="$PROJECT_DIR/Vendor/Python.xcframework"
if [ ! -d "$XCFW" ]; then
  echo "ERROR: Python.xcframework missing at $XCFW. Run ios/scripts/prepare_deps.sh first." >&2
  exit 1
fi

if [ "${EFFECTIVE_PLATFORM_NAME:-}" = "-iphonesimulator" ]; then
  echo "==> Embedding Python 3.13 stdlib for iOS Simulator..."
  if [ -d "$XCFW/ios-arm64_x86_64-simulator" ]; then
    SLICE_FOLDER="ios-arm64_x86_64-simulator"
  else
    SLICE_FOLDER="ios-arm64-simulator"
  fi
  SUPPORTED_PLATFORM="iPhoneSimulator"
else
  echo "==> Embedding Python 3.13 stdlib for iOS Device..."
  SLICE_FOLDER="ios-arm64"
  SUPPORTED_PLATFORM="iPhoneOS"
fi

TARGET_LIB="$CODESIGNING_FOLDER_PATH/python/lib"
mkdir -p "$TARGET_LIB"

if [ "${EFFECTIVE_PLATFORM_NAME:-}" = "-iphonesimulator" ]; then
  BUILD_ARCH="${CURRENT_ARCH:-${ARCHS:-$(uname -m)}}"
  BUILD_ARCH="${BUILD_ARCH%% *}"
  if [ "$BUILD_ARCH" = "undefined_arch" ] || [ -z "$BUILD_ARCH" ]; then
    BUILD_ARCH="$(uname -m)"
  fi
else
  BUILD_ARCH="arm64"
fi

if [ -d "$XCFW/lib" ]; then
  rsync -au --delete "$XCFW/lib/" "$TARGET_LIB/" --exclude 'libpython*.dylib'
  if [ -d "$XCFW/$SLICE_FOLDER/lib-$BUILD_ARCH" ]; then
    rsync -au "$XCFW/$SLICE_FOLDER/lib-$BUILD_ARCH/" "$TARGET_LIB/" --exclude 'libpython*.dylib'
  elif [ -d "$XCFW/$SLICE_FOLDER/lib-arm64" ] && [ "$BUILD_ARCH" = "arm64" ]; then
    rsync -au "$XCFW/$SLICE_FOLDER/lib-arm64/" "$TARGET_LIB/" --exclude 'libpython*.dylib'
  elif [ -d "$XCFW/$SLICE_FOLDER/lib" ]; then
    rsync -au "$XCFW/$SLICE_FOLDER/lib/" "$TARGET_LIB/" --exclude 'libpython*.dylib'
  fi
else
  rsync -au --delete "$XCFW/$SLICE_FOLDER/lib/" "$TARGET_LIB/" --exclude 'libpython*.dylib'
fi

PYTHON_VER=$(ls -1 "$TARGET_LIB" | grep -E "^python3\.[0-9]+$" | head -n 1)
if [ -z "$PYTHON_VER" ]; then
  echo "ERROR: Could not locate python3.x inside $TARGET_LIB" >&2
  ls -la "$TARGET_LIB" >&2
  exit 1
fi

# Prune unneeded desktop/test packages to keep the app bundle small (keep unittest)
for prune_dir in test tkinter idlelib turtledemo ensurepip pydoc_data __pycache__; do
  rm -rf "$TARGET_LIB/$PYTHON_VER/$prune_dir"
done
find "$TARGET_LIB/$PYTHON_VER" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

TEMPLATE_PLIST="$XCFW/build/iOS-dylib-Info-template.plist"
if [ ! -f "$TEMPLATE_PLIST" ]; then
  TEMPLATE_PLIST="$CODESIGNING_FOLDER_PATH/dylib-Info-template.plist"
fi

install_dylib() {
  local INSTALL_BASE="$1"
  local FULL_EXT="$2"
  local RELATIVE_EXT="${FULL_EXT#$CODESIGNING_FOLDER_PATH/}"
  local PYTHON_EXT="${RELATIVE_EXT#$INSTALL_BASE}"
  local FULL_MODULE_NAME
  FULL_MODULE_NAME=$(echo "$PYTHON_EXT" | cut -d "." -f 1 | tr "/" ".")
  local FRAMEWORK_BUNDLE_ID
  FRAMEWORK_BUNDLE_ID=$(echo "${PRODUCT_BUNDLE_IDENTIFIER}.${FULL_MODULE_NAME}" | tr "_" "-")
  local FRAMEWORK_FOLDER="Frameworks/${FULL_MODULE_NAME}.framework"
  local DEST_FW="$CODESIGNING_FOLDER_PATH/$FRAMEWORK_FOLDER"

  if [ ! -d "$DEST_FW" ]; then
    mkdir -p "$DEST_FW"
    cp "$TEMPLATE_PLIST" "$DEST_FW/Info.plist"
    plutil -replace CFBundleExecutable -string "$FULL_MODULE_NAME" "$DEST_FW/Info.plist"
    plutil -replace CFBundleIdentifier -string "$FRAMEWORK_BUNDLE_ID" "$DEST_FW/Info.plist"
    plutil -replace CFBundleSupportedPlatforms -json "[\"$SUPPORTED_PLATFORM\"]" "$DEST_FW/Info.plist"
  fi

  mv "$FULL_EXT" "$DEST_FW/$FULL_MODULE_NAME"
  echo "${FRAMEWORK_FOLDER}/${FULL_MODULE_NAME}" > "${FULL_EXT%.so}.fwork"
  echo "${RELATIVE_EXT%.so}.fwork" > "$DEST_FW/${FULL_MODULE_NAME}.origin"
}

echo "==> Packaging $PYTHON_VER lib-dynload extensions as frameworks..."
while IFS= read -r FULL_EXT; do
  [ -n "$FULL_EXT" ] && install_dylib "python/lib/$PYTHON_VER/lib-dynload/" "$FULL_EXT"
done < <(find "$TARGET_LIB/$PYTHON_VER/lib-dynload" -name "*.so" | sort)

# Remove template plist from app root
rm -f "$CODESIGNING_FOLDER_PATH/dylib-Info-template.plist"

SIGN_ID="${EXPANDED_CODE_SIGN_IDENTITY:-}"
if [ -n "$SIGN_ID" ] && [ "$SIGN_ID" != "-" ]; then
  echo "==> Signing embedded frameworks with $SIGN_ID..."
  find "$CODESIGNING_FOLDER_PATH/Frameworks" -maxdepth 1 -name "*.framework" -exec \
    /usr/bin/codesign --force --sign "$SIGN_ID" ${OTHER_CODE_SIGN_FLAGS:-} --timestamp=none --preserve-metadata=identifier,entitlements,flags --generate-entitlement-der "{}" \;
else
  echo "==> Ad-hoc signing embedded frameworks..."
  find "$CODESIGNING_FOLDER_PATH/Frameworks" -maxdepth 1 -name "*.framework" -exec \
    /usr/bin/codesign --force --sign - --timestamp=none "{}" \;
fi
