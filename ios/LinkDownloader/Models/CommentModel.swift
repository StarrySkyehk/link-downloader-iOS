import Foundation

struct CommentOpts: Codable, Equatable {
    var sort: String = "hot"       // "hot" | "time"
    var maxMain: Int = 500         // 0 = all
    var subMode: String = "limit"  // "all" | "limit" | "none"
    var subLimit: Int = 3
    var images: Bool = true
    var quality: String = "compressed" // "compressed" | "original"
    var avatars: Bool = true
    var html: Bool = true
    var xlsx: Bool = true
    var csv: Bool = false

    enum CodingKeys: String, CodingKey {
        case sort
        case maxMain = "max_main"
        case subMode = "sub_mode"
        case subLimit = "sub_limit"
        case images
        case quality
        case avatars
        case html
        case xlsx
        case csv
    }

    func toJson() -> String {
        guard let data = try? JSONEncoder().encode(self),
              let s = String(data: data, encoding: .utf8) else { return "{}" }
        return s
    }

    static func fromJson(_ s: String?) -> CommentOpts {
        guard let s, !s.isEmpty, let data = s.data(using: .utf8),
              let o = try? JSONDecoder().decode(CommentOpts.self, from: data) else {
            return CommentOpts()
        }
        return o
    }
}

struct CommentResult: Codable, Identifiable {
    var id: String { "\(folder)|\(time)" }
    let title: String
    let folder: String
    let htmlRef: String?
    let xlsxRef: String?
    let csvRef: String?
    let summary: String
    let notes: [String]
    let time: Double
    var fresh: Bool
}

