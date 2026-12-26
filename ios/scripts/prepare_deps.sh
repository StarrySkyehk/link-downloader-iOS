#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd "$IOS_DIR/.." && pwd)"

YTDLP_VERSION="${YTDLP_VERSION:-2026.12.12}"
YTDLP_EJS_VERSION="${YTDLP_EJS_VERSION:-0.9.0}"
PY_SUPPORT_TAG="${PY_SUPPORT_TAG:-3.13-b18}"
PY_SUPPORT_ARCHIVE="Python-3.13-iOS-support.b18.tar.gz"
PY_SUPPORT_URL="https://github.com/beeware/Python-Apple-support/releases/download/${PY_SUPPORT_TAG}/${PY_SUPPORT_ARCHIVE}"

CACHE_DIR="$IOS_DIR/Generated/cache"
VENDOR_DIR="$IOS_DIR/Vendor"
PYCORE_DIR="$IOS_DIR/Generated/pycore"
APP_PACKAGES_DIR="$IOS_DIR/Generated/app_packages"
IOS_PYTHON_DIR="$IOS_DIR/Generated/ios_python"

mkdir -p "$CACHE_DIR" "$VENDOR_DIR"

echo "==> Step 1: Preparing Python.xcframework (${PY_SUPPORT_TAG})..."
TARBALL="$CACHE_DIR/$PY_SUPPORT_ARCHIVE"
if [ ! -f "$TARBALL" ] || ! gzip -t "$TARBALL" 2>/dev/null; then
  echo "Downloading $PY_SUPPORT_URL ..."
  curl -fL --retry 3 -o "$TARBALL.tmp" "$PY_SUPPORT_URL"
  mv "$TARBALL.tmp" "$TARBALL"
fi

EXTRACT_DIR="$IOS_DIR/Generated/py_extract"
rm -rf "$EXTRACT_DIR" "$VENDOR_DIR/Python.xcframework"
mkdir -p "$EXTRACT_DIR"
tar -xzf "$TARBALL" -C "$EXTRACT_DIR"

echo "Extracted Python-Apple-support contents:"
ls -la "$EXTRACT_DIR"
FOUND_XCFW="$(find "$EXTRACT_DIR" -maxdepth 3 -name "Python.xcframework" -type d | head -n 1)"
if [ -z "$FOUND_XCFW" ]; then
  echo "ERROR: Python.xcframework not found inside $PY_SUPPORT_ARCHIVE" >&2
  exit 1
fi
mv "$FOUND_XCFW" "$VENDOR_DIR/Python.xcframework"
PARENT_DIR="$(dirname "$FOUND_XCFW")"
for extra in lib build python-stdlib; do
  if [ -d "$PARENT_DIR/$extra" ] && [ ! -d "$VENDOR_DIR/Python.xcframework/$extra" ]; then
    mv "$PARENT_DIR/$extra" "$VENDOR_DIR/Python.xcframework/$extra"
  fi
done
rm -rf "$EXTRACT_DIR"

echo "Python.xcframework contents:"
ls -la "$VENDOR_DIR/Python.xcframework"

echo "==> Step 2: Syncing shared Python core (app/ -> Generated/pycore/app)..."
rm -rf "$PYCORE_DIR"
mkdir -p "$PYCORE_DIR/app/core" "$PYCORE_DIR/app/fonts"
CORE_FILES=(
  __init__.py app_update.py bili_lists.py bilibili.py browser.py clip.py
  cloud_guide.py collection.py comment_page.py comments.py config.py
  core_update.py danmaku.py details.py douyin_comments.py douyin_detail.py
  douyin_posts.py explain.py extractors.py fastdl.py fastfd.py ffdl.py
  ffmpeg_runner.py ffprog.py fmt.py fragfix.py fsutil.py gdrive.py gif.py
  help_guide.py history.py login_check.py logsafe.py motion_photo.py
  page_sniff.py pixiv.py pixiv_lists.py pixiv_novel.py proc_job.py
  render_files.py runtime_update.py secure_store.py site_login.py sniffer.py
  song_tags.py stdio.py task_files.py webpage.py
)
for f in "${CORE_FILES[@]}"; do
  cp "$ROOT_DIR/app/$f" "$PYCORE_DIR/app/$f"
done
cp "$ROOT_DIR/app/core/"*.py "$PYCORE_DIR/app/core/"
cp "$ROOT_DIR/app/fonts/VDSans-Regular.ttf" \
   "$ROOT_DIR/app/fonts/VDSans-SemiBold.ttf" \
   "$ROOT_DIR/app/fonts/VDSerif-Regular.ttf" \
   "$ROOT_DIR/app/fonts/VDSerif-SemiBold.ttf" \
   "$ROOT_DIR/app/fonts/OFL.txt" \
   "$PYCORE_DIR/app/fonts/"

cat > "$PYCORE_DIR/app/_bundled.py" <<EOF
# 构建时生成，不要手改
YTDLP = '${YTDLP_VERSION}'
YTDLP_EJS = '${YTDLP_EJS_VERSION}'
EOF

echo "==> Step 3: Syncing ios/python -> Generated/ios_python..."
rm -rf "$IOS_PYTHON_DIR"
mkdir -p "$IOS_PYTHON_DIR"
cp "$IOS_DIR"/python/*.py "$IOS_PYTHON_DIR/"

echo "==> Step 4: Installing pure-Python dependencies into Generated/app_packages..."
rm -rf "$APP_PACKAGES_DIR"
mkdir -p "$APP_PACKAGES_DIR"
python3 -m pip install \
  --no-compile \
  --upgrade \
  --target "$APP_PACKAGES_DIR" \
  --no-binary charset-normalizer \
  "yt-dlp==${YTDLP_VERSION}" \
  "yt-dlp-ejs==${YTDLP_EJS_VERSION}" \
  "requests" \
  "segno"

# Prune unneeded directories and verify zero native compiled modules leak into app_packages
find "$APP_PACKAGES_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
rm -rf "$APP_PACKAGES_DIR/bin"

BAD_BINARIES="$(find "$APP_PACKAGES_DIR" \( -name "*.so" -o -name "*.dylib" -o -name "*.pyd" \) 2>/dev/null || true)"
if [ -n "$BAD_BINARIES" ]; then
  echo "ERROR: Compiled binary extensions found in app_packages (must be pure Python for iOS):" >&2
  echo "$BAD_BINARIES" >&2
  exit 1
fi

test -f "$APP_PACKAGES_DIR/yt_dlp/__init__.py"
test -f "$APP_PACKAGES_DIR/yt_dlp_ejs/__init__.py"
test -f "$APP_PACKAGES_DIR/certifi/cacert.pem"
test -f "$APP_PACKAGES_DIR/requests/__init__.py"
test -f "$APP_PACKAGES_DIR/segno/__init__.py"

echo "==> Step 5: Building PanEngine.xcframework..."
"$SCRIPT_DIR/build_pan_ios.sh"

echo "==> All iOS dependencies prepared successfully!"
