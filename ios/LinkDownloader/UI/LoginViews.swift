import SwiftUI
import UniformTypeIdentifiers
import WebKit

// MARK: - B站登录（扫码 + 网页登录）

struct BiliLoginSheet: View {
    @ObservedObject var vm: AppViewModel
    let onSuccess: () -> Void
    let onDismiss: () -> Void

    @State private var tab: Int = 0 // 0 = QR, 1 = Web
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("登录方式", selection: $tab) {
                    Text("扫码登录（约180天）").tag(0)
                    Text("网页密码 / 短信").tag(1)
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)

                if tab == 0 {
                    BiliQrTab(vm: vm, onSuccess: onSuccess)
                } else {
                    BiliWebTab(vm: vm, onSuccess: onSuccess)
                }
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("登录 B站")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { onDismiss() }
                }
            }
        }
    }
}

private struct BiliQrTab: View {
    @ObservedObject var vm: AppViewModel
    let onSuccess: () -> Void

    @State private var qrImage: UIImage?
    @State private var status: String = "正在获取登录二维码…"
    @State private var round: Int = 0
    @State private var savedPhotoId: String?
    @State private var pollTask: Task<Void, Never>?

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                ZStack {
                    RoundedRectangle(cornerRadius: 18).fill(Color.white).frame(width: 240, height: 240)
                        .overlay(RoundedRectangle(cornerRadius: 18).stroke(P.border, lineWidth: 1))
                    if let qrImage {
                        Image(uiImage: qrImage)
                            .interpolation(.none)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 210, height: 210)
                    } else {
                        SparkView(size: 38, busy: true)
                    }
                }

                Text(status)
                    .font(typo.sans(14, weight: .semibold))
                    .foregroundColor(P.text)

                HStack(spacing: 10) {
                    OutlineButton("刷新二维码", icon: "refresh") {
                        round += 1
                    }
                    PrimaryButton("保存二维码到相册", icon: "image", enabled: qrImage != nil) {
                        guard let qrImage else { return }
                        Task {
                            if let oldId = savedPhotoId {
                                await StorageManager.deletePhotoAssets(localIdentifiers: [oldId])
                                savedPhotoId = nil
                            }
                            do {
                                savedPhotoId = try await StorageManager.saveImageToPhotos(qrImage)
                                vm.toast("已保存到相册「链接解析下载器」，去 B站 App 扫一扫 → 相册选图")
                            } catch {
                                vm.toast("保存失败：\(error.localizedDescription)，可以直接截屏")
                            }
                        }
                    }
                }

                Text("用法：保存二维码到相册 → 打开哔哩哔哩 App → 左上角「扫一扫」→ 右上角「相册」选这张图 → 确认登录。\n这是「长效登录」：有效期约 180 天，清晰度、弹幕、字幕和网页登录完全一样。B站 App 里显示「云视听小电视」是正常的；登录成功后相册里的二维码会自动清理。")
                    .font(typo.sans(13))
                    .foregroundColor(P.text3)
                    .lineSpacing(3)
                    .padding(.top, 6)
            }
            .padding(20)
        }
        .task(id: round) {
            await runQrSession()
        }
        .onDisappear {
            pollTask?.cancel()
        }
    }

    private func runQrSession() async {
        qrImage = nil
        status = "正在获取登录二维码…"
        let tmpPath = FileManager.default.temporaryDirectory
            .appendingPathComponent("bili_qr_\(round).png").path
        let startRes = await Task.detached(priority: .userInitiated) {
            PyBridge.shared.qrStart(pngPath: tmpPath)
        }.value

        if let err = startRes["error"] as? String, !err.isEmpty {
            status = "获取失败：\(err)"
            return
        }
        if let data = try? Data(contentsOf: URL(fileURLWithPath: tmpPath)),
           let img = UIImage(data: data) {
            qrImage = img
            status = "请用哔哩哔哩 App 扫码登录"
        } else {
            status = "生成二维码失败"
            return
        }

        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            if Task.isCancelled { break }
            let pollRes = await Task.detached(priority: .utility) {
                PyBridge.shared.qrPoll()
            }.value
            let st = (pollRes["status"] as? String) ?? (pollRes["state"] as? String) ?? ""
            switch st {
            case "waiting": status = "等待扫码…"
            case "scanned": status = "已扫码，请在 B站 App 上点击确认"
            case "expired":
                status = "二维码已过期，请点击刷新"
                return
            case "error":
                let msg = (pollRes["msg"] as? String) ?? (pollRes["error"] as? String) ?? "查询出错"
                status = msg
                return
            case "success":
                status = "登录成功"
                if let pid = savedPhotoId {
                    await StorageManager.deletePhotoAssets(localIdentifiers: [pid])
                    savedPhotoId = nil
                }
                onSuccess()
                return
            default: break
            }
        }
    }
}

