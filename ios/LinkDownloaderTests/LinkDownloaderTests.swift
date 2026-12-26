import SwiftUI
import XCTest
@testable import LinkDownloader

@MainActor
final class LinkDownloaderTests: XCTestCase {

    func testPyBridgeHealthCheckAndModules() async throws {
        try await Task.detached(priority: .userInitiated) {
            try PyBridge.shared.ensureInitialized()
        }.value

        XCTAssertTrue(PyBridge.shared.isReady)

        let health = await Task.detached {
            PyBridge.shared.healthCheck()
        }.value

        XCTAssertNil(health["error"], "healthCheck reported error: \(health)")
        if let ok = health["ok"] as? Bool {
            XCTAssertTrue(ok, "healthCheck ok=false: \(health)")
        }

        // Core info check (bundled yt-dlp & yt-dlp-ejs versions)
        let core = await Task.detached {
            PyBridge.shared.coreInfo()
        }.value
        let ytVer = (core["yt_dlp"] as? String) ?? (core["yt_dlp_version"] as? String) ?? (core["version"] as? String) ?? ""
        XCTAssertFalse(ytVer.isEmpty, "Expected bundled yt-dlp version in coreInfo: \(core)")
    }

    func testPyBridgeUrlExtractionAndDatabase() async throws {
        try await Task.detached {
            try PyBridge.shared.ensureInitialized()
        }.value

        let sample = "推荐你看 https://www.bilibili.com/video/BV1xx411c7mD 还有 https://youtu.be/dQw4w9WgXcQ 谢谢"
        let urls = await Task.detached {
            PyBridge.shared.extractUrls(sample)
        }.value
        XCTAssertEqual(urls.count, 2)
        XCTAssertTrue(urls.contains { $0.contains("BV1xx411c7mD") })
        XCTAssertTrue(urls.contains { $0.contains("dQw4w9WgXcQ") })

        // Parse history CRUD
        let pid = await Task.detached {
            PyBridge.shared.parseAdd(
                kind: "video",
                pkey: "test_pkey_ios_1",
                title: "iOS 单元测试视频",
                platform: "B站",
                uploader: "Tester",
                url: "https://www.bilibili.com/video/BV1xx411c7mD",
                info: "1080P",
                count: 1,
                size: 1024
            )
        }.value
        XCTAssertGreaterThan(pid, 0)

        let list = await Task.detached {
            PyBridge.shared.parseList(search: "单元测试", kind: "", section: -1, limit: 20)
        }.value
        XCTAssertTrue(list.contains { ($0["id"] as? NSNumber)?.int64Value == pid })

        await Task.detached {
            PyBridge.shared.parseRename(id: pid, title: "重命名后标题")
        }.value
        let list2 = await Task.detached {
            PyBridge.shared.parseList(search: "重命名后", kind: "", section: -1, limit: 20)
        }.value
        XCTAssertTrue(list2.contains { ($0["id"] as? NSNumber)?.int64Value == pid })

        await Task.detached {
            PyBridge.shared.parseDelete(id: pid)
        }.value

        // Sections built-in check + custom section CRUD
        let secs = await Task.detached {
            PyBridge.shared.historySections()
        }.value
        XCTAssertFalse(secs.isEmpty, "Built-in sections should be populated")

        let sid = await Task.detached {
            PyBridge.shared.sectionCreate(name: "TestSection", icon: "star", kind: "video")
        }.value
        XCTAssertGreaterThan(sid, 0)
        await Task.detached {
            PyBridge.shared.sectionDelete(id: sid)
        }.value
    }

