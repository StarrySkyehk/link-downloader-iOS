import Foundation
import UIKit

/// 上次头像框选的位置（和电脑版 / 安卓版 crop.json 一致）：cx/cy 是旋转后图片上的相对坐标，zoom >= 1，rot = 0/90/180/270
struct CropState: Codable {
    var cx: Double
    var cy: Double
    var zoom: Double
    var rot: Int
}

struct AvatarEdit: Identifiable {
    let id = UUID()
    let image: UIImage
    let state: CropState?
    let isNew: Bool
}

/// 头像文件存储：Application Support/avatar/
enum AvatarStore {
    static let outSize: CGFloat = 512
    private static let srcMax: CGFloat = 2048

    private static var dirURL: URL {
        StorageManager.appSupportURL.appendingPathComponent("avatar", isDirectory: true)
    }

    static func load() -> UIImage? {
        let url = dirURL.appendingPathComponent("avatar.png")
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        return UIImage(contentsOfFile: url.path)
    }

    static func exists() -> Bool {
        FileManager.default.fileExists(atPath: dirURL.appendingPathComponent("avatar.png").path)
    }

    static func decode(data: Data) -> UIImage? {
        guard let raw = UIImage(data: data) else { return nil }
        let normalized = normalizeOrientation(raw)
        let maxSide = max(normalized.size.width, normalized.size.height)
        guard min(normalized.size.width, normalized.size.height) >= 8 else { return nil }
        if maxSide <= srcMax { return normalized }
        let ratio = srcMax / maxSide
        let target = CGSize(width: max(1, (normalized.size.width * ratio).rounded()),
                            height: max(1, (normalized.size.height * ratio).rounded()))
        let fmt = UIGraphicsImageRendererFormat.default()
        fmt.scale = 1
        return UIGraphicsImageRenderer(size: target, format: fmt).image { _ in
            normalized.draw(in: CGRect(origin: .zero, size: target))
        }
    }

    private static func normalizeOrientation(_ img: UIImage) -> UIImage {
        if img.imageOrientation == .up { return img }
        let fmt = UIGraphicsImageRendererFormat.default()
        fmt.scale = img.scale
        return UIGraphicsImageRenderer(size: img.size, format: fmt).image { _ in
            img.draw(in: CGRect(origin: .zero, size: img.size))
        }
    }

    static func loadSaved() -> AvatarEdit? {
        let d = dirURL
        let srcURL = ["source.png", "source.jpg"].map { d.appendingPathComponent($0) }
            .first { FileManager.default.fileExists(atPath: $0.path) }
        guard let srcURL, let img = UIImage(contentsOfFile: srcURL.path) else { return nil }
        let cropURL = d.appendingPathComponent("crop.json")
        let state = (try? Data(contentsOf: cropURL)).flatMap { try? JSONDecoder().decode(CropState.self, from: $0) }
        return AvatarEdit(image: img, state: state, isNew: false)
    }

    static func save(result: UIImage, state: CropState, source: UIImage?) {
        let d = dirURL
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        if let source {
            for old in ["source.png", "source.jpg"] {
                try? FileManager.default.removeItem(at: d.appendingPathComponent(old))
            }
            if let jpg = source.jpegData(compressionQuality: 0.92) {
                try? jpg.write(to: d.appendingPathComponent("source.jpg"))
            }
        }
        if let png = result.pngData() {
            let tmp = d.appendingPathComponent("avatar.tmp.png")
            let dst = d.appendingPathComponent("avatar.png")
            try? png.write(to: tmp)
            try? FileManager.default.removeItem(at: dst)
            try? FileManager.default.moveItem(at: tmp, to: dst)
        }
        if let json = try? JSONEncoder().encode(state) {
            try? json.write(to: d.appendingPathComponent("crop.json"))
        }
    }

    static func remove() {
        try? FileManager.default.removeItem(at: dirURL)
    }
}
