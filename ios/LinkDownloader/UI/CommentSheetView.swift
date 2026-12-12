import SwiftUI
import WebKit

private struct HtmlViewerItem: Identifiable {
    let id = UUID().uuidString
    let url: URL
    let title: String
}

struct CommentSheetView: View {
    @ObservedObject var job: CommentJob
    @ObservedObject var vm: AppViewModel

    @State private var opts: CommentOpts = CommentOpts()
    @State private var customMain: Bool = false
    @State private var customCountText: String = "300"
    @State private var subLimitText: String = "3"
    @State private var showYtKeyDialog: Bool = false
    @State private var ytKeyInput: String = ""
    @State private var viewerItem: HtmlViewerItem?

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private let presets = [100, 500, 1000, 0]

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text(job.title.isEmpty ? job.url : job.title)
                            .font(typo.sans(15.5, weight: .semibold))
                            .foregroundColor(P.text)
                            .lineLimit(2)

                        Text(job.count > 0 ? "\(job.pf) 显示 \(job.count) 条评论（包括楼中楼）" : "评论数开始抓取后才知道")
                            .font(typo.sans(12.5))
                            .foregroundColor(P.text3)

                        if job.youtube {
                            SettingsGroup(title: "抓取方式") {
                                let k = vm.ytApiKey
                                SettingsRow(
                                    title: k.isEmpty ? "内置方式" : "官方 API（密钥 …\(k.suffix(4))）",
                                    subtitle: k.isEmpty
                                        ? "不需要密钥。点这里可填 YouTube Data API v3 密钥获取更准确的点赞与时间"
                                        : "时间与点赞数准确；配额用尽时自动退回内置方式",
                                    divider: false,
                                    onClick: {
                                        if !job.running {
                                            ytKeyInput = vm.ytApiKey
                                            showYtKeyDialog = true
                                        }
                                    }
                                ) {
                                    LIcon("chevron_right", tint: P.text3, size: 16)
                                }
                            }
                        }

                        SettingsGroup(title: "抓哪些") {
                            SettingsRow(
                                title: "排序",
                                subtitle: opts.sort == "hot" ? "按热度，和 \(job.pf) 默认一样" : "按时间，最新的在前"
                            ) {
                                pillChoices(items: [("hot", "热度"), ("time", "最新")], value: opts.sort, enabled: !job.running) {
                                    opts.sort = $0
                                }
                            }

                            SettingsRow(
                                title: "主评论",
                                subtitle: opts.maxMain == 0 ? "全部（评论多的视频需要几分钟）" : "前 \(opts.maxMain) 条",
                                divider: customMain || true
                            ) {
                                pillChoices(
                                    items: [(100, "100"), (500, "500"), (1000, "1000"), (0, "全部"), (-1, "自定义")],
                                    value: customMain ? -1 : opts.maxMain,
                                    enabled: !job.running
                                ) { val in
                                    if val == -1 {
                                        customMain = true
                                        customCountText = "\(opts.maxMain > 0 ? opts.maxMain : 300)"
                                        if opts.maxMain == 0 { opts.maxMain = 300 }
                                    } else {
                                        customMain = false
                                        opts.maxMain = val
                                    }
                                }
                            }

                            if customMain {
                                SettingsRow(title: "自定义条数") {
                                    TextField("300", text: $customCountText)
                                        .keyboardType(.numberPad)
                                        .multilineTextAlignment(.trailing)
                                        .frame(width: 80)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 6)
                                        .background(RoundedRectangle(cornerRadius: 8).fill(P.surface2))
                                        .disabled(job.running)
                                        .onChange(of: customCountText) { v in
                                            if let n = Int(v), n > 0 { opts.maxMain = n }
                                        }
                                }
                            }

                            SettingsRow(
                                title: "楼中楼",
                                subtitle: opts.subMode == "all" ? "每一层回复都要" : (opts.subMode == "limit" ? "每层最多 \(opts.subLimit) 条" : "只要主评论"),
                                divider: opts.subMode == "limit"
                            ) {
                                pillChoices(
                                    items: [("all", "全部"), ("limit", "每层最多"), ("none", "不要")],
                                    value: opts.subMode,
                                    enabled: !job.running
                                ) {
                                    opts.subMode = $0
                                }
                            }