private struct BiliWebTab: View {
    @ObservedObject var vm: AppViewModel
    let onSuccess: () -> Void

    @State private var status: String = "用手机号验证码或密码登录 B站（网页登录）"
    @State private var saving: Bool = false

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        VStack(spacing: 0) {
            Text(status)
                .font(typo.sans(12))
                .foregroundColor(P.text3)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, alignment: .leading)

            LoginWebView(
                initialURL: URL(string: "https://passport.bilibili.com/login")!,
                targetDomains: ["bilibili.com"],
                requiredCookieNames: ["SESSDATA"],
                onCookiesMatched: { header in
                    guard !saving else { return }
                    saving = true
                    status = "登录成功，正在加密保存…"
                    Task.detached(priority: .userInitiated) {
                        let r = PyBridge.shared.saveBiliCookies(cookieHeader: header)
                        await MainActor.run {
                            if (r["logged_in"] as? Bool) == true {
                                onSuccess()
                            } else {
                                saving = false
                                status = (r["error"] as? String) ?? "保存登录信息失败，请重试"
                            }
                        }
                    }
                }
            )
        }
    }
}

// MARK: - 通用网站登录（YouTube / X / 抖音 / 小红书等）

struct SiteLoginSheet: View {
    let site: SiteLoginTarget
    @ObservedObject var vm: AppViewModel
    let onSuccess: () -> Void
    let onDismiss: () -> Void

    @State private var status: String = "请在下方页面登录，完成后点右上角「保存」"
    @State private var saving: Bool = false
    @State private var triggerSaveSeq: Int = 0

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Text(status)
                    .font(typo.sans(12))
                    .foregroundColor(P.text3)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)

                SiteCookieWebView(
                    initialURL: URL(string: site.url)!,
                    site: site,
                    manualSaveSeq: triggerSaveSeq
                ) { cookiesDict in
                    guard !saving else { return }
                    if cookiesDict.isEmpty {
                        status = "这个网站还没有登录 Cookie：请先在下面登录"
                        return
                    }
                    saving = true
                    status = "正在加密保存登录信息…"
                    Task.detached(priority: .userInitiated) {
                        let data = (try? JSONSerialization.data(withJSONObject: cookiesDict)) ?? Data()
                        let jsonStr = String(data: data, encoding: .utf8) ?? "{}"
                        let r = PyBridge.shared.saveSiteCookies(site: site.key, cookiesJSON: jsonStr)
                        await MainActor.run {
                            if let err = r["error"] as? String, !err.isEmpty {
                                saving = false
                                status = "保存失败：\(err)"
                            } else {
                                onSuccess()
                            }
                        }
                    }
                }
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("登录 \(site.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { onDismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        triggerSaveSeq += 1
                    }
                    .disabled(saving)
                    .foregroundColor(P.accent)
                }
            }
        }
    }
}

private struct LoginWebView: UIViewRepresentable {
    let initialURL: URL
    let targetDomains: [String]
    let requiredCookieNames: [String]
    let onCookiesMatched: (String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(parent: self) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.allowsInlineMediaPlayback = true
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.navigationDelegate = context.coordinator
        wv.load(URLRequest(url: initialURL))
        context.coordinator.startPolling(store: wv.configuration.websiteDataStore.httpCookieStore)
        return wv
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        coordinator.stopPolling()
    }

