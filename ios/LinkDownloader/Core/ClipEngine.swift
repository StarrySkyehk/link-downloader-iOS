import AVFoundation
import Foundation
import UniformTypeIdentifiers

/// 只下载视频里的一段：利用 AVAssetResourceLoaderDelegate + Python HTTP RangeReader（直链）
/// 或裁剪后的 HLS / DASH 分片（m3u8/mpd），再用系统 AVAssetExportSession Passthrough 无损裁剪。
/// 当服务器不支持区间请求时，自动回退到「先下载整个再裁剪」。
enum ClipEngine {
    static func label(seconds: Double) -> String {
        let s = max(0, Int(seconds))
        if s >= 3600 {
            return String(format: "%dh%02dm%02ds", s / 3600, (s % 3600) / 60, s % 60)
        }
        return String(format: "%dm%02ds", s / 60, s % 60)
    }

    static func clock(seconds: Double) -> String {
        let s = max(0, Int(seconds))
        if s >= 3600 {
            return String(format: "%d:%02d:%02d", s / 3600, (s % 3600) / 60, s % 60)
        }
        return String(format: "%d:%02d", s / 60, s % 60)
    }

    static func download(
        key: String,
        optionIndex: Int,
        duration: Double,
        from: Double,
        to: Double,
        workDir: URL,
        callback: DownloadCallback
    ) async -> [String: Any] {
        let clipDir = workDir.appendingPathComponent("clip", isDirectory: true)
        try? FileManager.default.createDirectory(at: clipDir, withIntermediateDirectories: true)

        callback.onRetry = { msg in
            callback.onProgress(0, 0, 0, msg)
        }

        let prep = await Task.detached(priority: .userInitiated) {
            PyBridge.shared.clipPrepare(
                key: key,
                index: optionIndex,
                start: from,
                end: to,
                outDir: clipDir.path,
                callback: callback
            )
        }.value

        if let err = prep["error"] as? String {
            let cancelled = (prep["cancelled"] as? Bool) ?? false
            let whole = (prep["whole"] as? Bool) ?? false
            if cancelled || !whole {
                return prep
            }
            return await downloadWholeAndCut(
                key: key,
                optionIndex: optionIndex,
                from: from,
                to: to,
                workDir: workDir,
                callback: callback
            )
        }

        let streams = (prep["streams"] as? [[String: Any]]) ?? []
        let ext = (prep["ext"] as? String) ?? "mp4"
        let outFile = workDir.appendingPathComponent("clip.\(ext)")
        var loaders: [RemoteStreamLoader] = []
        var idsToClose: [Int] = []
        let meter = ClipMeter(callback: callback)
        callback.onRetry = { meter.retry($0) }

        defer {
            for id in idsToClose {
                PyBridge.shared.clipClose(id: id)
            }
        }

        do {
            let share: Double = {
                let totalDur = max(duration, to - from, 1.0)
                return min(1.0, max(0.02, (to - from) / totalDur))
            }()
            var totalPlannedBytes: Int64 = 0
            for s in streams {
                if let sz = (s["size"] as? NSNumber)?.int64Value, sz > 0 {
                    totalPlannedBytes += Int64(Double(sz) * share * 1.15)
                }
            }
            meter.setTotal(totalPlannedBytes)

            var partFiles: [(kind: String, url: URL)] = []
            for (idx, s) in streams.enumerated() {
                if callback.cancelled { throw MediaMuxer.MuxError.cancelled }
                let kind = (s["kind"] as? String) ?? "both"

                if let sid = (s["id"] as? NSNumber)?.intValue {
                    idsToClose.append(sid)
                    let size = (s["size"] as? NSNumber)?.int64Value ?? 0
                    let cacheFile = clipDir.appendingPathComponent("s\(idx)-\(size).bin")
                    let loader = RemoteStreamLoader(
                        streamId: sid,
                        totalSize: size,
                        cacheURL: cacheFile,
                        isCancelled: { callback.cancelled },
                        onBytes: { delta in meter.add(delta) }
                    )
                    loaders.append(loader)

                    let schemeURL = URL(string: "vdclip://stream/\(sid)/\(idx).\(kind == "audio" ? "m4a" : "mp4")")!
                    let asset = AVURLAsset(url: schemeURL)
                    asset.resourceLoader.setDelegate(loader, queue: loader.queue)

                    let partURL = clipDir.appendingPathComponent("part_\(idx).\(kind == "audio" ? "m4a" : "mp4")")
                    let range = CMTimeRange(
                        start: CMTime(seconds: from, preferredTimescale: 600),
                        end: CMTime(seconds: to, preferredTimescale: 600)
                    )
                    let labelMsg = streams.count > 1 ? (kind == "audio" ? "裁剪音频" : "裁剪视频") : "下载并裁剪片段"
                    meter.stage(labelMsg)
                    try await MediaMuxer.trimMedia(asset: asset, output: partURL, timeRange: range) { callback.cancelled }
                    if let loaderErr = loader.lastError {
                        throw loaderErr
                    }
                    partFiles.append((kind: kind, url: partURL))
                } else if let path = s["path"] as? String {
                    let offset = (s["offset"] as? NSNumber)?.doubleValue ?? 0.0
                    var srcURL = URL(fileURLWithPath: path)
                    if MediaMuxer.isMpegTs(srcURL) {
                        let remuxURL = URL(fileURLWithPath: path + ".remux.mp4")
                        try await MediaMuxer.remuxTs(input: srcURL, output: remuxURL, audioOnly: kind == "audio") {
                            callback.cancelled
                        }
                        srcURL = remuxURL
                    }
                    let asset = AVURLAsset(url: srcURL, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
                    let localFrom = max(0, from - offset)
                    let localTo = max(localFrom + 0.1, to - offset)
                    let partURL = clipDir.appendingPathComponent("part_\(idx).\(kind == "audio" ? "m4a" : "mp4")")
                    try await MediaMuxer.trimMedia(
                        asset: asset,
                        output: partURL,
                        timeRange: CMTimeRange(
                            start: CMTime(seconds: localFrom, preferredTimescale: 600),
                            end: CMTime(seconds: localTo, preferredTimescale: 600)
                        )
                    ) { callback.cancelled }
                    partFiles.append((kind: kind, url: partURL))
                }
            }

            if callback.cancelled { throw MediaMuxer.MuxError.cancelled }

            if partFiles.count == 2 {
                let vURL = partFiles.first(where: { $0.kind == "video" })?.url ?? partFiles[0].url
                let aURL = partFiles.first(where: { $0.kind == "audio" })?.url ?? partFiles[1].url
                callback.onProgress(meter.done, max(meter.done, meter.total), 0, "合并音视频片段")
                try await MediaMuxer.merge(video: vURL, audio: aURL, output: outFile) { callback.cancelled }
            } else if let only = partFiles.first {
                try? FileManager.default.removeItem(at: outFile)
                try FileManager.default.moveItem(at: only.url, to: outFile)
            } else {
                throw MediaMuxer.MuxError.exportFailed("没有生成视频片段")
            }

            return buildResult(prep: prep, outFile: outFile, from: from, to: to)
        } catch {
            if callback.cancelled || isCancelError(error) {
                return ["error": "已取消", "cancelled": true]
            }
            for loader in loaders where loader.lastError != nil {
                let errRes = PyBridge.shared.clipError(id: loader.streamId)
                if let eMsg = errRes["error"] as? String, !eMsg.isEmpty {
                    let whole = (errRes["whole"] as? Bool) ?? false
                    if !whole { return errRes }
                }
            }
            // 回退到整个下载再剪
            return await downloadWholeAndCut(
                key: key,
                optionIndex: optionIndex,
                from: from,
                to: to,
                workDir: workDir,
                callback: callback
            )
        }
    }

    private static func downloadWholeAndCut(
        key: String,
        optionIndex: Int,
        from: Double,
        to: Double,
        workDir: URL,
        callback: DownloadCallback
    ) async -> [String: Any] {
        callback.prefix = "先下整个视频"
        callback.onRetry = nil
        let dl = await Task.detached(priority: .userInitiated) {
            PyBridge.shared.download(key: key, index: optionIndex, outDir: workDir.path, callback: callback, wantSubs: false)
        }.value
        if dl["error"] != nil {
            return dl
        }
        let files = (dl["files"] as? [String]) ?? []
        let ext = (dl["ext"] as? String) ?? "mp4"
        let outExt = ["m4a", "mp3", "mov", "mp4"].contains(ext) ? ext : "mp4"
        let outFile = workDir.appendingPathComponent("clip.\(outExt)")

        do {
            var sourceURL: URL
            if files.count >= 2 {
                let merged = workDir.appendingPathComponent("whole_merged.mp4")
                var vURL = URL(fileURLWithPath: files[0])
                var aURL = URL(fileURLWithPath: files[1])
                if MediaMuxer.isMpegTs(vURL) {
                    let remuxV = URL(fileURLWithPath: files[0] + ".remux.mp4")
                    try await MediaMuxer.remuxTs(input: vURL, output: remuxV, audioOnly: false) { callback.cancelled }
                    vURL = remuxV
                }
                if MediaMuxer.isMpegTs(aURL) {
                    let remuxA = URL(fileURLWithPath: files[1] + ".remux.m4a")
                    try await MediaMuxer.remuxTs(input: aURL, output: remuxA, audioOnly: true) { callback.cancelled }
                    aURL = remuxA
                }
                try await MediaMuxer.merge(video: vURL, audio: aURL, output: merged) { callback.cancelled }
                sourceURL = merged
            } else if let first = files.first {
                sourceURL = URL(fileURLWithPath: first)
                if MediaMuxer.isMpegTs(sourceURL) {
                    let remuxed = URL(fileURLWithPath: first + ".remux.mp4")
                    try await MediaMuxer.remuxTs(input: sourceURL, output: remuxed, audioOnly: false) { callback.cancelled }
                    sourceURL = remuxed
                }
            } else {
                return ["error": "没有可裁剪的视频文件"]
            }

            let asset = AVURLAsset(url: sourceURL, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
            callback.prefix = ""
            callback.onProgress(0, 0, 0, "正在裁剪片段")
            try await MediaMuxer.trimMedia(
                asset: asset,
                output: outFile,
                timeRange: CMTimeRange(
                    start: CMTime(seconds: from, preferredTimescale: 600),
                    end: CMTime(seconds: to, preferredTimescale: 600)
                )
            ) { callback.cancelled }

            var out = dl
            let baseTag = (dl["tag"] as? String) ?? ""
            out["tag"] = "\(baseTag)] [片段 \(label(seconds: from))-\(label(seconds: to))"
            return buildResult(prep: out, outFile: outFile, from: from, to: to)
        } catch {
            if callback.cancelled || isCancelError(error) {
                return ["error": "已取消", "cancelled": true]
            }
            return ["error": "这个视频没法只剪一段：\(error.localizedDescription)"]
        }
    }

    private static func buildResult(prep: [String: Any], outFile: URL, from: Double, to: Double) -> [String: Any] {
        var res = prep
        res["files"] = [outFile.path]
        res["ext"] = outFile.pathExtension
        res["start"] = from
        res["end"] = to
        res["subs"] = []
        return res
    }

    private static func isCancelError(_ e: Error) -> Bool {
        if let m = e as? MediaMuxer.MuxError, case .cancelled = m { return true }
        return false
    }
}

// MARK: - Progress Meter

private final class ClipMeter: @unchecked Sendable {
    private let lock = NSLock()
    private let callback: DownloadCallback
    private let startTime = Date()
    private var _done: Int64 = 0
    private var _total: Int64 = 0
    private var _stage: String = "准备读取片段"
    private var lastReport = Date.distantPast

    init(callback: DownloadCallback) {
        self.callback = callback
    }

    var done: Int64 { lock.lock(); defer { lock.unlock() }; return _done }
    var total: Int64 { lock.lock(); defer { lock.unlock() }; return _total }

    func setTotal(_ t: Int64) {
        lock.lock()
        _total = max(t, _done)
        lock.unlock()
    }

    func stage(_ s: String) {
        lock.lock()
        _stage = s
        let d = _done
        let t = _total
        lock.unlock()
        callback.onProgress(d, t, 0, s)
    }

    func retry(_ msg: String) {
        lock.lock()
        let d = _done
        let t = _total
        lock.unlock()
        callback.onProgress(d, t, 0, msg)
    }

    func add(_ bytes: Int64) {
        lock.lock()
        _done += bytes
        let now = Date()
        guard now.timeIntervalSince(lastReport) >= 0.25 else {
            lock.unlock()
            return
        }
        lastReport = now
        let d = _done
        let t = max(_total, d)
        let elapsed = max(0.3, now.timeIntervalSince(startTime))
        let speed = Int64(Double(d) / elapsed)
        let st = _stage
        lock.unlock()
        callback.onProgress(d, t, speed, st)
    }
}

// MARK: - Sparse HTTP Range AVAssetResourceLoaderDelegate

private final class RemoteStreamLoader: NSObject, AVAssetResourceLoaderDelegate, @unchecked Sendable {
    let streamId: Int
    let totalSize: Int64
    let queue = DispatchQueue(label: "com.videodl.ios.clip.loader", qos: .userInitiated)
    private let cacheURL: URL
    private let isCancelled: () -> Bool
    private let onBytes: (Int64) -> Void
    private var handle: FileHandle?
    private(set) var lastError: Error?

    init(
        streamId: Int,
        totalSize: Int64,
        cacheURL: URL,
        isCancelled: @escaping () -> Bool,
        onBytes: @escaping (Int64) -> Void
    ) {
        self.streamId = streamId
        self.totalSize = totalSize
        self.cacheURL = cacheURL
        self.isCancelled = isCancelled
        self.onBytes = onBytes
        super.init()
        if !FileManager.default.fileExists(atPath: cacheURL.path) {
            FileManager.default.createFile(atPath: cacheURL.path, contents: nil)
        }
        self.handle = try? FileHandle(forUpdating: cacheURL)
    }

    deinit {
        try? handle?.close()
    }

    func resourceLoader(
        _ resourceLoader: AVAssetResourceLoader,
        shouldWaitForLoadingOfRequestedResource loadingRequest: AVAssetResourceLoadingRequest
    ) -> Bool {
        if let contentInfo = loadingRequest.contentInformationRequest {
            contentInfo.contentType = UTType.mpeg4Movie.identifier
            contentInfo.contentLength = totalSize
            contentInfo.isByteRangeAccessSupported = true
        }

        guard let dataReq = loadingRequest.dataRequest else {
            loadingRequest.finishLoading()
            return true
        }

        if isCancelled() {
            loadingRequest.finishLoading(with: MediaMuxer.MuxError.cancelled)
            return true
        }

        let reqOffset = dataReq.requestedOffset
        let reqLength = Int64(dataReq.requestedLength)
        let maxAvail = max(0, totalSize - reqOffset)
        let toRead = min(reqLength, maxAvail)
        if toRead <= 0 {
            loadingRequest.finishLoading()
            return true
        }

        // 分小块调用 PyBridge.clipRead（单次 <= 512 KB）以免 base64 内存峰值过高并及时响应取消
        let chunkSize: Int64 = 512 * 1024
        var cursor: Int64 = reqOffset
        let targetEnd = reqOffset + toRead

        while cursor < targetEnd {
            if isCancelled() {
                loadingRequest.finishLoading(with: MediaMuxer.MuxError.cancelled)
                return true
            }
            let stepEnd = min(targetEnd, cursor + chunkSize)
            do {
                let data = try PyBridge.shared.clipRead(id: streamId, start: cursor, end: stepEnd)
                if data.isEmpty { break }
                dataReq.respond(with: data)
                onBytes(Int64(data.count))
                cursor += Int64(data.count)
            } catch {
                lastError = error
                loadingRequest.finishLoading(with: error)
                return true
            }
        }
        loadingRequest.finishLoading()
        return true
    }
}
