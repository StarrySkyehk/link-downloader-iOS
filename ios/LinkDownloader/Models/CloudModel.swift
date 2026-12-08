import Foundation

struct CloudGroup {
    let state: String // "queued", "running", "done", "failed"
    let done: Int64
    let total: Int64
    let ndone: Int
    let n: Int
    let error: String
    let title: String

    var percent: Int {
        total > 0 ? Int(min(100, (done * 100) / total)) : 0
    }
}

@MainActor
final class CloudModel: ObservableObject {
    @Published var hasKey: Bool = false
    @Published var loggedIn: Bool = false
    @Published var email: String = ""
    @Published var wanted: Bool = false
    @Published var keepLocal: Bool = true
    @Published var busy: Bool = false
    @Published var showGuide: Bool = false
    @Published var groups: [String: CloudGroup] = [:]

    weak var vm: AppViewModel?

    private let wantKey = "cloud_wanted_v1"
    private let keepKey = "cloud_keep_local_v1"
    private let flaggedKey = "cloud_batches_v1"
    private var flagged: Set<String>
    private var announced: Set<String> = []
    private var poller: Task<Void, Never>?

    var uploadOnDownload: Bool { wanted }

    init() {
        let ud = UserDefaults.standard
        self.wanted = ud.object(forKey: wantKey) as? Bool ?? false
        self.keepLocal = ud.object(forKey: keepKey) as? Bool ?? true
        let arr = ud.stringArray(forKey: flaggedKey) ?? []
        self.flagged = Set(arr)
    }

    func attach(to vm: AppViewModel) {
        self.vm = vm
    }

    func initSetup() {
        DispatchQueue.global(qos: .utility).async {
            _ = PyBridge.shared.cloudSetup()
            let st = PyBridge.shared.cloudState()
            let sum = PyBridge.shared.cloudSummary()
            let pending = (sum["pending"] as? NSNumber)?.intValue ?? 0
            Task { @MainActor in
                self.applyState(st)
                DownloadRepo.shared.wantCloud = self.wanted && self.loggedIn
                if pending > 0 { self.startPolling() }
            }
        }
    }

    func refreshState() {
        DispatchQueue.global(qos: .utility).async {
            let st = PyBridge.shared.cloudState()
            Task { @MainActor in
                self.applyState(st)
            }
        }
    }

    private func applyState(_ st: [String: Any]) {
        hasKey = (st["has_key"] as? Bool) ?? (st["hasKey"] as? Bool) ?? false
        loggedIn = (st["logged_in"] as? Bool) ?? (st["loggedIn"] as? Bool) ?? false
        email = (st["email"] as? String) ?? ""
        DownloadRepo.shared.wantCloud = wanted && loggedIn
    }

    func chooseUploadOnDownload(_ on: Bool) {
        wanted = on
        UserDefaults.standard.set(on, forKey: wantKey)
        DownloadRepo.shared.wantCloud = on && loggedIn
    }

    func chooseKeepLocal(_ on: Bool) {
        keepLocal = on
        UserDefaults.standard.set(on, forKey: keepKey)
    }

    func importKey(from fileURL: URL) {
        Task.detached(priority: .userInitiated) {
            let accessed = fileURL.startAccessingSecurityScopedResource()
            defer { if accessed { fileURL.stopAccessingSecurityScopedResource() } }
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("gdrive_client_secret.json")
            try? FileManager.default.removeItem(at: tmp)
            do {
                try FileManager.default.copyItem(at: fileURL, to: tmp)
            } catch {
                await MainActor.run { self.vm?.toast("读取密钥文件失败：\(error.localizedDescription)") }
                return
            }
            defer { try? FileManager.default.removeItem(at: tmp) }
            let r = PyBridge.shared.cloudImportKey(path: tmp.path)
            let st = PyBridge.shared.cloudState()
            await MainActor.run {
                self.applyState(st)
                if let err = r["error"] as? String, !err.isEmpty {
                    self.vm?.toast("密钥无效：\(err)")
                } else {
                    self.vm?.toast("✓ 已导入密钥文件，现在可以点「连接」了")
                }
            }
        }
    }

    func login() {
        guard !busy else { return }
        busy = true
        Task.detached(priority: .userInitiated) {
            let r = PyBridge.shared.cloudLogin()
            let st = PyBridge.shared.cloudState()
            await MainActor.run {
                self.busy = false
                self.applyState(st)
                if let err = r["error"] as? String, !err.isEmpty {
                    self.vm?.toast("没有连接成功：\(err)")
                } else {
                    let mail = (r["email"] as? String) ?? self.email
                    self.vm?.toast("✓ 已连接谷歌云盘：\(mail)")
                }
            }
        }
    }

    func logout() {
        Task.detached(priority: .userInitiated) {
            PyBridge.shared.cloudLogout()
            let st = PyBridge.shared.cloudState()
            await MainActor.run {
                self.applyState(st)
                DownloadRepo.shared.wantCloud = false
                self.vm?.toast("已断开谷歌账号")
            }
        }
    }

    // MARK: - Uploads

    private func enqueue(group: String, title: String, manual: Bool, work: @escaping () -> Int) {
        guard loggedIn else {
            vm?.toast("请先在 设置 → 谷歌云盘 里连接谷歌账号")
            return
        }
        Task.detached(priority: .utility) {
            let n = work()
            await MainActor.run {
                if n > 0 {
                    self.announced.remove(group)
                    BackgroundKeeper.shared.updateActiveState(hasActiveWork: true, keepAwake: true)
                    if manual { self.vm?.toast("开始上传到谷歌云盘：\(title)") }
                } else if manual {
                    self.vm?.toast("已经在云盘里了，或者本地文件已经不在了")
                }
                self.startPolling()
            }
        }
    }