    final class Coordinator: NSObject, WKNavigationDelegate {
        let parent: LoginWebView
        private var timer: Timer?

        init(parent: LoginWebView) { self.parent = parent }

        func startPolling(store: WKHTTPCookieStore) {
            timer = Timer.scheduledTimer(withTimeInterval: 1.2, repeats: true) { [weak self, weak store] _ in
                guard let self, let store else { return }
                store.getAllCookies { cookies in
                    let matched = cookies.filter { c in
                        let dom = c.domain.trimmingCharacters(in: CharacterSet(charactersIn: ".")).lowercased()
                        return self.parent.targetDomains.contains { dom == $0 || dom.hasSuffix(".\($0)") }
                    }
                    let hasReq = self.parent.requiredCookieNames.allSatisfy { req in
                        matched.contains { $0.name == req && !$0.value.isEmpty }
                    }
                    if hasReq {
                        let header = matched.map { "\($0.name)=\($0.value)" }.joined(separator: "; ")
                        Task { @MainActor in self.parent.onCookiesMatched(header) }
                    }
                }
            }
        }

        func stopPolling() {
            timer?.invalidate()
            timer = nil
        }
    }
}

private struct SiteCookieWebView: UIViewRepresentable {
    let initialURL: URL
    let site: SiteLoginTarget
    let manualSaveSeq: Int
    let onSave: ([String: [String: String]]) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(site: site, onSave: onSave) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.allowsInlineMediaPlayback = true
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
        wv.load(URLRequest(url: initialURL))
        context.coordinator.store = wv.configuration.websiteDataStore.httpCookieStore
        context.coordinator.startAutoDetect()
        return wv
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {
        if context.coordinator.lastSeq != manualSaveSeq {
            context.coordinator.lastSeq = manualSaveSeq
            context.coordinator.collectAndSave(requireMatch: false)
        }
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        coordinator.stop()
    }

    final class Coordinator: NSObject {
        let site: SiteLoginTarget
        let onSave: ([String: [String: String]]) -> Void
        weak var store: WKHTTPCookieStore?
        var lastSeq: Int = 0
        private var timer: Timer?

        init(site: SiteLoginTarget, onSave: @escaping ([String: [String: String]]) -> Void) {
            self.site = site
            self.onSave = onSave
        }

        func startAutoDetect() {
            timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
                self?.collectAndSave(requireMatch: true)
            }
        }

        func stop() {
            timer?.invalidate()
            timer = nil
        }

        func collectAndSave(requireMatch: Bool) {
            guard let store else { return }
            store.getAllCookies { [weak self] cookies in
                guard let self else { return }
                var out: [String: [String: String]] = [:]
                for d in self.site.domains {
                    var pairs: [String: String] = [:]
                    for c in cookies {
                        let dom = c.domain.trimmingCharacters(in: CharacterSet(charactersIn: ".")).lowercased()
                        if dom == d || dom.hasSuffix(".\(d)") {
                            pairs[c.name] = c.value
                        }
                    }
                    if !pairs.isEmpty { out[d] = pairs }
                }
                if requireMatch {
                    let hit = self.site.cookieNames.contains { key in
                        out.values.contains { !($0[key] ?? "").isEmpty }
                    }
                    if !hit { return }
                }
                Task { @MainActor in self.onSave(out) }
            }
        }
    }
}

// MARK: - Cookie Management & Help Sheets

struct CookieManagerSheet: View {
    @ObservedObject var vm: AppViewModel
    let onDismiss: () -> Void

