import AVFoundation
import CoreGraphics
import CoreText
import CoreVideo
import Foundation
import VideoToolbox

/// 弹幕版：用 iOS 硬件编码器把 B站弹幕烧录进视频（AVAssetReader + CoreGraphics/CoreText + AVAssetWriter）。
enum DanmakuBurner {
    struct Item {
        let t: Double
        let kind: Int // 0 滚动 1 逆向 2 顶部 3 底部
        let fs: CGFloat
        let color: UInt32
        let w: CGFloat
        let row: Int
        let text: String
    }

    struct Layout {
        let canvasW: Int
        let canvasH: Int
        let rowH: CGFloat
        let scrollSec: Double
        let fixedSec: Double
        let opacity: CGFloat
        let items: [Item]

        static func load(from url: URL) throws -> Layout {
            let data = try Data(contentsOf: url)
            return try parse(data: data)
        }

        static func parse(data: Data) throws -> Layout {
            guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw NSError(domain: "DanmakuBurner", code: 1, userInfo: [NSLocalizedDescriptionKey: "弹幕布局格式错误"])
            }
            let canvas = (obj["canvas"] as? [Any]) ?? [1920, 1080]
            let cw = (canvas.first as? NSNumber)?.intValue ?? 1920
            let ch = (canvas.dropFirst().first as? NSNumber)?.intValue ?? 1080
            let rowH = CGFloat((obj["row_h"] as? NSNumber)?.doubleValue ?? 52)
            let scrollSec = (obj["scroll_seconds"] as? NSNumber)?.doubleValue ?? 8.0
            let fixedSec = (obj["fixed_seconds"] as? NSNumber)?.doubleValue ?? 4.0
            let opacity = CGFloat((obj["opacity"] as? NSNumber)?.doubleValue ?? 0.82)
            let rawItems = (obj["items"] as? [[Any]]) ?? []

