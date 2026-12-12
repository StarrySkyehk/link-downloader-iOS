import CoreMedia
import Foundation
import VideoToolbox

/// 判断当前 iPhone / iPad 硬件可处理的视频编码，过滤 AVFoundation 无法合并/播放的纯流（如 VP9）。
enum MediaCaps {
    static func containerFor(codec: String, width: Int, height: Int, fps: Double, hdr: Bool) -> String {
        switch codec {
        case "h264", "h265":
            return "mp4"
        case "av1":
            // AV1 在较新的 Apple 芯片上支持硬件解码并封装进 MP4
            if #available(iOS 17.0, *) {
                let supported = VTIsHardwareDecodeSupported(kCMVideoCodecType_AV1)
                return supported ? "mp4" : ""
            }
            return ""
        case "vp9":
            // iOS 原生 AVFoundation 不支持打包 WebM，避免列出无法本地合并的纯 VP9 流
            return ""
        default:
            return ""
        }
    }
}
