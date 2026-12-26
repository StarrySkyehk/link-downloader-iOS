import Foundation
import UIKit

let TG_PROVIDER = "telegram"
let TG_BATCH = 60
let TG_SAVED_URL = "tg://saved"
let TG_PRIVATE_KINDS: Set<String> = ["bot", "saved"]

let TG_PEER_KINDS: [String: String] = [
    "channel": "频道",
    "group": "群组",
    "chat": "群组",
    "supergroup": "超级群组",
    "user": "对话",
    "bot": "机器人",
    "saved": "Saved Messages",
]

func tgDur(_ seconds: Int) -> String {
    if seconds <= 0 { return "" }
    let h = seconds / 3600
    let m = (seconds % 3600) / 60
    let s = seconds % 60
    if h > 0 { return String(format: "%d:%02d:%02d", h, m, s) }
    return String(format: "%d:%02d", m, s)
}

func tgDate(_ ts: Int64) -> String {
    if ts <= 0 { return "" }
    let d = Date(timeIntervalSince1970: TimeInterval(ts))
    let df = DateFormatter()
    df.locale = Locale(identifier: "zh_CN")
    let cal = Calendar.current
    df.dateFormat = cal.isDate(d, equalTo: Date(), toGranularity: .year) ? "MM-dd" : "yyyy-MM-dd"
    return df.string(from: d)
}

func tgFmtCount(_ n: Int) -> String {
    if n >= 10000 {
        return String(format: "%.1f 万", Double(n) / 10000.0)
    }
    return "\(n)"
}

func fileIcon(_ name: String, isDir: Bool = false) -> String {
    if isDir { return "folder" }
    let ext = (name as NSString).pathExtension.lowercased()
    switch ext {
    case "mp4", "mkv", "mov", "webm", "avi", "flv", "ts", "m4v", "wmv":
        return "film"
    case "mp3", "m4a", "flac", "wav", "ogg", "aac", "opus", "wma":
        return "music"
    case "jpg", "jpeg", "png", "webp", "gif", "heic", "bmp", "svg":
        return "image"
    default:
        return "file_text"
    }
}

func tgKindIcon(_ kind: String, _ name: String) -> String {
    switch kind {
    case "video", "round": return "film"
    case "audio", "voice": return "music"
    case "photo", "animation": return "image"
    case "post": return "file_text"
    default: return fileIcon(name)
    }
}

@MainActor
final class TgItem: ObservableObject, Identifiable {
    let id: String
    let kind: String
    let name: String
    let title: String
    let caption: String
    let size: Int64
    let duration: Int
    let width: Int
    let height: Int
    let date: Int64
    let protected: Bool
    let thumb: UIImage?

    @Published var checked: Bool = false
    @Published var state: String = "" // "", "queued", "done"
    @Published var open: Bool = false

    init(dict: [String: Any]) {
        let parsedId: String
        if let s = dict["id"] as? String {
            parsedId = s
        } else if let n = dict["id"] as? NSNumber {
            parsedId = n.stringValue
        } else {
            parsedId = ""
        }
        self.id = parsedId
        self.kind = (dict["kind"] as? String) ?? "file"
        let n = (dict["name"] as? String) ?? ""
        self.name = n
        self.protected = (dict["protected"] as? Bool) ?? false
        let t = (dict["title"] as? String) ?? ""
        self.title = t.isEmpty ? (n.isEmpty ? "文件 #\(parsedId)" : n) : t
        self.caption = (dict["caption"] as? String) ?? ""
        self.size = (dict["size"] as? NSNumber)?.int64Value ?? 0
        self.duration = (dict["duration"] as? NSNumber)?.intValue ?? 0
        self.width = (dict["width"] as? NSNumber)?.intValue ?? 0
        self.height = (dict["height"] as? NSNumber)?.intValue ?? 0
        self.date = (dict["date"] as? NSNumber)?.int64Value ?? 0
        let rawThumb = ((dict["thumb"] as? String) ?? "").components(separatedBy: ",").last ?? ""
        if !rawThumb.isEmpty, let data = Data(base64Encoded: rawThumb, options: .ignoreUnknownCharacters) {
            self.thumb = UIImage(data: data)
        } else {
            self.thumb = nil
        }
    }
}

