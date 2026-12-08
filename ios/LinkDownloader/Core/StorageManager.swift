import Foundation
import Photos
import UIKit

/// 管理 iOS 沙盒路径（「文件」App 可见的 Documents/链接解析下载器、私有数据目录、缓存目录）与系统相册写入。
enum StorageManager {
    static let folderName = "链接解析下载器"
    static let subsFolder = "字幕"
    static let danmakuFolder = "弹幕数据"
    static let commentsFolder = "评论"
    static let panFolder = "网盘"
    static let telegramFolder = "Telegram"
    static let torrentFolder = "BT 种子"

    static var documentsURL: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    static var appSupportURL: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base
    }

    static var cachesURL: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
    }

    static var pythonFilesDir: URL {
        let dir = appSupportURL.appendingPathComponent("pyfiles", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static var pythonCacheDir: URL {
        let dir = cachesURL.appendingPathComponent("pycache", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static var panDataDir: URL {
        let dir = appSupportURL.appendingPathComponent("pan", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// 对外可见根目录：Documents/链接解析下载器/（可在系统「文件」App 里直接查看、分享、拖拽）
    static var downloadRootURL: URL {
        let dir = documentsURL.appendingPathComponent(folderName, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static func subfolderURL(_ name: String) -> URL {
        let dir = downloadRootURL.appendingPathComponent(name, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static var panDownloadRootURL: URL { subfolderURL(panFolder) }
    static var telegramDownloadRootURL: URL { subfolderURL(telegramFolder) }
    static var torrentDownloadRootURL: URL { subfolderURL(torrentFolder) }
    static var commentsDownloadRootURL: URL { subfolderURL(commentsFolder) }

    static func safeName(_ name: String, maxLen: Int = 80) -> String {
        let invalid = CharacterSet(charactersIn: "\\/:*?\"<>|\u{0000}\u{001F}")
        var s = name.components(separatedBy: invalid).joined(separator: " ")
        s = s.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
            .trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        if s.count > maxLen {
            s = String(s.prefix(maxLen)).trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        }
        return s.isEmpty ? "video" : s
    }

    static func uniqueFileURL(in directory: URL, filename: String) -> URL {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let candidate = directory.appendingPathComponent(filename)
        if !FileManager.default.fileExists(atPath: candidate.path) {
            return candidate
        }
        let ns = filename as NSString
        let ext = ns.pathExtension
        let stem = ns.deletingPathExtension
        for i in 2...9999 {
            let nextName = ext.isEmpty ? "\(stem) (\(i))" : "\(stem) (\(i)).\(ext)"
            let url = directory.appendingPathComponent(nextName)
            if !FileManager.default.fileExists(atPath: url.path) {
                return url
            }
        }
        return directory.appendingPathComponent("\(UUID().uuidString)_\(filename)")
    }

    /// 把临时文件移动到「文件」App 的下载目录中，返回相对于 Documents/ 的稳定路径（容器 UUID 变化也能找到）。
    @discardableResult
    static func saveToDownloads(from src: URL, filename: String, subfolder: String = "") throws -> (url: URL, storedRef: String) {
        let dir = subfolder.isEmpty ? downloadRootURL : subfolderURL(subfolder)
        let dest = uniqueFileURL(in: dir, filename: filename)
        if FileManager.default.fileExists(atPath: dest.path) {
            try FileManager.default.removeItem(at: dest)
        }
        do {
            try FileManager.default.moveItem(at: src, to: dest)
        } catch {
            try FileManager.default.copyItem(at: src, to: dest)
        }
        let rel = dest.path.replacingOccurrences(of: documentsURL.path + "/", with: "")
        return (dest, rel)
    }

    /// 解析存储的路径引用（支持相对 Documents 路径、file:// URL、绝对路径或 ph:// 相册标识）
    static func resolveURL(_ ref: String) -> URL? {
        if ref.isEmpty || ref.hasPrefix("ph://") { return nil }
        if ref.hasPrefix("file://"), let u = URL(string: ref) {
            if FileManager.default.fileExists(atPath: u.path) { return u }
            let fallback = downloadRootURL.appendingPathComponent(u.lastPathComponent)
            return FileManager.default.fileExists(atPath: fallback.path) ? fallback : nil
        }
        if ref.hasPrefix("/") {
            if FileManager.default.fileExists(atPath: ref) { return URL(fileURLWithPath: ref) }
            // 容器 UUID 更新后尝试匹配 Documents/链接解析下载器 下同名文件
            if let range = ref.range(of: "/\(folderName)/") {
                let rel = String(ref[range.lowerBound...].dropFirst())
                let candidate = documentsURL.appendingPathComponent(rel)
                if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
            }
            return nil
        }
        let relURL = documentsURL.appendingPathComponent(ref)
        if FileManager.default.fileExists(atPath: relURL.path) { return relURL }
        return nil
    }

    static func refExists(_ ref: String) -> Bool {
        if ref.hasPrefix("ph://") {
            let localId = String(ref.dropFirst("ph://".count))
            let res = PHAsset.fetchAssets(withLocalIdentifiers: [localId], options: nil)
            return res.count > 0
        }
        return resolveURL(ref) != nil
    }

    static func trashFile(atPath path: String) -> Bool {
        let url = URL(fileURLWithPath: path)
        do {
            try FileManager.default.trashItem(at: url, resultingItemURL: nil)
            return true
        } catch {
            return false
        }
    }

    static func mimeOf(_ ext: String) -> String {
        switch ext.lowercased() {
        case "mp4", "m4v": return "video/mp4"
        case "webm": return "video/webm"
        case "mov": return "video/quicktime"
        case "m4a": return "audio/mp4"
        case "mp3": return "audio/mpeg"
        case "flac": return "audio/flac"
        case "jpg", "jpeg": return "image/jpeg"
        case "png": return "image/png"
        case "webp": return "image/webp"
        case "heic": return "image/heic"
        default: return "application/octet-stream"
        }
    }

    static func isVideoExtension(_ ext: String) -> Bool {
        ["mp4", "m4v", "mov", "webm", "ts", "mkv", "avi", "flv"].contains(ext.lowercased())
    }

    // MARK: - 相册写入（图文帖、封面、二维码、可选自动存相册视频）

    static func ensurePhotoWritePermission() async -> Bool {
        let status = PHPhotoLibrary.authorizationStatus(for: .addOnly)
        if status == .authorized || status == .limited { return true }
        if status == .notDetermined {
            let next = await PHPhotoLibrary.requestAuthorization(for: .addOnly)
            return next == .authorized || next == .limited
        }
        return false
    }

    static func ensurePhotoReadWritePermission() async -> Bool {
        let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        if status == .authorized || status == .limited { return true }
        if status == .notDetermined {
            let next = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
            return next == .authorized || next == .limited
        }
        return false
    }

    /// 把图片或视频保存到系统相册，返回 localIdentifier（可用于之后删除临时二维码或记录 ph://）
    static func saveMediaToPhotos(fileURL: URL, isVideo: Bool) async throws -> String {
        let ok = await ensurePhotoWritePermission()
        guard ok else {
            throw NSError(domain: "StorageManager", code: 1, userInfo: [NSLocalizedDescriptionKey: "没有系统相册写入权限，请在系统设置中开启"])
        }
        var localId = ""
        try await PHPhotoLibrary.shared().performChanges {
            let req: PHAssetChangeRequest?
            if isVideo {
                req = PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: fileURL)
            } else if let img = UIImage(contentsOfFile: fileURL.path) {
                req = PHAssetChangeRequest.creationRequestForAsset(from: img)
            } else {
                req = PHAssetChangeRequest.creationRequestForAssetFromImage(atFileURL: fileURL)
            }
            localId = req?.placeholderForCreatedAsset?.localIdentifier ?? ""
        }
        return localId
    }

    static func saveImageToPhotos(_ image: UIImage) async throws -> String {
        let ok = await ensurePhotoWritePermission()
        guard ok else {
            throw NSError(domain: "StorageManager", code: 1, userInfo: [NSLocalizedDescriptionKey: "没有系统相册写入权限，请在系统设置中开启"])
        }
        var localId = ""
        try await PHPhotoLibrary.shared().performChanges {
            let req = PHAssetChangeRequest.creationRequestForAsset(from: image)
            localId = req.placeholderForCreatedAsset?.localIdentifier ?? ""
        }
        return localId
    }

    static func deletePhotoAssets(localIdentifiers: [String]) async {
        guard !localIdentifiers.isEmpty else { return }
        let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        guard status == .authorized || status == .limited else { return }
        let assets = PHAsset.fetchAssets(withLocalIdentifiers: localIdentifiers, options: nil)
        guard assets.count > 0 else { return }
        try? await PHPhotoLibrary.shared().performChanges {
            PHAssetChangeRequest.deleteAssets(assets)
        }
    }
}
