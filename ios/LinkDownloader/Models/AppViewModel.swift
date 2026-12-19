import Combine
import CoreText
import Foundation
import SwiftUI
import UIKit

enum NavPage: Equatable {
    case home
    case tasks
    case history
    case search
    case settings
}

struct BiliAccount {
    var loggedIn: Bool = false
    var name: String = ""
    var vipLabel: String = ""
    var expired: Bool = false
}

struct CookieSite: Identifiable, Hashable {
    var id: String { site }
    let site: String
    let name: String
    let count: Int
    let ageDays: Int
    let expires: Int64
}

struct HistoryRecord: Identifiable, Hashable {
    let id: Int64
    let title: String
    let platform: String
    let quality: String
    let filepath: String
    let size: Int64
    let ts: Double
    let url: String
    let exists: Bool
    let sectionId: Int64
    let origTitle: String
}

struct ParseRecord: Identifiable, Hashable {
    let id: Int64
    let kind: String
    let title: String
    let origTitle: String
    let platform: String
    let url: String
    let info: String
    let ts: Double
    let sectionId: Int64
}

struct AppSection: Identifiable, Hashable {
    let id: Int64
    let name: String
    let icon: String
    let builtin: Bool
    let count: Int
    let kind: String // "video" | "pan"
    let hidden: Bool
}

struct SectionEdit: Identifiable {
    let id: String = UUID().uuidString
    let section: AppSection?
    let moveIn: HistoryRecord?
    let kind: String
    let moveParse: ParseRecord?
}

struct Episode: Identifiable, Hashable {
    var id: Int { index }
    let index: Int
    let url: String
    let title: String
    let duration: Double
    let invalid: Bool
}

struct EpisodeSource: Identifiable, Hashable {
    var id: String { key }
    let key: String
    let label: String
    let count: Int
}

@MainActor
final class EpisodeSheet: ObservableObject, Identifiable {
    let id: String = UUID().uuidString
    let kind: String
    let title: String
    let current: Int
    let key: String
    let sources: [EpisodeSource]
    @Published var episodes: [Episode]
    @Published var source: String
    @Published var switching: Bool = false

    init(
        kind: String,
        title: String,
        current: Int,
        episodes: [Episode],
        key: String,
        sources: [EpisodeSource],
        source: String
    ) {
        self.kind = kind
        self.title = title
        self.current = current
        self.episodes = episodes
        self.key = key
        self.sources = sources
        self.source = source
    }
}

struct CoreStatus {
    var ytDlpVersion: String = ""
    var ejsVersion: String = ""
    var updated: Bool = false
    var canReset: Bool = false
    var latestVersion: String = ""
    var hasUpdate: Bool = false
    var updating: Bool = false
    var progress: Double = 0
    var note: String = ""
}

struct UpdateNoteSection: Identifiable {
    let id: String = UUID().uuidString
    let title: String
    let items: [String]
}

struct AppUpdateInfo: Identifiable {
    var id: String { version }
    let version: String
    let url: String
    let downloadUrl: String
    let assetName: String
    let size: Int64
    let body: String
    let groups: [UpdateNoteSection]
    let publishedAt: String
    let rawDict: [String: Any]
}

struct CookieValidity: Hashable {
    let state: String // "ok", "expired", "offline", "unknown"
    let text: String
}

struct HelpGuideStep: Identifiable, Hashable {
    var id: String { title }
    let icon: String
    let title: String
    let body: String
}

struct HelpGuideQA: Identifiable, Hashable {
    var id: String { q }
    let q: String
    let a: String
    let group: String
}

struct HelpGuideData {
    let steps: [HelpGuideStep]
    let faq: [HelpGuideQA]
}

struct DetailsSheetData: Identifiable {
    var id: Int64 { recordId }
    let recordId: Int64
    let title: String
    let thumb: String
    let rows: [[String]]
}

struct SiteLoginTarget: Identifiable {
    var id: String { key }
    let key: String
    let name: String
    let url: String
    let domains: [String]
    let cookieNames: [String]

    static let presets: [SiteLoginTarget] = [
        SiteLoginTarget(
            key: "youtube",
            name: "YouTube",
            url: "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fm.youtube.com%2F",
            domains: ["youtube.com", "google.com"],
            cookieNames: ["SID", "HSID", "SSID", "SAPISID", "LOGIN_INFO"]
        ),
        SiteLoginTarget(
            key: "twitter",
            name: "X (Twitter)",
            url: "https://x.com/i/flow/login",
            domains: ["x.com", "twitter.com"],
            cookieNames: ["auth_token", "ct0"]
        ),
        SiteLoginTarget(
            key: "douyin",
            name: "抖音",
            url: "https://www.douyin.com/",
            domains: ["douyin.com"],
            cookieNames: ["sessionid", "sessionid_ss"]
        ),
        SiteLoginTarget(
            key: "tiktok",
            name: "TikTok",
            url: "https://www.tiktok.com/login",
            domains: ["tiktok.com"],
            cookieNames: ["sessionid", "sid_tt"]
        ),
        SiteLoginTarget(
            key: "instagram",
            name: "Instagram",
            url: "https://www.instagram.com/accounts/login/",
            domains: ["instagram.com"],
            cookieNames: ["sessionid", "ds_user_id"]
        ),
        SiteLoginTarget(
            key: "xiaohongshu",
            name: "小红书",
            url: "https://www.xiaohongshu.com/",
            domains: ["xiaohongshu.com"],
            cookieNames: ["web_session"]
        ),
        SiteLoginTarget(
            key: "kuaishou",
            name: "快手",
            url: "https://www.kuaishou.com/",
            domains: ["kuaishou.com"],
            cookieNames: ["passToken", "userId"]
        ),
    ]
}

enum AppFontStore {
    private static var registeredFonts: [String: String] = [:]