struct TgScan {
    let kind: String
    var items: [TgItem] = []
    var done: Bool = false
    var hasMore: Bool = true
    var total: Int = 0
    var scanned: Int = 0
}

@MainActor
final class TgShare: ObservableObject, Identifiable {
    let id: String = UUID().uuidString
    let detected: [String: Any]
    let url: String
    let token: String

    @Published var state: String = "opening" // opening, login, list, error
    @Published var session: String = ""
    @Published var title: String = ""
    @Published var peerKind: String = "channel"
    @Published var username: String = ""
    @Published var channelId: Int64 = 0
    @Published var members: Int = 0
    @Published var error: String = ""
    @Published var kind: String = "video"
    @Published var query: String = ""
    @Published var scans: [String: TgScan] = [:]
    @Published var counts: [String: Int] = [:]
    @Published var scanProgress: String = ""
    @Published var scanning: Bool = false
    @Published var adding: Bool = false
    @Published var batchIds: [Int64] = []

    var saveDir: String = ""
    var reqId: Int64 = 0
    var scanReqId: Int64 = 0
    var byId: [String: TgItem] = [:]

    init(detected: [String: Any]) {
        self.detected = detected
        let rawUrl = (detected["url"] as? String) ?? (detected["raw"] as? String) ?? ""
        self.url = rawUrl
        self.token = (detected["token"] as? String) ?? ""
        self.username = (detected["username"] as? String) ?? ""
        self.channelId = (detected["channel"] as? NSNumber)?.int64Value ?? 0
        let isSaved = ((detected["saved"] as? Bool) ?? false) || rawUrl == TG_SAVED_URL
        self.peerKind = isSaved ? "saved" : ((detected["kind"] as? String) ?? (token.isEmpty ? "channel" : "user"))
        let t = (detected["title"] as? String) ?? ""
        self.title = !t.isEmpty ? t : (isSaved ? "Saved Messages" : (username.isEmpty ? (token.isEmpty ? rawUrl : "私聊") : "@\(username)"))
    }

    func visible() -> [TgItem] {
        let base = scans[kind]?.items ?? []
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return base }
        return base.filter {
            $0.title.lowercased().contains(q)
            || $0.name.lowercased().contains(q)
            || $0.caption.lowercased().contains(q)
        }
    }

    func picked() -> [TgItem] {
        byId.values.filter { $0.checked }.sorted { (Int64($0.id) ?? 0) > (Int64($1.id) ?? 0) }
    }

    func messageUrl(_ item: TgItem) -> String {
        if !username.isEmpty { return "https://t.me/\(username)/\(item.id)" }
        if channelId > 0 { return "https://t.me/c/\(channelId)/\(item.id)" }
        return url
    }
}

@MainActor
final class TgLogin: ObservableObject, Identifiable {
    let id: String = UUID().uuidString
    @Published var mode: String // "phone", "qr", "api"
    @Published var stage: String = "" // "", "qr", "code", "password", "done", "error"
    @Published var status: String = ""
    @Published var error: Bool = false
    @Published var busy: Bool = false
    @Published var qr: UIImage?
    @Published var qrPng: Data?
    @Published var qrSeq: Int = -1
    @Published var expiresIn: Int = 0
    @Published var codeVia: String = ""
    @Published var codeLen: Int = 0
    @Published var nextVia: String = ""
    @Published var hint: String = ""

    init(mode: String) {
        self.mode = mode
    }
}

@MainActor
final class TgPicker: ObservableObject, Identifiable {
    let id: String = UUID().uuidString
    @Published var tab: String = "group" // "group" | "private"
    @Published var search: String = ""
    @Published var dialogs: [[String: Any]]?
    @Published var privateDialogs: [[String: Any]]?
    @Published var checked: Set<String> = []
    @Published var checkedPrivate: Set<String> = []
    @Published var error: String = ""
    @Published var privateError: String = ""
}

