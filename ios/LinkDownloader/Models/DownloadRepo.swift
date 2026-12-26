import Foundation
import UIKit

func fmtSize(_ bytes: Int64) -> String {
    if bytes <= 0 { return "" }
    let b = Double(bytes)
    if b < 1024 { return "\(bytes) B" }
    if b < 1024 * 1024 { return String(format: "%.1f KB", b / 1024) }
    if b < 1024 * 1024 * 1024 { return String(format: "%.1f MB", b / (1024 * 1024)) }
    return String(format: "%.2f GB", b / (1024 * 1024 * 1024))
}

func fmtDuration(_ seconds: Double) -> String {
    if seconds <= 0 || seconds.isNaN || seconds.isInfinite { return "" }
    let s = Int(seconds.rounded())
    let h = s / 3600
    let m = (s % 3600) / 60
    let r = s % 60
    if h > 0 { return String(format: "%d:%02d:%02d", h, m, r) }
    return String(format: "%d:%02d", m, r)
}

func fmtDateShort(_ ts: Double) -> String {
    if ts <= 0 { return "" }
    let d = Date(timeIntervalSince1970: ts)
    let df = DateFormatter()
    df.locale = Locale(identifier: "zh_CN")
    let cal = Calendar.current
    if cal.isDateInToday(d) {
        df.dateFormat = "HH:mm"
        return "今天 " + df.string(from: d)
    }
    df.dateFormat = cal.isDate(d, equalTo: Date(), toGranularity: .year) ? "MM-dd HH:mm" : "yyyy-MM-dd"
    return df.string(from: d)
}

struct FormatOption: Identifiable, Hashable {
    var id: Int { index }
    let index: Int
    let label: String
    let tag: String
    let res: Int
    let kind: String
    let ext: String
    let size: Int64
    let sizeText: String
    let locked: Bool
    let hdr: Bool
    let vcodec: String
    let fps: Double
    let save: String
    var preview: Bool = false
}

struct GalleryImageItem: Identifiable, Hashable {
    let id: Int
    let thumbURL: String
    let live: Bool
    let originalURL: String
}

struct CollectionInfo: Hashable {
    let kind: String
    let title: String
    let count: Int
    let current: Int
}

struct HistoryHit: Identifiable, Hashable {
    var id: String { "\(quality)|\(uri)" }
    let quality: String
    let uri: String
    let ts: Double
}

@MainActor
final class VideoItem: ObservableObject, Identifiable {
    let id: String
    let url: String
    @Published var state: String // "parsing", "ok", "error", "list"
    @Published var parseNote: String = ""
    @Published var key: String = ""
    @Published var title: String = ""
    @Published var platform: String = ""
    @Published var uploader: String = ""
    @Published var duration: Double = 0
    @Published var thumbURL: String = ""
    @Published var galleryText: String = ""
    @Published var images: [GalleryImageItem] = []
    @Published var pick: String = ""
    @Published var options: [FormatOption] = []
    @Published var selected: Int = 0
    @Published var danmaku: Bool = false
    @Published var subtitleText: String = ""
    @Published var commentCount: Int = 0
    @Published var collection: CollectionInfo?
    @Published var history: [HistoryHit] = []
    @Published var error: String = ""
    @Published var explainBody: String = ""
    @Published var explainAct: String = ""
    @Published var explainDead: Bool = false
    @Published var explainHelp: String = ""
    @Published var latestError: String = ""
    @Published var detail: String = ""
    @Published var logText: String = ""
    @Published var outdated: Bool = false
    @Published var needLogin: Bool = false
    @Published var loginSite: String = ""
    @Published var loginHint: String = ""
    @Published var sheetData: [String: Any]?
    @Published var expandMulti: Bool
    var autoRes: Int?

    init(url: String, state: String = "parsing", expandMulti: Bool = true, autoRes: Int? = nil) {
        self.id = UUID().uuidString
        self.url = url
        self.state = state
        self.expandMulti = expandMulti
        self.autoRes = autoRes
    }
}

@MainActor
final class DownloadTask: ObservableObject, Identifiable {
    static let danmakuSuffix = " [弹幕版]"