            let items: [Item] = rawItems.compactMap { arr in
                guard arr.count >= 7,
                      let t = (arr[0] as? NSNumber)?.doubleValue,
                      let kind = (arr[1] as? NSNumber)?.intValue,
                      let fs = (arr[2] as? NSNumber)?.doubleValue,
                      let color = (arr[3] as? NSNumber)?.uint32Value,
                      let w = (arr[4] as? NSNumber)?.doubleValue,
                      let row = (arr[5] as? NSNumber)?.intValue,
                      let text = arr[6] as? String else { return nil }
                return Item(t: t, kind: kind, fs: CGFloat(fs), color: color, w: CGFloat(w), row: row, text: text)
            }
            return Layout(canvasW: cw, canvasH: ch, rowH: rowH, scrollSec: scrollSec, fixedSec: fixedSec, opacity: opacity, items: items)
        }
    }

    struct Plan {
        let outW: Int
        let outH: Int
        let fps: Int
        let hevc: Bool
        let note: String
    }

    struct BurnResult {
        let fps: Int
        let note: String
        let diag: String
        let hevc: Bool
    }

    static func resLabel(_ shortSide: Int) -> String {
        switch shortSide {
        case 2000...: return "4K"
        case 1400...: return "2K"
        case 1000...: return "1080p"
        case 700...: return "720p"
        default: return "\(shortSide)p"
        }
    }

    static func planFor(width: Int, height: Int, wantFps: Int, allowHevc: Bool, preferFps: Bool) -> Plan {
        let shortSide = min(width, height)
        let is4K = shortSide >= 1800
        if wantFps >= 120 && is4K && !allowHevc {
            if preferFps {
                // H.264 4K 120fps 降分辨率到 1080p 保持 120 帧
                let scale = 1080.0 / Double(shortSide)
                let w = max(2, Int((Double(width) * scale).rounded()) & ~1)
                let h = max(2, Int((Double(height) * scale).rounded()) & ~1)
                return Plan(outW: w, outH: h, fps: 120, hevc: false,
                            note: "为保持 120 帧弹幕，已将分辨率从 \(resLabel(shortSide)) 降为 1080p")
            }
            return Plan(outW: width, outH: height, fps: 60, hevc: false,
                        note: "保持原分辨率，弹幕降为 60 帧（开启「允许 H.265」可出 4K 120 帧）")
        }
        let useHevc = allowHevc && (is4K || wantFps >= 120)
        return Plan(outW: width, outH: height, fps: wantFps >= 120 ? 120 : 60, hevc: useHevc, note: "")
    }

    private static func bitrateFor(width: Int, height: Int, durationSec: Double, sourceBytes: Int64) -> Int {
        let shortSide = min(width, height)
        let floor: Int64
        switch shortSide {
        case 2000...: floor = 20_000_000
        case 1400...: floor = 12_000_000
        case 1000...: floor = 6_000_000
        case 700...: floor = 4_000_000
        default: floor = 2_500_000
        }
        let src = durationSec > 0 ? Int64(Double(sourceBytes * 8) / durationSec) : 0
        return Int(min(max(src * 16 / 10, floor), 60_000_000))
    }

    static func burn(input: URL, output: URL, layout: Layout, sourceVideoBytes: Int64, wantFps: Int,
                     allowHevc: Bool, preferFps: Bool, onPlan: @escaping (Plan) -> Void,
                     onProgress: @escaping (Int) -> Void, isCancelled: @escaping () -> Bool) async throws -> BurnResult {
        let asset = AVURLAsset(url: input)
        let vTracks = try await asset.loadTracks(withMediaType: .video)
        guard let vTrack = vTracks.first else {
            throw NSError(domain: "DanmakuBurner", code: 2, userInfo: [NSLocalizedDescriptionKey: "找不到视频画面"])
        }
        let natural = try await vTrack.load(.naturalSize)
        let transform = try await vTrack.load(.preferredTransform)
        let duration = try await asset.load(.duration)
        let nominalFps = Double(try await vTrack.load(.nominalFrameRate))
        let durSec = CMTimeGetSeconds(duration)

        let transformed = natural.applying(transform)
        let dispW = max(2, Int(abs(transformed.width).rounded()) & ~1)
        let dispH = max(2, Int(abs(transformed.height).rounded()) & ~1)

        // 检查是否 HDR（色域 / 传输函数）
        let formats = try await vTrack.load(.formatDescriptions)
        var isHdr = false
        if let desc = formats.first, let ext = CMFormatDescriptionGetExtensions(desc) as? [String: Any] {
            let tf = ext[kCMFormatDescriptionExtension_TransferFunction as String] as? String
            if tf == (kCMFormatDescriptionTransferFunction_SMPTE_ST_2084_PQ as String) ||
                tf == (kCMFormatDescriptionTransferFunction_ITU_R_2100_HLG as String) {
                isHdr = true
            }
        }

        let plan: Plan
        if isHdr {
            let srcFps = max(24, Int(nominalFps.rounded()))
            plan = Plan(outW: dispW, outH: dispH, fps: srcFps, hevc: allowHevc,
                        note: "HDR 视频的弹幕版按视频原帧率（\(srcFps) 帧）生成")
        } else {
            plan = planFor(width: dispW, height: dispH, wantFps: wantFps, allowHevc: allowHevc, preferFps: preferFps)
        }
        let diag = """
        源视频：\(dispW)x\(dispH) · \(String(format: "%.1f", nominalFps)) fps · HDR=\(isHdr ? "是" : "否")
        输出方案：\(plan.outW)x\(plan.outH) · \(plan.fps) fps · \(plan.hevc ? "H.265" : "H.264")
        弹幕条数：\(layout.items.count)
        """
        DispatchQueue.main.async { onPlan(plan) }

        try? FileManager.default.removeItem(at: output)
        let reader = try AVAssetReader(asset: asset)
        let vComp = AVMutableVideoComposition(propertiesOf: asset)
        vComp.renderSize = CGSize(width: dispW, height: dispH)
        let srcFrameDur = CMTime(value: 1, timescale: CMTimeScale(max(24, Int(nominalFps.rounded()))))
        vComp.frameDuration = srcFrameDur

        let vOut = AVAssetReaderVideoCompositionOutput(
            videoTracks: [vTrack],
            videoSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
        )
        vOut.videoComposition = vComp
        vOut.alwaysCopiesSampleData = false
        guard reader.canAdd(vOut) else {
            throw NSError(domain: "DanmakuBurner", code: 3, userInfo: [NSLocalizedDescriptionKey: "无法读取视频帧"])
        }
        reader.add(vOut)

        let aTracks = try await asset.loadTracks(withMediaType: .audio)
        var aOut: AVAssetReaderTrackOutput?
        if let at = aTracks.first {
            let ao = AVAssetReaderTrackOutput(track: at, outputSettings: nil)
            ao.alwaysCopiesSampleData = false
            if reader.canAdd(ao) {
                reader.add(ao)
                aOut = ao
            }
        }

        let writer = try AVAssetWriter(outputURL: output, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true
        let bitrate = bitrateFor(width: plan.outW, height: plan.outH, durationSec: durSec, sourceBytes: sourceVideoBytes)
        let codecType: AVVideoCodecType = plan.hevc ? .hevc : .h264
        let vSettings: [String: Any] = [
            AVVideoCodecKey: codecType,
            AVVideoWidthKey: plan.outW,
            AVVideoHeightKey: plan.outH,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: bitrate,
                AVVideoExpectedSourceFrameRateKey: plan.fps,
            ],
        ]
        let vIn = AVAssetWriterInput(mediaType: .video, outputSettings: vSettings)
        vIn.expectsMediaDataInRealTime = false
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(
            assetWriterInput: vIn,
            sourcePixelBufferAttributes: [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferWidthKey as String: plan.outW,
                kCVPixelBufferHeightKey as String: plan.outH,
            ]
        )
        guard writer.canAdd(vIn) else {
            throw NSError(domain: "DanmakuBurner", code: 4, userInfo: [NSLocalizedDescriptionKey: "编码器不支持此视频参数"])
        }
        writer.add(vIn)

        var aIn: AVAssetWriterInput?
        if let at = aTracks.first, aOut != nil {
            let fmt = try await at.load(.formatDescriptions).first
            let ai = AVAssetWriterInput(mediaType: .audio, outputSettings: nil, sourceFormatHint: fmt)
            ai.expectsMediaDataInRealTime = false
            if writer.canAdd(ai) {
                writer.add(ai)
                aIn = ai
            }
        }

        guard reader.startReading() else {
            throw reader.error ?? NSError(domain: "DanmakuBurner", code: 5, userInfo: [NSLocalizedDescriptionKey: "读取视频失败"])
        }
        guard writer.startWriting() else {
            throw writer.error ?? NSError(domain: "DanmakuBurner", code: 6, userInfo: [NSLocalizedDescriptionKey: "启动编码器失败"])
        }
        writer.startSession(atSourceTime: .zero)

        // 先写视频帧（按目标弹幕 fps 步进，视频画面跟随时间戳）
        let dt = 1.0 / Double(plan.fps)
        var outIdx: Int64 = 0
        var lastPct = -1
        var currentSample = vOut.copyNextSampleBuffer()
        var nextSample = vOut.copyNextSampleBuffer()

        let scaleX = CGFloat(plan.outW) / CGFloat(max(1, layout.canvasW))
        let scaleY = CGFloat(plan.outH) / CGFloat(max(1, layout.canvasH))
        let scale = min(scaleX, scaleY)
        let cs = CGColorSpaceCreateDeviceRGB()

        while let cur = currentSample {
            if isCancelled() {
                reader.cancelReading()
                writer.cancelWriting()
                try? FileManager.default.removeItem(at: output)
                throw CancellationError()
            }
            let curPts = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(cur))
            let endPts: Double
            if let nxt = nextSample {
                endPts = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(nxt))
            } else {
                endPts = max(durSec, curPts + dt)
            }

            guard let srcPix = CMSampleBufferGetImageBuffer(cur) else {
                currentSample = nextSample
                nextSample = vOut.copyNextSampleBuffer()
                continue
            }

            var t = Double(outIdx) * dt
            while t < endPts - 0.0005 {
                if isCancelled() {
                    reader.cancelReading()
                    writer.cancelWriting()
                    try? FileManager.default.removeItem(at: output)
                    throw CancellationError()
                }
                while !vIn.isReadyForMoreMediaData {
                    try await Task.sleep(nanoseconds: 2_000_000)
                }
                if let pool = adaptor.pixelBufferPool {
                    var dstBuf: CVPixelBuffer?
                    CVPixelBufferPoolCreatePixelBuffer(nil, pool, &dstBuf)
                    if let dst = dstBuf {
                        renderFrame(src: srcPix, dst: dst, outW: plan.outW, outH: plan.outH, colorSpace: cs,
                                    layout: layout, timeSec: t, scale: scale)
                        let pts = CMTime(value: outIdx, timescale: CMTimeScale(plan.fps))
                        adaptor.append(dst, withPresentationTime: pts)
                    }
                }
                outIdx += 1
                t = Double(outIdx) * dt
                if durSec > 0 {
                    let pct = min(99, max(0, Int((t / durSec) * 100)))
                    if pct != lastPct {
                        lastPct = pct
                        DispatchQueue.main.async { onProgress(pct) }
                    }
                }
            }

            currentSample = nextSample
            nextSample = vOut.copyNextSampleBuffer()
        }
        vIn.markAsFinished()

        if let ao = aOut, let ai = aIn {
            while let s = ao.copyNextSampleBuffer() {
                if isCancelled() {
                    reader.cancelReading()
                    writer.cancelWriting()
                    try? FileManager.default.removeItem(at: output)
                    throw CancellationError()
                }
                while !ai.isReadyForMoreMediaData {
                    try await Task.sleep(nanoseconds: 2_000_000)
                }
                ai.append(s)
            }
            ai.markAsFinished()
        }

        await writer.finishWriting()
        if writer.status != .completed {
            try? FileManager.default.removeItem(at: output)
            throw writer.error ?? NSError(domain: "DanmakuBurner", code: 7, userInfo: [NSLocalizedDescriptionKey: "弹幕版视频导出失败"])
        }
        DispatchQueue.main.async { onProgress(100) }
        return BurnResult(fps: plan.fps, note: plan.note, diag: diag, hevc: plan.hevc)
    }

    private static func renderFrame(src: CVPixelBuffer, dst: CVPixelBuffer, outW: Int, outH: Int, colorSpace: CGColorSpace,
                                    layout: Layout, timeSec: Double, scale: CGFloat) {
        CVPixelBufferLockBaseAddress(src, .readOnly)
        CVPixelBufferLockBaseAddress(dst, [])
        defer {
            CVPixelBufferUnlockBaseAddress(dst, [])
            CVPixelBufferUnlockBaseAddress(src, .readOnly)
        }
        guard let dstBase = CVPixelBufferGetBaseAddress(dst),
              let srcBase = CVPixelBufferGetBaseAddress(src) else { return }

        let srcW = CVPixelBufferGetWidth(src)
        let srcH = CVPixelBufferGetHeight(src)
        let srcBPR = CVPixelBufferGetBytesPerRow(src)
        let dstBPR = CVPixelBufferGetBytesPerRow(dst)

        let bitmapInfo = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        guard let ctx = CGContext(data: dstBase, width: outW, height: outH, bitsPerComponent: 8, bytesPerRow: dstBPR,
                                  space: colorSpace, bitmapInfo: bitmapInfo) else { return }

        if let provider = CGDataProvider(dataInfo: nil, data: srcBase, size: srcBPR * srcH, releaseData: { _, _, _ in }),
           let img = CGImage(width: srcW, height: srcH, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: srcBPR,
                             space: colorSpace, bitmapInfo: CGBitmapInfo(rawValue: bitmapInfo), provider: provider,
                             decode: nil, shouldInterpolate: true, intent: .defaultIntent) {
            ctx.draw(img, in: CGRect(x: 0, y: 0, width: outW, height: outH))
        }

        // CoreGraphics 原点在左下角，翻转坐标到左上角以对齐 layout.canvas
        ctx.saveGState()
        ctx.translateBy(x: 0, y: CGFloat(outH))
        ctx.scaleBy(x: 1, y: -1)
        ctx.setAlpha(layout.opacity)

        let wF = CGFloat(outW)
        let hF = CGFloat(outH)
        let rowH = layout.rowH * scale

        for item in layout.items {
            if item.t > timeSec { break }
            let dur = (item.kind == 2 || item.kind == 3) ? layout.fixedSec : layout.scrollSec
            let age = timeSec - item.t
            if age < 0 || age > dur { continue }

            let fontSize = max(12, item.fs * scale)
            let estW = item.w * scale
            let x: CGFloat
            let y: CGFloat
            var alignCenter = false
            switch item.kind {
            case 0: // 右 -> 左
                let frac = CGFloat(age / dur)
                x = wF - (wF + estW) * frac
                y = CGFloat(item.row) * rowH
            case 1: // 左 -> 右
                let frac = CGFloat(age / dur)
                x = -estW + (wF + estW) * frac
                y = CGFloat(item.row) * rowH
            case 2: // 顶部居中
                x = wF / 2
                y = CGFloat(item.row) * rowH
                alignCenter = true
            default: // 底部居中
                x = wF / 2
                y = hF - CGFloat(item.row + 1) * rowH - fontSize * 0.2
                alignCenter = true
            }

            let r = CGFloat((item.color >> 16) & 0xFF) / 255.0
            let g = CGFloat((item.color >> 8) & 0xFF) / 255.0
            let b = CGFloat(item.color & 0xFF) / 255.0
            let fill = CGColor(colorSpace: colorSpace, components: [r, g, b, 1.0])!
            let stroke = CGColor(colorSpace: colorSpace, components: [0, 0, 0, 0.9])!
            let font = CTFontCreateWithName("PingFangSC-Semibold" as CFString, fontSize, nil)
            let attrs: [NSAttributedString.Key: Any] = [
                NSAttributedString.Key(kCTFontAttributeName as String): font,
                NSAttributedString.Key(kCTForegroundColorAttributeName as String): fill,
                NSAttributedString.Key(kCTStrokeColorAttributeName as String): stroke,
                NSAttributedString.Key(kCTStrokeWidthAttributeName as String): -3.2,
            ]
            let attrStr = NSAttributedString(string: item.text, attributes: attrs)
            let line = CTLineCreateWithAttributedString(attrStr)
            let bounds = CTLineGetBoundsWithOptions(line, .useGlyphPathBounds)
            let drawX = alignCenter ? (x - bounds.width / 2) : x
            let drawY = y + fontSize

            // 翻转回来单独画单行文字，避免文字倒置
            ctx.saveGState()
            ctx.translateBy(x: drawX, y: drawY)
            ctx.scaleBy(x: 1, y: -1)
            ctx.textPosition = .zero
            CTLineDraw(line, ctx)
            ctx.restoreGState()
        }
        ctx.restoreGState()
    }
}
