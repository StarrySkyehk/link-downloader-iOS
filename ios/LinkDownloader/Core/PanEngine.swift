import Foundation

/// 网盘引擎里的一个下载任务（和 Android PanTask 一致）。status：queued / running / paused / completed / failed
struct PanTask: Identifiable {
    let id: String
    let provider: String
    let name: String
    let saveDir: String
    let filePath: String
    var size: Int64
    var downloaded: Int64
    let status: String
    var phase: String
    let error: String
    var speed: Int64
    var eta: Int64
    let verified: String
    let files: Int
    let needLogin: Bool
    let retryAt: Int64
    let code: String
    let batchId: String
    let batchSize: Int

    var active: Bool { status == "running" || status == "queued" }

    static func from(_ o: [String: Any]) -> PanTask {
        PanTask(
            id: o["id"] as? String ?? "",
            provider: o["provider"] as? String ?? "",
            name: o["name"] as? String ?? "",
            saveDir: o["saveDir"] as? String ?? "",
            filePath: o["filePath"] as? String ?? "",
            size: (o["size"] as? NSNumber)?.int64Value ?? -1,
            downloaded: (o["downloaded"] as? NSNumber)?.int64Value ?? 0,
            status: o["status"] as? String ?? "",
            phase: o["phase"] as? String ?? "",
            error: o["error"] as? String ?? "",
            speed: (o["speed"] as? NSNumber)?.int64Value ?? 0,
            eta: (o["eta"] as? NSNumber)?.int64Value ?? -1,
            verified: o["verified"] as? String ?? "",
            files: (o["files"] as? NSNumber)?.intValue ?? 0,
            needLogin: (o["needLogin"] as? Bool) ?? false,
            retryAt: (o["retryAt"] as? NSNumber)?.int64Value ?? 0,
            code: o["code"] as? String ?? "",
            batchId: o["batchId"] as? String ?? "",
            batchSize: (o["batchSize"] as? NSNumber)?.intValue ?? 0
        )
    }
}

private func panCCallback(_ cStr: UnsafePointer<CChar>?) {
    guard let cStr else { return }
    let line = String(cString: cStr)
    DispatchQueue.main.async {
        PanEngine.shared.handleEventLine(line)
    }
}

/// 进程内运行的 Go 网盘 / BT / Telegram 下载引擎（PanEngine.xcframework）。
@MainActor
final class PanEngine: ObservableObject {
    static let shared = PanEngine()

    @Published private(set) var alive = false
    @Published private(set) var error = ""
    @Published var startupWarning = ""
    @Published var tasks: [String: PanTask] = [:]
    @Published private(set) var totalSpeed: Int64 = 0
    @Published var settings: [String: Any] = [:]
    @Published private(set) var tasksLoaded = false

    var onTasks: (() -> Void)?
    var onCaptcha: (() -> Void)?
    var onAddProgress: (([String: Any]) -> Void)?
    var onListProgress: (([String: Any]) -> Void)?
    var onTgScanProgress: (([String: Any]) -> Void)?
    var onTgAuthLost: (() -> Void)?
    var onReady: (() -> Void)?

    var activeCount: Int {
        tasks.values.filter(\.active).count
    }

    var retrying: Bool {
        tasks.values.contains { $0.status == "failed" && $0.retryAt > 0 }
    }

    private var nextReqId: Int64 = 1
    private var callbacks: [Int64: (Any?, String) -> Void] = [:]
    private var stopping = false

    private init() {}

    func updateSettings(_ dict: [String: Any]) {
        settings = dict
    }

