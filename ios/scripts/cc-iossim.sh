#!/bin/bash
set -euo pipefail
SDK=$(xcrun --sdk iphonesimulator --show-sdk-path)
exec xcrun --sdk iphonesimulator clang -isysroot "$SDK" -arch arm64 -target arm64-apple-ios16.0-simulator -mios-simulator-version-min=16.0 "$@"