    let id: String
    let item: VideoItem
    let optIndex: Int
    let option: FormatOption
    let title: String
    let platform: String
    let cloud: Bool
    let section: (Double, Double)?
    let pick: String

    @Published var status: String = "queued" // queued, running, merging, burning, paused, done, failed, cancelled
    @Published var phase: String = "等待下载…"
    @Published var progress: Double = 0 // 0...1, < 0 indeterminate
    @Published var speedText: String = ""
    @Published var sizeText: String = ""
    @Published var error: String = ""
    @Published var note: String = ""
    @Published var savedRef: String?
    @Published var savedURL: URL?
    @Published var savedPhotoId: String?
    @Published var savedTag: String
    @Published var burned: Bool = false
    @Published var coverSaved: Bool = false
    @Published var heldByNet: Bool = false
    @Published var exemptNet: Bool = false
    var pausedByUser: Bool = false

    private final class CancelBox: @unchecked Sendable {
        private let lock = NSLock()
        private var cancelled = false
        private var callback: DownloadCallback?

        var isCancelled: Bool {
            lock.lock()
            defer { lock.unlock() }
            return cancelled
        }

        func setCallback(_ cb: DownloadCallback?) {
            lock.lock()
            callback = cb
            if cancelled { cb?.cancelled = true }
            lock.unlock()
        }

        func markCancelled() {
            lock.lock()
            cancelled = true
            let cb = callback
            lock.unlock()
            cb?.cancelled = true
        }

        func reset() {
            lock.lock()
            cancelled = false
            callback = nil
            lock.unlock()
        }
    }

    nonisolated private let cancelBox = CancelBox()

    nonisolated var isCancelledFlag: Bool {
        cancelBox.isCancelled
    }

    func setCallback(_ cb: DownloadCallback?) {
        cancelBox.setCallback(cb)
    }

    func markCancelled() {
        cancelBox.markCancelled()
    }

    func resetForRetry() {
        cancelBox.reset()
        status = "queued"
        phase = "等待下载…"
        progress = 0
        speedText = ""
        sizeText = ""
        error = ""
        note = ""
        burned = false
        heldByNet = false
        pausedByUser = false
    }

    var isActive: Bool {
        status == "queued" || status == "running" || status == "merging" || status == "burning"
    }

    init(
        item: VideoItem,
        optIndex: Int,
        option: FormatOption,
        cloud: Bool,
        section: (Double, Double)? = nil,
        pick: String = ""
    ) {
        self.id = UUID().uuidString
        self.item = item
        self.optIndex = optIndex
        self.option = option
        self.title = item.title.isEmpty ? item.url : item.title
        self.platform = item.platform
        self.cloud = cloud
        self.section = section
        self.pick = pick
        let baseTag = option.tag
        if let section {
            self.savedTag = "\(baseTag)] [片段 \(ClipEngine.label(seconds: section.0))-\(ClipEngine.label(seconds: section.1))"
        } else {
            self.savedTag = baseTag
        }
    }
}

private actor AsyncGate {
    private var permits: Int
    private var waiters: [CheckedContinuation<Void, Never>] = []

    init(permits: Int) {
        self.permits = max(1, permits)
    }

    func acquire() async {
        if permits > 0 {
            permits -= 1
            return
        }
        await withCheckedContinuation { cont in
            waiters.append(cont)
        }
    }

    func release() {
        if waiters.isEmpty {
            permits += 1
        } else {
            let next = waiters.removeFirst()
            next.resume()
        }
    }
}

@MainActor
final class DownloadRepo: ObservableObject {
    static let shared = DownloadRepo()

    @Published var tasks: [DownloadTask] = []

    var wantSubs: Bool = true
    var wantCover: Bool = false
    var wantDanmaku: Bool = false
    var danmakuFps: Int = 60
    var danmakuArea: Int = 75
    var danmakuHevc: Bool = true
    var danmakuPreferFps: Bool = false
    var wantCloud: Bool = false
    var saveToPhotos: Bool = true
    var folderMode: String = "platform" // "platform", "uploader", "flat"