@MainActor
final class TgModel: ObservableObject {
    @Published var shares: [TgShare] = []
    @Published var status: [String: Any] = [:]
    @Published var login: TgLogin?
    @Published var picker: TgPicker?

    weak var vm: AppViewModel?
    private var afterLogin: (() -> Void)?
    private var scannedIds: Set<String> = []
    private var hooked = false

    func attach(to vm: AppViewModel) {
        self.vm = vm
        setupHooksIfNeeded()
    }

    private func setupHooksIfNeeded() {
        guard !hooked else { return }
        hooked = true
        let eng = PanEngine.shared

        let prevReady = eng.onReady
        eng.onReady = { [weak self] in
            prevReady?()
            Task { @MainActor in
                self?.onEngineReady()
            }
        }

        let prevTg = eng.onTgScanProgress
        eng.onTgScanProgress = { [weak self] data in
            prevTg?(data)
            let o = data
            let sid = (o["sessionId"] as? String) ?? ""
            let msg = (o["message"] as? String) ?? ""
            let scanned = (o["scanned"] as? NSNumber)?.intValue ?? 0
            let matched = (o["matched"] as? NSNumber)?.intValue ?? 0
            Task { @MainActor in
                guard let s = self?.shares.first(where: { $0.session == sid }) else { return }
                if !msg.isEmpty {
                    s.scanProgress = msg
                } else if scanned > 0 {
                    s.scanProgress = "已扫描 \(scanned) 条，找到 \(matched) 个"
                }
            }
        }

        let prevAuthLost = eng.onTgAuthLost
        eng.onTgAuthLost = { [weak self] in
            prevAuthLost?()
            Task { @MainActor in
                guard let self else { return }
                self.picker = nil
                self.shares.filter { $0.peerKind == "user" }.forEach { self.remove($0) }
                self.refreshStatus()
                self.vm?.toast("Telegram 登录已失效，已清理对话列表")
            }
        }

        if eng.alive {
            onEngineReady()
        }
    }

    private func onEngineReady() {
        refreshStatus()
        shares.filter { $0.state == "opening" && $0.reqId == 0 }.forEach { open($0) }
    }

    func rootURL() -> URL {
        StorageManager.telegramDownloadRootURL
    }

    func safeDirName(_ title: String) -> String {
        let cleaned = StorageManager.safeName(title, maxLen: 60)
        return cleaned.isEmpty ? "Telegram" : cleaned
    }

    func addLinks(_ list: [[String: Any]]) -> Int {
        var n = 0
        for d in list {
            let tok = (d["token"] as? String) ?? ""
            let url = (d["url"] as? String) ?? (d["raw"] as? String) ?? ""
            if tok.isEmpty && url.isEmpty { continue }
            if !tok.isEmpty && shares.contains(where: { $0.token == tok }) { continue }
            if tok.isEmpty && shares.contains(where: { $0.token.isEmpty && $0.url == url }) { continue }
            let s = TgShare(detected: d)
            shares.insert(s, at: 0)
            n += 1
            open(s)
        }
        return n
    }