    func start() {
        if alive { return }
        stopping = false
        let dataDir = StorageManager.panDataDir.path
        let dlDir = StorageManager.panDownloadRootURL.path
        let ver = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "2.9.7"
        let keyHex = PanKey.getHex() ?? ""

        DispatchQueue.global(qos: .userInitiated).async {
            let rc = dataDir.withCString { dPtr in
                dlDir.withCString { dlPtr in
                    ver.withCString { vPtr in
                        keyHex.withCString { kPtr in
                            PanEngineStart(
                                UnsafeMutablePointer(mutating: dPtr),
                                UnsafeMutablePointer(mutating: dlPtr),
                                UnsafeMutablePointer(mutating: vPtr),
                                UnsafeMutablePointer(mutating: kPtr),
                                panCCallback
                            )
                        }
                    }
                }
            }
            if rc != 0 {
                DispatchQueue.main.async {
                    if self.error.isEmpty {
                        self.error = "网盘解析组件启动失败（\(rc)）"
                    }
                    self.alive = false
                }
            }
        }
    }

    func stop() {
        stopping = true
        _ = call("shutdown")
        DispatchQueue.global(qos: .utility).async {
            PanEngineStop()
        }
        alive = false
    }

    @discardableResult
    func call(_ method: String, params: [String: Any]? = nil, cb: ((Any?, String) -> Void)? = nil) -> Int64 {
        let id = nextReqId
        nextReqId += 1
        if let cb {
            callbacks[id] = cb
        }
        let payload: [String: Any] = ["id": id, "method": method, "params": params ?? [:]]
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let json = String(data: data, encoding: .utf8) else {
            callbacks.removeValue(forKey: id)
            cb?(nil, "请求序列化失败")
            return id
        }
        let rc = sendRaw(json)
        if rc != 0 {
            callbacks.removeValue(forKey: id)
            let msg = error.isEmpty ? "网盘解析组件没有运行" : error
            DispatchQueue.main.async { cb?(nil, msg) }
        }
        return id
    }

    func callAsync(_ method: String, params: [String: Any]? = nil) async -> (Any?, String) {
        await withCheckedContinuation { cont in
            call(method, params: params) { res, err in
                cont.resume(returning: (res, err))
            }
        }
    }

    nonisolated func callBlocking(_ method: String, params: [String: Any]? = nil, timeoutSec: TimeInterval = 5.0) -> (Any?, String) {
        let sema = DispatchSemaphore(value: 0)
        var outRes: Any?
        var outErr = "网盘解析组件没有响应"
        DispatchQueue.main.async {
            self.call(method, params: params) { r, e in
                outRes = r
                outErr = e
                sema.signal()
            }
        }
        if sema.wait(timeout: .now() + timeoutSec) == .timedOut {
            return (nil, "网盘解析组件没有响应")
        }
        return (outRes, outErr)
    }

    func cancel(requestId: Int64) {
        callbacks.removeValue(forKey: requestId)
        sendNoReply("cancel", params: ["request": requestId])
    }

    func interrupt(requestId: Int64) {
        sendNoReply("cancel", params: ["request": requestId])
    }

    private func sendNoReply(_ method: String, params: [String: Any]) {
        let payload: [String: Any] = ["id": 0, "method": method, "params": params]
        if let data = try? JSONSerialization.data(withJSONObject: payload),
           let json = String(data: data, encoding: .utf8) {
            _ = sendRaw(json)
        }
    }

    private func sendRaw(_ json: String) -> Int32 {
        json.withCString { ptr in
            PanEngineSend(UnsafeMutablePointer(mutating: ptr))
        }
    }

    nonisolated func detect(text: String) -> [[String: Any]] {
        let (r, e) = callBlocking("detect", params: ["text": text])
        guard e.isEmpty, let dict = r as? [String: Any],
              let arr = dict["shares"] as? [[String: Any]] else {
            return []
        }
        return arr
    }

    nonisolated func tgDetect(text: String) -> [[String: Any]] {
        let (r, e) = callBlocking("tgDetect", params: ["text": text])
        guard e.isEmpty else { return [] }
        if let arr = r as? [[String: Any]] {
            return arr
        }
        if let dict = r as? [String: Any], let arr = dict["shares"] as? [[String: Any]] {
            return arr
        }
        return []
    }

