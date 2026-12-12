#!/bin/bash
set -euo pipefail
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
exec xcrun --sdk iphoneos clang -isysroot "$SDK" -arch arm64 -target arm64-apple-ios16.0 -mios-version-min=16.0 "$@"