    func open(_ s: TgShare) {
        if !PanEngine.shared.alive {
            s.state = "opening"
            s.error = ""
            return
        }
        if s.reqId != 0 { PanEngine.shared.cancel(requestId: s.reqId) }
        s.state = "opening"
        s.error = ""
        s.scanProgress = ""
        s.scans.removeAll()
        s.byId.removeAll()

        let openParams: [String: Any] = s.token.isEmpty ? ["url": s.url] : ["token": s.token]
        s.reqId = PanEngine.shared.call("tgOpen", params: openParams) { [weak self, weak s] res, err in
            guard let self, let s else { return }
            s.reqId = 0
            if !err.isEmpty {
                let needLogin = err.contains("请先登录") || err.contains("登录") || err.contains("API ID")
                s.state = needLogin ? "login" : "error"
                s.error = err
                return
            }
            guard let o = res as? [String: Any] else {
                s.state = "error"
                s.error = "返回数据无效"
                return
            }
            if (o["needLogin"] as? Bool) == true {
                s.state = "login"
                s.error = (o["error"] as? String) ?? "请先登录 Telegram"
                return
            }
            s.session = (o["sessionId"] as? String) ?? ""
            let t = (o["title"] as? String) ?? ""
            if !t.isEmpty { s.title = t }
            s.peerKind = (o["peerKind"] as? String) ?? (o["kind"] as? String) ?? "channel"
            if let u = o["username"] as? String, !u.isEmpty { s.username = u }
            if let c = (o["channel"] as? NSNumber)?.int64Value, c > 0 { s.channelId = c }
            s.members = (o["members"] as? NSNumber)?.intValue ?? 0
            if let cnts = o["counts"] as? [String: NSNumber] {
                s.counts = cnts.mapValues { $0.intValue }
            }
            s.saveDir = self.rootURL().appendingPathComponent(self.safeDirName(s.title), isDirectory: true).path
            s.state = "list"

            // If engine already included initial items, load them cleanly; otherwise start scanning video tab
            if let initial = o["items"] as? [[String: Any]], !initial.isEmpty {
                let items = initial.map { TgItem(dict: $0) }
                items.forEach { s.byId[$0.id] = $0 }
                self.markFiles(s, list: items)
                var scanObj = TgScan(kind: s.kind)
                scanObj.items = items
                scanObj.done = (o["done"] as? Bool) ?? false
                scanObj.hasMore = !scanObj.done
                scanObj.scanned = items.count
                scanObj.total = (o["total"] as? NSNumber)?.intValue ?? items.count
                s.scans[s.kind] = scanObj
            } else {
                self.scan(s, kind: s.kind, limit: TG_BATCH)
            }
        }
    }

    func scan(_ s: TgShare, kind: String, limit: Int) {
        guard !s.session.isEmpty else { return }
        if s.scanReqId != 0 { PanEngine.shared.cancel(requestId: s.scanReqId) }
        s.scanning = true
        s.scanProgress = "正在扫描…"
        s.scanReqId = PanEngine.shared.call("tgScan", params: [
            "sessionId": s.session,
            "kind": kind,
            "limit": limit,
        ]) { [weak self, weak s] res, err in
            guard let self, let s else { return }
            s.scanReqId = 0
            s.scanning = false
            s.scanProgress = ""
            if !err.isEmpty {
                self.vm?.toast("扫描失败：\(err)")
                return
            }
            guard let o = res as? [String: Any] else { return }
            let rawItems = (o["items"] as? [[String: Any]]) ?? []
            var existing = s.scans[kind] ?? TgScan(kind: kind)
            var mergedIds = Set(existing.items.map { $0.id })
            for raw in rawItems {
                let item = TgItem(dict: raw)
                if mergedIds.insert(item.id).inserted {
                    s.byId[item.id] = item
                    existing.items.append(item)
                } else if let prev = s.byId[item.id] {
                    // Reuse existing checked state
                    if !existing.items.contains(where: { $0.id == prev.id }) {
                        existing.items.append(prev)
                    }
                }
            }
            self.markFiles(s, list: existing.items)
            existing.done = (o["done"] as? Bool) ?? false
            existing.hasMore = (o["hasMore"] as? Bool) ?? !existing.done
            existing.scanned = (o["scanned"] as? NSNumber)?.intValue ?? existing.items.count
            existing.total = (o["total"] as? NSNumber)?.intValue ?? existing.items.count
            s.scans[kind] = existing
            if let cnts = o["counts"] as? [String: NSNumber] {
                s.counts = cnts.mapValues { $0.intValue }
            }
        }
    }

    func scanMore(_ s: TgShare) {
        scan(s, kind: s.kind, limit: TG_BATCH)
    }

    func stopScan(_ s: TgShare) {
        if s.scanReqId != 0 {
            PanEngine.shared.interrupt(requestId: s.scanReqId)
        }
    }