    func handleEventLine(_ line: String) {
        guard let data = line.data(using: .utf8),
              let msg = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return
        }
        if let id = (msg["id"] as? NSNumber)?.int64Value, id != 0 {
            if let cb = callbacks.removeValue(forKey: id) {
                let err = msg["error"] as? String ?? ""
                let res = msg["result"] is NSNull ? nil : msg["result"]
                cb(res, err)
            }
            return
        }
        let payload = msg["data"]
        switch msg["event"] as? String {
        case "ready":
            alive = true
            error = ""
            tasksLoaded = false
            if let d = payload as? [String: Any] {
                if let s = d["settings"] as? [String: Any] { settings = s }
                var warnings: [String] = []
                if let lw = d["loginWarning"] as? String, !lw.isEmpty { warnings.append(lw) }
                if let cl = d["cleanup"] as? [String: Any] {
                    let retained = (cl["retained"] as? NSNumber)?.intValue ?? 0
                    if retained > 0 {
                        warnings.append("有 \(retained) 个临时转存副本无法确认归属，已保留，请在网盘中核对")
                    }
                }
                startupWarning = warnings.joined(separator: "；")
            }
            call("listTasks") { [weak self] r, e in
                guard let self else { return }
                if e.isEmpty, let arr = r as? [[String: Any]] {
                    self.tasks.removeAll()
                    for obj in arr {
                        let t = PanTask.from(obj)
                        self.tasks[t.id] = t
                    }
                    self.tasksLoaded = true
                    self.onTasks?()
                }
            }
            onReady?()

        case "tasks":
            guard let o = payload as? [String: Any] else { return }
            if let updated = o["updated"] as? [[String: Any]] {
                for obj in updated {
                    var t = PanTask.from(obj)
                    if let old = tasks[t.id], t.status == "running", t.speed == 0 {
                        t.speed = old.speed
                    }
                    tasks[t.id] = t
                }
            }
            if let removed = o["removed"] as? [String] {
                for id in removed {
                    tasks.removeValue(forKey: id)
                }
            }
            onTasks?()

        case "progress":
            guard let o = payload as? [String: Any] else { return }
            totalSpeed = (o["totalSpeed"] as? NSNumber)?.int64Value ?? 0
            var running = Set<String>()
            if let items = o["items"] as? [[String: Any]] {
                for it in items {
                    guard let id = it["id"] as? String, var t = tasks[id] else { continue }
                    running.insert(id)
                    if let dl = (it["downloaded"] as? NSNumber)?.int64Value { t.downloaded = dl }
                    if let sz = (it["size"] as? NSNumber)?.int64Value { t.size = sz }
                    t.speed = (it["speed"] as? NSNumber)?.int64Value ?? 0
                    t.eta = (it["eta"] as? NSNumber)?.int64Value ?? -1
                    if let ph = it["phase"] as? String { t.phase = ph }
                    tasks[id] = t
                }
            }
            for (id, var t) in tasks where !running.contains(id) && t.speed != 0 {
                t.speed = 0
                tasks[id] = t
            }

        case "addProgress":
            if let d = payload as? [String: Any] { onAddProgress?(d) }
        case "listProgress":
            if let d = payload as? [String: Any] { onListProgress?(d) }
        case "tgScanProgress":
            if let d = payload as? [String: Any] { onTgScanProgress?(d) }
        case "tgAuthLost":
            onTgAuthLost?()
        case "cleanupWarning":
            if let d = payload as? [String: Any] {
                let retained = (d["retained"] as? NSNumber)?.intValue ?? 0
                if retained > 0 {
                    let provider = (d["provider"] as? String) ?? ""
                    let name = PAN_PROVIDERS[provider] ?? (provider.isEmpty ? "网盘" : provider)
                    let msg = "\(name)有 \(retained) 个临时转存副本无法确认归属，已保留，请在网盘中核对"
                    if !startupWarning.contains(msg) {
                        startupWarning = startupWarning.isEmpty ? msg : "\(startupWarning)；\(msg)"
                    }
                }
            }
        case "captcha":
            onCaptcha?()
        case "fatal":
            alive = false
            error = (payload as? String) ?? "网盘解析组件出错"
        default:
            break
        }
    }
}
