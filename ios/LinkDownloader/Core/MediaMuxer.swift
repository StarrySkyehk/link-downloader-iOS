import AVFoundation
import CoreMedia
import Foundation

/// 用系统 AVFoundation 无损合并音视频（不重新编码），以及把 HLS 的 MPEG-TS 重新封装成标准 MP4。
enum MediaMuxer {
    enum MuxError: LocalizedError {
        case cancelled
        case missingTrack(String)
        case exportFailed(String)
        case unsupportedTs(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "已取消"
            case .missingTrack(let msg): return msg
            case .exportFailed(let msg): return msg
            case .unsupportedTs(let msg): return msg
            }
        }
    }

    static func etaText(progress: Double, elapsed: TimeInterval) -> String {
        guard progress >= 0.03, progress < 0.99, elapsed >= 1.5 else { return "" }
        let remain = max(0, elapsed * (1.0 - progress) / progress)
        if remain < 1 { return "" }
        if remain < 60 { return "约剩 \(Int(remain.rounded())) 秒" }
        let mins = Int((remain / 60).rounded())
        return "约剩 \(mins) 分钟"
    }

    static func merge(
        video: URL,
        audio: URL,
        output: URL,
        onProgress: ((Double, String) -> Void)? = nil,
        isCancelled: @escaping () -> Bool
    ) async throws {
        try? FileManager.default.removeItem(at: output)
        let composition = AVMutableComposition()
        let vAsset = AVURLAsset(url: video, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        let aAsset = AVURLAsset(url: audio, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])

        let vTracks = try await vAsset.loadTracks(withMediaType: .video)
        guard let vSrc = vTracks.first else {
            throw MuxError.missingTrack("\(video.lastPathComponent) 里没有找到视频轨道")
        }
        let aTracks = try await aAsset.loadTracks(withMediaType: .audio)
        guard let aSrc = aTracks.first else {
            throw MuxError.missingTrack("\(audio.lastPathComponent) 里没有找到音频轨道")
        }

        let vDur = try await vAsset.load(.duration)
        let aDur = try await aAsset.load(.duration)
        let vTrans = try await vSrc.load(.preferredTransform)

        guard let vDst = composition.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid),
              let aDst = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) else {
            throw MuxError.exportFailed("无法创建音视频轨道")
        }

        try vDst.insertTimeRange(CMTimeRange(start: .zero, duration: vDur), of: vSrc, at: .zero)
        vDst.preferredTransform = vTrans
        try aDst.insertTimeRange(CMTimeRange(start: .zero, duration: aDur), of: aSrc, at: .zero)

        if isCancelled() { throw MuxError.cancelled }

        do {
            try await exportPassthrough(asset: composition, output: output, onProgress: onProgress, isCancelled: isCancelled)
        } catch {
            if isCancelled() || (error as? MuxError).map({ if case .cancelled = $0 { return true }; return false }) == true {
                throw MuxError.cancelled
            }
            try? FileManager.default.removeItem(at: output)
            try await remuxCompositionReaderWriter(composition: composition, output: output, isCancelled: isCancelled)
        }
    }

    static func extractAudio(
        input: URL,
        output: URL,
        onProgress: ((Double, String) -> Void)? = nil,
        isCancelled: @escaping () -> Bool
    ) async throws {
        try? FileManager.default.removeItem(at: output)
        let asset = AVURLAsset(url: input, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        let aTracks = try await asset.loadTracks(withMediaType: .audio)
        guard !aTracks.isEmpty else {
            throw MuxError.missingTrack("这个视频里没有音轨")
        }
        guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetAppleM4A) else {
            throw MuxError.exportFailed("无法初始化音频提取器")
        }
        session.outputURL = output
        session.outputFileType = .m4a
        session.shouldOptimizeForNetworkUse = true

        let start = Date()
        let monitor = Task {
            while !Task.isCancelled {
                if isCancelled() {
                    session.cancelExport()
                    break
                }
                let p = Double(session.progress)
                if p > 0 {
                    onProgress?(p, etaText(progress: p, elapsed: Date().timeIntervalSince(start)))
                }
                try? await Task.sleep(nanoseconds: 200_000_000)
            }
        }
        await session.export()
        monitor.cancel()

        if isCancelled() || session.status == .cancelled {
            try? FileManager.default.removeItem(at: output)
            throw MuxError.cancelled
        }
        if session.status != .completed {
            throw MuxError.exportFailed(session.error?.localizedDescription ?? "提取音频失败")
        }
        onProgress?(1.0, "")
    }

    private static func exportPassthrough(
        asset: AVAsset,
        output: URL,
        onProgress: ((Double, String) -> Void)? = nil,
        isCancelled: @escaping () -> Bool
    ) async throws {
        guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough) else {
            throw MuxError.exportFailed("无法初始化 Passthrough 导出器")
        }
        session.outputURL = output
        session.outputFileType = .mp4
        session.shouldOptimizeForNetworkUse = true

        let start = Date()
        let monitor = Task {
            while !Task.isCancelled {
                if isCancelled() {
                    session.cancelExport()
                    break
                }
                let p = Double(session.progress)
                if p > 0 {
                    onProgress?(p, etaText(progress: p, elapsed: Date().timeIntervalSince(start)))
                }
                try? await Task.sleep(nanoseconds: 200_000_000)
            }
        }
        await session.export()
        monitor.cancel()

        if isCancelled() || session.status == .cancelled {
            try? FileManager.default.removeItem(at: output)
            throw MuxError.cancelled
        }
        if session.status != .completed {
            throw MuxError.exportFailed(session.error?.localizedDescription ?? "合并导出失败")
        }
        onProgress?(1.0, "")
    }

    private static func remuxCompositionReaderWriter(composition: AVAsset, output: URL, isCancelled: @escaping () -> Bool) async throws {
        let reader = try AVAssetReader(asset: composition)
        let writer = try AVAssetWriter(outputURL: output, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true

        var pairs: [(AVAssetReaderTrackOutput, AVAssetWriterInput)] = []
        for mediaType in [AVMediaType.video, AVMediaType.audio] {
            let tracks = try await composition.loadTracks(withMediaType: mediaType)
            for t in tracks {
                let rout = AVAssetReaderTrackOutput(track: t, outputSettings: nil)
                rout.alwaysCopiesSampleData = false
                let formats = try await t.load(.formatDescriptions)
                let win = AVAssetWriterInput(mediaType: mediaType, outputSettings: nil, sourceFormatHint: formats.first)
                win.expectsMediaDataInRealTime = false
                if mediaType == .video {
                    win.transform = try await t.load(.preferredTransform)
                }
                if reader.canAdd(rout) && writer.canAdd(win) {
                    reader.add(rout)
                    writer.add(win)
                    pairs.append((rout, win))
                }
            }
        }
        guard !pairs.isEmpty else { throw MuxError.exportFailed("没有可合并的音视频轨道") }
        guard reader.startReading() else {
            throw MuxError.exportFailed(reader.error?.localizedDescription ?? "无法读取流")
        }
        guard writer.startWriting() else {
            throw MuxError.exportFailed(writer.error?.localizedDescription ?? "无法写入 MP4")
        }
        writer.startSession(atSourceTime: .zero)

        for (rout, win) in pairs {
            while let sample = rout.copyNextSampleBuffer() {
                if isCancelled() {
                    reader.cancelReading()
                    writer.cancelWriting()
                    try? FileManager.default.removeItem(at: output)
                    throw MuxError.cancelled
                }
                while !win.isReadyForMoreMediaData {
                    if isCancelled() {
                        reader.cancelReading()
                        writer.cancelWriting()
                        try? FileManager.default.removeItem(at: output)
                        throw MuxError.cancelled
                    }
                    try await Task.sleep(nanoseconds: 5_000_000)
                }
                win.append(sample)
            }
            win.markAsFinished()
        }

        await writer.finishWriting()
        if writer.status != .completed {
            throw MuxError.exportFailed(writer.error?.localizedDescription ?? "封装 MP4 失败")
        }
    }

    /// 文件实际是不是 MPEG-TS（HLS 下载的常见结果）：每 188 字节一个 0x47 同步字节
    static func isMpegTs(_ url: URL) -> Bool {
        guard let fh = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? fh.close() }
        guard let data = try? fh.read(upToCount: 188 * 3 + 1), data.count == 188 * 3 + 1 else {
            return false
        }
        return data[0] == 0x47 && data[188] == 0x47 && data[376] == 0x47
    }

    /// 轻量级 MPEG-TS → MP4 封装（支持 H.264/H.265 + AAC ADTS）；不支持的编码抛异常由调用方保留 .ts
    static func remuxTsToMp4(input: URL, output: URL, isCancelled: () -> Bool) throws {
        let data = try Data(contentsOf: input, options: .mappedIfSafe)
        guard data.count >= 188, data[0] == 0x47 else {
            throw MuxError.unsupportedTs("不是有效的 TS 文件")
        }

        var pmtPid: UInt16?
        var videoPid: UInt16?
        var audioPid: UInt16?
        var videoCodec: UInt8 = 0 // 0x1B = H264, 0x24 = HEVC
        var audioCodec: UInt8 = 0 // 0x0F = AAC

        struct PesStream {
            var buf = Data()
            var pts: Int64 = -1
            var dts: Int64 = -1
        }
        var videoPes = PesStream()
        var audioPes = PesStream()

        struct VideoSample {
            let nalData: Data
            let pts: Int64
            let dts: Int64
            let isSync: Bool
        }
        struct AudioSample {
            let frameData: Data
            let pts: Int64
            let sampleRate: Int
            let channels: Int
            let profile: Int
        }

        var spsList: [Data] = []
        var ppsList: [Data] = []
        var vpsList: [Data] = []
        var videoSamples: [VideoSample] = []
        var audioSamples: [AudioSample] = []

        func parsePts(_ bytes: UnsafeBufferPointer<UInt8>) -> Int64 {
            let p0 = Int64(bytes[0] & 0x0E) << 29
            let p1 = Int64(bytes[1]) << 22
            let p2 = Int64(bytes[2] & 0xFE) << 14
            let p3 = Int64(bytes[3]) << 7
            let p4 = Int64(bytes[4] & 0xFE) >> 1
            return p0 | p1 | p2 | p3 | p4
        }

        func splitAnnexB(_ pes: Data) -> [(UInt8, Data)] {
            var nals: [(UInt8, Data)] = []
            let count = pes.count
            var i = 0
            func findStartCode(from start: Int) -> (Int, Int)? {
                var j = start
                while j + 2 < count {
                    if pes[j] == 0 && pes[j + 1] == 0 {
                        if pes[j + 2] == 1 { return (j, 3) }
                        if j + 3 < count && pes[j + 2] == 0 && pes[j + 3] == 1 { return (j, 4) }
                    }
                    j += 1
                }
                return nil
            }
            while let (pos, scLen) = findStartCode(from: i) {
                let nalStart = pos + scLen
                let next = findStartCode(from: nalStart)?.0 ?? count
                if nalStart < next {
                    let nal = pes.subdata(in: nalStart..<next)
                    if let first = nal.first {
                        nals.append((first, nal))
                    }
                }
                i = next
            }
            return nals
        }

        func flushVideoPes() {
            guard !videoPes.buf.isEmpty, videoPes.pts >= 0 else {
                videoPes.buf.removeAll(keepingCapacity: true)
                return
            }
            let nals = splitAnnexB(videoPes.buf)
            var avcc = Data()
            var isSync = false
            for (hdr, nal) in nals {
                if videoCodec == 0x24 {
                    let typ = (hdr >> 1) & 0x3F
                    if typ == 32 { vpsList.append(nal); continue }
                    if typ == 33 { spsList.append(nal); continue }
                    if typ == 34 { ppsList.append(nal); continue }
                    if typ == 35 || typ == 39 || typ == 40 { continue }
                    if typ >= 16 && typ <= 21 { isSync = true }
                } else {
                    let typ = hdr & 0x1F
                    if typ == 7 { spsList.append(nal); continue }
                    if typ == 8 { ppsList.append(nal); continue }
                    if typ == 9 { continue }
                    if typ == 5 { isSync = true }
                }
                var lenBE = UInt32(nal.count).bigEndian
                withUnsafeBytes(of: &lenBE) { avcc.append(contentsOf: $0) }
                avcc.append(nal)
            }
            if !avcc.isEmpty {
                videoSamples.append(VideoSample(
                    nalData: avcc,
                    pts: videoPes.pts,
                    dts: videoPes.dts >= 0 ? videoPes.dts : videoPes.pts,
                    isSync: isSync
                ))
            }
            videoPes.buf.removeAll(keepingCapacity: true)
        }

        let adtsRates = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350]
        var adtsAcc = Data()
        var lastAudioPts: Int64 = -1

        func flushAudioPes() {
            guard !audioPes.buf.isEmpty else { return }
            adtsAcc.append(audioPes.buf)
            if lastAudioPts < 0 { lastAudioPts = audioPes.pts }
            audioPes.buf.removeAll(keepingCapacity: true)

            var pos = 0
            while pos + 7 <= adtsAcc.count {
                if adtsAcc[pos] != 0xFF || (adtsAcc[pos + 1] & 0xF0) != 0xF0 {
                    pos += 1
                    continue
                }
                let protectionAbsent = (adtsAcc[pos + 1] & 0x01) != 0
                let hdrLen = protectionAbsent ? 7 : 9
                guard pos + hdrLen <= adtsAcc.count else { break }
                let profile = Int((adtsAcc[pos + 2] >> 6) & 0x03) + 1
                let freqIdx = Int((adtsAcc[pos + 2] >> 2) & 0x0F)
                let channels = Int(((adtsAcc[pos + 2] & 0x01) << 2) | ((adtsAcc[pos + 3] >> 6) & 0x03))
                let frameLen = (Int(adtsAcc[pos + 3] & 0x03) << 11) | (Int(adtsAcc[pos + 4]) << 3) | (Int(adtsAcc[pos + 5] >> 5) & 0x07)
                guard frameLen >= hdrLen, pos + frameLen <= adtsAcc.count, freqIdx < adtsRates.count else { break }
                let sr = adtsRates[freqIdx]
                let raw = adtsAcc.subdata(in: (pos + hdrLen)..<(pos + frameLen))
                let pts = lastAudioPts >= 0 ? lastAudioPts : 0
                audioSamples.append(AudioSample(frameData: raw, pts: pts, sampleRate: sr, channels: max(1, channels), profile: profile))
                lastAudioPts = pts + Int64(1024 * 90000 / sr)
                pos += frameLen
            }
            if pos > 0 {
                adtsAcc.removeFirst(pos)
            }
        }

        func feedPes(_ stream: inout PesStream, payload: Data, pusi: Bool, onFlush: () -> Void) {
            if pusi {
                onFlush()
                if payload.count >= 9 && payload[0] == 0 && payload[1] == 0 && payload[2] == 1 {
                    let flags = payload[7]
                    let hdrLen = Int(payload[8])
                    if 9 + hdrLen <= payload.count {
                        if (flags & 0x80) != 0 && 14 <= payload.count {
                            payload.withUnsafeBytes { raw in
                                let base = raw.bindMemory(to: UInt8.self).baseAddress!
                                stream.pts = parsePts(UnsafeBufferPointer(start: base + 9, count: 5))
                                if (flags & 0x40) != 0 && 19 <= payload.count {
                                    stream.dts = parsePts(UnsafeBufferPointer(start: base + 14, count: 5))
                                } else {
                                    stream.dts = stream.pts
                                }
                            }
                        }
                        stream.buf.append(payload.subdata(in: (9 + hdrLen)..<payload.count))
                    }
                }
            } else {
                stream.buf.append(payload)
            }
        }

        var offset = 0
        var pktIdx = 0
        while offset + 188 <= data.count {
            pktIdx += 1
            if pktIdx % 256 == 0 && isCancelled() { throw MuxError.cancelled }
            guard data[offset] == 0x47 else {
                offset += 1
                continue
            }
            let pusi = (data[offset + 1] & 0x40) != 0
            let pid = (UInt16(data[offset + 1] & 0x1F) << 8) | UInt16(data[offset + 2])
            let afc = (data[offset + 3] >> 4) & 0x03
            var payloadStart = offset + 4
            if afc == 2 || afc == 0 {
                offset += 188
                continue
            }
            if afc == 3 {
                let adaptLen = Int(data[payloadStart])
                payloadStart += 1 + adaptLen
            }
            guard payloadStart < offset + 188 else {
                offset += 188
                continue
            }
            let payload = data.subdata(in: payloadStart..<(offset + 188))

            if pid == 0 && pusi {
                let ptr = Int(payload[0])
                let secStart = 1 + ptr
                if secStart + 8 <= payload.count {
                    let secLen = (Int(payload[secStart + 1] & 0x0F) << 8) | Int(payload[secStart + 2])
                    let end = min(payload.count, secStart + 3 + secLen - 4)
                    var p = secStart + 8
                    while p + 4 <= end {
                        let progNum = (UInt16(payload[p]) << 8) | UInt16(payload[p + 1])
                        let progPid = (UInt16(payload[p + 2] & 0x1F) << 8) | UInt16(payload[p + 3])
                        if progNum != 0 {
                            pmtPid = progPid
                            break
                        }
                        p += 4
                    }
                }
            } else if let pmt = pmtPid, pid == pmt && pusi {
                let ptr = Int(payload[0])
                let secStart = 1 + ptr
                if secStart + 12 <= payload.count {
                    let secLen = (Int(payload[secStart + 1] & 0x0F) << 8) | Int(payload[secStart + 2])
                    let progInfoLen = (Int(payload[secStart + 10] & 0x0F) << 8) | Int(payload[secStart + 11])
                    var p = secStart + 12 + progInfoLen
                    let end = min(payload.count, secStart + 3 + secLen - 4)
                    while p + 5 <= end {
                        let streamType = payload[p]
                        let elemPid = (UInt16(payload[p + 1] & 0x1F) << 8) | UInt16(payload[p + 2])
                        let esInfoLen = (Int(payload[p + 3] & 0x0F) << 8) | Int(payload[p + 4])
                        if streamType == 0x1B || streamType == 0x24 {
                            videoPid = elemPid
                            videoCodec = streamType
                        } else if streamType == 0x0F {
                            audioPid = elemPid
                            audioCodec = streamType
                        }
                        p += 5 + esInfoLen
                    }
                }
            } else if let vp = videoPid, pid == vp {
                feedPes(&videoPes, payload: payload, pusi: pusi, onFlush: flushVideoPes)
            } else if let ap = audioPid, pid == ap {
                feedPes(&audioPes, payload: payload, pusi: pusi, onFlush: flushAudioPes)
            }
            offset += 188
        }
        flushVideoPes()
        flushAudioPes()

        guard !videoSamples.isEmpty else {
            throw MuxError.unsupportedTs("TS 里没有找到 H.264/H.265 视频轨道")
        }

        // 构造 CMVideoFormatDescription
        var videoDesc: CMVideoFormatDescription?
        if videoCodec == 0x24, let vps = vpsList.first, let sps = spsList.first, let pps = ppsList.first {
            let status: OSStatus = vps.withUnsafeBytes { vBuf in
                sps.withUnsafeBytes { sBuf in
                    pps.withUnsafeBytes { pBuf in
                        let ptrs = [vBuf.bindMemory(to: UInt8.self).baseAddress!,
                                    sBuf.bindMemory(to: UInt8.self).baseAddress!,
                                    pBuf.bindMemory(to: UInt8.self).baseAddress!]
                        let sizes = [vps.count, sps.count, pps.count]
                        return CMVideoFormatDescriptionCreateFromHEVCParameterSets(
                            allocator: kCFAllocatorDefault,
                            parameterSetCount: 3,
                            parameterSetPointers: ptrs,
                            parameterSetSizes: sizes,
                            nalUnitHeaderLength: 4,
                            extensions: nil,
                            formatDescriptionOut: &videoDesc
                        )
                    }
                }
            }
            guard status == noErr else { throw MuxError.unsupportedTs("HEVC 参数集无效") }
        } else if let sps = spsList.first, let pps = ppsList.first {
            let status: OSStatus = sps.withUnsafeBytes { sBuf in
                pps.withUnsafeBytes { pBuf in
                    let ptrs = [sBuf.bindMemory(to: UInt8.self).baseAddress!,
                                pBuf.bindMemory(to: UInt8.self).baseAddress!]
                    let sizes = [sps.count, pps.count]
                    return CMVideoFormatDescriptionCreateFromH264ParameterSets(
                        allocator: kCFAllocatorDefault,
                        parameterSetCount: 2,
                        parameterSetPointers: ptrs,
                        parameterSetSizes: sizes,
                        nalUnitHeaderLength: 4,
                        formatDescriptionOut: &videoDesc
                    )
                }
            }
            guard status == noErr else { throw MuxError.unsupportedTs("H.264 参数集无效") }
        } else {
            throw MuxError.unsupportedTs("缺少视频参数集")
        }

        var audioDesc: CMAudioFormatDescription?
        if audioCodec == 0x0F, let firstAudio = audioSamples.first {
            var asbd = AudioStreamBasicDescription(
                mSampleRate: Float64(firstAudio.sampleRate),
                mFormatID: kAudioFormatMPEG4AAC,
                mFormatFlags: UInt32(firstAudio.profile),
                mBytesPerPacket: 0,
                mFramesPerPacket: 1024,
                mBytesPerFrame: 0,
                mChannelsPerFrame: UInt32(firstAudio.channels),
                mBitsPerChannel: 0,
                mReserved: 0
            )
            CMAudioFormatDescriptionCreate(
                allocator: kCFAllocatorDefault,
                asbd: &asbd,
                layoutSize: 0,
                layout: nil,
                magicCookieSize: 0,
                magicCookie: nil,
                extensions: nil,
                formatDescriptionOut: &audioDesc
            )
        }

        let basePts = min(videoSamples.map(\.dts).min() ?? 0, audioSamples.map(\.pts).min() ?? Int64.max)
        try? FileManager.default.removeItem(at: output)
        let writer = try AVAssetWriter(outputURL: output, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true

        let vInput = AVAssetWriterInput(mediaType: .video, outputSettings: nil, sourceFormatHint: videoDesc)
        vInput.expectsMediaDataInRealTime = false
        guard writer.canAdd(vInput) else { throw MuxError.unsupportedTs("无法添加视频写入轨") }
        writer.add(vInput)

        var aInput: AVAssetWriterInput?
        if let aDesc = audioDesc, !audioSamples.isEmpty {
            let ai = AVAssetWriterInput(mediaType: .audio, outputSettings: nil, sourceFormatHint: aDesc)
            ai.expectsMediaDataInRealTime = false
            if writer.canAdd(ai) {
                writer.add(ai)
                aInput = ai
            }
        }

        guard writer.startWriting() else {
            throw MuxError.exportFailed(writer.error?.localizedDescription ?? "无法启动 MP4 写入")
        }
        writer.startSession(atSourceTime: .zero)

        for (idx, s) in videoSamples.enumerated() {
            if idx % 128 == 0 && isCancelled() {
                writer.cancelWriting()
                try? FileManager.default.removeItem(at: output)
                throw MuxError.cancelled
            }
            while !vInput.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
            if let sb = try createSampleBuffer(data: s.nalData, desc: videoDesc, pts: CMTime(value: s.pts - basePts, timescale: 90000),
                                               dts: CMTime(value: s.dts - basePts, timescale: 90000), isSync: s.isSync) {
                vInput.append(sb)
            }
        }
        vInput.markAsFinished()

        if let ai = aInput {
            for (idx, s) in audioSamples.enumerated() {
                if idx % 128 == 0 && isCancelled() {
                    writer.cancelWriting()
                    try? FileManager.default.removeItem(at: output)
                    throw MuxError.cancelled
                }
                while !ai.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
                if let sb = try createSampleBuffer(data: s.frameData, desc: audioDesc, pts: CMTime(value: s.pts - basePts, timescale: 90000),
                                                   dts: .invalid, isSync: true) {
                    ai.append(sb)
                }
            }
            ai.markAsFinished()
        }

        let sema = DispatchSemaphore(value: 0)
        writer.finishWriting { sema.signal() }
        sema.wait()
        if writer.status != .completed {
            try? FileManager.default.removeItem(at: output)
            throw MuxError.exportFailed(writer.error?.localizedDescription ?? "TS 封装 MP4 失败")
        }
    }

    private static func createSampleBuffer(data: Data, desc: CMFormatDescription?, pts: CMTime, dts: CMTime, isSync: Bool) throws -> CMSampleBuffer? {
        var block: CMBlockBuffer?
        let len = data.count
        var status = CMBlockBufferCreateWithMemoryBlock(
            allocator: kCFAllocatorDefault,
            memoryBlock: nil,
            blockLength: len,
            blockAllocator: kCFAllocatorDefault,
            customBlockSource: nil,
            offsetToData: 0,
            dataLength: len,
            flags: 0,
            blockBufferOut: &block
        )
        guard status == kCMBlockBufferNoErr, let block else { return nil }
        data.withUnsafeBytes { ptr in
            if let base = ptr.baseAddress {
                CMBlockBufferReplaceDataBytes(with: base, blockBuffer: block, offsetIntoDestination: 0, dataLength: len)
            }
        }
        var timing = CMSampleTimingInfo(duration: .invalid, presentationTimeStamp: pts, decodeTimeStamp: dts)
        var sampleSize = len
        var sample: CMSampleBuffer?
        status = CMSampleBufferCreateReady(
            allocator: kCFAllocatorDefault,
            dataBuffer: block,
            formatDescription: desc,
            sampleCount: 1,
            sampleTimingEntryCount: 1,
            sampleTimingArray: &timing,
            sampleSizeEntryCount: 1,
            sampleSizeArray: &sampleSize,
            sampleBufferOut: &sample
        )
        guard status == noErr, let sample else { return nil }
        if !isSync {
            let attachments = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: true)
            if let dict = unsafeBitCast(CFArrayGetValueAtIndex(attachments, 0), to: CFMutableDictionary?.self) {
                CFDictionarySetValue(dict, Unmanaged.passUnretained(kCMSampleAttachmentKey_NotSync).toOpaque(),
                                     Unmanaged.passUnretained(kCFBooleanTrue).toOpaque())
            }
        }
        return sample
    }

    // MARK: - 片段无损裁剪 & 媒体元数据读取

    static func trimMedia(asset: AVAsset, output: URL, timeRange: CMTimeRange, isCancelled: @escaping () -> Bool) async throws {
        try? FileManager.default.removeItem(at: output)
        guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough) else {
            throw MuxError.exportFailed("无法初始化无损裁剪导出器")
        }
        session.outputURL = output
        let ext = output.pathExtension.lowercased()
        session.outputFileType = ext == "m4a" ? .m4a : (ext == "mov" ? .mov : .mp4)
        session.timeRange = timeRange
        session.shouldOptimizeForNetworkUse = true

        let monitor = Task {
            while !Task.isCancelled {
                if isCancelled() {
                    session.cancelExport()
                    break
                }
                try? await Task.sleep(nanoseconds: 100_000_000)
            }
        }
        await session.export()
        monitor.cancel()

        if isCancelled() || session.status == .cancelled {
            try? FileManager.default.removeItem(at: output)
            throw MuxError.cancelled
        }
        if session.status != .completed {
            throw MuxError.exportFailed(session.error?.localizedDescription ?? "裁剪导出失败")
        }
    }

    static func inspectMedia(url: URL) async -> String {
        guard FileManager.default.fileExists(atPath: url.path) else { return "{}" }
        let asset = AVURLAsset(url: url, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        var info: [String: Any] = [:]

        if let dur = try? await asset.load(.duration), dur.seconds.isFinite, dur.seconds > 0 {
            info["dur"] = (dur.seconds * 10).rounded() / 10.0
        }

        if let vTracks = try? await asset.loadTracks(withMediaType: .video), let vt = vTracks.first {
            if let size = try? await vt.load(.naturalSize),
               let tx = try? await vt.load(.preferredTransform) {
                let transformed = size.applying(tx)
                let w = Int(abs(transformed.width).rounded())
                let h = Int(abs(transformed.height).rounded())
                if w > 0 && h > 0 {
                    info["w"] = w
                    info["h"] = h
                }
            }
            if let fps = try? await vt.load(.nominalFrameRate), fps > 0 {
                info["fps"] = (Double(fps) * 100).rounded() / 100.0
            }
            if let vrate = try? await vt.load(.estimatedDataRate), vrate > 0 {
                info["rate"] = Int((vrate / 1000).rounded())
            }
            if let descs = try? await vt.load(.formatDescriptions), let desc = descs.first {
                let subType = CMFormatDescriptionGetMediaSubType(desc)
                switch subType {
                case kCMVideoCodecType_H264: info["vc"] = "avc1"
                case kCMVideoCodecType_HEVC: info["vc"] = "hev1"
                case kCMVideoCodecType_AV1: info["vc"] = "av01"
                case kCMVideoCodecType_MPEG4Video: info["vc"] = "mp4v"
                default:
                    if subType == 0x64766831 || subType == 0x64766865 { // dvh1 / dvhe
                        info["vc"] = "dvhe"
                        info["hdr"] = "Dolby Vision"
                    }
                }
                if let exts = CMFormatDescriptionGetExtensions(desc) as? [String: Any] {
                    if let transfer = exts[kCMFormatDescriptionExtension_TransferFunction as String] as? String {
                        if transfer.contains("2084") || transfer.contains("PQ") {
                            info["hdr"] = info["hdr"] ?? "HDR10"
                        } else if transfer.contains("HLG") {
                            info["hdr"] = info["hdr"] ?? "HLG"
                        }
                    }
                }
            }
        }

        if let aTracks = try? await asset.loadTracks(withMediaType: .audio), let at = aTracks.first {
            if let descs = try? await at.load(.formatDescriptions), let desc = descs.first {
                if let basic = CMAudioFormatDescriptionGetStreamBasicDescription(desc) {
                    switch basic.pointee.mFormatID {
                    case kAudioFormatMPEG4AAC, kAudioFormatMPEG4AAC_HE, kAudioFormatMPEG4AAC_HE_V2:
                        info["ac"] = "mp4a"
                    case kAudioFormatFLAC: info["ac"] = "flac"
                    case kAudioFormatAppleLossless: info["ac"] = "alac"
                    case kAudioFormatOpus: info["ac"] = "opus"
                    case kAudioFormatMPEGLayer3: info["ac"] = "mp3"
                    case kAudioFormatAC3: info["ac"] = "ac-3"
                    case kAudioFormatEnhancedAC3: info["ac"] = "ec-3"
                    default: break
                    }
                }
            }
            if info["rate"] == nil, let arate = try? await at.load(.estimatedDataRate), arate > 0 {
                info["rate"] = Int((arate / 1000).rounded())
            }
        }

        guard let data = try? JSONSerialization.data(withJSONObject: info),
              let json = String(data: data, encoding: .utf8) else { return "{}" }
        return json
    }
}
