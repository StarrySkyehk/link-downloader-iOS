import AVFoundation
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// 把无声音的短视频（如 X 动图 MP4）转换成动图 GIF：用系统 AVFoundation 取帧 + ImageIO 打包。
/// 按上限体积（如 1 MB）先降帧率、再按比例缩小分辨率，尽可能保持画质。
enum GifMaker {
    struct Result {
        let width: Int
        let height: Int
        let bytes: Int64
        let note: String
    }

    enum GifError: LocalizedError {
        case cancelled
        case noFrames
        case encodeFailed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "已取消"
            case .noFrames: return "动图里没有画面"
            case .encodeFailed(let msg): return msg
            }
        }
    }

    private static let maxFps: Double = 25.0
    private static let minFps: Double = 10.0
    private static let minSide: Double = 100.0

    static func make(
        src: URL,
        out: URL,
        limit: Int64,
        isCancelled: @escaping () -> Bool = { false }
    ) async throws -> Result {
        let asset = AVURLAsset(url: src, options: [AVURLAssetPreferPreciseDurationAndTimingKey: true])
        let vTracks = try await asset.loadTracks(withMediaType: .video)
        guard let vt = vTracks.first else { throw GifError.noFrames }

        let dur = try await asset.load(.duration)
        let seconds = dur.seconds
        guard seconds.isFinite && seconds > 0 else { throw GifError.noFrames }

        let natSize = try await vt.load(.naturalSize)
        let tx = try await vt.load(.preferredTransform)
        let rectSize = natSize.applying(tx)
        let srcW = max(1, Int(abs(rectSize.width).rounded()))
        let srcH = max(1, Int(abs(rectSize.height).rounded()))
        let rawFps = Double(try await vt.load(.nominalFrameRate))
        let srcFps = rawFps > 0 ? rawFps : 25.0

        var targetFps = min(srcFps, maxFps)
        var scale = 1.0
        if limit > 0 {
            let roughOver = Double(srcW * srcH) * targetFps * seconds * 0.25 / Double(limit)
            if roughOver > 3.5 {
                scale = max(minSide / Double(min(srcW, srcH)), 1.0 / sqrt(roughOver / 2.0))
                scale = min(1.0, scale)
            }
        }

        let gen = AVAssetImageGenerator(asset: asset)
        gen.appliesPreferredTrackTransform = true
        gen.requestedTimeToleranceBefore = CMTime(seconds: 0.02, preferredTimescale: 600)
        gen.requestedTimeToleranceAfter = CMTime(seconds: 0.02, preferredTimescale: 600)

        var lastData: Data?
        var lastW = srcW
        var lastH = srcH
        var lastFps = targetFps

        for attempt in 1...8 {
            if isCancelled() { throw GifError.cancelled }
            let minScale = minSide / Double(min(srcW, srcH))
            let curScale = max(minScale, min(1.0, scale))
            let gw = max(1, Int((Double(srcW) * curScale).rounded()))
            let gh = max(1, Int((Double(srcH) * curScale).rounded()))
            let count = max(1, min(600, Int((seconds * targetFps).rounded())))
            let delay = max(0.02, seconds / Double(count))

            gen.maximumSize = CGSize(width: gw, height: gh)

            let buf = NSMutableData()
            guard let dest = CGImageDestinationCreateWithData(buf, UTType.gif.identifier as CFString, count, nil) else {
                throw GifError.encodeFailed("无法创建 GIF 编码器")
            }
            let fileProps: [String: Any] = [
                kCGImagePropertyGIFDictionary as String: [
                    kCGImagePropertyGIFLoopCount as String: 0,
                ],
            ]
            CGImageDestinationSetProperties(dest, fileProps as CFDictionary)
            let frameProps: [String: Any] = [
                kCGImagePropertyGIFDictionary as String: [
                    kCGImagePropertyGIFDelayTime as String: delay,
                    kCGImagePropertyGIFUnclampedDelayTime as String: delay,
                ],
            ]

            var added = 0
            for i in 0..<count {
                if isCancelled() { throw GifError.cancelled }
                let t = CMTime(seconds: Double(i) * delay, preferredTimescale: 600)
                if let cg = try? gen.copyCGImage(at: t, actualTime: nil) {
                    CGImageDestinationAddImage(dest, cg, frameProps as CFDictionary)
                    added += 1
                }
            }
            if added == 0 { throw GifError.noFrames }
            guard CGImageDestinationFinalize(dest) else {
                throw GifError.encodeFailed("生成 GIF 文件失败")
            }

            lastData = buf as Data
            lastW = gw
            lastH = gh
            lastFps = targetFps

            let size = Int64(buf.length)
            let atSmallest = targetFps <= minFps && Double(min(gw, gh)) <= minSide + 1.0
            if limit <= 0 || size <= limit || attempt == 8 || atSmallest {
                try? FileManager.default.removeItem(at: out)
                try (buf as Data).write(to: out)
                return Result(
                    width: gw,
                    height: gh,
                    bytes: size,
                    note: note(srcW: srcW, srcH: srcH, srcFps: srcFps, gw: gw, gh: gh, gifFps: targetFps)
                )
            }

            let over = Double(size) / Double(limit)
            var left = over * 1.1
            if targetFps > minFps {
                let nextFps = max(minFps, targetFps / left)
                left *= pow(nextFps / targetFps, 0.8)
                targetFps = nextFps
            }
            if left > 1.0 {
                scale *= 0.94 / sqrt(left)
            }
        }

        if let lastData {
            try? FileManager.default.removeItem(at: out)
            try lastData.write(to: out)
            return Result(
                width: lastW,
                height: lastH,
                bytes: Int64(lastData.count),
                note: note(srcW: srcW, srcH: srcH, srcFps: srcFps, gw: lastW, gh: lastH, gifFps: lastFps)
            )
        }
        throw GifError.encodeFailed("生成 GIF 失败")
    }

    private static func note(srcW: Int, srcH: Int, srcFps: Double, gw: Int, gh: Int, gifFps: Double) -> String {
        var cuts: [String] = []
        if Double(gw) < Double(srcW) * 0.85 {
            cuts.append("画面从 \(srcW)×\(srcH) 缩小到 \(gw)×\(gh)")
        }
        if gifFps < srcFps * 0.7 {
            cuts.append("每秒 \(Int(srcFps.rounded())) 帧减到 \(Int(gifFps.rounded())) 帧")
        }
        if cuts.isEmpty { return "" }
        return "为了压到 1 MB 以内，\(cuts.joined(separator: "、"))。想要更清楚的：重新选「原尺寸」；或者下载「MP4 视频」，交给 AI 工具转成 GIF"
    }
}