    var onMessage: ((String) -> Void)?
    var onDone: ((DownloadTask) -> Void)?

    private let downloadGate = AsyncGate(permits: 2)
    private let burnGate = AsyncGate(permits: 1)
    private var activeWorkers: [String: Task<Void, Never>] = [:]

    private init() {}

    var activeCount: Int {
        tasks.filter { $0.isActive }.count
    }

    func willBurn(_ item: VideoItem, _ optIndex: Int) -> Bool {
        guard wantDanmaku, item.danmaku else { return false }
        guard optIndex >= 0, optIndex < item.options.count else { return false }
        return item.options[optIndex].kind == "video"
    }

    private func workDir(for task: DownloadTask) -> URL {
        StorageManager.cachesURL.appendingPathComponent("dl_\(task.id)", isDirectory: true)
    }

    func enqueue(
        _ item: VideoItem,
        _ optIndex: Int,
        section: (Double, Double)? = nil,
        pick: String? = nil
    ) {
        guard optIndex >= 0, optIndex < item.options.count else { return }
        let opt = item.options[optIndex]
        let task = DownloadTask(
            item: item,
            optIndex: optIndex,
            option: opt,
            cloud: wantCloud,
            section: section,
            pick: pick ?? item.pick
        )
        tasks.insert(task, at: 0)
        if NetGuard.shared.blocked {
            task.status = "paused"
            task.heldByNet = true
            task.phase = "已暂停（等待 Wi-Fi）"
            NetGuard.shared.promptIfBlocked()
            refreshBackgroundState()
            return
        }
        startWorker(for: task)
    }

    func pause(_ task: DownloadTask, byNet: Bool = false) {
        guard task.isActive else { return }
        task.heldByNet = byNet
        task.pausedByUser = !byNet
        task.markCancelled()
        activeWorkers[task.id]?.cancel()
        task.status = "paused"
        task.phase = byNet ? "已暂停（等待 Wi-Fi）" : "已暂停"
        task.speedText = ""
        refreshBackgroundState()
    }

    func resume(_ task: DownloadTask) {
        guard task.status == "paused" || task.status == "failed" || task.status == "cancelled" else { return }
        if NetGuard.shared.blocked && !task.heldByNet {
            task.exemptNet = true
        }
        activeWorkers[task.id]?.cancel()
        task.resetForRetry()
        startWorker(for: task)
    }

    func pauseAll() {
        tasks.filter { $0.status == "running" || $0.status == "queued" }.forEach { pause($0, byNet: false) }
    }

    func resumeAll() {
        let resumable = tasks.filter { $0.status == "paused" }
        guard !resumable.isEmpty else { return }
        if NetGuard.shared.blocked {
            NetGuard.shared.promptIfBlocked()
            return
        }
        resumable.forEach { resume($0) }
    }

    func retry(_ task: DownloadTask) {
        resume(task)
    }

    func cancel(_ task: DownloadTask) {
        task.heldByNet = false
        task.pausedByUser = false
        task.markCancelled()
        activeWorkers[task.id]?.cancel()
        task.status = "cancelled"
        task.phase = "已取消"
        task.speedText = ""
        try? FileManager.default.removeItem(at: workDir(for: task))
        refreshBackgroundState()
    }

    func remove(_ task: DownloadTask) {
        if task.isActive { cancel(task) }
        else { try? FileManager.default.removeItem(at: workDir(for: task)) }
        tasks.removeAll { $0.id == task.id }
        refreshBackgroundState()
    }

    func clearFinished() {
        let dead = tasks.filter { !$0.isActive && $0.status != "paused" }
        dead.forEach { try? FileManager.default.removeItem(at: workDir(for: $0)) }
        tasks.removeAll { !$0.isActive && $0.status != "paused" }
        refreshBackgroundState()
    }

    private func startWorker(for task: DownloadTask) {
        refreshBackgroundState()
        let worker = Task { [weak self] in
            guard let self else { return }
            await self.runTask(task)
        }
        activeWorkers[task.id] = worker
    }