private let BILI_COMMENT_RE = try! NSRegularExpression(
    pattern: #"(bilibili\.com/(video|bangumi/play|list/)|b23\.tv/|bili2233\.cn/|\bBV[0-9A-Za-z]{10}\b|\bav\d+\b|\bep\d+\b)"#,
    options: [.caseInsensitive]
)
private let YT_COMMENT_RE = try! NSRegularExpression(
    pattern: #"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/)|youtu\.be/)([0-9A-Za-z_-]{11})"#,
    options: []
)
private let BV_EXTRACT_RE = try! NSRegularExpression(pattern: #"\b(BV[0-9A-Za-z]{10})\b"#, options: [])
private let AV_EXTRACT_RE = try! NSRegularExpression(pattern: #"\bav(\d+)\b"#, options: [.caseInsensitive])
private let EP_EXTRACT_RE = try! NSRegularExpression(pattern: #"\bep(\d+)\b"#, options: [.caseInsensitive])

func commentPlatform(_ url: String) -> String {
    let range = NSRange(location: 0, length: url.utf16.count)
    if YT_COMMENT_RE.firstMatch(in: url, options: [], range: range) != nil { return "youtube" }
    if BILI_COMMENT_RE.firstMatch(in: url, options: [], range: range) != nil { return "bili" }
    return ""
}

func commentSupported(_ url: String) -> Bool {
    !commentPlatform(url).isEmpty
}

func commentKey(_ url: String) -> String {
    let range = NSRange(location: 0, length: url.utf16.count)
    if let m = YT_COMMENT_RE.firstMatch(in: url, options: [], range: range),
       let r = Range(m.range(at: 1), in: url) {
        return "yt:" + String(url[r])
    }
    if let m = BV_EXTRACT_RE.firstMatch(in: url, options: [], range: range),
       let r = Range(m.range(at: 1), in: url) {
        return "bili:" + String(url[r])
    }
    if let m = AV_EXTRACT_RE.firstMatch(in: url, options: [], range: range),
       let r = Range(m.range(at: 1), in: url) {
        return "bili:av" + String(url[r])
    }
    if let m = EP_EXTRACT_RE.firstMatch(in: url, options: [], range: range),
       let r = Range(m.range(at: 1), in: url) {
        return "bili:ep" + String(url[r])
    }
    return url.components(separatedBy: "#").first ?? url
}

func saveCommentFiles(_ r: [String: Any]) throws -> CommentResult {
    let outDirPath = (r["out_dir"] as? String) ?? ""
    let folder = (r["folder"] as? String) ?? StorageManager.safeName((r["title"] as? String) ?? "评论", maxLen: 60)
    let sub = "评论/\(folder)"
    let outDir = URL(fileURLWithPath: outDirPath, isDirectory: true)
    let files = (r["files"] as? [String: String]) ?? [:]

    func saveKey(_ key: String) -> String? {
        guard let name = files[key], !name.isEmpty else { return nil }
        let src = outDir.appendingPathComponent(name)
        guard FileManager.default.fileExists(atPath: src.path) else { return nil }
        return try? StorageManager.saveToDownloads(from: src, filename: name, subfolder: sub).storedRef
    }

    let htmlRef = saveKey("html")
    let xlsxRef = saveKey("xlsx")
    let csvRef = saveKey("csv")

    if let pics = r["pics"] as? [String] {
        for p in pics {
            let src = outDir.appendingPathComponent(p)
            if FileManager.default.fileExists(atPath: src.path) {
                _ = try? StorageManager.saveToDownloads(from: src, filename: src.lastPathComponent, subfolder: "\(sub)/图片")
            }
        }
    }

    let nMain = (r["n_main"] as? NSNumber)?.intValue ?? 0
    let nSub = (r["n_sub"] as? NSNumber)?.intValue ?? 0
    let nPics = (r["n_pics"] as? NSNumber)?.intValue ?? 0
    var summary = "主评论 \(nMain) 条、楼中楼 \(nSub) 条" + (nPics > 0 ? "、图片 \(nPics) 张" : "")
    if let stopped = r["stopped"] as? String, !stopped.isEmpty {
        summary = "没有抓完（\(stopped)）：\(summary)"
    }
    let notes = (r["notes"] as? [String]) ?? []
    return CommentResult(
        title: (r["title"] as? String) ?? folder,
        folder: folder,
        htmlRef: htmlRef,
        xlsxRef: xlsxRef,
        csvRef: csvRef,
        summary: summary,
        notes: notes,
        time: Date().timeIntervalSince1970,
        fresh: true
    )
}

@MainActor
func commentEstimate(job: CommentJob, opts: CommentOpts, hasKey: Bool) -> String {
    let count = job.count
    if count <= 0 {
        return job.youtube ? "" : "每页之间会停半秒左右，免得被 B站限流。"
    }
    let c = Double(count)
    let mains = c * 0.35
    let want = opts.maxMain > 0 ? min(mains, Double(opts.maxMain)) : mains
    let share = mains > 0 ? want / mains : 0.0
    var reqs = ceil(want / 20.0) + 1.0
    if opts.subMode != "none" {
        var subs = (c - mains) * share
        if opts.subMode == "limit" { subs = min(subs, want * Double(min(opts.subLimit, 8))) }
        reqs += want * 0.18 + subs / 20.0
    }
    var sec = reqs * 0.9 + (want + (c - mains) * share) * 0.01 + 3.0
    if job.youtube {
        let subs = opts.subMode == "none" ? 0.0 : (c - mains) * share
        sec = hasKey
            ? 3.0 + want / 100.0 + (opts.subMode == "none" ? 0.0 : want * 0.04)
            : 10.0 + want / 20.0 * 1.2 + (opts.subMode == "none" ? 0.0 : want * 0.3 + subs / 10.0 * 1.2)
        let prefix = sec < 60 ? "预计不到 1 分钟" : "预计大约 \(Int(ceil(sec / 60.0))) 分钟"
        return "\(prefix)（只是估计）。"
    }
    let prefix = sec < 60 ? "预计不到 1 分钟" : "预计大约 \(Int(ceil(sec / 60.0))) 分钟"
    return "\(prefix)（只是估计），每页之间会停半秒左右，免得被 B站限流。"
}

@MainActor
final class CommentJob: ObservableObject, Identifiable {
    let id: String = UUID().uuidString
    let url: String
    let title: String
    let count: Int
    var youtube: Bool { commentPlatform(url) == "youtube" }
    var pf: String { youtube ? "YouTube" : "B站" }

    @Published var shown: Bool = true
    @Published var running: Bool = false
    @Published var stopping: Bool = false
    @Published var status: String = ""
    @Published var frac: Double = 0
    @Published var error: String = ""
    @Published var result: CommentResult?

    var cb: CommentCallback?

    init(url: String, title: String, count: Int) {
        self.url = url
        self.title = title
        self.count = count
    }

    func apply(_ d: [String: Any]) {
        let stage = (d["stage"] as? String) ?? ""
        let main = (d["main"] as? NSNumber)?.intValue ?? 0
        let mainTarget = (d["main_target"] as? NSNumber)?.intValue ?? 0
        let mainTotal = (d["main_total"] as? NSNumber)?.intValue ?? 0
        let sub = (d["sub"] as? NSNumber)?.intValue ?? 0
        let subTarget = (d["sub_target"] as? NSNumber)?.intValue ?? 0
        let media = (d["media"] as? NSNumber)?.intValue ?? 0
        let mediaTotal = (d["media_total"] as? NSNumber)?.intValue ?? 0
        let countNow = (d["count"] as? NSNumber)?.intValue ?? 0
        let countGoal = (d["count_goal"] as? NSNumber)?.intValue ?? max(1, count)
        let wait = (d["wait"] as? NSNumber)?.intValue ?? 0

        var parts: [String] = []
        if stage == "all" {
            if main > 0 {
                parts.append("正在第 \(main)" + (mainTarget > 0 ? " / \(mainTarget)" : "") + " 条主评论")
            }
        } else if mainTarget > 0 && stage == "main" {
            parts.append("主评论 \(main) / \(mainTarget)")
        } else if stage != "start" && main > 0 {
            parts.append("主评论 \(main)")
        }
        if ["sub", "media", "export"].contains(stage) && subTarget > 0 {
            parts.append("楼中楼 \(sub) / \(subTarget)")
        }
        if ["media", "export"].contains(stage) && mediaTotal > 0 {
            parts.append("图片 \(media) / \(mediaTotal)")
        }
        if stage == "export" {
            parts.append("正在生成文件…")
        }
        if wait > 0 {
            parts.append("\(pf) 说太频繁了，等 \(wait) 秒再继续")
        }
        status = parts.isEmpty ? "正在获取视频信息…" : parts.joined(separator: " · ")

        let mainGoal = max(1.0, mainTarget > 0 ? Double(mainTarget) : Double(mainTotal) * 0.35)
        switch stage {
        case "all":
            let ratio = (mainTarget > 0 && main > 0)
                ? Double(main) / Double(mainTarget)
                : Double(countNow) / Double(max(1, countGoal))
            frac = 0.8 * min(1.0, ratio)
        case "main":
            frac = 0.35 * min(1.0, Double(main) / mainGoal)
        case "sub":
            frac = 0.35 + 0.45 * min(1.0, Double(sub) / Double(max(1, subTarget)))
        case "media":
            frac = 0.8 + 0.17 * min(1.0, Double(media) / Double(max(1, mediaTotal)))
        case "export":
            frac = 0.97
        default:
            break
        }
    }
}
