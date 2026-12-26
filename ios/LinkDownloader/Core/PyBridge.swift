import Foundation
import UIKit

/// 线程安全的下载进度 / 取消令牌（供 Python 回调）
final class DownloadCallback {
    private let lock = NSLock()
    private var _cancelled = false
    var prefix: String = ""
    let onProgress: (Int64, Int64, Int64, String) -> Void
    var onRetry: ((String) -> Void)?

    init(
        prefix: String = "",
        onProgress: @escaping (Int64, Int64, Int64, String) -> Void,
        onRetry: ((String) -> Void)? = nil
    ) {
        self.prefix = prefix
        self.onProgress = onProgress
        self.onRetry = onRetry
    }

    var cancelled: Bool {
        get { lock.lock(); defer { lock.unlock() }; return _cancelled }
        set { lock.lock(); defer { lock.unlock() }; _cancelled = newValue }
    }
}

/// 评论抓取进度 / 取消令牌
final class CommentCallback {
    private let lock = NSLock()
    private var _cancelled = false
    let onProgress: ([String: Any]) -> Void

    init(onProgress: @escaping ([String: Any]) -> Void) {
        self.onProgress = onProgress
    }

    var cancelled: Bool {
        get { lock.lock(); defer { lock.unlock() }; return _cancelled }
        set { lock.lock(); defer { lock.unlock() }; _cancelled = newValue }
    }
}

/// 封装与嵌入式 CPython 3.13（ios_bridge / ios_cloud_bridge）的通信。
final class PyBridge {
    static let shared = PyBridge()

    private let initLock = NSLock()
    private var initialized = false

    private let tokenLock = NSLock()
    private var nextToken: Int64 = 1
    private var dlCallbacks: [Int64: DownloadCallback] = [:]
    private var parseNoteCallbacks: [Int64: (String) -> Bool] = [:]
    private var commentCallbacks: [Int64: CommentCallback] = [:]
    private var coreCallbacks: [Int64: (Float) -> Void] = [:]

    private init() {
        registerNativeHandlers()
    }

    private func registerNativeHandlers() {
        PyBridgeRuntime.setEncryptHandler({ plain in
            SecureStore.encrypt(plainB64: plain)
        }, decryptHandler: { blob in
            SecureStore.decrypt(blobB64: blob)
        })

        PyBridgeRuntime.setJsAvailableHandler({
            JsEngine.shared.available()
        }, evaluateHandler: { code in
            JsEngine.shared.evaluate(code)
        })

        PyBridgeRuntime.setMediaContainerHandler { codec, width, height, fps, hdr in
            MediaCaps.containerFor(codec: codec, width: width, height: height, fps: fps, hdr: hdr)
        }

        PyBridgeRuntime.setDownloadProgressHandler({ [weak self] token, done, total, speed, stage in
            guard let cb = self?.dlCallback(for: token) else { return }
            let msg = cb.prefix.isEmpty ? stage : (stage.isEmpty ? cb.prefix : "\(cb.prefix) · \(stage)")
            cb.onProgress(done, total, speed, msg)
        }, isCancelledHandler: { [weak self] token in
            self?.dlCallback(for: token)?.cancelled ?? false
        }, retryHandler: { [weak self] token, text in
            self?.dlCallback(for: token)?.onRetry?(text)
        })

        PyBridgeRuntime.setParseNoteHandler { [weak self] token, text in
            guard let cb = self?.parseNoteCallback(for: token) else { return true }
            return cb(text)
        }

        PyBridgeRuntime.setPageFetchHandler({ url, marks in
            PageFetcher.shared.fetch(url: url, marks: marks)
        }, watchHandler: { url, playJs in
            PageFetcher.shared.watch(url: url, playJs: playJs)
        })

        PyBridgeRuntime.setCommentProgressHandler({ [weak self] token, jsonStr in
            guard let cb = self?.commentCallback(for: token),
                  let data = jsonStr.data(using: .utf8),
                  let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return }
            cb.onProgress(obj)
        }, isCancelledHandler: { [weak self] token in
            self?.commentCallback(for: token)?.cancelled ?? false
        })