    private func refreshBackgroundState() {
        BackgroundKeeper.shared.updateActiveState(
            hasActiveWork: activeCount > 0 || PanEngine.shared.activeCount > 0 || NetGuard.shared.holding,
            keepAwake: activeCount > 0 || PanEngine.shared.activeCount > 0
        )
    }

    private func runTask(_ task: DownloadTask) async {
        await downloadGate.acquire()
        var gateHeld = true
        let releaseGate: () -> Void = { [weak self] in
            guard gateHeld, let self else { return }
            gateHeld = false
            Task { await self.downloadGate.release() }
        }
        defer { releaseGate() }

        if task.isCancelledFlag || Task.isCancelled {
            if task.status != "paused" {
                task.status = "cancelled"
                task.phase = "已取消"
            }
            refreshBackgroundState()
            return
        }

        task.status = "running"
        task.phase = "正在连接…"
        if task.progress < 0 { task.progress = 0 }
        refreshBackgroundState()

        let wDir = workDir(for: task)
        try? FileManager.default.createDirectory(at: wDir, withIntermediateDirectories: true)
        defer {
            if task.status != "paused" {
                try? FileManager.default.removeItem(at: wDir)
            }
            activeWorkers.removeValue(forKey: task.id)
        }

        let key = task.item.key
        let optIndex = task.optIndex
        let durationNow = task.item.duration
        let sectionNow = task.section
        let pickNow = task.pick
        let wantSubsNow = wantSubs
        let wantCoverNow = wantCover
        let shouldBurn = willBurn(task.item, optIndex)
        let fpsNow = danmakuFps
        let areaNow = danmakuArea
        let hevcNow = danmakuHevc
        let preferFpsNow = danmakuPreferFps
        let titleNow = task.title
        let platformNow = task.platform
        let uploaderNow = task.item.uploader
        let folderModeNow = folderMode
        let savePhotosNow = saveToPhotos
        let tagNow = task.savedTag.isEmpty ? task.option.tag : task.savedTag

        do {
            let cb = DownloadCallback { [weak task] done, total, speed, stage in
                Task { @MainActor in
                    guard let task, !task.isCancelledFlag else { return }
                    if total > 0 {
                        task.progress = min(1.0, max(0.0, Double(done) / Double(total)))
                        let dl = fmtSize(done).isEmpty ? "0 B" : fmtSize(done)
                        task.sizeText = "\(dl) / \(fmtSize(total))"
                    } else if done > 0 {
                        task.progress = -1
                        task.sizeText = fmtSize(done)
                    }
                    if speed > 0 { task.speedText = "\(fmtSize(speed))/s" }
                    if !stage.isEmpty {
                        task.phase = stage
                    } else if task.progress >= 0 {
                        task.phase = "下载中 \(Int(task.progress * 100))%"
                    } else {
                        task.phase = "正在下载…"
                    }
                }
            }
            task.setCallback(cb)
            defer { task.setCallback(nil) }

            let dlRes: [String: Any]
            if let sec = sectionNow {
                dlRes = await ClipEngine.download(
                    key: key,
                    optionIndex: optIndex,
                    duration: durationNow,
                    from: sec.0,
                    to: sec.1,
                    workDir: wDir,
                    callback: cb
                )
            } else {
                dlRes = await withCheckedContinuation { cont in
                    DispatchQueue.global(qos: .userInitiated).async {
                        let res = PyBridge.shared.download(
                            key: key,
                            index: optIndex,
                            outDir: wDir.path,
                            callback: cb,
                            wantSubs: wantSubsNow,
                            pick: pickNow
                        )
                        cont.resume(returning: res)
                    }
                }
            }

            // 下载阶段结束，立即释放下载并发名额（合并/提取音频/弹幕合成/保存到相册不再占着排队名额）
            releaseGate()

            if task.isCancelledFlag || (dlRes["cancelled"] as? Bool) == true {
                if task.status != "paused" {
                    task.status = "cancelled"
                    task.phase = "已取消"
                }
                refreshBackgroundState()
                return
            }

            if (dlRes["restart"] as? Bool) == true {
                try? FileManager.default.removeItem(at: wDir)
            }
            if let err = dlRes["error"] as? String, !err.isEmpty {
                throw NSError(domain: "DownloadRepo", code: 1, userInfo: [NSLocalizedDescriptionKey: err])
            }

            if let actualTag = dlRes["tag"] as? String, !actualTag.isEmpty {
                task.savedTag = actualTag
            }
            if let n = dlRes["note"] as? String, !n.isEmpty {
                task.note = n
            }

            let subfolder = makeSubfolder(mode: folderModeNow, platform: platformNow, uploader: uploaderNow)
            let files = (dlRes["files"] as? [String]) ?? []
            let isGallery = (dlRes["gallery"] as? Bool) ?? false

            if isGallery && !files.isEmpty {
                task.phase = "正在保存图文…"
                task.progress = 1.0
                var firstSaved: (url: URL, storedRef: String)?
                var totalBytes: Int64 = 0
                var firstPhotoId: String?

                let galleryMotion = (dlRes["gallery_motion"] as? Bool) ?? false
                let motionPairs = (dlRes["motion_pairs"] as? [[String]]) ?? []
                var pairedPaths: Set<String> = []
                if galleryMotion && savePhotosNow {
                    for pair in motionPairs where pair.count >= 2 {
                        let imgPath = pair[0]
                        let vidPath = pair[1]
                        if FileManager.default.fileExists(atPath: imgPath),
                           FileManager.default.fileExists(atPath: vidPath) {
                            pairedPaths.insert(imgPath)
                            pairedPaths.insert(vidPath)
                            if let pid = try? await StorageManager.saveLivePhotoToPhotos(
                                imageURL: URL(fileURLWithPath: imgPath),
                                videoURL: URL(fileURLWithPath: vidPath)
                            ), firstPhotoId == nil {
                                firstPhotoId = pid
                            }
                        }
                    }
                }

                for fPath in files where FileManager.default.fileExists(atPath: fPath) {
                    let srcURL = URL(fileURLWithPath: fPath)
                    let targetName = await Task.detached {
                        PyBridge.shared.galleryName(key: key, name: srcURL.lastPathComponent)
                    }.value
                    let saved = try StorageManager.saveToDownloads(from: srcURL, filename: targetName, subfolder: subfolder)
                    if firstSaved == nil { firstSaved = saved }
                    let fSize = (try? FileManager.default.attributesOfItem(atPath: saved.url.path)[.size] as? NSNumber)?.int64Value ?? 0
                    totalBytes += fSize
                    if savePhotosNow && !pairedPaths.contains(fPath) {
                        let fExt = saved.url.pathExtension.lowercased()
                        let isVid = StorageManager.isVideoExtension(fExt)
                        let isImg = ["jpg", "jpeg", "png", "webp", "heic", "gif"].contains(fExt)
                        if (isVid || isImg), let pid = try? await StorageManager.saveMediaToPhotos(fileURL: saved.url, isVideo: isVid), firstPhotoId == nil {
                            firstPhotoId = pid
                        }
                    }
                }

                guard let primary = firstSaved else {
                    throw NSError(domain: "DownloadRepo", code: 2, userInfo: [NSLocalizedDescriptionKey: "图文文件保存失败"])
                }

                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    DispatchQueue.global(qos: .userInitiated).async {
                        PyBridge.shared.historyAdd(
                            key: key,
                            index: optIndex,
                            uri: primary.storedRef,
                            size: totalBytes,
                            suffix: ""
                        )
                        cont.resume()
                    }
                }

                task.burned = false
                task.savedRef = primary.storedRef
                task.savedURL = primary.url
                task.savedPhotoId = firstPhotoId
                task.sizeText = fmtSize(totalBytes)
                task.speedText = ""
                task.progress = 1.0
                task.status = "done"
                task.phase = "已保存 \(files.count) 个文件"
                BackgroundKeeper.shared.notifyDone(title: titleNow, detail: task.phase)
                onDone?(task)
                refreshBackgroundState()
                return
            }

            // Locate downloaded video/audio file(s)
            var mediaURL: URL
            if files.count >= 2 {
                task.status = "merging"
                task.phase = "正在合并音视频…"
                task.progress = -1
                task.speedText = ""
                let mergedURL = wDir.appendingPathComponent("merged.mp4")
                try await MediaMuxer.merge(
                    video: URL(fileURLWithPath: files[0]),
                    audio: URL(fileURLWithPath: files[1]),
                    output: mergedURL,
                    onProgress: { [weak task] p, eta in
                        Task { @MainActor in
                            task?.progress = p
                            let pct = Int((p * 100).rounded())
                            task?.phase = eta.isEmpty ? "正在合并音视频 \(pct)%" : "正在合并音视频 \(pct)% · \(eta)"
                        }
                    },
                    isCancelled: { task.isCancelledFlag }
                )
                mediaURL = mergedURL
            } else if files.count == 1 && !files[0].isEmpty {
                mediaURL = URL(fileURLWithPath: files[0])
            } else {
                throw NSError(domain: "DownloadRepo", code: 2, userInfo: [NSLocalizedDescriptionKey: "下载完成但找不到输出文件"])
            }

            if task.isCancelledFlag {
                if task.status != "paused" {
                    task.status = "cancelled"
                    task.phase = "已取消"
                }
                refreshBackgroundState()
                return
            }

            if MediaMuxer.isMpegTs(mediaURL) {
                task.status = "merging"
                task.phase = "正在转为 MP4…"
                task.progress = -1
                let remuxedURL = wDir.appendingPathComponent("remuxed.mp4")
                try await Task.detached(priority: .userInitiated) {
                    try MediaMuxer.remuxTsToMp4(input: mediaURL, output: remuxedURL, isCancelled: { task.isCancelledFlag })
                }.value
                mediaURL = remuxedURL
            }

            if (dlRes["extractAudio"] as? Bool) == true {
                task.status = "merging"
                task.phase = "正在提取音频…"
                task.progress = 0
                task.speedText = ""
                let audioOut = wDir.appendingPathComponent("audio.m4a")
                try await MediaMuxer.extractAudio(
                    input: mediaURL,
                    output: audioOut,
                    onProgress: { [weak task] p, eta in
                        Task { @MainActor in
                            task?.progress = p
                            let pct = Int((p * 100).rounded())
                            task?.phase = eta.isEmpty ? "正在提取音频 \(pct)%" : "正在提取音频 \(pct)% · \(eta)"
                        }
                    },
                    isCancelled: { task.isCancelledFlag }
                )
                mediaURL = audioOut
            }

            if let gifLimitNum = dlRes["gif"] as? NSNumber {
                task.status = "merging"
                task.phase = "正在转为 GIF 动图…"
                task.progress = -1
                task.speedText = ""
                let gifOut = wDir.appendingPathComponent("out.gif")
                let gifRes = try await GifMaker.make(
                    src: mediaURL,
                    out: gifOut,
                    limit: gifLimitNum.int64Value,
                    isCancelled: { task.isCancelledFlag }
                )
                mediaURL = gifOut
                if !gifRes.note.isEmpty {
                    task.note = task.note.isEmpty ? gifRes.note : "\(task.note)；\(gifRes.note)"
                }
            }

            var didBurn = false
            if shouldBurn {
                task.status = "burning"
                task.phase = "正在获取弹幕…"
                task.progress = 0
                task.speedText = ""

                let dmRes: [String: Any] = await withCheckedContinuation { cont in
                    DispatchQueue.global(qos: .userInitiated).async {
                        cont.resume(returning: PyBridge.shared.danmakuPrepare(
                            key: key,
                            index: optIndex,
                            outDir: wDir.path,
                            start: sectionNow?.0 ?? 0,
                            end: sectionNow?.1 ?? 0,
                            area: areaNow
                        ))
                    }
                }

                if task.isCancelledFlag {
                    if task.status != "paused" {
                        task.status = "cancelled"
                        task.phase = "已取消"
                    }
                    refreshBackgroundState()
                    return
                }

                let layoutPath = (dmRes["layout"] as? String)
                    ?? (dmRes["json"] as? String)
                    ?? (dmRes["path"] as? String)
                    ?? wDir.appendingPathComponent("danmaku.json").path

                if FileManager.default.fileExists(atPath: layoutPath),
                   let layout = try? DanmakuBurner.Layout.load(from: URL(fileURLWithPath: layoutPath)),
                   !layout.items.isEmpty {
                    let srcSize = (try? FileManager.default.attributesOfItem(atPath: mediaURL.path)[.size] as? NSNumber)?.int64Value ?? 0
                    let burnedURL = wDir.appendingPathComponent("burned.mp4")
                    await burnGate.acquire()
                    defer { Task { await self.burnGate.release() } }
                    do {
                        _ = try await DanmakuBurner.burn(
                            input: mediaURL,
                            output: burnedURL,
                            layout: layout,
                            sourceVideoBytes: srcSize,
                            wantFps: fpsNow,
                            allowHevc: hevcNow,
                            preferFps: preferFpsNow,
                            onPlan: { [weak task] plan in
                                Task { @MainActor in
                                    task?.phase = "正在生成弹幕版（\(plan.fps) 帧）…"
                                }
                            },
                            onProgress: { [weak task] pct in
                                Task { @MainActor in
                                    task?.progress = Double(pct) / 100.0
                                    task?.phase = "正在生成弹幕版 \(pct)%"
                                }
                            },
                            isCancelled: { task.isCancelledFlag }
                        )
                        if !task.isCancelledFlag && FileManager.default.fileExists(atPath: burnedURL.path) {
                            mediaURL = burnedURL
                            didBurn = true
                        }
                    } catch {
                        if task.isCancelledFlag {
                            if task.status != "paused" {
                                task.status = "cancelled"
                                task.phase = "已取消"
                            }
                            refreshBackgroundState()
                            return
                        }
                        onMessage?("弹幕版生成失败（\(error.localizedDescription)），已保留原视频")
                    }
                }
            }

            if task.isCancelledFlag {
                if task.status != "paused" {
                    task.status = "cancelled"
                    task.phase = "已取消"
                }
                refreshBackgroundState()
                return
            }

            task.phase = "正在保存…"
            task.progress = 1.0
            let ext = mediaURL.pathExtension.isEmpty ? (task.option.ext.isEmpty ? "mp4" : task.option.ext) : mediaURL.pathExtension
            let cleanTitle = StorageManager.safeName(titleNow, maxLen: 80)
            let tagPart = tagNow.isEmpty ? "" : " [\(StorageManager.safeName(tagNow, maxLen: 24))]"
            let burnPart = didBurn ? DownloadTask.danmakuSuffix : ""
            let finalName = "\(cleanTitle)\(tagPart)\(burnPart).\(ext)"

            let saved = try StorageManager.saveToDownloads(from: mediaURL, filename: finalName, subfolder: subfolder)
            let finalSize = (try? FileManager.default.attributesOfItem(atPath: saved.url.path)[.size] as? NSNumber)?.int64Value ?? 0
            let baseStem = (saved.url.lastPathComponent as NSString).deletingPathExtension

            // Save subtitles next to video
            let rawSubDicts = (dlRes["subs"] as? [[String: Any]]) ?? (dlRes["subtitles"] as? [[String: Any]]) ?? []
            let subPaths: [String] = rawSubDicts.compactMap { $0["path"] as? String }
                + (dlRes["subtitles"] as? [String] ?? dlRes["subs"] as? [String] ?? [])
            let subsSubfolder = subfolder.isEmpty ? StorageManager.subsFolder : "\(subfolder)/\(StorageManager.subsFolder)"
            for sp in subPaths where !sp.isEmpty && FileManager.default.fileExists(atPath: sp) {
                let sURL = URL(fileURLWithPath: sp)
                let sExt = sURL.pathExtension.isEmpty ? "srt" : sURL.pathExtension
                let langPart = sURL.deletingPathExtension().lastPathComponent
                let suffix = langPart.contains(".") ? "." + langPart.components(separatedBy: ".").last! : ""
                let subName = "\(baseStem)\(suffix).\(sExt)"
                _ = try? StorageManager.saveToDownloads(from: sURL, filename: subName, subfolder: subsSubfolder)
            }

            // Optional cover file alongside video
            if wantCoverNow {
                _ = await saveCover(item: task.item, title: baseStem, workDir: wDir, subfolder: subfolder, toPhotos: false)
                task.coverSaved = true
            }

            // Optionally copy media to iOS Photos Library ("链接解析下载器" album)
            var photoId: String?
            if savePhotosNow {
                if ext.lowercased() == "gif" {
                    photoId = try? await StorageManager.saveGifToPhotos(fileURL: saved.url)
                } else {
                    let isVid = StorageManager.isVideoExtension(ext)
                    let isImg = ["jpg", "jpeg", "png", "webp", "heic"].contains(ext.lowercased())
                    if isVid || isImg {
                        photoId = try? await StorageManager.saveMediaToPhotos(fileURL: saved.url, isVideo: isVid)
                    }
                }
            }

            // Record history
            await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                DispatchQueue.global(qos: .userInitiated).async {
                    PyBridge.shared.historyAdd(
                        key: key,
                        index: optIndex,
                        uri: saved.storedRef,
                        size: finalSize,
                        suffix: didBurn ? DownloadTask.danmakuSuffix : ""
                    )
                    cont.resume()
                }
            }