    static var fontDirectory: URL {
        let appSup = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        let dir = appSup.appendingPathComponent("Fonts", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static func fileURL(for kind: String) -> URL {
        fontDirectory.appendingPathComponent("custom_\(kind).font")
    }

    static func registerAll() {
        registerBundledFonts()
        for kind in ["sans", "serif", "mono"] {
            let u = fileURL(for: kind)
            if FileManager.default.fileExists(atPath: u.path), let name = registerFontFile(u) {
                registeredFonts[kind] = name
            }
        }
    }

    private static func registerBundledFonts() {
        let exts = ["ttf", "otf"]
        for ext in exts {
            let urls = Bundle.main.urls(forResourcesWithExtension: ext, subdirectory: nil) ?? []
            for url in urls {
                CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
            }
            let subUrls = Bundle.main.urls(forResourcesWithExtension: ext, subdirectory: "Fonts") ?? []
            for url in subUrls {
                CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
            }
        }
    }

    @discardableResult
    static func registerFontFile(_ url: URL) -> String? {
        guard let provider = CGDataProvider(url: url as CFURL),
              let cgFont = CGFont(provider),
              let psName = cgFont.postScriptName as String? else {
            return nil
        }
        CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        return psName
    }

    static func customPostScriptName(for kind: String) -> String? {
        registeredFonts[kind]
    }

    static func unregister(kind: String) {
        let u = fileURL(for: kind)
        if FileManager.default.fileExists(atPath: u.path) {
            CTFontManagerUnregisterFontsForURL(u as CFURL, .process, nil)
            try? FileManager.default.removeItem(at: u)
        }
        registeredFonts.removeValue(forKey: kind)
    }

    static func setCustom(kind: String, name: String) {
        registeredFonts[kind] = name
    }
}

private actor ParseLimiter {
    private var permits: Int
    private var waiters: [CheckedContinuation<Void, Never>] = []

    init(permits: Int) { self.permits = permits }

    func acquire() async {
        if permits > 0 { permits -= 1; return }
        await withCheckedContinuation { waiters.append($0) }
    }

    func release() {
        if waiters.isEmpty { permits += 1 }
        else { waiters.removeFirst().resume() }
    }
}

@MainActor
final class AppViewModel: ObservableObject {
    // Readiness & errors
    @Published var ready: Bool = false
    @Published var initError: String = ""

    // Navigation & overlays
    @Published var page: NavPage = .home
    @Published var drawerOpen: Bool = false
    @Published var fresh: Bool = false
    @Published var homeRequest: Int = 0

    // Toast
    @Published var message: String = ""
    @Published var toastSeq: Int = 0

    // Input & results
    @Published var inputText: String = ""
    @Published var items: [VideoItem] = []

    // Sheets & Modals
    @Published var episodeSheet: EpisodeSheet?
    @Published var loadingEpisodes: Bool = false
    @Published var duplicate: (VideoItem, HistoryHit)?
    @Published var showBiliLogin: Bool = false
    @Published var siteLoginTarget: SiteLoginTarget?
    @Published var showCookieManager: Bool = false
    @Published var showCookieHelp: Bool = false
    @Published var renaming: HistoryRecord?
    @Published var moving: HistoryRecord?
    @Published var renamingParse: ParseRecord?
    @Published var movingParse: ParseRecord?
    @Published var sectionEditor: SectionEdit?
    @Published var appUpdateModal: AppUpdateInfo?
    @Published var commentJob: CommentJob?
    @Published var galleryItem: VideoItem?
    @Published var clipItem: VideoItem?
    @Published var detailsSheet: DetailsSheetData?
    @Published var showHelp: Bool = false
    @Published var showTour: Bool = false
    @Published var showQrScanner: Bool = false
    @Published var helpData: HelpGuideData?

    // Greeting & Persona
    @Published var greeting: String = Greetings.pick(name: "")
    private var greetSlot: String = Greetings.slot()
    @Published var nickname: String = ""
    @Published var avatar: UIImage?
    @Published var avatarEdit: AvatarEdit?

    // Theme & Typography
    @Published var themeMode: String = "system" // "system", "light", "dark"
    @Published var darkOled: Bool = false
    @Published var fontScale: Int = 100
    @Published var sideFontScale: Int = 100
    @Published var fontNames: [String: String] = ["sans": "", "serif": "", "mono": ""]
    @Published var showTips: Bool = true
    @Published var fontGeneration: Int = 0

    // Download preferences
    @Published var defaultRes: Int = 1080
    @Published var audioOnly: Bool = false
    @Published var wantSubs: Bool = true
    @Published var wantCover: Bool = false
    @Published var wantDanmaku: Bool = false
    @Published var danmakuFps: Int = 60
    @Published var danmakuArea: Int = 75
    @Published var danmakuHevc: Bool = true
    @Published var danmakuPreferFps: Bool = false
    @Published var saveToPhotos: Bool = true
    @Published var folderMode: String = "platform"
    @Published var showHdr: Bool = false
    @Published var codecPref: String = "compat"
    @Published var connections: Int = 8
    @Published var netMode: String = "ask" // ask, continue, wifi
    @Published var libraryView: String = "list" // list, grid
    @Published var tourShown: Bool = false

    // Accounts & Updates
    @Published var bili: BiliAccount?
    @Published var cookieSites: [CookieSite] = []
    @Published var cookieValidity: [String: CookieValidity] = [:]
    @Published var core: CoreStatus = CoreStatus()
    @Published var autoCoreUpdate: Bool = true
    @Published var coreChannel: String = "stable"
    @Published var appUpdate: AppUpdateInfo?
    @Published var appBannerHidden: Bool = false
    @Published var checkAppUpdate: Bool = true
    @Published var appDlActive: Bool = false
    @Published var appDlProgress: Double = 0
    @Published var appDlSpeed: String = ""
    @Published var appDlStage: String = ""
    @Published var appDlPath: URL?
    @Published var appDlError: String = ""
    @Published var appDlBad: Bool = false
    private var appDlCb: DownloadCallback?

    // History, Parses, Sections, Search
    @Published var historySearch: String = ""
    @Published var historyMode: String = "parses" // "parses" | "downloads"
    @Published var historyKind: String = ""       // "" | "video" | "pan"
    @Published var historySection: Int64 = -1
    @Published var sections: [AppSection] = []
    @Published var parses: [ParseRecord] = []
    @Published var history: [HistoryRecord] = []
    @Published var recent: [HistoryRecord] = []
    @Published var parseCounts: [String: Int] = [:]
    @Published var searchQuery: String = ""
    @Published var searchResults: [HistoryRecord] = []
    @Published var searchParses: [ParseRecord] = []

    // Comment preferences
    @Published var commentOpts: CommentOpts
    @Published var ytApiKey: String = ""

    // Submodels
    let pan = PanModel()
    let tg = TgModel()
    let cloud = CloudModel()
    let repo = DownloadRepo.shared
    let netGuard = NetGuard.shared

    private let parseLimiter = ParseLimiter(permits: 3)
    private var cancellables: Set<AnyCancellable> = []
    private var danmakuHintsCache: [String: String] = [:]
    private let ud = UserDefaults.standard

    var appVersion: String {
        (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "2.9.2"
    }

    var appBuild: String {
        (Bundle.main.infoDictionary?["CFBundleVersion"] as? String) ?? "22"
    }

    var showUpdateBanner: AppUpdateInfo? {
        guard let up = appUpdate else { return nil }
        let skipped = ud.string(forKey: "skip_app_version") ?? ""
        if appBannerHidden || skipped == up.version { return nil }
        return up
    }

    init() {
        AppFontStore.registerAll()

        themeMode = ud.string(forKey: "theme") ?? "system"
        darkOled = ud.bool(forKey: "dark_oled")
        fontScale = ud.object(forKey: "font_scale") as? Int ?? 100
        sideFontScale = ud.object(forKey: "side_font_scale") as? Int ?? 100
        fontNames = [
            "sans": ud.string(forKey: "font_sans_name") ?? "",
            "serif": ud.string(forKey: "font_serif_name") ?? "",
            "mono": ud.string(forKey: "font_mono_name") ?? "",
        ]
        showTips = ud.object(forKey: "show_tips") as? Bool ?? true
        nickname = ud.string(forKey: "nickname") ?? ""

        defaultRes = ud.object(forKey: "default_res") as? Int ?? 1080
        audioOnly = ud.bool(forKey: "audio_only")
        wantSubs = ud.object(forKey: "want_subs") as? Bool ?? true
        wantCover = ud.object(forKey: "want_cover") as? Bool ?? false
        wantDanmaku = ud.object(forKey: "want_danmaku") as? Bool ?? false
        danmakuFps = ud.object(forKey: "danmaku_fps") as? Int ?? 60
        let rawArea = ud.object(forKey: "danmaku_area") as? Int ?? 75
        danmakuArea = [10, 25, 50, 75, 100].contains(rawArea) ? rawArea : 75
        danmakuHevc = ud.object(forKey: "danmaku_hevc") as? Bool ?? true
        danmakuPreferFps = ud.object(forKey: "danmaku_prefer_fps") as? Bool ?? false
        saveToPhotos = ud.object(forKey: "save_to_photos") as? Bool ?? true
        folderMode = ud.string(forKey: "folder_mode") ?? "platform"
        showHdr = ud.bool(forKey: "show_hdr")
        codecPref = ud.string(forKey: "codec_pref") ?? "compat"
        connections = ud.object(forKey: "connections") as? Int ?? 8
        netMode = ud.string(forKey: "net_mode") ?? "ask"
        libraryView = ud.string(forKey: "library_view") ?? "list"
        tourShown = ud.bool(forKey: "tour_shown")
        autoCoreUpdate = ud.object(forKey: "auto_core_update") as? Bool ?? true
        coreChannel = ud.string(forKey: "core_channel") ?? "stable"
        checkAppUpdate = ud.object(forKey: "check_app_update") as? Bool ?? true
        ytApiKey = ud.string(forKey: "yt_api_key") ?? ""
        commentOpts = CommentOpts.fromJson(ud.string(forKey: "comment_opts"))

        avatar = AvatarStore.load()
        greeting = Greetings.pick(name: nickname)

        // Sync repo preferences
        repo.wantSubs = wantSubs
        repo.wantCover = wantCover
        repo.wantDanmaku = wantDanmaku
        repo.danmakuFps = danmakuFps
        repo.danmakuArea = danmakuArea
        repo.danmakuHevc = danmakuHevc
        repo.danmakuPreferFps = danmakuPreferFps
        repo.saveToPhotos = saveToPhotos
        repo.folderMode = folderMode

        repo.onMessage = { [weak self] msg in
            Task { @MainActor in self?.toast(msg) }
        }
        repo.onDone = { [weak self] task in
            Task { @MainActor in self?.onDownloaded(task) }
        }

        netGuard.mode = netMode
        netGuard.onMessage = { [weak self] msg in
            Task { @MainActor in self?.toast(msg) }
        }
        netGuard.onResumeAppUpdate = { [weak self] in
            Task { @MainActor in
                if let up = self?.appUpdateModal ?? self?.appUpdate {
                    self?.startAppDownload(info: up, mirror: true)
                }
            }
        }
        netGuard.start()

        pan.attach(to: self)
        tg.attach(to: self)
        cloud.attach(to: self)

        // Forward nested ObservableObject changes so views reading `vm.pan.*`, `vm.tg.*`, etc. refresh reliably
        pan.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)
        tg.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)
        cloud.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)
        repo.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)
        netGuard.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)
        PanEngine.shared.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }.store(in: &cancellables)

        bootEngines()
    }

    private func bootEngines() {
        PanEngine.shared.start()
        BackgroundKeeper.shared.requestNotificationPermissionIfNeeded()

        Task.detached(priority: .userInitiated) {
            do {
                try PyBridge.shared.ensureInitialized()
                await MainActor.run {
                    self.ready = true
                    self.initError = ""
                    PyBridge.shared.setCodecPref(self.codecPref)
                    PyBridge.shared.setShowHdr(self.showHdr)
                    PyBridge.shared.setConnections(self.connections)
                }
                await self.initialDataLoad()
            } catch {
                await MainActor.run {
                    self.initError = "初始化解析引擎失败：\(error.localizedDescription)"
                    self.toast(self.initError)
                }
            }
        }
    }

    private func initialDataLoad() async {
        refreshBili()
        refreshCookies()
        loadHistory()
        loadCoreInfo()
        loadHelpGuide()
        cloud.initSetup()
        Task.detached(priority: .background) {
            _ = PyBridge.shared.preload()
        }
        if !tourShown {
            showTour = true
        }
        if autoCoreUpdate {
            checkCoreLatest(silent: true, autoApply: true)
        }
        if checkAppUpdate {
            checkAppUpdateNow(silent: true)
        }
    }

    func toast(_ text: String) {
        message = text
        toastSeq += 1
    }

    private func awaitReady() async {
        while !ready && initError.isEmpty {
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    // MARK: - Appearance & Fonts & Profile

    func changeTheme(_ mode: String) {
        themeMode = mode
        ud.set(mode, forKey: "theme")
    }

    func changeOled(_ on: Bool) {
        darkOled = on
        ud.set(on, forKey: "dark_oled")
    }

    func changeFontScale(_ v: Int) {
        fontScale = min(160, max(80, v))
        ud.set(fontScale, forKey: "font_scale")
    }

    func changeSideFontScale(_ v: Int) {
        sideFontScale = min(160, max(80, v))
        ud.set(sideFontScale, forKey: "side_font_scale")
    }

    func changeShowTips(_ on: Bool) {
        showTips = on
        ud.set(on, forKey: "show_tips")
    }

    func importFont(kind: String, url: URL) {
        Task.detached(priority: .userInitiated) {
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let name = url.lastPathComponent.isEmpty ? "自选字体" : url.lastPathComponent
            let dest = AppFontStore.fileURL(for: kind)
            AppFontStore.unregister(kind: kind)
            var psName: String?
            do {
                try FileManager.default.copyItem(at: url, to: dest)
                psName = AppFontStore.registerFontFile(dest)
                if psName == nil {
                    try? FileManager.default.removeItem(at: dest)
                }
            } catch {
                psName = nil
            }
            await MainActor.run {
                guard let psName else {
                    self.toast("这不是可用的字体文件（请选 .ttf 或 .otf）")
                    return
                }
                AppFontStore.setCustom(kind: kind, name: psName)
                self.ud.set(name, forKey: "font_\(kind)_name")
                self.fontNames[kind] = name
                self.fontGeneration += 1
                self.toast("已换成「\(name)」")
            }
        }
    }

    func resetFont(kind: String) {
        AppFontStore.unregister(kind: kind)
        ud.removeObject(forKey: "font_\(kind)_name")
        fontNames[kind] = ""
        fontGeneration += 1
        toast("已恢复默认字体")
    }

    func changeNickname(_ name: String) {
        nickname = String(name.trimmingCharacters(in: .whitespacesAndNewlines).prefix(20))
        ud.set(nickname, forKey: "nickname")
        newGreeting()
    }

    func openAvatarData(_ data: Data) {
        Task.detached(priority: .userInitiated) {
            let img = AvatarStore.decode(data: data)
            await MainActor.run {
                if let img {
                    self.avatarEdit = AvatarEdit(image: img, state: nil, isNew: true)
                } else {
                    self.toast("打不开这张图片")
                }
            }
        }
    }

    func adjustAvatar() {
        Task.detached(priority: .userInitiated) {
            let saved = AvatarStore.loadSaved()
            await MainActor.run {
                if let saved {
                    self.avatarEdit = saved
                } else {
                    self.toast("找不到原图，请重新选择图片")
                }
            }
        }
    }

    func saveAvatar(result: UIImage, state: CropState, source: UIImage?) {
        avatarEdit = nil
        avatar = result
        Task.detached(priority: .userInitiated) {
            AvatarStore.save(result: result, state: state, source: source)
            await MainActor.run {
                self.toast("✓ 头像已更新")
            }
        }
    }

    func removeAvatar() {
        avatar = nil
        Task.detached(priority: .utility) { AvatarStore.remove() }
        toast("已移除头像")
    }

    func newGreeting() {
        greetSlot = Greetings.slot()
        greeting = Greetings.pick(name: nickname)
    }

    func refreshGreeting(force: Bool = false) {
        if force || greetSlot != Greetings.slot() {
            newGreeting()
        }
    }

    // MARK: - Download Option Toggles

    func chooseDefaultRes(_ res: Int) {
        defaultRes = res
        ud.set(res, forKey: "default_res")
    }

    func toggleAudioOnly(_ on: Bool) {
        audioOnly = on
        ud.set(on, forKey: "audio_only")
        for item in items where item.state == "ok" && item.images.isEmpty {
            item.selected = pickDefaultOptionIndex(options: item.options, targetRes: defaultRes)
        }
    }

    func toggleSubs(_ on: Bool) {
        wantSubs = on
        repo.wantSubs = on
        ud.set(on, forKey: "want_subs")
    }

    func toggleCover(_ on: Bool) {
        wantCover = on
        repo.wantCover = on
        ud.set(on, forKey: "want_cover")
    }

    func toggleDanmaku(_ on: Bool) {
        wantDanmaku = on
        repo.wantDanmaku = on
        ud.set(on, forKey: "want_danmaku")
        toast(on ? "B站视频将只下载弹幕版（下载完会在手机上生成，需要等一会儿）" : "将只下载原视频")
    }

    func chooseDanmakuFps(_ fps: Int) {
        danmakuFps = fps
        repo.danmakuFps = fps
        ud.set(fps, forKey: "danmaku_fps")
        toast(fps == 120 ? "弹幕 120 帧：高刷屏上更顺滑，文件更大、生成更久" : "弹幕 60 帧")
    }

    func chooseDanmakuArea(_ area: Int) {
        let valid = [10, 25, 50, 75, 100].contains(area) ? area : 75
        danmakuArea = valid
        repo.danmakuArea = valid
        ud.set(valid, forKey: "danmaku_area")
        toast("弹幕显示区域：画面顶部 \(valid)%")
    }

    func chooseDanmakuHevc(_ on: Bool) {
        danmakuHevc = on
        repo.danmakuHevc = on
        ud.set(on, forKey: "danmaku_hevc")
        toast(on ? "弹幕版：H.264 跑不了时改用 HEVC" : "弹幕版只用 H.264，任何设备都能放")
    }

    func chooseDanmakuPreferFps(_ on: Bool) {
        danmakuPreferFps = on
        repo.danmakuPreferFps = on
        ud.set(on, forKey: "danmaku_prefer_fps")
        toast(on ? "优先保证 120 帧率，超限则适当降分辨率" : "优先保证清晰度，超限则降为 60 帧")
    }

    func toggleSaveToPhotos(_ on: Bool) {
        saveToPhotos = on
        repo.saveToPhotos = on
        ud.set(on, forKey: "save_to_photos")
    }

    func chooseFolderMode(_ mode: String) {
        folderMode = mode
        repo.folderMode = mode
        ud.set(mode, forKey: "folder_mode")
    }

    func toggleShowHdr(_ on: Bool) {
        showHdr = on
        ud.set(on, forKey: "show_hdr")
        Task.detached { PyBridge.shared.setShowHdr(on) }
        toast(on ? "之后解析的视频会列出 HDR / 杜比视界版本" : "之后解析的视频只列出普通（SDR）版本")
    }

    func chooseConnections(_ n: Int) {
        let clamped = min(32, max(1, n))
        connections = clamped
        ud.set(clamped, forKey: "connections")
        Task.detached { PyBridge.shared.setConnections(clamped) }
    }

    func chooseCodecPref(_ pref: String) {
        codecPref = pref
        ud.set(pref, forKey: "codec_pref")
        Task.detached { PyBridge.shared.setCodecPref(pref) }
        switch pref {
        case "quality": toast("体积优先：之后解析的视频优先选 AV1 / H.265，同画质文件更小")
        case "best": toast("画质优先：之后解析的视频同一清晰度选码率最高的")
        case "h264": toast("指定 H.264：所有设备通用，兼容性最好")
        case "h265": toast("指定 H.265：画质更高、文件更小")
        case "av1": toast("指定 AV1：更高压缩比，需较新芯片硬件解码")
        default: toast("兼容优先：之后解析的视频优先选 H.264，任何播放器都能放")
        }
    }

    func changeNetMode(_ mode: String) {
        netMode = mode
        ud.set(mode, forKey: "net_mode")
        netGuard.changeMode(mode)
    }

    func changeLibraryView(_ mode: String) {
        libraryView = mode == "grid" ? "grid" : "list"
        ud.set(libraryView, forKey: "library_view")
    }

    func markTourShown() {
        tourShown = true
        ud.set(true, forKey: "tour_shown")
        showTour = false
    }

    nonisolated static func parseHelpGuide(_ r: [String: Any]) -> HelpGuideData {
        let stepIcons = ["link", "sliders", "photo.on.rectangle", "person.crop.circle"]
        let rawTour = (r["tour"] as? [[Any]]) ?? []
        var steps: [HelpGuideStep] = rawTour.enumerated().compactMap { idx, pair in
            guard pair.count >= 2 else { return nil }
            let title = ((pair[0] as? String) ?? "").replacingOccurrences(of: "**", with: "")
            let body = ((pair[1] as? String) ?? "").replacingOccurrences(of: "**", with: "")
            guard !title.isEmpty else { return nil }
            let icon = idx < stepIcons.count ? stepIcons[idx] : "sparkle"
            return HelpGuideStep(icon: icon, title: title, body: body)
        }
        if steps.isEmpty, let legacy = r["steps"] as? [[String: Any]] {
            steps = legacy.map {
                HelpGuideStep(
                    icon: ($0["icon"] as? String) ?? "sparkle",
                    title: ($0["title"] as? String) ?? "",
                    body: ($0["body"] as? String) ?? ""
                )
            }
        }

        var faq: [HelpGuideQA] = []
        let rawGroups = (r["groups"] as? [[Any]]) ?? []
        for grp in rawGroups {
            guard grp.count >= 2,
                  let gName = grp[0] as? String,
                  let entries = grp[1] as? [[Any]] else { continue }
            for entry in entries {
                guard entry.count >= 2,
                      let q = entry[0] as? String,
                      let a = entry[1] as? String else { continue }
                faq.append(HelpGuideQA(
                    q: q.replacingOccurrences(of: "**", with: ""),
                    a: a.replacingOccurrences(of: "**", with: ""),
                    group: gName
                ))
            }
        }
        if faq.isEmpty, let legacyFaq = r["faq"] as? [[String: Any]] {
            faq = legacyFaq.map {
                HelpGuideQA(
                    q: ($0["q"] as? String) ?? "",
                    a: ($0["a"] as? String) ?? "",
                    group: ($0["group"] as? String) ?? "常见问题"
                )
            }
        }
        return HelpGuideData(steps: steps, faq: faq)
    }

    func loadHelpGuide() {
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let parsed = Self.parseHelpGuide(PyBridge.shared.helpJSON())
            if !parsed.steps.isEmpty || !parsed.faq.isEmpty {
                await MainActor.run {
                    self.helpData = parsed
                }
            }
        }
    }

    func danmakuHint(for item: VideoItem) -> String {
        guard wantDanmaku, item.danmaku, danmakuFps > 60 else { return "" }
        guard item.selected >= 0, item.selected < item.options.count else { return "" }
        let o = item.options[item.selected]
        if o.kind != "video" || o.res < 1440 { return "" }
        let key = "\(o.res)/\(danmakuFps)/\(danmakuHevc)/\(danmakuPreferFps)"
        if let cached = danmakuHintsCache[key] { return cached }
        let hint: String
        if o.res >= 2160 && !danmakuHevc {
            hint = danmakuPreferFps
                ? "4K H.264 无法 120 帧，生成弹幕版时会自动降为 1080P 120 帧（可在设置开启 HEVC）"
                : "4K H.264 最高 60 帧，弹幕版将按 60 帧生成"
        } else if o.res >= 2160 {
            hint = "4K 120 帧在手机上编码较慢、文件较大，生成时请耐心等待"
        } else {
            hint = ""
        }
        danmakuHintsCache[key] = hint
        return hint
    }

    // MARK: - Site Cookies & Bili Login

    func refreshCookies(check: Bool = false) {
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let st = PyBridge.shared.cookiesStatus()
            let parsed = Self.parseCookieSites(st)
            await MainActor.run { self.cookieSites = parsed }
            if check && !parsed.isEmpty {
                let checked = PyBridge.shared.loginsCheck(force: false)
                var map: [String: CookieValidity] = [:]
                for (siteKey, rawVal) in checked {
                    if let d = rawVal as? [String: Any] {
                        map[siteKey] = CookieValidity(
                            state: (d["state"] as? String) ?? "unknown",
                            text: (d["text"] as? String) ?? ""
                        )
                    }
                }
                await MainActor.run { self.cookieValidity = map }
            }
        }
    }

    func testCookieSite(_ site: CookieSite) {
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let r = PyBridge.shared.loginTest(site: site.site)
            let val = CookieValidity(
                state: (r["state"] as? String) ?? "unknown",
                text: (r["text"] as? String) ?? ""
            )
            await MainActor.run {
                self.cookieValidity[site.site] = val
                if !val.text.isEmpty {
                    self.toast("\(site.name)：\(val.text)")
                }
            }
        }
    }

    private nonisolated static func parseCookieSites(_ st: [String: Any]) -> [CookieSite] {
        let arr = (st["sites"] as? [[String: Any]]) ?? []
        return arr.map {
            CookieSite(
                site: ($0["site"] as? String) ?? "",
                name: ($0["name"] as? String) ?? "",
                count: ($0["count"] as? NSNumber)?.intValue ?? 0,
                ageDays: ($0["age_days"] as? NSNumber)?.intValue ?? 0,
                expires: ($0["expires"] as? NSNumber)?.int64Value ?? 0
            )
        }
    }

    func importCookies(from url: URL) {
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("import_cookies.txt")
            try? FileManager.default.removeItem(at: tmp)
            var result: [String: Any]
            do {
                try FileManager.default.copyItem(at: url, to: tmp)
                result = PyBridge.shared.cookiesImport(path: tmp.path)
            } catch {
                result = ["error": "读取文件失败：\(error.localizedDescription)"]
            }
            try? FileManager.default.removeItem(at: tmp)

            await MainActor.run {
                if let err = result["error"] as? String, !err.isEmpty {
                    self.toast(err)
                    return
                }
                self.cookieSites = Self.parseCookieSites(result)
                self.refreshCookies(check: true)
                let names = (result["imported"] as? [String]) ?? []
                let failed = self.items.filter { $0.state == "error" }
                failed.forEach { self.reparseVideoItem($0) }
                let joined = names.isEmpty ? "网站" : names.joined(separator: "、")
                let retrySuffix = failed.isEmpty ? "" : "，正在重新解析 \(failed.count) 个失败的链接"
                self.toast("✓ 已导入 \(joined) 的登录信息\(retrySuffix)")
            }
        }
    }

    func clearCookies(_ site: CookieSite) {
        Task.detached(priority: .userInitiated) {
            let r = PyBridge.shared.cookiesClear(site: site.site)
            let parsed = Self.parseCookieSites(r)
            await MainActor.run {
                self.cookieSites = parsed
                self.cookieValidity.removeValue(forKey: site.site)
                self.toast("已清除 \(site.name) 的登录信息")
            }
        }
    }

    func onSiteLoggedIn(name: String) {
        refreshCookies(check: true)
        let failed = items.filter { $0.state == "error" }
        failed.forEach { reparseVideoItem($0) }
        let suffix = failed.isEmpty ? "" : "，正在重新解析 \(failed.count) 个失败的链接"
        toast("✓ 已登录 \(name)，登录信息已加密保存\(suffix)")
    }

    func refreshBili() {
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let r = PyBridge.shared.biliStatus()
            let acc = BiliAccount(
                loggedIn: (r["logged_in"] as? Bool) ?? false,
                name: (r["name"] as? String) ?? "",
                vipLabel: (r["vip_label"] as? String) ?? "",
                expired: (r["expired"] as? Bool) ?? false
            )
            await MainActor.run { self.bili = acc }
        }
    }

    func refreshBiliIfOffline() {
        guard ready, let b = bili, b.loggedIn, b.name.isEmpty else { return }
        refreshBili()
    }

    func onBiliLoggedIn() {
        refreshBili()
        let biliItems = items.filter {
            $0.platform.hasPrefix("B站") || $0.url.contains("bilibili.com") || $0.url.contains("b23.tv")
        }
        biliItems.forEach { reparseVideoItem($0) }
        let suffix = biliItems.isEmpty ? "" : "，已重新解析 \(biliItems.count) 个 B站视频"
        toast("✓ B站登录成功\(suffix)")
    }

    func logoutBili() {
        Task.detached(priority: .userInitiated) {
            _ = PyBridge.shared.biliLogout()
            await MainActor.run {
                self.bili = BiliAccount(loggedIn: false)
                self.toast("已退出 B站登录")
            }
        }
    }

    // MARK: - Incoming Shared Files & URLs

    func handleIncomingURL(_ url: URL) {
        if url.scheme == "linkdownloader" {
            let comps = URLComponents(url: url, resolvingAgainstBaseURL: false)
            if let q = comps?.queryItems?.first(where: { $0.name == "url" || $0.name == "text" })?.value, !q.isEmpty {
                page = .home
                submit(q)
            }
            return
        }
        guard url.isFileURL else {
            page = .home
            submit(url.absoluteString)
            return
        }
        Task.detached(priority: .userInitiated) {
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let data = (try? Data(contentsOf: url, options: .mappedIfSafe)) ?? Data()
            let headData = data.prefix(256 * 1024)
            let headStr = String(data: headData, encoding: .utf8) ?? String(data: headData, encoding: .isoLatin1) ?? ""
            let ext = url.pathExtension.lowercased()

            let lines = headStr.components(separatedBy: .newlines)
            let cookieLines = lines.filter { line in
                let clean = line.hasPrefix("#HttpOnly_") ? String(line.dropFirst(10)) : line
                let cols = clean.split(separator: "\t", omittingEmptySubsequences: false)
                return cols.count == 7 && cols[0].contains(".")
            }.count
            let isCookies = headStr.contains("Netscape HTTP Cookie") || cookieLines >= 2
            let isTorrent = ext == "torrent" || (headStr.hasPrefix("d") && headStr.contains("4:infod"))

            await MainActor.run {
                self.page = .home
                if isCookies {
                    self.importCookies(from: url)
                } else if isTorrent {
                    self.openTorrentFile(url)
                } else if !headStr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    self.submit(headStr)
                } else {
                    self.toast("无法读取分享的文件")
                }
            }
        }
    }

    func openTorrentFile(_ url: URL) {
        Task.detached(priority: .userInitiated) {
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("torrents", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let stem = StorageManager.safeName(url.deletingPathExtension().lastPathComponent, maxLen: 60)
            let safeStem = stem.isEmpty ? "torrent" : stem
            let dest = dir.appendingPathComponent("\(safeStem)-\(Int(Date().timeIntervalSince1970) % 100000).torrent")
            try? FileManager.default.removeItem(at: dest)
            do {
                try FileManager.default.copyItem(at: url, to: dest)
                let size = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? NSNumber)?.int64Value ?? 0
                if size >= 1 && size <= (32 << 20) {
                    await MainActor.run { self.submit(dest.path) }
                } else {
                    try? FileManager.default.removeItem(at: dest)
                    await MainActor.run { self.toast("没能读取这个种子文件") }
                }
            } catch {
                await MainActor.run { self.toast("读取种子文件失败：\(error.localizedDescription)") }
            }
        }
    }

    // MARK: - Link Submission & Parsing

    func submit(_ rawText: String) {
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            toast("请先粘贴一个视频或网盘链接")
            return
        }
        page = .home

        Task {
            if !ready { await awaitReady() }
            if !ready {
                toast(initError.isEmpty ? "解析引擎还没准备好" : initError)
                return
            }

            let isLocalFile = FileManager.default.fileExists(atPath: text)
            let scanText: String
            if isLocalFile {
                scanText = text
            } else {
                scanText = await Task.detached(priority: .userInitiated) {
                    PyBridge.shared.unwrapLinks(text)
                }.value
            }

            // Detect netdisk / magnet / torrent / Telegram via Go pan-engine
            var detectedPan: [[String: Any]] = []
            var detectedTg: [[String: Any]] = []
            var claimedRaw: Set<String> = []

            // Wait briefly for pan-engine if user pasted a pan / magnet / t.me link on cold launch
            let looksPanOrTg = scanText.contains("t.me/") || scanText.contains("tg://saved")
                || scanText.contains("pan.baidu") || scanText.contains("quark.cn")
                || scanText.contains("123pan") || scanText.contains("123865") || scanText.contains("123912")
                || scanText.contains("mypikpak.com") || scanText.contains("pikpak.me")
                || scanText.contains("mega.nz") || scanText.contains("magnet:?") || scanText.hasSuffix(".torrent")
            if looksPanOrTg && !PanEngine.shared.alive {
                for _ in 0..<20 {
                    if PanEngine.shared.alive { break }
                    try? await Task.sleep(nanoseconds: 100_000_000)
                }
            }

            if PanEngine.shared.alive {
                let (panList, tgList) = await Task.detached(priority: .userInitiated) {
                    (PanEngine.shared.detect(text: scanText), PanEngine.shared.tgDetect(text: scanText))
                }.value
                for d in panList {
                    let prov = (d["provider"] as? String) ?? ""
                    if let raw = d["raw"] as? String, !raw.isEmpty { claimedRaw.insert(raw) }
                    if let u = d["url"] as? String, !u.isEmpty { claimedRaw.insert(u) }
                    if prov == TG_PROVIDER {
                        detectedTg.append(d)
                    } else if !prov.isEmpty {
                        detectedPan.append(d)
                    }
                }
                for d in tgList {
                    if let raw = d["raw"] as? String, !raw.isEmpty { claimedRaw.insert(raw) }
                    if let u = d["url"] as? String, !u.isEmpty { claimedRaw.insert(u) }
                    detectedTg.append(d)
                }
            }

            // Extract regular video URLs
            var videoUrls: [String] = []
            if !isLocalFile {
                let extracted = await Task.detached(priority: .userInitiated) {
                    PyBridge.shared.extractUrls(scanText)
                }.value
                videoUrls = extracted.filter { u in
                    !claimedRaw.contains(u) && !claimedRaw.contains { raw in u.contains(raw) || raw.contains(u) }
                }
            }

            if detectedPan.isEmpty && detectedTg.isEmpty && videoUrls.isEmpty {
                let reason = await Task.detached(priority: .userInitiated) {
                    PyBridge.shared.noLinkReason(scanText)
                }.value
                toast(reason.isEmpty ? "没有识别出链接，请检查复制的内容" : reason)
                return
            }

            if fresh {
                items.removeAll()
                pan.clear()
                tg.clear()
                fresh = false
            }

            var addedPan = 0
            var addedTg = 0
            if !detectedPan.isEmpty { addedPan = pan.addDetected(detectedPan) }
            if !detectedTg.isEmpty { addedTg = tg.addLinks(detectedTg) }
            if !videoUrls.isEmpty {
                submitUrls(videoUrls, fromCollection: false, autoRes: nil)
            } else if addedPan == 0 && addedTg == 0 {
                toast("已经在解析列表里了")
            }
            inputText = ""
        }
    }

    func openTelegramLinks(_ links: [[String: Any]]) {
        if fresh {
            items.removeAll()
            pan.clear()
            tg.clear()
            fresh = false
        }
        let n = tg.addLinks(links)
        page = .home
        homeRequest += 1
        if n == 0 { toast("已经在解析列表里了") }
    }

    func submitUrls(_ urls: [String], fromCollection: Bool, autoRes: Int?) {
        var added = 0
        for url in urls {
            if items.contains(where: { $0.url == url && $0.state != "error" }) { continue }
            let item = VideoItem(url: url, state: "parsing", expandMulti: !fromCollection, autoRes: autoRes)
            items.insert(item, at: 0)
            added += 1
            startParse(item)
        }
        if added == 0 && !urls.isEmpty {
            toast("已经在解析列表里了")
        }
    }

    func reparseVideoItem(_ item: VideoItem) {
        item.state = "parsing"
        item.error = ""
        item.detail = ""
        item.outdated = false
        item.needLogin = false
        startParse(item)
    }

    private func startParse(_ item: VideoItem) {
        Task {
            await parseLimiter.acquire()
            defer { Task { await self.parseLimiter.release() } }

            await awaitReady()
            let url = item.url
            let itemId = item.id
            let res: [String: Any] = await Task.detached(priority: .userInitiated) {
                PyBridge.shared.parse(url: url, probe: true) { note in
                    Task { @MainActor [weak self] in
                        guard let self, let target = self.items.first(where: { $0.id == itemId }) else { return }
                        target.parseNote = note
                    }
                    return true
                }
            }.value

            applyParseResult(res, to: item)
        }
    }

    private func applyParseResult(_ res: [String: Any], to item: VideoItem) {
        // Multi-video expansion from playlist/multi-part response
        if let videos = res["videos"] as? [[String: Any]], !videos.isEmpty {
            applySingleVideoDict(videos[0], to: item)
            if videos.count > 1, let baseIdx = items.firstIndex(where: { $0.id == item.id }) {
                var offset = 1
                for v in videos.dropFirst() {
                    let subUrl = (v["url"] as? String) ?? item.url
                    let subItem = VideoItem(url: subUrl, state: "parsing", expandMulti: false, autoRes: item.autoRes)
                    items.insert(subItem, at: baseIdx + offset)
                    applySingleVideoDict(v, to: subItem)
                    offset += 1
                }
            }
            if let playlist = res["playlist"] as? [String: Any] {
                item.sheetData = playlist
            }
            return
        }

        // Direct playlist/collection link
        if let playlist = res["playlist"] as? [String: Any] {
            item.parseNote = ""
            item.sheetData = playlist
            item.key = (playlist["key"] as? String) ?? (res["key"] as? String) ?? ""
            item.title = (playlist["title"] as? String) ?? (res["title"] as? String) ?? item.url
            item.platform = (res["platform"] as? String) ?? (playlist["platform"] as? String) ?? ""
            item.uploader = (res["uploader"] as? String) ?? (playlist["uploader"] as? String) ?? ""
            item.thumbURL = (res["thumbnail"] as? String) ?? (res["thumb"] as? String) ?? ""
            item.state = "list"
            let entries = (playlist["entries"] as? [[String: Any]]) ?? []
            if item.expandMulti && entries.count <= 1 {
                // Single item in playlist
            } else {
                episodeSheet = sheetOf(playlist)
            }
            afterParseRecorded()
            return
        }

        applySingleVideoDict(res, to: item)
    }

    private func applySingleVideoDict(_ res: [String: Any], to item: VideoItem) {
        item.parseNote = ""
        if let err = res["error"] as? String, !err.isEmpty {
            item.state = "error"
            item.error = err
            item.explainBody = (res["body"] as? String) ?? ""
            item.explainAct = (res["act"] as? String) ?? ""
            item.explainDead = (res["dead"] as? Bool) ?? false
            item.explainHelp = (res["help"] as? String) ?? ""
            item.latestError = (res["latest_error"] as? String) ?? ""
            item.logText = (res["log"] as? String) ?? ""
            item.detail = (res["raw"] as? String) ?? (res["detail"] as? String) ?? ""
            item.outdated = (res["outdated"] as? Bool) ?? false
            item.needLogin = (res["login"] as? Bool) ?? (res["need_login"] as? Bool) ?? (item.explainAct == "login")
            item.loginSite = (res["site"] as? String) ?? (res["login_site"] as? String) ?? ""
            item.loginHint = (res["login_hint"] as? String) ?? ""
            if item.outdated && autoCoreUpdate && !core.updating {
                checkCoreLatest(silent: true, autoApply: false)
            }
            return
        }

        item.key = (res["key"] as? String) ?? ""
        item.title = (res["title"] as? String) ?? item.url
        item.platform = (res["platform"] as? String) ?? ""
        item.uploader = (res["uploader"] as? String) ?? ""
        item.duration = (res["duration"] as? NSNumber)?.doubleValue ?? 0
        item.thumbURL = (res["thumbnail"] as? String) ?? (res["thumb"] as? String) ?? (res["cover"] as? String) ?? ""
        item.galleryText = (res["gallery"] as? String) ?? ""
        let rawImages = (res["images"] as? [[Any]]) ?? []
        item.images = rawImages.compactMap { row in
            guard row.count >= 4 else { return nil }
            let idx = (row[0] as? NSNumber)?.intValue ?? 0
            let thumb = (row[1] as? String) ?? ""
            let live = (row[2] as? Bool) ?? false
            let orig = (row[3] as? String) ?? ""
            return GalleryImageItem(id: idx, thumbURL: thumb, live: live, originalURL: orig)
        }
        item.pick = ""
        item.danmaku = (res["danmaku"] as? Bool) ?? false
        if let subsArr = res["subs"] as? [String], !subsArr.isEmpty {
            item.subtitleText = subsArr.joined(separator: "/")
        } else {
            item.subtitleText = (res["subs_label"] as? String) ?? (res["subtitles_label"] as? String) ?? ""
        }
        item.commentCount = (res["comment_count"] as? NSNumber)?.intValue ?? 0

        if let col = res["collection"] as? [String: Any] {
            item.collection = CollectionInfo(
                kind: (col["kind"] as? String) ?? "合集",
                title: (col["title"] as? String) ?? "",
                count: (col["count"] as? NSNumber)?.intValue ?? -1,
                current: (col["current"] as? NSNumber)?.intValue ?? -1
            )
        } else {
            item.collection = nil
        }

        let rawOpts = (res["options"] as? [[String: Any]]) ?? []
        var opts: [FormatOption] = rawOpts.enumerated().map { idx, o in
            let size = (o["size"] as? NSNumber)?.int64Value ?? 0
            let sizeStr = (o["size_str"] as? String) ?? fmtSize(size)
            return FormatOption(
                index: idx,
                label: (o["label"] as? String) ?? (o["tag"] as? String) ?? "默认",
                tag: (o["tag"] as? String) ?? "",
                res: (o["res"] as? NSNumber)?.intValue ?? 0,
                kind: (o["kind"] as? String) ?? "video",
                ext: (o["ext"] as? String) ?? "mp4",
                size: size,
                sizeText: sizeStr,
                locked: (o["locked"] as? Bool) ?? false,
                hdr: (o["hdr"] as? Bool) ?? false,
                vcodec: (o["vcodec"] as? String) ?? "",
                fps: (o["fps"] as? NSNumber)?.doubleValue ?? 0,
                save: (o["save"] as? String) ?? "",
                preview: (o["preview"] as? Bool) ?? false
            )
        }

        let lockedLabels = (res["locked"] as? [String]) ?? []
        for label in lockedLabels where !label.isEmpty {
            opts.append(FormatOption(
                index: opts.count,
                label: label,
                tag: label,
                res: 0,
                kind: "locked",
                ext: "mp4",
                size: 0,
                sizeText: "需要登录",
                locked: true,
                hdr: false,
                vcodec: "",
                fps: 0,
                save: "",
                preview: false
            ))
        }
        item.options = opts

        let rawHist = (res["history"] as? [[String: Any]]) ?? []
        item.history = rawHist.map {
            HistoryHit(
                quality: ($0["quality"] as? String) ?? "",
                uri: ($0["uri"] as? String) ?? ($0["filepath"] as? String) ?? "",
                ts: ($0["ts"] as? NSNumber)?.doubleValue ?? 0
            )
        }

        item.selected = pickDefaultOptionIndex(options: item.options, targetRes: item.autoRes ?? defaultRes)
        item.state = item.options.isEmpty ? "error" : "ok"
        if item.options.isEmpty { item.error = "没有找到可下载的清晰度" }

        afterParseRecorded()

        if item.state == "ok", item.autoRes != nil {
            item.autoRes = nil
            startDownload(item)
        }
    }

    private func pickDefaultOptionIndex(options: [FormatOption], targetRes: Int) -> Int {
        let unlocked = options.indices.filter { !options[$0].locked }
        guard !unlocked.isEmpty else { return 0 }
        if audioOnly, let audioIdx = unlocked.first(where: { options[$0].kind == "audio" }) {
            return audioIdx
        }
        let videos = unlocked.filter { options[$0].kind == "video" }
        guard !videos.isEmpty else { return unlocked[0] }
        if targetRes <= 0 { return videos[0] }
        if let exact = videos.first(where: { options[$0].res == targetRes }) { return exact }
        if let below = videos.first(where: { options[$0].res > 0 && options[$0].res <= targetRes }) { return below }
        return videos.last ?? unlocked[0]
    }

    func remove(_ item: VideoItem) {
        items.removeAll { $0.id == item.id }
        onCardsEmptyCheck()
    }

    func onCardsEmptyCheck() {
        if items.isEmpty && pan.shares.isEmpty && tg.shares.isEmpty {
            fresh = false
            refreshGreeting(force: true)
        }
    }

    func clearItems() {
        items.removeAll()
        pan.clear()
        tg.clear()
        fresh = false
        refreshGreeting(force: true)
    }

    func newSession() {
        if !items.isEmpty || !pan.shares.isEmpty || !tg.shares.isEmpty {
            fresh = true
        }
        refreshGreeting(force: true)
        page = .home
    }

    func backToResults() {
        fresh = false
        page = .home
    }

    // MARK: - Collection / Episodes

    func openList(_ item: VideoItem) {
        if let s = item.sheetData {
            episodeSheet = sheetOf(s)
        }
    }

    func openCollection(_ item: VideoItem) {
        guard !loadingEpisodes else { return }
        loadingEpisodes = true
        if item.collection?.count == -1 { toast("正在获取视频列表…") }
        let key = item.key
        Task.detached(priority: .userInitiated) {
            let r = PyBridge.shared.collectionEntries(key: key)
            await MainActor.run {
                self.loadingEpisodes = false
                if let err = r["error"] as? String, !err.isEmpty {
                    self.toast("获取列表失败：\(err)")
                } else {
                    self.episodeSheet = self.sheetOf(r)
                }
            }
        }
    }

    private func sheetOf(_ o: [String: Any]) -> EpisodeSheet {
        let srcs = (o["sources"] as? [[String: Any]]) ?? []
        let sources = srcs.map {
            EpisodeSource(
                key: ($0["key"] as? String) ?? "",
                label: ($0["label"] as? String) ?? "",
                count: ($0["count"] as? NSNumber)?.intValue ?? 0
            )
        }
        return EpisodeSheet(
            kind: (o["kind"] as? String) ?? "播放列表",
            title: (o["title"] as? String) ?? "",
            current: (o["current"] as? NSNumber)?.intValue ?? -1,
            episodes: episodesOf((o["entries"] as? [[String: Any]]) ?? []),
            key: (o["key"] as? String) ?? "",
            sources: sources,
            source: (o["source"] as? String) ?? ""
        )
    }

    private func episodesOf(_ arr: [[String: Any]]) -> [Episode] {
        arr.enumerated().map { idx, o in
            Episode(
                index: idx,
                url: (o["url"] as? String) ?? "",
                title: (o["title"] as? String) ?? "",
                duration: (o["duration"] as? NSNumber)?.doubleValue ?? 0,
                invalid: (o["invalid"] as? Bool) ?? false
            )
        }
    }

    func switchSource(_ sheet: EpisodeSheet, key: String) {
        guard !sheet.switching, key != sheet.source, !sheet.key.isEmpty else { return }
        sheet.switching = true
        let sheetKey = sheet.key
        Task.detached(priority: .userInitiated) {
            let r = PyBridge.shared.collectionSwitch(key: sheetKey, source: key)
            await MainActor.run {
                sheet.switching = false
                if let err = r["error"] as? String, !err.isEmpty {
                    self.toast("读取列表失败：\(err)")
                    return
                }
                sheet.episodes = self.episodesOf((r["entries"] as? [[String: Any]]) ?? [])
                sheet.source = key
            }
        }
    }

    func openBiliFavorites() {
        guard !loadingEpisodes else { return }
        loadingEpisodes = true
        toast("正在读取 B站 收藏夹…")
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let r = PyBridge.shared.biliFavorites()
            await MainActor.run {
                self.loadingEpisodes = false
                if let p = r["playlist"] as? [String: Any] {
                    self.episodeSheet = self.sheetOf(p)
                } else {
                    self.toast("读取收藏夹失败：\((r["error"] as? String) ?? "未知错误")")
                }
            }
        }
    }

    func addEpisodes(_ selected: [Episode], autoDownload: Bool, res: Int) {
        episodeSheet = nil
        fresh = false
        submitUrls(selected.map { $0.url }, fromCollection: true, autoRes: autoDownload ? res : nil)
    }

    // MARK: - Downloads & Cover

    func download(_ item: VideoItem) {
        guard item.state == "ok", item.selected >= 0, item.selected < item.options.count else { return }
        let tag = effectiveTag(item)
        if let hit = item.history.first(where: { $0.quality == tag }) {
            duplicate = (item, hit)
            return
        }
        startDownload(item)
        if repo.willBurn(item, item.selected) {
            toast("✓ 已加入下载，下载完会生成弹幕版")
        } else {
            toast("✓ 已加入下载队列")
        }
    }

    func downloadAll() {
        var n = 0
        var skipped = 0
        for s in pan.shares where s.state == "list" && s.note.isEmpty && s.batchIds.isEmpty && !s.adding && !pan.picked(s).isEmpty {
            pan.download(s)
            n += 1
        }
        for s in tg.shares where s.state == "list" && s.batchIds.isEmpty && !s.adding && !s.picked().isEmpty {
            tg.download(s)
            n += 1
        }
        for item in items where item.state == "ok" {
            let busy = repo.tasks.contains { $0.item === item && $0.optIndex == item.selected && ($0.isActive || $0.status == "done") }
            if busy { continue }
            if item.history.contains(where: { $0.quality == effectiveTag(item) }) {
                skipped += 1
            } else {
                startDownload(item)
                n += 1
            }
        }
        if n > 0 {
            toast("✓ 已加入 \(n) 个下载" + (skipped > 0 ? "，跳过 \(skipped) 个下载过的" : ""))
        } else if skipped > 0 {
            toast("这 \(skipped) 个视频都下载过了（单独点「下载」可以重新下载）")
        } else {
            toast("没有可下载的视频")
        }
    }

    func effectiveTag(_ item: VideoItem) -> String {
        guard item.selected >= 0, item.selected < item.options.count else { return "" }
        return item.options[item.selected].tag + (repo.willBurn(item, item.selected) ? DownloadTask.danmakuSuffix : "")
    }

    func startDownload(_ item: VideoItem, section: (Double, Double)? = nil) {
        repo.enqueue(item, item.selected, section: section, pick: item.pick)
    }

    func saveCoverNow(_ item: VideoItem) {
        guard !item.key.isEmpty else { return }
        let safeTitle = StorageManager.safeName(item.title, maxLen: 80)
        let work = FileManager.default.temporaryDirectory.appendingPathComponent("cover_\(item.id)", isDirectory: true)
        try? FileManager.default.createDirectory(at: work, withIntermediateDirectories: true)
        Task {
            defer { try? FileManager.default.removeItem(at: work) }
            let ok = await repo.saveCover(item: item, title: safeTitle, workDir: work, subfolder: "封面", toPhotos: true)
            toast(ok ? "✓ 封面已保存到相册「链接解析下载器」" : "保存封面失败，请稍后重试")
        }
    }

    private func onDownloaded(_ task: DownloadTask) {
        guard let ref = task.savedRef else { return }
        if task.cloud { cloud.uploadTask(task) }
        let q = task.savedTag + (task.burned ? DownloadTask.danmakuSuffix : "")
        let hit = HistoryHit(quality: q, uri: ref, ts: Date().timeIntervalSince1970)
        task.item.history = [hit] + task.item.history.filter { $0.quality != q }
        loadHistory()
    }

    // MARK: - History, Parses, Sections, Search

    private nonisolated static func parseHistoryRecords(_ arr: [[String: Any]]) -> [HistoryRecord] {
        arr.map { o in
            let fp = (o["filepath"] as? String) ?? ""
            return HistoryRecord(
                id: (o["id"] as? NSNumber)?.int64Value ?? 0,
                title: (o["title"] as? String) ?? "",
                platform: (o["platform"] as? String) ?? "",
                quality: (o["quality"] as? String) ?? "",
                filepath: fp,
                size: (o["size"] as? NSNumber)?.int64Value ?? 0,
                ts: (o["ts"] as? NSNumber)?.doubleValue ?? 0,
                url: (o["url"] as? String) ?? "",
                exists: StorageManager.refExists(fp),
                sectionId: (o["section_id"] as? NSNumber)?.int64Value ?? -1,
                origTitle: (o["orig_title"] as? String) ?? ""
            )
        }
    }

    private nonisolated static func parseParseRecords(_ arr: [[String: Any]]) -> [ParseRecord] {
        arr.map { o in
            ParseRecord(
                id: (o["id"] as? NSNumber)?.int64Value ?? 0,
                kind: (o["kind"] as? String) ?? "video",
                title: (o["title"] as? String) ?? "",
                origTitle: (o["orig_title"] as? String) ?? "",
                platform: (o["platform"] as? String) ?? "",
                url: (o["url"] as? String) ?? "",
                info: (o["info"] as? String) ?? "",
                ts: (o["ts"] as? NSNumber)?.doubleValue ?? 0,
                sectionId: (o["section_id"] as? NSNumber)?.int64Value ?? -1
            )
        }
    }

    private nonisolated static func parseSectionsList(_ arr: [[String: Any]]) -> [AppSection] {
        arr.map { o in
            AppSection(
                id: (o["id"] as? NSNumber)?.int64Value ?? 0,
                name: (o["name"] as? String) ?? "",
                icon: (o["icon"] as? String) ?? "folder",
                builtin: ((o["builtin"] as? NSNumber)?.intValue ?? 0) == 1,
                count: (o["count"] as? NSNumber)?.intValue ?? 0,
                kind: (o["kind"] as? String) ?? "video",
                hidden: ((o["hidden"] as? NSNumber)?.intValue ?? 0) == 1
            )
        }
    }

    func loadHistory(search: String? = nil) {
        let q = search ?? historySearch
        let downloadsMode = (historyMode == "downloads")
        let sec = historySection
        let kind = sec >= 0 ? "" : historyKind

        Task.detached(priority: .utility) {
            await self.awaitReady()
            let dlList: [HistoryRecord]? = downloadsMode
                ? Self.parseHistoryRecords(PyBridge.shared.historyList(search: q, section: sec))
                : nil
            let plList: [ParseRecord]? = !downloadsMode
                ? Self.parseParseRecords(PyBridge.shared.parseList(search: q, kind: kind, section: sec))
                : nil
            let recList = Array(Self.parseHistoryRecords(PyBridge.shared.historyList(search: "", section: -1)).prefix(40))
            let secs = Self.parseSectionsList(PyBridge.shared.historySections())
            let cntRaw = PyBridge.shared.parseCounts()
            var cntMap: [String: Int] = [:]
            for (k, v) in cntRaw {
                if let n = v as? NSNumber { cntMap[k] = n.intValue }
            }
            let counts = cntMap

            await MainActor.run {
                if let dlList { self.history = dlList }
                if let plList { self.parses = plList }
                self.recent = recList
                self.sections = secs
                self.parseCounts = counts
                if self.historySection >= 0 && !secs.contains(where: { $0.id == self.historySection }) {
                    self.historySection = -1
                }
            }
        }
    }

    func openDetails(for rec: HistoryRecord) {
        let localURL = StorageManager.resolveURL(rec.filepath)
        let whereText: String = {
            if rec.filepath.hasPrefix("ph://") {
                return "系统相册「\(StorageManager.folderName)」"
            }
            if let u = localURL {
                let rel = u.path.replacingOccurrences(of: StorageManager.documentsURL.path + "/", with: "")
                return "文件 App · \(rel)"
            }
            return rec.filepath
        }()
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let mediaJSON: String
            if let localURL, StorageManager.refExists(rec.filepath) {
                mediaJSON = await MediaMuxer.inspectMedia(url: localURL)
            } else {
                mediaJSON = "{}"
            }
            let rows = PyBridge.shared.historyDetails(rowId: rec.id, mediaJSON: mediaJSON, whereText: whereText)
            await MainActor.run {
                if rows.isEmpty {
                    self.toast("没有找到详细参数")
                } else {
                    self.detailsSheet = DetailsSheetData(
                        recordId: rec.id,
                        title: rec.title,
                        thumb: "",
                        rows: rows
                    )
                }
            }
        }
    }

    func performSearch(_ q: String) {
        searchQuery = q
        let trimmed = q.trimmingCharacters(in: .whitespacesAndNewlines)
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let pl = Self.parseParseRecords(PyBridge.shared.parseList(search: trimmed, kind: "", section: -1, limit: trimmed.isEmpty ? 30 : 60))
            let hl = trimmed.isEmpty ? [] : Array(Self.parseHistoryRecords(PyBridge.shared.historyList(search: trimmed, section: -1)).prefix(60))
            await MainActor.run {
                if self.searchQuery == q {
                    self.searchParses = pl
                    self.searchResults = hl
                }
            }
        }
    }

    private func afterChange() {
        loadHistory()
        performSearch(searchQuery)
    }

    func afterParseRecorded() {
        loadHistory()
    }

    func showSection(_ id: Int64) {
        let kind = sections.first(where: { $0.id == id })?.kind
        historySection = id
        historyMode = (kind == "video") ? "downloads" : "parses"
        historyKind = (kind == "pan") ? "pan" : ""
        historySearch = ""
        page = .history
        loadHistory(search: "")
    }

    func filterKind(_ kind: String) {
        historyMode = "parses"
        historyKind = kind
        historySection = -1
        loadHistory()
    }

    func showDownloads() {
        historyMode = "downloads"
        historyKind = ""
        historySection = -1
        loadHistory()
    }

    func deleteHistory(_ rec: HistoryRecord) {
        Task.detached {
            PyBridge.shared.historyDelete(id: rec.id)
            await MainActor.run { self.afterChange() }
        }
    }

    func clearHistory() {
        let downloads = historyMode == "downloads"
        let kind = historyKind
        Task.detached {
            if downloads { PyBridge.shared.historyClear() }
            else { PyBridge.shared.parseClear(kind: kind) }
            await MainActor.run { self.afterChange() }
        }
    }

    func renameRecord(_ rec: HistoryRecord, _ title: String) {
        let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
        Task.detached {
            PyBridge.shared.historyRename(id: rec.id, title: clean)
            await MainActor.run {
                self.afterChange()
                self.toast(clean.isEmpty ? "已恢复原标题" : "✓ 已重命名")
            }
        }
    }

    func moveRecord(_ rec: HistoryRecord, sectionId: Int64) {
        let targetName = sections.first(where: { $0.id == sectionId })?.name
        Task.detached {
            PyBridge.shared.historyMove(id: rec.id, sectionId: sectionId)
            await MainActor.run {
                self.afterChange()
                self.toast(targetName.map { "✓ 已移至「\($0)」" } ?? "已移出分区")
            }
        }
    }

    func reparse(_ url: String) {
        submit(url)
    }

    func renameParse(_ rec: ParseRecord, _ title: String) {
        let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
        Task.detached {
            PyBridge.shared.parseRename(id: rec.id, title: clean)
            await MainActor.run {
                self.afterChange()
                self.toast(clean.isEmpty ? "已恢复原标题" : "✓ 已重命名")
            }
        }
    }

    func moveParse(_ rec: ParseRecord, sectionId: Int64) {
        let targetName = sections.first(where: { $0.id == sectionId })?.name
        Task.detached {
            PyBridge.shared.parseMove(id: rec.id, sectionId: sectionId)
            await MainActor.run {
                self.afterChange()
                self.toast(targetName.map { "✓ 已移至「\($0)」" } ?? "已移出分区")
            }
        }
    }

    func deleteParse(_ rec: ParseRecord) {
        Task.detached {
            PyBridge.shared.parseDelete(id: rec.id)
            await MainActor.run { self.afterChange() }
        }
    }

    func createSection(name: String, icon: String, moveIn: HistoryRecord? = nil, kind: String = "video", moveParse: ParseRecord? = nil) {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        Task.detached {
            let sid = PyBridge.shared.sectionCreate(name: clean, icon: icon, kind: kind)
            if let moveIn { PyBridge.shared.historyMove(id: moveIn.id, sectionId: sid) }
            if let moveParse { PyBridge.shared.parseMove(id: moveParse.id, sectionId: sid) }
            await MainActor.run {
                self.afterChange()
                let kindLabel = kind == "pan" ? "网盘" : "视频"
                let movedNote = (moveIn != nil || moveParse != nil) ? "，已移进去" : ""
                self.toast("✓ 已新建\(kindLabel)分区「\(clean)」\(movedNote)")
            }
        }
    }

    func updateSection(_ s: AppSection, name: String, icon: String) {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        Task.detached {
            PyBridge.shared.sectionUpdate(id: s.id, name: clean, icon: s.builtin ? "" : icon)
            await MainActor.run { self.afterChange() }
        }
    }

    func hideSection(_ s: AppSection, hidden: Bool = true) {
        Task.detached {
            PyBridge.shared.sectionHidden(id: s.id, hidden: hidden)
            await MainActor.run {
                self.afterChange()
                self.toast(hidden
                    ? "已从侧边栏移除「\(s.name)」，记录还在。想找回：点分区标题右边的 +，再点「已移除」"
                    : "「\(s.name)」已放回侧边栏")
            }
        }
    }

    func deleteSection(_ s: AppSection) {
        Task.detached {
            PyBridge.shared.sectionDelete(id: s.id)
            await MainActor.run {
                self.afterChange()
                self.toast("已删除分区「\(s.name)」，里面的记录回到所属平台的分区")
            }
        }
    }

    // MARK: - Core & App Updates

    func changeAutoCoreUpdate(_ on: Bool) {
        autoCoreUpdate = on
        ud.set(on, forKey: "auto_core_update")
    }

    func changeCoreChannel(_ ch: String) {
        coreChannel = ch
        ud.set(ch, forKey: "core_channel")
        checkCoreLatest(silent: false, autoApply: false)
    }

    func loadCoreInfo() {
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let r = PyBridge.shared.coreInfo()
            await MainActor.run {
                let ver = (r["version"] as? String) ?? (r["yt_dlp"] as? String) ?? ""
                let bundled = (r["bundled"] as? String) ?? ""
                let downloaded = (r["downloaded"] as? String) ?? ""
                let active = (r["active"] as? Bool) ?? false
                let warning = (r["error"] as? String) ?? ""
                self.core.ytDlpVersion = ver
                self.core.ejsVersion = (r["ejs"] as? String) ?? (r["yt_dlp_ejs"] as? String) ?? ""
                self.core.updated = active || (!downloaded.isEmpty && downloaded != bundled)
                self.core.canReset = !downloaded.isEmpty || active
                if !warning.isEmpty {
                    self.core.note = warning
                }
            }
        }
    }

    func checkCoreLatest(silent: Bool = false, autoApply: Bool = false) {
        let ch = coreChannel
        let curYtVer = core.ytDlpVersion
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let r = PyBridge.shared.coreLatest(channel: ch)
            let err = (r["error"] as? String) ?? ""
            let latest = (r["latest"] as? String) ?? (r["version"] as? String) ?? ""
            let hasUp = (r["newer"] as? Bool) ?? (r["has_update"] as? Bool) ?? (!latest.isEmpty && latest != curYtVer)
            await MainActor.run {
                if !err.isEmpty {
                    if !silent { self.toast("检查内核更新失败：\(err)") }
                    return
                }
                self.core.latestVersion = latest
                self.core.hasUpdate = hasUp
                if hasUp && autoApply {
                    self.updateCoreNow(silent: silent)
                } else if !silent {
                    self.toast(hasUp ? "发现新解析内核 \(latest)" : "解析内核已是最新（\(self.core.ytDlpVersion)）")
                }
            }
        }
    }

    func updateCoreNow(silent: Bool = false, retryItem: VideoItem? = nil) {
        guard !core.updating else { return }
        core.updating = true
        core.progress = 0
        core.note = "正在下载新版解析内核…"
        let ch = coreChannel
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let r = PyBridge.shared.coreUpdate(channel: ch) { p in
                Task { @MainActor in
                    self.core.progress = Double(p)
                }
            }
            await MainActor.run {
                self.core.updating = false
                self.core.progress = 0
                if let err = r["error"] as? String, !err.isEmpty {
                    self.core.note = err
                    if !silent { self.toast("内核更新失败：\(err)") }
                    return
                }
                let pending = (r["pending"] as? Bool) ?? false
                self.core.note = pending ? "已下载新版内核，重启应用后生效" : ""
                self.loadCoreInfo()
                self.core.hasUpdate = false
                if let retryItem {
                    self.toast(pending ? "✓ 新内核已就绪，重启 App 后生效（先为你重试一次）" : "✓ 内核已更新，正在重新解析…")
                    self.reparseVideoItem(retryItem)
                } else if !silent {
                    self.toast(pending ? "✓ 新解析内核已下载，重启 App 后生效" : "✓ 解析内核已更新")
                }
            }
        }
    }

    func resetCoreNow() {
        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let r = PyBridge.shared.coreReset()
            await MainActor.run {
                if let err = r["error"] as? String, !err.isEmpty {
                    self.toast("恢复失败：\(err)")
                } else {
                    self.loadCoreInfo()
                    self.toast("已恢复为内置解析内核")
                }
            }
        }
    }

    func changeCheckAppUpdate(_ on: Bool) {
        checkAppUpdate = on
        ud.set(on, forKey: "check_app_update")
    }

    func checkAppUpdateNow(silent: Bool = false) {
        let cur = appVersion
        Task.detached(priority: .utility) {
            await self.awaitReady()
            let r = PyBridge.shared.appCheck(current: cur)
            let err = (r["error"] as? String) ?? ""
            let ver = (r["version"] as? String) ?? ""
            let hasUp = ((r["has_update"] as? Bool) ?? false) || !ver.isEmpty
            await MainActor.run {
                if !err.isEmpty {
                    if !silent { self.toast("检查版本失败：\(err)") }
                    return
                }
                guard hasUp && !ver.isEmpty else {
                    self.appUpdate = nil
                    if !silent { self.toast("当前已是最新版本 v\(cur)") }
                    return
                }
                let url = (r["page"] as? String) ?? (r["download"] as? String) ?? (r["url"] as? String) ?? ""
                let dlUrl = (r["download"] as? String) ?? ""
                let assetName = (r["asset"] as? String) ?? ""
                let size = (r["size"] as? NSNumber)?.int64Value ?? 0
                let body = (r["notes"] as? String) ?? (r["body"] as? String) ?? ""
                let pub = (r["published"] as? String) ?? (r["published_at"] as? String) ?? ""
                let rawGroups = (r["sections"] as? [[String: Any]]) ?? (r["groups"] as? [[String: Any]]) ?? []
                let groups = rawGroups.compactMap { g -> UpdateNoteSection? in
                    let title = (g["title"] as? String) ?? ""
                    let items = (g["items"] as? [String]) ?? []
                    return items.isEmpty ? nil : UpdateNoteSection(title: title, items: items)
                }
                let info = AppUpdateInfo(
                    version: ver,
                    url: url,
                    downloadUrl: dlUrl,
                    assetName: assetName,
                    size: size,
                    body: body,
                    groups: groups,
                    publishedAt: pub,
                    rawDict: r
                )
                self.appUpdate = info
                if !silent { self.appUpdateModal = info }
            }
        }
    }

    func startAppDownload(info: AppUpdateInfo, mirror: Bool = true) {
        guard !appDlActive else { return }
        if info.downloadUrl.isEmpty {
            if let u = URL(string: info.url) {
                UIApplication.shared.open(u)
            }
            return
        }
        appDlActive = true
        appDlProgress = 0
        appDlSpeed = ""
        appDlStage = "正在连接服务器…"
        appDlPath = nil
        appDlError = ""
        appDlBad = false

        let rel = info.rawDict
        let folder = StorageManager.subfolderURL("安装包").path
        let cb = DownloadCallback { [weak self] done, total, speed, stage in
            Task { @MainActor in
                guard let self else { return }
                if total > 0 {
                    self.appDlProgress = min(1.0, Double(done) / Double(total))
                }
                self.appDlSpeed = speed > 0 ? "\(fmtSize(speed))/s" : ""
                if !stage.isEmpty {
                    self.appDlStage = stage
                } else if total > 0 {
                    self.appDlStage = "\(fmtSize(done)) / \(fmtSize(total))"
                }
            }
        }
        appDlCb = cb

        Task.detached(priority: .userInitiated) {
            await self.awaitReady()
            let res = PyBridge.shared.appDownload(rel: rel, folder: folder, mirror: mirror, callback: cb)
            await MainActor.run {
                self.appDlActive = false
                self.appDlCb = nil
                if cb.cancelled {
                    self.appDlStage = ""
                    self.appDlSpeed = ""
                    return
                }
                if let err = res["error"] as? String, !err.isEmpty {
                    self.appDlError = err
                    self.appDlBad = (res["bad"] as? Bool) ?? false
                    self.appDlStage = ""
                    self.appDlSpeed = ""
                    return
                }
                if let path = res["path"] as? String, !path.isEmpty {
                    self.appDlProgress = 1.0
                    self.appDlStage = "下载完成"
                    self.appDlSpeed = ""
                    self.appDlPath = URL(fileURLWithPath: path)
                    self.toast("✓ 新版安装包已下载到「文件」")
                } else {
                    self.appDlError = "下载失败，未生成安装包"
                }
            }
        }
    }

    func cancelAppDownload() {
        appDlCb?.cancelled = true
        appDlActive = false
        appDlStage = ""
        appDlSpeed = ""
    }

    func skipAppVersion(_ version: String) {
        ud.set(version, forKey: "skip_app_version")
        appUpdateModal = nil
    }

    func dismissAppBanner() {
        appBannerHidden = true
    }

    // MARK: - Comments

    func changeYtApiKey(_ key: String) {
        ytApiKey = key.trimmingCharacters(in: .whitespacesAndNewlines)
        ud.set(ytApiKey, forKey: "yt_api_key")
        toast(ytApiKey.isEmpty ? "已清空密钥，YouTube 评论改用内置方式" : "已保存密钥，YouTube 评论改用官方接口")
    }

    private func savedCommentsMap() -> [String: Any] {
        guard let str = ud.string(forKey: "comment_exports"),
              let data = str.data(using: .utf8),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return [:]
        }
        return dict
    }

    private func rememberComments(keys: [String], res: CommentResult) {
        guard let data = try? JSONEncoder().encode(res),
              let obj = try? JSONSerialization.jsonObject(with: data) else { return }
        var all = savedCommentsMap()
        for k in keys where !k.isEmpty { all[k] = obj }
        if all.count > 300 {
            let sortedKeys = all.keys.sorted { k1, k2 in
                let t1 = ((all[k1] as? [String: Any])?["time"] as? Double) ?? 0
                let t2 = ((all[k2] as? [String: Any])?["time"] as? Double) ?? 0
                return t1 < t2
            }
            for k in sortedKeys.prefix(all.count - 300) { all.removeValue(forKey: k) }
        }
        if let out = try? JSONSerialization.data(withJSONObject: all),
           let s = String(data: out, encoding: .utf8) {
            ud.set(s, forKey: "comment_exports")
        }
    }

    func openComments(url: String, title: String, count: Int = 0) {
        if let j = commentJob, j.running {
            j.shown = true
            if j.url != url {
                toast("「\(j.title.prefix(16))」的评论还在抓，抓完再开始新的")
            }
            return
        }
        let job = CommentJob(url: url, title: title, count: count)
        if let raw = savedCommentsMap()[commentKey(url)] as? [String: Any],
           let data = try? JSONSerialization.data(withJSONObject: raw),
           var cached = try? JSONDecoder().decode(CommentResult.self, from: data) {
            cached.fresh = false
            job.result = cached
        }
        commentJob = job
    }

    func closeComments() {
        guard let j = commentJob else { return }
        if j.running {
            j.shown = false
            toast("评论在后台继续抓，抓完会提示你")
        } else {
            commentJob = nil
        }
    }

    func stopComments(_ job: CommentJob) {
        job.stopping = true
        job.cb?.cancelled = true
    }

    func startComments(_ job: CommentJob, opts: CommentOpts) {
        commentOpts = opts
        ud.set(opts.toJson(), forKey: "comment_opts")
        job.running = true
        job.stopping = false
        job.error = ""
        job.result = nil
        job.status = "正在获取视频信息…"
        job.frac = 0

        let cb = CommentCallback { [weak job] d in
            Task { @MainActor in
                if let job, job.running { job.apply(d) }
            }
        }
        job.cb = cb
        let apiKey = ytApiKey
        let stage = FileManager.default.temporaryDirectory.appendingPathComponent("comments_\(job.id)", isDirectory: true)
        try? FileManager.default.removeItem(at: stage)
        try? FileManager.default.createDirectory(at: stage, withIntermediateDirectories: true)

        Task.detached(priority: .userInitiated) {
            let r = PyBridge.shared.commentsFetch(
                url: job.url,
                opts: opts.toJson(),
                outRoot: stage.path,
                callback: cb,
                ytKey: apiKey
            )
            var result: CommentResult?
            var saveErr = ""
            if let err = r["error"] as? String, !err.isEmpty {
                saveErr = err
            } else {
                await MainActor.run {
                    job.status = "正在存到「文件」App…"
                    job.frac = 0.98
                }
                do {
                    result = try saveCommentFiles(r)
                } catch {
                    saveErr = "保存文件失败：\(error.localizedDescription)"
                }
            }
            try? FileManager.default.removeItem(at: stage)
            await MainActor.run {
                job.running = false
                job.stopping = false
                if let res = result {
                    job.result = res
                    job.frac = 1.0
                    self.rememberComments(keys: [commentKey(job.url), (r["key"] as? String) ?? ""], res: res)
                    if !job.shown {
                        self.toast("「\(res.title.prefix(16))」的评论已保存，在「链接解析下载器/评论」")
                        job.shown = true
                    }
                } else {
                    job.error = saveErr.isEmpty ? "抓取评论失败" : saveErr
                    if !job.shown {
                        self.toast("评论没抓到：\(job.error)")
                        job.shown = true
                    }
                }
            }
        }
    }
}