    func remove(_ s: TgShare) {
        if s.reqId != 0 { PanEngine.shared.cancel(requestId: s.reqId) }
        if s.scanReqId != 0 { PanEngine.shared.cancel(requestId: s.scanReqId) }
        shares.removeAll { $0.id == s.id }
        vm?.onCardsEmptyCheck()
    }

    func clear() {
        shares.forEach {
            if $0.reqId != 0 { PanEngine.shared.cancel(requestId: $0.reqId) }
            if $0.scanReqId != 0 { PanEngine.shared.cancel(requestId: $0.scanReqId) }
        }
        shares.removeAll()
    }

    func switchKind(_ s: TgShare, kind: String) {
        if kind == s.kind { return }
        s.kind = kind
        if s.scans[kind] == nil && s.scanReqId == 0 {
            scan(s, kind: kind, limit: TG_BATCH)
        }
    }

    func setAll(_ s: TgShare, _ on: Bool) {
        for item in s.visible() {
            if !on || (item.state != "done" && !item.protected) {
                item.checked = on
            }
        }
    }

    func only(_ s: TgShare, item: TgItem) {
        guard !item.protected else { return }
        s.byId.values.forEach { $0.checked = false }
        item.checked = true
    }

    private func markFiles(_ s: TgShare, list: [TgItem]) {
        guard !s.saveDir.isEmpty else { return }
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: s.saveDir) else { return }
        let set = Set(names)
        for item in list {
            if set.contains(item.name) && item.state != "queued" {
                item.state = "done"
            }
        }
    }

    // MARK: - Download

    func download(_ s: TgShare, repeatBatch: String = "") {
        guard !s.adding, s.state == "list" else { return }
        let picked = s.picked()
        guard !picked.isEmpty else {
            vm?.toast("还没有勾选要下载的文件")
            return
        }
        let dirPath = s.saveDir.isEmpty ? rootURL().appendingPathComponent(safeDirName(s.title), isDirectory: true).path : s.saveDir
        let dirURL = URL(fileURLWithPath: dirPath, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
        } catch {
            vm?.toast("无法创建 Telegram 下载目录：\(error.localizedDescription)")
            return
        }
        s.adding = true
        let title = picked.count == 1 ? picked[0].title : "\(s.title) · \(picked.count) 个文件"
        let ids = picked.map { $0.id }
        var reqParams: [String: Any] = [
            "sessionId": s.session,
            "ids": ids,
            "saveDir": dirURL.path,
        ]
        if !repeatBatch.isEmpty {
            reqParams["repeatBatch"] = repeatBatch
        }
        s.reqId = PanEngine.shared.call("tgDownload", params: reqParams) { [weak self, weak s] res, err in
            guard let self, let s else { return }
            s.reqId = 0
            s.adding = false
            if !err.isEmpty {
                if err.contains("过期") {
                    self.vm?.toast("频道打开太久了，已重新打开，请重新勾选后再点下载")
                    self.open(s)
                } else {
                    self.vm?.toast("添加失败：\(err)")
                }
                return
            }
            guard let o = res as? [String: Any] else { return }
            if let dup = o["duplicate"] as? String, !dup.isEmpty {
                self.vm?.pan.duplicatePrompt = DuplicateBatchPrompt(
                    title: "这批 Telegram 文件已在下载列表中",
                    message: "「\(title)」刚刚已经添加过一次，是否再下一份？",
                    onConfirm: { [weak self, weak s] in
                        guard let self, let s else { return }
                        self.download(s, repeatBatch: dup)
                    }
                )
                return
            }
            let added = (o["added"] as? [[String: Any]]) ?? []
            let errors = (o["errors"] as? [String]) ?? []
            if added.isEmpty {
                let firstErr = errors.first ?? ""
                self.vm?.toast("没有加入任何文件" + (firstErr.isEmpty ? "" : "：\(firstErr)"))
                return
            }
            let taskIds = added.compactMap { $0["id"] as? String }
            for item in added {
                let t = PanTask.from(item)
                if !t.id.isEmpty && PanEngine.shared.tasks[t.id] == nil {
                    PanEngine.shared.tasks[t.id] = t
                }
            }
            let nowMs = Int64(Date().timeIntervalSince1970 * 1000)
            let batch = PanBatch(
                id: nowMs,
                provider: TG_PROVIDER,
                title: title,
                url: s.url,
                saveDir: dirURL.path,
                taskIds: taskIds,
                ts: nowMs,
                state: "active"
            )
            if self.vm?.cloud.wanted == true && s.token.isEmpty && s.peerKind != "user" {
                self.vm?.cloud.flagBatch(batch.id)
            }
            self.vm?.pan.addBatch(batch)
            s.batchIds.append(batch.id)
            for p in picked {
                p.checked = false
                p.state = "queued"
            }
            BackgroundKeeper.shared.updateActiveState(hasActiveWork: true, keepAwake: true)
            let errNote = errors.isEmpty ? "" : "（\(errors.count) 个没加进去）"
            self.vm?.toast("✓ 已开始下载 \(taskIds.count) 个文件\(errNote)")
        }
    }

    func onTasks() {
        let done = PanEngine.shared.tasks.values.filter {
            $0.provider == TG_PROVIDER && $0.status == "completed" && !$0.filePath.isEmpty
        }
        let fresh = done.filter { scannedIds.insert($0.id).inserted }.map { $0.filePath }
        guard !fresh.isEmpty else { return }

        let names = Set(fresh.map { URL(fileURLWithPath: $0).lastPathComponent })
        for s in shares {
            for item in s.byId.values where names.contains(item.name) {
                item.state = "done"
            }
        }

        if DownloadRepo.shared.saveToPhotos {
            for path in fresh {
                let url = URL(fileURLWithPath: path)
                let ext = url.pathExtension.lowercased()
                let isVid = StorageManager.isVideoExtension(ext)
                let isImg = ["jpg", "jpeg", "png", "webp", "heic"].contains(ext)
                if isVid || isImg {
                    Task { _ = try? await StorageManager.saveMediaToPhotos(fileURL: url, isVideo: isVid) }
                }
            }
        }
    }

    func onFilesDeleted(_ paths: [String]) {
        let names = Set(paths.map { URL(fileURLWithPath: $0).lastPathComponent })
        for s in shares {
            for item in s.byId.values where names.contains(item.name) && item.state == "done" {
                item.state = ""
            }
        }
    }

    // MARK: - Login & Dialogs Picker

    func refreshStatus(_ onDone: (([String: Any]) -> Void)? = nil) {
        _ = PanEngine.shared.call("tgStatus") { [weak self] res, _ in
            guard let self, let o = res as? [String: Any] else { return }
            self.status = o
            onDone?(o)
        }
    }

    func startLogin(after: (() -> Void)? = nil) {
        guard PanEngine.shared.alive else {
            let err = PanEngine.shared.error
            vm?.toast(err.isEmpty ? "解析组件还没启动好，请稍后再试" : err)
            return
        }
        afterLogin = after
        refreshStatus { [weak self] st in
            let hasApi = (st["hasApi"] as? Bool) ?? false
            self?.login = TgLogin(mode: hasApi ? "phone" : "api")
        }
    }

    func setMode(_ l: TgLogin, mode: String) {
        guard !l.busy else { return }
        _ = PanEngine.shared.call("tgCancelLogin")
        l.mode = mode
        l.stage = ""
        l.status = ""
        l.error = false
        if mode == "qr" { requestQr(l) }
    }

    func requestQr(_ l: TgLogin) {
        l.stage = ""
        l.qr = nil
        l.qrPng = nil
        l.qrSeq = -1
        l.status = "正在连接 Telegram…"
        l.error = false
        _ = PanEngine.shared.call("tgLoginQR") { [weak self, weak l] res, err in
            guard let self, let l, self.login === l, l.mode == "qr" else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = "获取二维码失败：\(err)"
                l.error = true
                return
            }
            self.apply(l, st: o)
        }
    }

    func poll(_ l: TgLogin) {
        guard login === l, ["qr", "code", "password"].contains(l.stage) else { return }
        _ = PanEngine.shared.call("tgLoginState") { [weak self, weak l] res, _ in
            guard let self, let l, self.login === l, let o = res as? [String: Any] else { return }
            self.apply(l, st: o)
        }
    }

    func sendCode(_ l: TgLogin, phone: String) {
        let p = phone.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !p.isEmpty, !l.busy else { return }
        l.busy = true
        l.status = "正在发送验证码…"
        l.error = false
        _ = PanEngine.shared.call("tgSendCode", params: ["phone": p]) { [weak self, weak l] res, err in
            guard let self, let l else { return }
            l.busy = false
            guard self.login === l else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = err
                l.error = true
                return
            }
            self.apply(l, st: o)
        }
    }

    func resendCode(_ l: TgLogin) {
        _ = PanEngine.shared.call("tgResendCode") { [weak self, weak l] res, err in
            guard let self, let l, self.login === l else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = err
                l.error = true
                return
            }
            self.apply(l, st: o)
        }
    }

    func signIn(_ l: TgLogin, code: String) {
        let c = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !c.isEmpty, !l.busy else { return }
        l.busy = true
        l.status = "正在登录…"
        l.error = false
        _ = PanEngine.shared.call("tgSignIn", params: ["code": c]) { [weak self, weak l] res, err in
            guard let self, let l else { return }
            l.busy = false
            guard self.login === l else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = err
                l.error = true
                return
            }
            self.apply(l, st: o)
        }
    }

    func password(_ l: TgLogin, pw: String) {
        guard !pw.isEmpty, !l.busy else { return }
        l.busy = true
        l.status = "正在验证密码…"
        l.error = false
        _ = PanEngine.shared.call("tgPassword", params: ["password": pw]) { [weak self, weak l] res, err in
            guard let self, let l else { return }
            l.busy = false
            guard self.login === l else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = err
                l.error = true
                return
            }
            self.apply(l, st: o)
        }
    }

    func setApi(_ l: TgLogin, id: String, hash: String, reset: Bool = false) {
        var params: [String: Any]
        if reset {
            params = ["apiId": 0, "apiHash": ""]
        } else {
            guard let n = Int(id.trimmingCharacters(in: .whitespacesAndNewlines)) else {
                l.status = "api_id 应该是一串数字"
                l.error = true
                return
            }
            params = ["apiId": n, "apiHash": hash.trimmingCharacters(in: .whitespacesAndNewlines)]
        }
        _ = PanEngine.shared.call("tgSetApi", params: params) { [weak self, weak l] res, err in
            guard let self, let l else { return }
            guard err.isEmpty, let o = res as? [String: Any] else {
                l.status = err
                l.error = true
                return
            }
            self.status = o
            if (o["hasApi"] as? Bool) == true {
                self.setMode(l, mode: "phone")
            } else {
                l.status = "还没有可用的 API 凭据"
                l.error = true
            }
        }
    }

    private func apply(_ l: TgLogin, st: [String: Any]) {
        let stage = (st["stage"] as? String) ?? ""
        switch stage {
        case "qr":
            let seq = (st["qrSeq"] as? NSNumber)?.intValue ?? -1
            if seq != l.qrSeq {
                l.qrSeq = seq
                let b64 = ((st["qrImage"] as? String) ?? "").components(separatedBy: ",").last ?? ""
                if let data = Data(base64Encoded: b64, options: .ignoreUnknownCharacters),
                   let img = UIImage(data: data) {
                    l.qrPng = data
                    l.qr = img
                }
            }
            l.expiresIn = (st["expiresIn"] as? NSNumber)?.intValue ?? 0
            l.status = "等待扫码…"
            l.error = false
        case "code":
            l.codeVia = (st["codeVia"] as? String) ?? ""
            l.codeLen = (st["codeLen"] as? NSNumber)?.intValue ?? 0
            l.nextVia = (st["nextVia"] as? String) ?? ""
            if !l.error { l.status = "" }
        case "password":
            l.hint = (st["hint"] as? String) ?? ""
            if l.stage != "password" {
                l.status = ""
                l.error = false
            }
        case "done":
            login = nil
            let who = ((st["user"] as? [String: Any])?["name"] as? String) ?? ""
            vm?.toast("✓ 已登录 Telegram" + (who.isEmpty ? "" : "：\(who)"))
            refreshStatus()
            shares.filter { $0.state == "login" }.forEach { open($0) }
            afterLogin?()
            afterLogin = nil
            return
        case "error":
            let msg = (st["error"] as? String) ?? ""
            l.status = msg.isEmpty ? "登录失败" : msg
            l.error = true
        default:
            break
        }
        l.stage = stage
    }

    func cancelLogin() {
        login = nil
        afterLogin = nil
        _ = PanEngine.shared.call("tgCancelLogin")
    }

    func logout() {
        _ = PanEngine.shared.call("tgLogout") { [weak self] _, err in
            self?.vm?.toast(err.isEmpty ? "已退出 Telegram 登录" : "退出登录出错：\(err)")
            self?.refreshStatus()
        }
    }

    func openPicker() {
        guard PanEngine.shared.alive else {
            let err = PanEngine.shared.error
            vm?.toast(err.isEmpty ? "解析组件还没启动好，请稍后再试" : err)
            return
        }
        refreshStatus { [weak self] st in
            guard let self else { return }
            if (st["loggedIn"] as? Bool) != true {
                self.startLogin { self.openPicker() }
                return
            }
            let p = TgPicker()
            self.picker = p
            _ = PanEngine.shared.call("tgDialogs") { [weak self, weak p] res, err in
                guard let self, let p, self.picker === p else { return }
                guard err.isEmpty, let arr = res as? [[String: Any]] else {
                    p.error = "读取失败：\(err)"
                    return
                }
                p.dialogs = arr
            }
        }
    }

    func loadPrivateDialogs(_ p: TgPicker) {
        guard p.privateDialogs == nil else { return }
        p.privateError = ""
        _ = PanEngine.shared.call("tgDialogs", params: ["kind": "private"]) { [weak self, weak p] res, err in
            guard let self, let p, self.picker === p else { return }
            guard err.isEmpty, let arr = res as? [[String: Any]] else {
                p.privateError = "读取失败：\(err)"
                return
            }
            p.privateDialogs = arr
        }
    }

    func openPicked(_ p: TgPicker) {
        let urls = Array(p.checked)
        let privateTokens = Array(p.checkedPrivate)
        let privateMap: [String: [String: Any]] = (p.privateDialogs ?? []).reduce(into: [:]) { acc, d in
            if let tok = d["token"] as? String, !tok.isEmpty { acc[tok] = d }
        }
        picker = nil
        guard !urls.isEmpty || !privateTokens.isEmpty else { return }
        var links: [[String: Any]] = urls.map { u in
            var o: [String: Any] = ["url": u]
            if let range = u.range(of: #"https://t\.me/c/(\d+)"#, options: .regularExpression) {
                let sub = String(u[range]).replacingOccurrences(of: "https://t.me/c/", with: "")
                if let num = Int64(sub) { o["channel"] = num }
            } else if let range = u.range(of: #"https://t\.me/([A-Za-z0-9_]+)"#, options: .regularExpression) {
                let user = String(u[range]).replacingOccurrences(of: "https://t.me/", with: "")
                o["username"] = user
            }
            return o
        }
        for tok in privateTokens {
            let d = privateMap[tok] ?? [:]
            links.append([
                "token": tok,
                "kind": (d["kind"] as? String) ?? "user",
                "title": (d["title"] as? String) ?? "私聊",
                "username": (d["username"] as? String) ?? "",
            ])
        }
        vm?.openTelegramLinks(links)
    }
}