        PyBridgeRuntime.setCoreProgressHandler { [weak self] token, progress in
            guard let cb = self?.coreCallback(for: token) else { return }
            cb(Float(progress))
        }

        PyBridgeRuntime.setBrowserOpenerHandler({ urlStr in
            guard let url = URL(string: urlStr) else { return }
            DispatchQueue.main.async {
                UIApplication.shared.open(url, options: [:], completionHandler: nil)
            }
        }, trashFileHandler: { path in
            StorageManager.trashFile(atPath: path)
        })
    }

    private func allocToken() -> Int64 {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        let t = nextToken
        nextToken += 1
        return t
    }

    private func dlCallback(for token: Int64) -> DownloadCallback? {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        return dlCallbacks[token]
    }

    private func parseNoteCallback(for token: Int64) -> ((String) -> Bool)? {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        return parseNoteCallbacks[token]
    }

    private func commentCallback(for token: Int64) -> CommentCallback? {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        return commentCallbacks[token]
    }

    private func coreCallback(for token: Int64) -> ((Float) -> Void)? {
        tokenLock.lock()
        defer { tokenLock.unlock() }
        return coreCallbacks[token]
    }

    func ensureInitialized() throws {
        initLock.lock()
        defer { initLock.unlock() }
        if initialized { return }

        try PyBridgeRuntime.start()
        let res = callDict("init", args: [
            "files_dir": StorageManager.pythonFilesDir.path,
            "cache_dir": StorageManager.pythonCacheDir.path,
        ])
        if let e = res["error"] as? String, !e.isEmpty {
            throw NSError(domain: "PyBridge", code: 2, userInfo: [NSLocalizedDescriptionKey: e])
        }
        initialized = true
    }

    var isReady: Bool {
        initLock.lock()
        defer { initLock.unlock() }
        return initialized
    }

    private func encodeArgs(_ args: [String: Any]) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: args),
              let s = String(data: data, encoding: .utf8) else { return "{}" }
        return s
    }

    func callRaw(module: String = "ios_bridge", _ fn: String, args: [String: Any] = [:]) -> String {
        PyBridgeRuntime.dispatchModule(module, function: fn, argsJSON: encodeArgs(args))
    }

    func callDict(module: String = "ios_bridge", _ fn: String, args: [String: Any] = [:]) -> [String: Any] {
        let raw = callRaw(module: module, fn, args: args)
        guard let data = raw.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return ["error": "无效返回：\(raw.prefix(120))"]
        }
        return obj
    }

    func callArray(module: String = "ios_bridge", _ fn: String, args: [String: Any] = [:]) -> [[String: Any]] {
        let raw = callRaw(module: module, fn, args: args)
        guard let data = raw.data(using: .utf8),
              let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            return []
        }
        return arr
    }

    // MARK: - 业务方法

    func healthCheck() -> [String: Any] { callDict("health_check") }

    func preload() -> [String: Any] { callDict("preload") }

    func helpJSON() -> [String: Any] { callDict("help_json") }

    func needsQueue(_ url: String) -> Bool {
        (callDict("needs_queue", args: ["url": url])["queued"] as? Bool) ?? false
    }

    func parse(url: String, probe: Bool = true, onNote: ((String) -> Bool)? = nil) -> [String: Any] {
        var token: Int64 = 0
        if let onNote {
            token = allocToken()
            tokenLock.lock(); parseNoteCallbacks[token] = onNote; tokenLock.unlock()
        }
        defer {
            if token != 0 {
                tokenLock.lock(); parseNoteCallbacks.removeValue(forKey: token); tokenLock.unlock()
            }
        }
        return callDict("parse", args: ["url": url, "probe": probe, "token": token])
    }

    func collectionEntries(key: String) -> [String: Any] {
        callDict("collection_entries", args: ["key": key])
    }

    func collectionSwitch(key: String, source: String) -> [String: Any] {
        callDict("collection_switch", args: ["key": key, "source": source])
    }

    func biliFavorites() -> [String: Any] {
        callDict("bili_favorites")
    }

    func download(key: String, index: Int, outDir: String, callback: DownloadCallback, wantSubs: Bool, pick: String = "") -> [String: Any] {
        let token = allocToken()
        tokenLock.lock(); dlCallbacks[token] = callback; tokenLock.unlock()
        defer { tokenLock.lock(); dlCallbacks.removeValue(forKey: token); tokenLock.unlock() }
        return callDict("download", args: ["key": key, "index": index, "out_dir": outDir, "token": token, "want_subs": wantSubs, "pick": pick])
    }

    func clipPrepare(key: String, index: Int, start: Double, end: Double, outDir: String, callback: DownloadCallback) -> [String: Any] {
        let token = allocToken()
        tokenLock.lock(); dlCallbacks[token] = callback; tokenLock.unlock()
        defer { tokenLock.lock(); dlCallbacks.removeValue(forKey: token); tokenLock.unlock() }
        return callDict("clip_prepare", args: [
            "key": key, "index": index, "start": start, "end": end, "out_dir": outDir, "token": token,
        ])
    }

    func clipRead(id: Int, start: Int64, end: Int64) throws -> Data {
        let res = callDict("clip_read", args: ["n": id, "start": start, "end": end])
        if let err = res["error"] as? String, !err.isEmpty {
            throw NSError(domain: "PyBridge.Clip", code: 1, userInfo: [NSLocalizedDescriptionKey: err])
        }
        guard let b64 = res["b64"] as? String, let data = Data(base64Encoded: b64) else {
            throw NSError(domain: "PyBridge.Clip", code: 2, userInfo: [NSLocalizedDescriptionKey: "片段数据解码失败"])
        }
        return data
    }

    func clipError(id: Int) -> [String: Any] {
        callDict("clip_error", args: ["n": id])
    }

    func clipClose(id: Int) {
        _ = callDict("clip_close", args: ["n": id])
    }

    func commentsFetch(url: String, opts: String, outRoot: String, callback: CommentCallback, ytKey: String = "") -> [String: Any] {
        let token = allocToken()
        tokenLock.lock(); commentCallbacks[token] = callback; tokenLock.unlock()
        defer { tokenLock.lock(); commentCallbacks.removeValue(forKey: token); tokenLock.unlock() }
        return callDict("comments_fetch", args: ["url": url, "opts": opts, "out_root": outRoot, "token": token, "yt_key": ytKey])
    }

    func cover(key: String, outDir: String) -> [String: Any] {
        callDict("cover", args: ["key": key, "out_dir": outDir])
    }

    func danmakuPrepare(key: String, index: Int, outDir: String, start: Double = 0, end: Double = 0, area: Int = 75) -> [String: Any] {
        callDict("danmaku_prepare", args: [
            "key": key, "index": index, "out_dir": outDir, "start": start, "end": end, "area": area,
        ])
    }

    // MARK: - 历史记录与分区

    func historyAdd(key: String, index: Int, uri: String, size: Int64, suffix: String = "") {
        _ = callDict("history_add", args: ["key": key, "index": index, "uri": uri, "size": size, "suffix": suffix])
    }

    func galleryName(key: String, name: String) -> String {
        let res = callDict("gallery_name", args: ["key": key, "name": name])
        let out = (res["name"] as? String) ?? ""
        return out.isEmpty ? name : out
    }

    func historyDetails(rowId: Int64, mediaJSON: String, whereText: String) -> [[String]] {
        let raw = callRaw("history_details", args: ["row_id": rowId, "media_json": mediaJSON, "where": whereText])
        guard let data = raw.data(using: .utf8),
              let arr = try? JSONSerialization.jsonObject(with: data) as? [[String]] else { return [] }
        return arr
    }

    func historyList(search: String = "", section: Int64 = -1) -> [[String: Any]] {
        callArray("history_list", args: ["search": search, "section": section])
    }

    func historyTargets(mode: String, kind: String = "", section: Int64 = -1, search: String = "") -> [[String: Any]] {
        callArray("history_targets", args: ["mode": mode, "kind": kind, "section": section, "search": search])
    }

    func historyDeleteSelected(mode: String, kind: String = "", section: Int64 = -1, search: String = "", ids: [Int64]) -> Int {
        guard let data = try? JSONSerialization.data(withJSONObject: ids),
              let jsonStr = String(data: data, encoding: .utf8) else { return 0 }
        let res = callDict("history_delete_selected", args: [
            "mode": mode, "kind": kind, "section": section, "search": search, "ids_json": jsonStr,
        ])
        return (res["deleted"] as? NSNumber)?.intValue ?? 0
    }

    func historySections() -> [[String: Any]] {
        callArray("history_sections")
    }

    func sectionCreate(name: String, icon: String, kind: String = "video") -> Int64 {
        (callDict("section_create", args: ["name": name, "icon": icon, "kind": kind])["id"] as? NSNumber)?.int64Value ?? -1
    }

    func sectionUpdate(id: Int64, name: String, icon: String) {
        _ = callDict("section_update", args: ["section_id": id, "name": name, "icon": icon])
    }

    func sectionDelete(id: Int64) {
        _ = callDict("section_delete", args: ["section_id": id])
    }

    func sectionHidden(id: Int64, hidden: Bool) {
        _ = callDict("section_hidden", args: ["section_id": id, "hidden": hidden])
    }

    func historyMove(id: Int64, sectionId: Int64) {
        _ = callDict("history_move", args: ["row_id": id, "section_id": sectionId])
    }

    func historyRename(id: Int64, title: String) {
        _ = callDict("history_rename", args: ["row_id": id, "title": title])
    }

    func historyDelete(id: Int64) {
        _ = callDict("history_delete", args: ["row_id": id])
    }

    func historyClear() {
        _ = callDict("history_clear")
    }

    func parseAdd(kind: String, pkey: String, title: String, platform: String, uploader: String,
                  url: String, info: String, count: Int, size: Int64) -> Int64 {
        (callDict("parse_add", args: [
            "kind": kind, "pkey": pkey, "title": title, "platform": platform,
            "uploader": uploader, "url": url, "info": info, "count": count, "size": size,
        ])["id"] as? NSNumber)?.int64Value ?? -1
    }

    func parseList(search: String = "", kind: String = "", section: Int64 = -1, limit: Int = 500) -> [[String: Any]] {
        callArray("parse_list", args: ["search": search, "kind": kind, "section": section, "limit": limit])
    }

    func parseCounts() -> [String: Any] { callDict("parse_counts") }

    func parseRename(id: Int64, title: String) {
        _ = callDict("parse_rename", args: ["row_id": id, "title": title])
    }

    func parseMove(id: Int64, sectionId: Int64) {
        _ = callDict("parse_move", args: ["row_id": id, "section_id": sectionId])
    }

    func parseDelete(id: Int64) {
        _ = callDict("parse_delete", args: ["row_id": id])
    }

    func parseClear(kind: String = "") {
        _ = callDict("parse_clear", args: ["kind": kind])
    }

    // MARK: - 网站登录 & B站登录

    func cookiesImport(path: String) -> [String: Any] { callDict("cookies_import", args: ["path": path]) }
    func cookiesStatus() -> [String: Any] { callDict("cookies_status") }
    func cookiesClear(site: String = "") -> [String: Any] { callDict("cookies_clear", args: ["site": site]) }
    func loginsCheck(force: Bool = false) -> [String: Any] { callDict("logins_check", args: ["force": force]) }
    func loginTest(site: String) -> [String: Any] { callDict("login_test", args: ["site": site]) }

    func saveSiteCookies(site: String, cookiesJSON: String) -> [String: Any] {
        callDict("site_cookies_save", args: ["site": site, "cookies_json": cookiesJSON])
    }

    func saveBiliCookies(cookieHeader: String) -> [String: Any] {
        callDict("save_bilibili_cookies", args: ["cookie_header": cookieHeader])
    }

    func qrStart(pngPath: String) -> [String: Any] { callDict("qr_start", args: ["png_path": pngPath]) }
    func qrPoll() -> [String: Any] { callDict("qr_poll") }
    func biliStatus() -> [String: Any] { callDict("bili_status") }
    func biliLogout() -> [String: Any] { callDict("bili_logout") }

    // MARK: - 内核更新 / 设置 / 链接提取

    func coreInfo() -> [String: Any] { callDict("core_info") }
    func coreLatest(channel: String) -> [String: Any] { callDict("core_latest", args: ["channel": channel]) }

    func coreUpdate(channel: String, onProgress: @escaping (Float) -> Void) -> [String: Any] {
        let token = allocToken()
        tokenLock.lock(); coreCallbacks[token] = onProgress; tokenLock.unlock()
        defer { tokenLock.lock(); coreCallbacks.removeValue(forKey: token); tokenLock.unlock() }
        return callDict("core_update", args: ["token": token, "channel": channel])
    }

    func coreReset() -> [String: Any] { callDict("core_reset") }
    func appCheck(current: String) -> [String: Any] { callDict("app_check", args: ["current": current]) }

    func appDownload(rel: [String: Any], folder: String, mirror: Bool = true, callback: DownloadCallback) -> [String: Any] {
        let token = allocToken()
        tokenLock.lock(); dlCallbacks[token] = callback; tokenLock.unlock()
        defer { tokenLock.lock(); dlCallbacks.removeValue(forKey: token); tokenLock.unlock() }
        let relJSON: String = {
            guard let d = try? JSONSerialization.data(withJSONObject: rel),
                  let s = String(data: d, encoding: .utf8) else { return "{}" }
            return s
        }()
        return callDict("app_download", args: ["rel": relJSON, "folder": folder, "token": token, "mirror": mirror])
    }

    func v8Script(_ stdin: String) -> String { callRaw("v8_script", args: ["stdin": stdin]) }

    func setCodecPref(_ pref: String) { _ = callDict("set_codec_pref", args: ["pref": pref]) }
    func setShowHdr(_ on: Bool) { _ = callDict("set_show_hdr", args: ["on": on]) }
    func setConnections(_ n: Int) { _ = callDict("set_connections", args: ["n": n]) }

    func extractUrls(_ text: String) -> [String] {
        let raw = callRaw("extract_urls", args: ["text": text])
        guard let data = raw.data(using: .utf8),
              let arr = try? JSONSerialization.jsonObject(with: data) as? [String] else { return [] }
        return arr
    }

    func unwrapLinks(_ text: String) -> String {
        (callDict("unwrap_links", args: ["text": text])["text"] as? String) ?? text
    }

    func noLinkReason(_ text: String) -> String {
        (callDict("no_link_reason", args: ["text": text])["reason"] as? String) ?? ""
    }

    // MARK: - 谷歌云盘桥接（ios_cloud_bridge）

    func cloudSetup() -> [String: Any] { callDict(module: "ios_cloud_bridge", "setup") }
    func cloudState() -> [String: Any] { callDict(module: "ios_cloud_bridge", "state") }
    func cloudImportKey(path: String) -> [String: Any] { callDict(module: "ios_cloud_bridge", "import_key", args: ["path": path]) }
    func cloudLogin() -> [String: Any] { callDict(module: "ios_cloud_bridge", "login") }
    func cloudLogout() { _ = callDict(module: "ios_cloud_bridge", "logout") }

    func cloudAddVideo(path: String, platform: String, ts: Double, title: String, group: String, keepLocal: Bool) -> Int {
        (callDict(module: "ios_cloud_bridge", "add_video", args: [
            "path": path, "platform": platform, "ts": ts, "title": title, "group": group, "keep_local": keepLocal,
        ])["count"] as? NSNumber)?.intValue ?? 0
    }

    func cloudAddFiles(pathsJSON: String, provider: String, ts: Double, saveDir: String, title: String, group: String, keepLocal: Bool) -> Int {
        (callDict(module: "ios_cloud_bridge", "add_files", args: [
            "paths_json": pathsJSON, "provider_name": provider, "ts": ts, "save_dir": saveDir,
            "title": title, "group": group, "keep_local": keepLocal,
        ])["count"] as? NSNumber)?.intValue ?? 0
    }

    func cloudSummary() -> [String: Any] { callDict(module: "ios_cloud_bridge", "summary") }
    func cloudUploaded(path: String) -> String {
        callDict(module: "ios_cloud_bridge", "uploaded", args: ["path": path])["id"] as? String ?? ""
    }
    func cloudRetry(group: String) { _ = callDict(module: "ios_cloud_bridge", "retry", args: ["group": group]) }
    func cloudGuide() -> [String: Any] { callDict(module: "ios_cloud_bridge", "guide") }
}