    @State private var showPicker: Bool = false
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if !vm.cookieSites.isEmpty {
                        SettingsGroup(title: "已保存的登录信息") {
                            ForEach(Array(vm.cookieSites.enumerated()), id: \.element.id) { idx, site in
                                let validity = vm.cookieValidity[site.site]
                                let ageText = site.ageDays == 0 ? "今天更新" : "\(site.ageDays) 天前"
                                let meta: String = {
                                    let base = "已存 \(site.count) 条 · \(ageText)"
                                    if let v = validity, !v.text.isEmpty {
                                        return "\(v.text) · \(base)"
                                    }
                                    return base
                                }()
                                let subColor: Color = {
                                    switch validity?.state {
                                    case "expired": return P.err
                                    case "offline": return P.text3
                                    default: return P.ok
                                    }
                                }()
                                SettingsRow(
                                    icon: "user",
                                    title: site.name.isEmpty ? site.site : site.name,
                                    subtitle: meta,
                                    subtitleColor: subColor,
                                    divider: idx < vm.cookieSites.count - 1
                                ) {
                                    HStack(spacing: 12) {
                                        Button("检测") {
                                            vm.testCookieSite(site)
                                        }
                                        .font(typo.sans(13))
                                        .foregroundColor(P.accent)

                                        Button("清除") {
                                            vm.clearCookies(site)
                                        }
                                        .font(typo.sans(13))
                                        .foregroundColor(P.err)
                                    }
                                }
                            }
                        }
                    }

                    SettingsGroup(title: "在 App 里登录（推荐）") {
                        ForEach(Array(SiteLoginTarget.presets.enumerated()), id: \.element.id) { idx, target in
                            SettingsRow(
                                icon: "globe",
                                title: target.name,
                                subtitle: "在内置浏览器登录并加密保存到 Keychain",
                                divider: idx < SiteLoginTarget.presets.count - 1,
                                onClick: {
                                    onDismiss()
                                    vm.siteLoginTarget = target
                                }
                            ) {
                                LIcon("chevron_right", tint: P.text3, size: 16)
                            }
                        }
                    }

                    SettingsGroup(title: "其它方式") {
                        SettingsRow(
                            icon: "folder_plus",
                            title: "导入 cookies.txt 文件",
                            subtitle: "Netscape 格式，导入后明文文件不会留在应用内，转为加密保存",
                            divider: true,
                            onClick: { showPicker = true }
                        ) {
                            Text("选择文件").font(typo.sans(13)).foregroundColor(P.accent)
                        }
                        SettingsRow(
                            icon: "help",
                            title: "为什么需要登录 / 如何导出 cookies.txt？",
                            divider: false,
                            onClick: { vm.showCookieHelp = true }
                        ) {
                            LIcon("chevron_right", tint: P.text3, size: 16)
                        }
                    }
                }
                .padding(16)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("网站登录与 Cookie")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("完成") { onDismiss() }
                }
            }
        }
        .sheet(isPresented: $showPicker) {
            DocumentPickerSheet(types: [.plainText, .data]) { url in
                vm.importCookies(from: url)
            }
        }
    }
}

struct CookieHelpSheet: View {
    let onDismiss: () -> Void
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("何时需要登录")
                        .font(typo.sans(16, weight: .semibold)).foregroundColor(P.text)
                    Text("YouTube 遇到机器人验证、抖音/小红书限制未登录访客、或需要会员才看的高清内容时，在内置浏览器登录一次即可。")
                        .font(typo.sans(14)).foregroundColor(P.text2).lineSpacing(3)

                    Text("隐私与安全")
                        .font(typo.sans(16, weight: .semibold)).foregroundColor(P.text)
                    Text("所有网站 Cookie 均使用系统 Keychain + AES-GCM 密钥加密保存于本机应用沙盒中，只用来解析视频与评论，不会上传到任何第三方服务器。")
                        .font(typo.sans(14)).foregroundColor(P.text2).lineSpacing(3)

                    Text("导入 cookies.txt")
                        .font(typo.sans(16, weight: .semibold)).foregroundColor(P.text)
                    Text("如果手头有电脑浏览器插件导出的 Netscape 格式 cookies.txt，可通过「文件」App 直接分享给本应用，或在 Cookie 管理页选择导入。")
                        .font(typo.sans(14)).foregroundColor(P.text2).lineSpacing(3)
                }
                .padding(20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("登录与 Cookie 说明")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("知道了") { onDismiss() }
                }
            }
        }
    }
}