                            if opts.subMode == "limit" {
                                SettingsRow(title: "每层最多条数", divider: false) {
                                    TextField("3", text: $subLimitText)
                                        .keyboardType(.numberPad)
                                        .multilineTextAlignment(.trailing)
                                        .frame(width: 70)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 6)
                                        .background(RoundedRectangle(cornerRadius: 8).fill(P.surface2))
                                        .disabled(job.running)
                                        .onChange(of: subLimitText) { v in
                                            if let n = Int(v), n > 0 { opts.subLimit = n }
                                        }
                                }
                            }
                        }

                        if job.youtube {
                            SettingsGroup(title: "头像") {
                                SettingsRow(title: "保存头像", subtitle: "网页版里显示每位用户头像", divider: false) {
                                    Toggle("", isOn: $opts.avatars).labelsHidden().tint(P.brand).disabled(job.running)
                                }
                            }
                        } else {
                            SettingsGroup(title: "图片与头像") {
                                SettingsRow(title: "保存评论里的图片", subtitle: "动图不保存（体积过大）") {
                                    Toggle("", isOn: $opts.images).labelsHidden().tint(P.brand).disabled(job.running)
                                }
                                if opts.images {
                                    SettingsRow(title: "图片画质", subtitle: opts.quality == "compressed" ? "压缩：长边 1600，更省空间" : "原图：高清但占用较大") {
                                        pillChoices(items: [("compressed", "压缩"), ("original", "原图")], value: opts.quality, enabled: !job.running) {
                                            opts.quality = $0
                                        }
                                    }
                                }
                                SettingsRow(title: "保存头像", subtitle: "网页里显示评论者头像", divider: false) {
                                    Toggle("", isOn: $opts.avatars).labelsHidden().tint(P.brand).disabled(job.running)
                                }
                            }
                        }

                        SettingsGroup(title: "导出格式") {
                            SettingsRow(title: "网页 (HTML)", subtitle: "自带楼中楼搜索与对话浏览，可分享给他人直接打开") {
                                Toggle("", isOn: $opts.html).labelsHidden().tint(P.brand).disabled(job.running)
                            }
                            SettingsRow(title: "Excel (XLSX)", subtitle: "方便排序与筛选") {
                                Toggle("", isOn: $opts.xlsx).labelsHidden().tint(P.brand).disabled(job.running)
                            }
                            SettingsRow(title: "CSV", subtitle: "纯文本表格", divider: false) {
                                Toggle("", isOn: $opts.csv).labelsHidden().tint(P.brand).disabled(job.running)
                            }
                        }

                        let est = commentEstimate(job: job, opts: opts, hasKey: !vm.ytApiKey.isEmpty)
                        Text("保存到「文件」App → 链接解析下载器/评论。" + est)
                            .font(typo.sans(12))
                            .foregroundColor(P.text3)
                            .lineSpacing(2)

                        if !job.youtube && vm.bili?.loggedIn != true {
                            Text("还没有登录 B站：B站对未登录用户只返回前几条评论，去 设置 → B站扫码登录 后即可抓全。")
                                .font(typo.sans(12))
                                .foregroundColor(P.err)
                                .lineSpacing(2)
                        }
                    }
                    .padding(16)
                }

                // Bottom action card
                bottomFooter
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("抓取 \(job.pf) 评论")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { vm.closeComments() }
                }
            }
        }
        .onAppear {
            opts = vm.commentOpts
            customMain = !presets.contains(opts.maxMain)
            customCountText = "\(opts.maxMain > 0 ? opts.maxMain : 300)"
            subLimitText = "\(opts.subLimit)"
        }
        .alert("YouTube Data API v3 密钥", isPresented: $showYtKeyDialog) {
            TextField("AIza…（留空 = 恢复内置）", text: $ytKeyInput)
            Button("保存") { vm.changeYtApiKey(ytKeyInput) }
            Button("取消", role: .cancel) {}
        } message: {
            Text("在 Google Cloud Console 启用 YouTube Data API v3 后创建 API Key 粘贴到此处。")
        }
        .fullScreenCover(item: $viewerItem) { item in
            CommentHtmlViewer(url: item.url, title: item.title) {
                viewerItem = nil
            }
        }
    }

    private var bottomFooter: some View {
        CardBox(padding: 14) {
            if job.running {
                ProgressLine(progress: job.frac, color: P.brand, height: 6)
                Spacer().frame(height: 8)
                Text(job.stopping ? "正在停止，马上保存已经抓到的…" : job.status)
                    .font(typo.sans(13))
                    .foregroundColor(P.text2)
                Spacer().frame(height: 10)
                HStack(spacing: 10) {
                    Spacer()
                    OutlineButton("在后台继续") { vm.closeComments() }
                    OutlineButton("停止并保存", color: job.stopping ? P.text4 : P.text, enabled: !job.stopping) {
                        vm.stopComments(job)
                    }
                }
            } else if let res = job.result {
                let prefix = res.fresh ? "已保存：" : "上次抓取（\(fmtDateShort(res.time))）："
                Text(prefix + res.summary)
                    .font(typo.sans(14, weight: .medium))
                    .foregroundColor(P.text)
                ForEach(res.notes, id: \.self) { note in
                    Text(note).font(typo.sans(12)).foregroundColor(P.text3).padding(.top, 2)
                }
                Text("在「文件 → 链接解析下载器/评论/\(res.folder)」")
                    .font(typo.sans(12))
                    .foregroundColor(P.text3)
                    .padding(.vertical, 6)

                HStack(spacing: 8) {
                    if let htmlRef = res.htmlRef, let u = StorageManager.resolveURL(htmlRef) {
                        OutlineButton("分享", icon: "external") {
                            MediaOverlay.shared.shareRef(htmlRef, toast: { vm.toast($0) })
                        }
                        PrimaryButton("查看评论", icon: "chat", fillWidth: true) {
                            viewerItem = HtmlViewerItem(url: u, title: res.title)
                        }
                    } else if let tabRef = res.xlsxRef ?? res.csvRef {
                        PrimaryButton("打开表格", icon: "file_text", fillWidth: true) {
                            MediaOverlay.shared.openRef(tabRef, title: res.title, toast: { vm.toast($0) })
                        }
                    }
                }

                HStack {
                    if res.htmlRef != nil {
                        if let x = res.xlsxRef {
                            Button("打开 Excel") { MediaOverlay.shared.openRef(x, title: res.title, toast: { vm.toast($0) }) }
                                .font(typo.sans(12.5)).foregroundColor(P.text2)
                        }
                        if let c = res.csvRef {
                            Button("打开 CSV") { MediaOverlay.shared.openRef(c, title: res.title, toast: { vm.toast($0) }) }
                                .font(typo.sans(12.5)).foregroundColor(P.text2)
                        }
                    }
                    Spacer()
                    let canStart = opts.html || opts.xlsx || opts.csv
                    Button {
                        if canStart { vm.startComments(job, opts: opts) }
                        else { vm.toast("至少选一种导出格式") }
                    } label: {
                        HStack(spacing: 4) {
                            LIcon("refresh", tint: P.accent, size: 15)
                            Text("重新抓取").font(typo.sans(13, weight: .medium)).foregroundColor(P.accent)
                        }
                    }
                }
                .padding(.top, 6)
            } else {
                if !job.error.isEmpty {
                    Text(job.error).font(typo.sans(13)).foregroundColor(P.err).padding(.bottom, 8)
                }
                let ok = opts.html || opts.xlsx || opts.csv
                let btnTitle = !ok ? "至少选一种导出格式" : (job.error.isEmpty ? "开始抓取" : "重试")
                PrimaryButton(btnTitle, icon: "download", enabled: ok, fillWidth: true) {
                    vm.startComments(job, opts: opts)
                }
            }
        }
        .padding(12)
    }

    @ViewBuilder
    private func pillChoices<T: Hashable>(items: [(T, String)], value: T, enabled: Bool, onChange: @escaping (T) -> Void) -> some View {
        HStack(spacing: 5) {
            ForEach(items, id: \.0) { v, title in
                let on = (v == value)
                Button {
                    if enabled { onChange(v) }
                } label: {
                    Text(title)
                        .font(typo.sans(12))
                        .foregroundColor(on ? P.accent : (enabled ? P.text2 : P.text4))
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(Capsule().fill(on ? P.tintAccent : Color.clear))
                        .overlay(Capsule().stroke(on ? P.accent.opacity(0.45) : P.borderStrong, lineWidth: 1))
                }
                .buttonStyle(.plain)
            }
        }
    }
}

