# Developing Link Downloader

[English user guide](English.md) · [中文开发说明](开发说明.md) · [Run on Windows](#run-on-windows) · [Android debug build](#android-debug-build) · [Tests](#tests) · [Contributing](#contributing)

The project maintains Windows and Android. Both use the same Python download core and Go engine. You can run the Windows source and build an Android debug APK without release signing keys or a Telegram account.

For a small first change, try the share parser in [pan/internal/share](../pan/internal/share). With [Go](https://go.dev/dl/) installed, run `go test ./internal/share` from `pan`. The remaining examples use PowerShell on Windows from the repository root.

## Run on Windows

Install Git, 64-bit Python 3.13 and the Go toolchain specified in [pan/go.mod](../pan/go.mod) (currently 1.27.0). The first install and build need an internet connection.

```powershell
git clone https://github.com/MoyerZhang-Claude/link-downloader.git
Set-Location link-downloader
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -X utf8 -m pip install -c constraints.txt -r requirements.txt pyflakes==4.1.0
.\.venv\Scripts\python.exe -X utf8 tools\test_core_offline.py QrImportTest
```

The last command tests QR import offline with a generated image. Look for `OK`. In a fresh checkout with no `ffmpeg` folder, [ci_ffmpeg.py](../tools/ci_ffmpeg.py) downloads and verifies a test build of FFmpeg and FFprobe. If you already have a working `ffmpeg` folder, skip the first line below. The script refuses to overwrite an existing folder.

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\ci_ffmpeg.py
.\编译网盘引擎.bat
.\.venv\Scripts\python.exe -X utf8 main.py
```

The second line builds `pan\bin\pan-engine.exe`. After changing Go code, exit the running source app, rebuild the engine and relaunch. For everyday use, `启动.bat` builds a missing engine and starts the GUI. Running `main.py` from the console is useful when diagnosing startup errors.

**Local data.** The source, installed and portable apps share `%APPDATA%\VideoDownloader` for the current Windows user, including settings, history, tasks and sign-ins. Use a separate test user if you need a clean profile. Keep the data folder out of bug reports.

## Android debug build

Use the Python environment above, Go, a JDK (CI uses 25) and the Android SDK. Install SDK Platform 37 and NDK 28.2.13676358 with Android Studio's SDK Manager. For other revisions check `compileSdk` and `ndkVersion` in [app/build.gradle.kts](../android/app/build.gradle.kts).

Set `ANDROID_HOME` or put `sdk.dir` in `android\local.properties`. The `chaquopy.buildPython` property in that file takes precedence over the environment variable below.

```powershell
$env:CHAQUOPY_BUILD_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
Push-Location android
.\gradlew.bat :app:lintDebug :app:testDebugUnitTest
.\gradlew.bat :app:assembleDebug
Pop-Location
```

Lint and JVM tests run without a phone. The debug APK is at `android\app\build\outputs\apk\debug\app-debug.apk`. Use an ARM64 test device or compatible emulator running Android 10 or newer. The debug and release packages use the same application ID. A different signing key prevents installing one over the other.

Gradle's `syncPythonCore` task copies shared modules to `android/app/build/pycore/`. Edit the originals in `app/`. The `buildPanEngine` task cross-compiles the Go engine with the NDK.

## Code map

| Area | Where to start |
| --- | --- |
| Windows | [main.py](../main.py), [app/gui.py](../app/gui.py) and the `pan_ui.py` and `tg_ui.py` modules in `app/` |
| Video links and downloads | [app/core/](../app/core) for links, parsing, quality, options, task management and errors. [app/extractors.py](../app/extractors.py) for site-specific extractors |
| Android | [android/app/src/main/](../android/app/src/main) for Kotlin, Compose and the Python bridge |
| Cloud shares, torrents and Telegram | [pan/cmd/pan-engine/](../pan/cmd/pan-engine) for the background process, [pan/internal/](../pan/internal) for share recognition, providers and download jobs |
| AI assistant | [agent_main.py](../agent_main.py), [link_agent/](../link_agent) and the Windows integration in `app/ai_assistant.py` |
| Help and packaging | [app/help_guide.py](../app/help_guide.py) generates the beginner guide via `tools/gen_help.py`. [tools/build_release.py](../tools/build_release.py) coordinates distribution builds |

## Tests

Pick checks that exercise your change. The [CI workflow](../.github/workflows/ci.yml) shows the full matrix. These tests use local fixtures and mocks. The first build may still need to fetch dependencies.

| Change | Command from the repository root |
| --- | --- |
| Python core | `.\.venv\Scripts\python.exe -X utf8 tools\test_core_offline.py`. Append a class name to narrow the run. |
| Contracts between platforms | `.\.venv\Scripts\python.exe -X utf8 tools\test_consistency.py` |
| Windows UI | `.\.venv\Scripts\python.exe -X utf8 tools\test_gui_smoke.py` |
| App updates | `.\.venv\Scripts\python.exe -X utf8 tools\test_app_update.py` |
| AI assistant | `.\.venv\Scripts\python.exe -X utf8 tools\test_agent.py` |
| Documentation | `.\.venv\Scripts\python.exe -X utf8 tools\check_readme.py` and `.\.venv\Scripts\python.exe -X utf8 tools\check_labels.py`. Local links must point to Git-tracked files. |
| Android | Run the lint and unit test tasks in [Android debug build](#android-debug-build). |

For the Go engine, use the same build tags as the app.

```powershell
Push-Location pan
go test -count=1 -tags 'nowebtorrent,purego_utp,nosqlite' ./...
go vet -tags 'nowebtorrent,purego_utp,nosqlite' ./...
Pop-Location
```

To see the available check groups, run `.\.venv\Scripts\python.exe -X utf8 tools\release_check.py --list`. Running every group requires the full build toolchain and a maintainer-local privacy check. The separate `tools/check_links.py` script contacts live sites, reads local settings and sign-ins, and requests the start of each video. Use it only with material you have permission to test.

## Contributing

1. Add a regression test with synthetic input or a mocked response. Check both clients when changing a shared interface or an error message.
2. Run the relevant checks, `git diff --check` and `git status --short`. Exclude private URLs, QR images, cookies, account identifiers, signing files and raw logs.
3. In the pull request, describe the problem, the changed behavior and the platforms you tested. Mention anything still unverified. Redact screenshots before attaching them.

Please review the [platform policy](开发说明.md#平台支持说明) before proposing a port. Other platforms are maintained in [community forks](../README.md#社区移植).

## Credentials and distribution

For Telegram testing with a source build, obtain your own application credentials from [Telegram](https://my.telegram.org/apps) and enter them under **API 凭据** in the sign-in window. The [built-in credentials guide](../pan/internal/provider/telegram/builtin/README.md) describes the optional local file used at compile time.

The official packaging script checks for a clean commit, exact Python package versions, the [pinned FFmpeg distribution files](../tools/ffmpeg.json), Inno Setup 6, Go, Android release signing material and the Telegram application credentials. Its output goes to `dist\<commit-prefix>-<random>\installer`. See the [packaging and notice checks](开发说明.md#打包) and [license](../LICENSE) before distributing a build.