            task.burned = didBurn
            task.savedRef = saved.storedRef
            task.savedURL = saved.url
            task.savedPhotoId = photoId
            task.sizeText = fmtSize(finalSize)
            task.speedText = ""
            task.progress = 1.0
            task.status = "done"
            task.phase = didBurn ? "弹幕版已完成" : "已完成"

            BackgroundKeeper.shared.notifyDone(title: titleNow, detail: task.phase)
            onDone?(task)
            refreshBackgroundState()
        } catch {
            if task.status == "paused" {
                refreshBackgroundState()
                return
            }
            if task.isCancelledFlag || Task.isCancelled {
                task.status = "cancelled"
                task.phase = "已取消"
            } else {
                let msg = error.localizedDescription
                task.status = "failed"
                task.error = msg
                task.phase = "失败"
                task.speedText = ""
                BackgroundKeeper.shared.notifyFailed(title: titleNow, error: msg)
                onMessage?("下载失败（\(titleNow.prefix(16))）：\(msg)")
            }
            refreshBackgroundState()
        }
    }

    private func makeSubfolder(mode: String, platform: String, uploader: String) -> String {
        let p = StorageManager.safeName(platform.isEmpty ? "视频" : platform, maxLen: 40)
        switch mode {
        case "flat":
            return ""
        case "uploader":
            let u = StorageManager.safeName(uploader, maxLen: 40)
            return u.isEmpty ? p : "\(p)/\(u)"
        default:
            return p
        }
    }

    @discardableResult
    func saveCover(item: VideoItem, title: String, workDir: URL, subfolder: String = "", toPhotos: Bool = true) async -> Bool {
        if item.key.isEmpty { return false }
        let res: [String: Any] = await withCheckedContinuation { cont in
            DispatchQueue.global(qos: .userInitiated).async {
                cont.resume(returning: PyBridge.shared.cover(key: item.key, outDir: workDir.path))
            }
        }
        let path = (res["filepath"] as? String) ?? (res["path"] as? String) ?? ""
        guard !path.isEmpty, FileManager.default.fileExists(atPath: path) else { return false }
        let fileURL = URL(fileURLWithPath: path)
        if toPhotos, let data = try? Data(contentsOf: fileURL), let img = UIImage(data: data) {
            if (try? await StorageManager.saveImageToPhotos(img)) != nil {
                return true
            }
        }
        let ext = fileURL.pathExtension.isEmpty ? "jpg" : fileURL.pathExtension
        let name = "\(StorageManager.safeName(title, maxLen: 80)).\(ext)"
        return (try? StorageManager.saveToDownloads(from: fileURL, filename: name, subfolder: subfolder.isEmpty ? "封面" : subfolder)) != nil
    }
}