    func uploadTask(_ task: DownloadTask) {
        let localURL = task.savedURL ?? task.savedRef.flatMap { StorageManager.resolveURL($0) }
        guard let url = localURL, FileManager.default.fileExists(atPath: url.path) else { return }
        let platform = task.platform
        let title = task.title
        let keep = keepLocal
        let group = "task:\(task.id)"
        enqueue(group: group, title: title, manual: false) {
            PyBridge.shared.cloudAddVideo(
                path: url.path,
                platform: platform,
                ts: Date().timeIntervalSince1970,
                title: title,
                group: group,
                keepLocal: keep
            )
        }
    }

    func uploadRecord(_ h: HistoryRecord) {
        guard let url = StorageManager.resolveURL(h.filepath), FileManager.default.fileExists(atPath: url.path) else {
            vm?.toast("找不到本地文件")
            return
        }
        let platform = h.platform
        let ts = h.ts
        let title = h.title
        let keep = keepLocal
        let group = "rec:\(h.id)"
        enqueue(group: group, title: title, manual: true) {
            PyBridge.shared.cloudAddVideo(
                path: url.path,
                platform: platform,
                ts: ts,
                title: title,
                group: group,
                keepLocal: keep
            )
        }
    }

    func uploadBatch(_ b: PanBatch, manual: Bool = true) {
        let paths = b.tasks().filter { $0.status == "completed" && !$0.filePath.isEmpty }.map { $0.filePath }
        guard let jsonData = try? JSONSerialization.data(withJSONObject: paths),
              let pathsJson = String(data: jsonData, encoding: .utf8) else { return }
        let name = b.name
        let ts = Double(b.ts) / 1000.0
        let saveDir = b.saveDir
        let title = b.title
        let keep = keepLocal
        let group = "batch:\(b.id)"
        enqueue(group: group, title: title, manual: manual) {
            PyBridge.shared.cloudAddFiles(
                pathsJSON: pathsJson,
                provider: name,
                ts: ts,
                saveDir: saveDir,
                title: title,
                group: group,
                keepLocal: keep
            )
        }
    }

    func flagBatch(_ id: Int64) {
        flagged.insert(String(id))
        UserDefaults.standard.set(Array(flagged), forKey: flaggedKey)
    }

    func batchFinished(_ b: PanBatch) {
        if flagged.remove(String(b.id)) != nil {
            UserDefaults.standard.set(Array(flagged), forKey: flaggedKey)
            uploadBatch(b, manual: false)
        }
    }

    func isFlagged(_ id: Int64) -> Bool {
        flagged.contains(String(id))
    }

    func uploadedId(for ref: String) -> String {
        guard let url = StorageManager.resolveURL(ref) else { return "" }
        return PyBridge.shared.cloudUploaded(path: url.path)
    }

    func retry(group: String) {
        Task.detached(priority: .utility) {
            PyBridge.shared.cloudRetry(group: group)
            await MainActor.run { self.startPolling() }
        }
    }

    private func startPolling() {
        if poller != nil { return }
        poller = Task { [weak self] in
            guard let self else { return }
            defer { self.poller = nil }
            while !Task.isCancelled {
                let o = await Task.detached(priority: .utility) {
                    PyBridge.shared.cloudSummary()
                }.value
                guard let gs = o["groups"] as? [String: [String: Any]] else { break }
                var map: [String: CloudGroup] = [:]
                for (k, g) in gs {
                    map[k] = CloudGroup(
                        state: (g["state"] as? String) ?? "",
                        done: (g["done"] as? NSNumber)?.int64Value ?? 0,
                        total: (g["total"] as? NSNumber)?.int64Value ?? 0,
                        ndone: (g["ndone"] as? NSNumber)?.intValue ?? 0,
                        n: (g["n"] as? NSNumber)?.intValue ?? 0,
                        error: (g["error"] as? String) ?? "",
                        title: (g["title"] as? String) ?? ""
                    )
                }
                let pending = (o["pending"] as? NSNumber)?.intValue ?? 0
                self.groups = map
                for (k, g) in map {
                    guard (g.state == "done" || g.state == "failed"), !self.announced.contains(k) else { continue }
                    self.announced.insert(k)
                    if g.state == "done" {
                        let suffix = g.n > 1 ? "（\(g.n) 个文件）" : ""
                        BackgroundKeeper.shared.notifyDone(title: g.title, detail: "已上传到谷歌云盘\(suffix)")
                        self.vm?.toast("✓ 已上传到谷歌云盘\(suffix)")
                    } else {
                        BackgroundKeeper.shared.notifyFailed(title: g.title, error: g.error)
                        self.vm?.toast("上传到谷歌云盘失败：\(g.error)")
                    }
                }
                if pending == 0 {
                    BackgroundKeeper.shared.updateActiveState(
                        hasActiveWork: DownloadRepo.shared.activeCount > 0 || PanEngine.shared.activeCount > 0,
                        keepAwake: DownloadRepo.shared.activeCount > 0 || PanEngine.shared.activeCount > 0
                    )
                    break
                }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    func statusInfo(for group: String) -> (text: String, tone: String)? {
        guard let g = groups[group] else { return nil }
        let many = g.n > 1 ? " \(g.ndone)/\(g.n)" : ""
        switch g.state {
        case "done": return ("已传到云盘", "ok")
        case "failed": return ("云盘上传失败\(many)", "err")
        case "queued": return (g.done == 0 ? "等待上传云盘\(many)" : "云盘 \(g.percent)%\(many)", g.done == 0 ? "muted" : "accent")
        default: return ("云盘 \(g.percent)%\(many)", "accent")
        }
    }

    func guide() -> [String: Any] {
        PyBridge.shared.cloudGuide()
    }
}
