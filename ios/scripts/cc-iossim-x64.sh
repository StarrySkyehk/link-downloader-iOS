#!/bin/bash
set -euo pipefail
SDK=$(xcrun --sdk iphonesimulator --show-sdk-path)
exec xcrun --sdk iphonesimulator clang -isysroot "$SDK" -arch x86_64 -target x86_64-apple-ios16.0-simulator -mios-simulator-version-min=16.0 "$@"