private struct CommentHtmlViewer: View {
    let url: URL
    let title: String
    let onClose: () -> Void

    @Environment(\.palette) private var P

    var body: some View {
        VStack(spacing: 0) {
            TopBar(title, onBack: onClose) {
                RoundIcon(icon: "external", size: 34, iconSize: 17) {
                    MediaOverlay.shared.shareItem = SharePresentation(items: [url])
                }
            }
            HtmlWebView(url: url, dark: P.dark)
        }
        .background(P.bg.ignoresSafeArea())
    }
}

private struct HtmlWebView: UIViewRepresentable {
    let url: URL
    let dark: Bool

    func makeCoordinator() -> Coordinator { Coordinator(dark: dark) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        let wv = WKWebView(frame: .zero, configuration: cfg)
        wv.navigationDelegate = context.coordinator
        wv.isOpaque = false
        wv.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        return wv
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate {
        let dark: Bool
        init(dark: Bool) { self.dark = dark }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            let mode = dark ? "dark" : "light"
            webView.evaluateJavaScript("window.vdSetTheme && vdSetTheme('\(mode)')", completionHandler: nil)
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
            if let reqUrl = navigationAction.request.url,
               let scheme = reqUrl.scheme?.lowercased(),
               scheme == "http" || scheme == "https" {
                await MainActor.run { UIApplication.shared.open(reqUrl) }
                return .cancel
            }
            return .allow
        }
    }
}
