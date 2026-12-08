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
            PanEngine.shared.detect(text: "https://t.me/telegram/123")
        }.value
        XCTAssertTrue(detectedTg.contains { ($0["provider"] as? String) == "telegram" })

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
}