    func testPanEngineInProcessLifecycleAndDetect() async throws {
        let eng = PanEngine.shared
        eng.start()

        let deadline = Date().addingTimeInterval(15)
        while !eng.alive && eng.error.isEmpty && Date() < deadline {
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        XCTAssertTrue(eng.error.isEmpty, "PanEngine failed to start: \(eng.error)")
        XCTAssertTrue(eng.alive, "PanEngine did not become alive within timeout")

        let (pingRes, pingErr) = await eng.callAsync("ping")
        XCTAssertEqual(pingErr, "")
        XCTAssertNotNil(pingRes)

        let detectedPan = await Task.detached {
            PanEngine.shared.detect(text: "链接: https://pan.baidu.com/s/1abcdefghijk 提取码: abcd")
        }.value
        XCTAssertTrue(detectedPan.contains { ($0["provider"] as? String) == "baidu" })

        let detectedTg = await Task.detached {
            PanEngine.shared.tgDetect(text: "https://t.me/telegram/123")
        }.value
        XCTAssertFalse(detectedTg.isEmpty)

        let (accRes, accErr) = await eng.callAsync("accounts")
        XCTAssertEqual(accErr, "")
        XCTAssertTrue(accRes is [[String: Any]])

        let (taskRes, taskErr) = await eng.callAsync("listTasks")
        XCTAssertEqual(taskErr, "")
        XCTAssertNotNil(taskRes)

        eng.stop()
    }

    func testUIUtilitiesPaletteAndMediaHelpers() throws {
        // Greetings
        let slot = Greetings.slot()
        XCTAssertFalse(slot.isEmpty)
        let hello = Greetings.pick(name: "小明")
        XCTAssertFalse(hello.isEmpty)

        // OLED Palette
        let oled = AppPalette.resolve(mode: "dark", systemScheme: .light, oled: true)
        XCTAssertTrue(oled.dark)
        let light = AppPalette.resolve(mode: "light", systemScheme: .dark, oled: true)
        XCTAssertFalse(light.dark)

        // Safe filenames & MIME types
        let clean = StorageManager.safeName("a/b:c*d?e<f>g|h\\i\"j", maxLen: 60)
        XCTAssertFalse(clean.contains("/"))
        XCTAssertFalse(clean.contains(":"))
        XCTAssertEqual(StorageManager.mimeOf("mp4"), "video/mp4")
        XCTAssertTrue(StorageManager.isVideoExtension("mp4"))
        XCTAssertFalse(StorageManager.isVideoExtension("srt"))

        // MPEG-TS detection
        let tmpDir = FileManager.default.temporaryDirectory
        let tsURL = tmpDir.appendingPathComponent("test_sample_\(UUID().uuidString).ts")
        let mp4URL = tmpDir.appendingPathComponent("test_sample_\(UUID().uuidString).mp4")
        defer {
            try? FileManager.default.removeItem(at: tsURL)
            try? FileManager.default.removeItem(at: mp4URL)
        }

        var tsBytes = Data(repeating: 0, count: 188 * 4)
        for i in 0..<4 { tsBytes[i * 188] = 0x47 }
        try tsBytes.write(to: tsURL)
        XCTAssertTrue(MediaMuxer.isMpegTs(tsURL))

        let mp4Bytes = Data([0x00, 0x00, 0x00, 0x18, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6F, 0x6D])
        try mp4Bytes.write(to: mp4URL)
        XCTAssertFalse(MediaMuxer.isMpegTs(mp4URL))

        // Danmaku layout parser
        let layoutJson = """
        {
          "canvas": [1920, 1080],
          "row_h": 42,
          "scroll_seconds": 8.0,
          "fixed_seconds": 4.0,
          "opacity": 0.85,
          "items": []
        }
        """
        let layout = try DanmakuBurner.Layout.parse(data: Data(layoutJson.utf8))
        XCTAssertEqual(layout.items.count, 0)
    }

    func testVersion281Features() async throws {
        try await Task.detached(priority: .userInitiated) {
            try PyBridge.shared.ensureInitialized()
        }.value

        // Bundled coreInfo & healthCheck (yt-dlp + yt-dlp-ejs)
        let info = await Task.detached { PyBridge.shared.coreInfo() }.value
        let ytVer = (info["version"] as? String) ?? ""
        XCTAssertFalse(ytVer.isEmpty, "yt-dlp version missing: \(info)")

        let health = await Task.detached { PyBridge.shared.healthCheck() }.value
        let ejsStatus = (health["yt_dlp_ejs"] as? String) ?? ""
        XCTAssertFalse(ejsStatus.isEmpty, "yt_dlp_ejs missing in healthCheck: \(health)")
        XCTAssertFalse(ejsStatus.hasPrefix("ERR:"), "yt_dlp_ejs import failed: \(ejsStatus)")

        // help_json onboarding + FAQ schema (tour + groups)
        let help = await Task.detached { PyBridge.shared.helpJSON() }.value
        let guide = AppViewModel.parseHelpGuide(help)
        XCTAssertFalse(guide.steps.isEmpty, "help_json tour steps should not be empty: \(help)")
        XCTAssertFalse(guide.faq.isEmpty, "help_json faq groups should not be empty: \(help)")

        // Link unwrapping & descriptive no-link reason
        let unwrapped = await Task.detached {
            PyBridge.shared.unwrapLinks("https://example.com/?url=https%3A%2F%2Fwww.bilibili.com%2Fvideo%2FBV1xx411c7mD")
        }.value
        XCTAssertTrue(unwrapped.contains("bilibili.com"))

        let ftpReason = await Task.detached { PyBridge.shared.noLinkReason("ftp://files.example.com/a.mp4") }.value
        XCTAssertTrue(ftpReason.contains("FTP"))
        let plainReason = await Task.detached { PyBridge.shared.noLinkReason("hello world without link") }.value
        XCTAssertEqual(plainReason, "")

        // structuredClone polyfill for yt-dlp-ejs 0.9.0 in JavaScriptCore
        let jsOut = await Task.detached { () -> String? in
            let code = PyBridge.shared.v8Script("console.log(structuredClone({v: 281}).v);")
            return JsEngine.shared.evaluate(code)
        }.value
        XCTAssertEqual(jsOut?.trimmingCharacters(in: .whitespacesAndNewlines), "281")

        // ClipEngine & Gallery helpers
        XCTAssertEqual(ClipEngine.clock(seconds: 75), "1:15")
        XCTAssertFalse(ClipEngine.label(seconds: 75).isEmpty)

        let dummyImages = (1...5).map {
            GalleryImageItem(id: $0, thumbURL: "", live: $0 == 1, originalURL: "")
        }
        let parsedPick = GalleryPickerView.parsePick("1-3, 5", items: dummyImages)
        XCTAssertEqual(parsedPick, Set([1, 2, 3, 5]))
        XCTAssertEqual(GalleryPickerView.formatPick(parsedPick), "1-3,5")

        // MediaMuxer.inspectMedia resilience on non-media file
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("empty_\(UUID().uuidString).mp4")
        try Data().write(to: tmp)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let inspected = await MediaMuxer.inspectMedia(url: tmp)
        XCTAssertFalse(inspected.isEmpty)

        // NetGuard mode updates on MainActor
        await MainActor.run {
            let ng = NetGuard.shared
            let orig = ng.mode
            ng.changeMode("wifi")
            XCTAssertEqual(ng.mode, "wifi")
            ng.changeMode(orig)
        }
    }

    func testVersion292Features() async throws {
        // MediaMuxer ETA helper
        let eta = MediaMuxer.etaText(progress: 0.5, elapsed: 10.0)
        XCTAssertFalse(eta.isEmpty, "Expected ETA text at 50% / 10s")
        XCTAssertEqual(MediaMuxer.etaText(progress: 0.0, elapsed: 10.0), "")

        // FormatOption default preview flag
        let opt = FormatOption(
            index: 0,
            label: "1080P",
            tag: "1080P",
            res: 1080,
            kind: "video",
            ext: "mp4",
            size: 0,
            sizeText: "",
            locked: false,
            hdr: false,
            vcodec: "avc1",
            fps: 30,
            save: ""
        )
        XCTAssertFalse(opt.preview)

        // PanEngine startupWarning starts empty
        XCTAssertEqual(PanEngine.shared.startupWarning, "")

        // Refactored app/core package still initializes cleanly
        try await Task.detached(priority: .userInitiated) {
            try PyBridge.shared.ensureInitialized()
        }.value
        let info = await Task.detached { PyBridge.shared.coreInfo() }.value
        XCTAssertFalse(((info["version"] as? String) ?? "").isEmpty)
        let help = await Task.detached { PyBridge.shared.helpJSON() }.value
        let guide = AppViewModel.parseHelpGuide(help)
        XCTAssertFalse(guide.steps.isEmpty)
        XCTAssertFalse(guide.faq.isEmpty)
    }

    func testVersion297Features() async throws {
        // UC & Xunlei provider registry metadata
        XCTAssertEqual(PAN_PROVIDERS["uc"], "UC 网盘")
        XCTAssertEqual(PAN_PROVIDERS["xunlei"], "迅雷云盘")
        XCTAssertTrue(PAN_LOGIN_PROVIDERS.contains("uc"))
        XCTAssertEqual(tgKindIcon("animation", "demo.gif"), "image")

        // PanEngine event handling for cleanupWarning & tgAuthLost
        var authLostCalled = false
        let eng = PanEngine.shared
        let prevLost = eng.onTgAuthLost
        let prevWarn = eng.startupWarning
        defer {
            eng.onTgAuthLost = prevLost
            eng.startupWarning = prevWarn
        }
        eng.onTgAuthLost = { authLostCalled = true }
        eng.startupWarning = ""
        eng.handleEventLine(#"{"event":"tgAuthLost"}"#)
        XCTAssertTrue(authLostCalled)
        eng.handleEventLine(#"{"event":"cleanupWarning","data":{"provider":"xunlei","pending":1,"retained":2}}"#)
        XCTAssertTrue(eng.startupWarning.contains("迅雷云盘"))
        XCTAssertTrue(eng.startupWarning.contains("2"))

        // Refactored Python v2.9.7 bridge helpers
        try await Task.detached(priority: .userInitiated) {
            try PyBridge.shared.ensureInitialized()
        }.value

        let renamed = await Task.detached {
            PyBridge.shared.galleryName(key: "nonexistent:1", name: "photo.jpg")
        }.value
        XCTAssertEqual(renamed, "photo.jpg")

        let targets = await Task.detached {
            PyBridge.shared.historyTargets(mode: "parses", kind: "video", section: -1, search: "__no_match_297__")
        }.value
        XCTAssertEqual(targets.count, 0)

        let deleted = await Task.detached {
            PyBridge.shared.historyDeleteSelected(mode: "parses", kind: "video", section: -1, search: "__no_match_297__", ids: [])
        }.value
        XCTAssertEqual(deleted, 0)

        // PanEngine detects UC and Xunlei share links
        eng.start()
        let deadline = Date().addingTimeInterval(15)
        while !eng.alive && eng.error.isEmpty && Date() < deadline {
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        XCTAssertTrue(eng.alive, "PanEngine failed to start: \(eng.error)")

        let ucDetected = await Task.detached {
            PanEngine.shared.detect(text: "https://drive.uc.cn/s/abcdef123456")
        }.value
        XCTAssertTrue(ucDetected.contains { ($0["provider"] as? String) == "uc" }, "UC not detected: \(ucDetected)")

        let xlDetected = await Task.detached {
            PanEngine.shared.detect(text: "https://pan.xunlei.com/s/VNabcdef123456")
        }.value
        XCTAssertTrue(xlDetected.contains { ($0["provider"] as? String) == "xunlei" }, "Xunlei not detected: \(xlDetected)")

        eng.stop()
    }

    func testVersion298Features() async throws {
        // TgItem protected flag (v2.9.8 protocol.json tgScan schema)
        let protItem = TgItem(dict: ["id": "43", "kind": "video", "title": "Protected", "size": 512, "protected": true])
        XCTAssertTrue(protItem.protected)
        let normalItem = TgItem(dict: ["id": "42", "kind": "video", "title": "Sample", "size": 1024])
        XCTAssertFalse(normalItem.protected)

        // PanEngine ready event clears startupWarning when loginWarning is empty
        let eng = PanEngine.shared
        eng.start()
        let deadline = Date().addingTimeInterval(15)
        while !eng.alive && eng.error.isEmpty && Date() < deadline {
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        XCTAssertTrue(eng.alive, "PanEngine failed to start: \(eng.error)")
        let prevWarn = eng.startupWarning
        defer {
            eng.startupWarning = prevWarn
            eng.stop()
        }
        eng.startupWarning = "stale warning"
        eng.handleEventLine(#"{"event":"ready","data":{"version":"1.1.0","settings":{},"loginWarning":""}}"#)
        XCTAssertEqual(eng.startupWarning, "")
        eng.handleEventLine(#"{"event":"cleanupWarning","data":{"provider":"quark","pending":0,"retained":1}}"#)
        XCTAssertTrue(eng.startupWarning.contains("夸克网盘"))

        // Refactored app/core package & new v2.9.8 modules initialize cleanly
        try await Task.detached(priority: .userInitiated) {
            try PyBridge.shared.ensureInitialized()
        }.value
        let info = await Task.detached { PyBridge.shared.coreInfo() }.value
        XCTAssertFalse(((info["version"] as? String) ?? "").isEmpty)
        let help = await Task.detached { PyBridge.shared.helpJSON() }.value
        let guide = AppViewModel.parseHelpGuide(help)
        XCTAssertFalse(guide.steps.isEmpty)
        XCTAssertFalse(guide.faq.isEmpty)
    }
}
