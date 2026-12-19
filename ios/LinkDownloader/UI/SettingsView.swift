import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

struct SettingsView: View {
    @ObservedObject var vm: AppViewModel

    @State private var confirmBiliLogout: Bool = false
    @State private var confirmResetCore: Bool = false
    @State private var showNicknameAlert: Bool = false
    @State private var nicknameInput: String = ""
    @State private var showYtKeyAlert: Bool = false
    @State private var ytKeyInput: String = ""
    @State private var pickingFontKind: String?
    @State private var showAvatarPicker: Bool = false
    @State private var pickedPhotoItem: PhotosPickerItem?

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        VStack(spacing: 0) {
            TopBar("设置", onBack: { vm.page = .home })

            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    biliSection
                    netdiskAndTgSection
                    cloudSection
                    cookieSection
                    personalAndAppearanceSection
                    downloadAndMediaSection
                    danmakuSection
                    panEngineSection
                    coreUpdateSection
                    aboutSection
                }
                .padding(.horizontal, 14)
                .padding(.top, 6)
                .padding(.bottom, 30)
            }
        }
        .background(P.bg.ignoresSafeArea())
        .onAppear {
            vm.pan.refreshAccounts(check: true)
            vm.refreshCookies(check: true)
        }
        .photosPicker(isPresented: $showAvatarPicker, selection: $pickedPhotoItem, matching: .images)
        .onChange(of: pickedPhotoItem) { newItem in
            guard let newItem else { return }
            Task {
                if let data = try? await newItem.loadTransferable(type: Data.self) {
                    vm.openAvatarData(data)
                } else {
                    vm.toast("读取图片失败")
                }
                pickedPhotoItem = nil
            }
        }
        .sheet(isPresented: Binding(get: { pickingFontKind != nil }, set: { if !$0 { pickingFontKind = nil } })) {
            DocumentPickerSheet(types: [.font, .data]) { url in
                if let kind = pickingFontKind {
                    vm.importFont(kind: kind, url: url)
                }
                pickingFontKind = nil
            }
        }
        .alert("退出 B站登录？", isPresented: $confirmBiliLogout) {
            Button("退出", role: .destructive) { vm.logoutBili() }
            Button("取消", role: .cancel) {}
        } message: {
            Text("清除本机加密保存的 B站登录信息，之后将无法下载 4K / 大会员画质。")
        }
        .alert("恢复内置解析内核？", isPresented: $confirmResetCore) {
            Button("恢复", role: .destructive) { vm.resetCoreNow() }
            Button("取消", role: .cancel) {}
        } message: {
            Text("会删掉在线更新的新内核，退回安装包里自带的版本。")
        }
        .alert("设置称呼", isPresented: $showNicknameAlert) {
            TextField("首页问候语里的名字（留空不显示）", text: $nicknameInput)
            Button("保存") { vm.changeNickname(nicknameInput) }
            Button("取消", role: .cancel) {}
        }
        .alert("YouTube Data API v3 密钥", isPresented: $showYtKeyAlert) {
            TextField("AIza…（留空改回内置）", text: $ytKeyInput)
            Button("保存") { vm.changeYtApiKey(ytKeyInput) }
            Button("取消", role: .cancel) {}
        } message: {
            Text("可选，仅在抓取 YouTube 评论时用于官方接口。")
        }
    }

    // MARK: - Sections

    private var biliSection: some View {
        SettingsGroup(title: "B站账号") {
            let b = vm.bili
            let logged = b?.loggedIn == true
            let sub: String = {
                guard let b, logged else { return "扫码登录后可下载 4K 超清、高码率与大会员番剧" }
                if b.expired { return "登录已过期，请重新扫码" }
                let bits = [b.name.isEmpty ? "已登录" : b.name, b.vipLabel].filter { !$0.isEmpty }
                return bits.joined(separator: " · ")
            }()

            SettingsRow(
                icon: "brand_bilibili",
                title: "哔哩哔哩",
                subtitle: sub,
                subtitleColor: b?.expired == true ? P.err : (logged ? P.ok : nil),
                divider: logged,
                onClick: {
                    if logged { confirmBiliLogout = true }
                    else { vm.showBiliLogin = true }
                }
            ) {
                Text(logged ? (b?.expired == true ? "重新登录" : "退出") : "扫码登录")
                    .font(typo.sans(13.5))
                    .foregroundColor(logged && b?.expired != true ? P.text3 : P.accent)
            }

            if logged {
                SettingsRow(
                    icon: "star",
                    title: "我的 B站 收藏夹与合集",
                    subtitle: "查看全部收藏夹（含私密）、稍后再看与追番",
                    divider: false,
                    subtitleIsTip: true,
                    onClick: {
                        vm.page = .home
                        vm.openBiliFavorites()
                    }
                ) {
                    LIcon("chevron_right", tint: P.text3, size: 17)
                }
            }
        }
    }

    private var netdiskAndTgSection: some View {
        SettingsGroup(title: "网盘与 Telegram") {
            TgAccountRows(vm: vm)
            Rectangle().fill(P.border).frame(height: 1)
            PanAccountRows(vm: vm)
        }
    }

    private var cloudSection: some View {
        SettingsGroup(title: "谷歌云盘备份") {
            CloudRows(vm: vm, cloud: vm.cloud)
        }
    }

    private var cookieSection: some View {
        SettingsGroup(title: "网站登录与评论") {
            let siteCount = vm.cookieSites.count
            SettingsRow(
                icon: "globe",
                title: "网站登录 Cookie",
                subtitle: siteCount > 0 ? "已保存 \(siteCount) 个网站的登录信息（Keychain 加密）" : "登录 YouTube / X / 抖音 / 小红书，或导入 cookies.txt",
                onClick: { vm.showCookieManager = true }
            ) {
                LIcon("chevron_right", tint: P.text3, size: 17)
            }

            SettingsRow(
                icon: "chat",
                title: "YouTube 评论 API 密钥",
                subtitle: vm.ytApiKey.isEmpty ? "未设置（使用内置方式抓取评论）" : "已设置（尾号 …\(vm.ytApiKey.suffix(4))）",
                divider: false,
                onClick: {
                    ytKeyInput = vm.ytApiKey
                    showYtKeyAlert = true
                }
            ) {
                LIcon("chevron_right", tint: P.text3, size: 17)
            }
        }
    }

    private var personalAndAppearanceSection: some View {
        SettingsGroup(title: "个人与外观") {
            SettingsRow(
                icon: "smile",
                title: "首页称呼",
                subtitle: vm.nickname.isEmpty ? "未设置" : vm.nickname,
                onClick: {
                    nicknameInput = vm.nickname
                    showNicknameAlert = true
                }
            ) {
                LIcon("chevron_right", tint: P.text3, size: 17)
            }

            SettingsRow(
                icon: "user",
                title: "头像",
                subtitle: vm.avatar != nil ? "已设置个人头像" : "点此从相册挑选并裁剪圆形头像",
                onClick: { showAvatarPicker = true }
            ) {
                HStack(spacing: 10) {
                    if let av = vm.avatar {
                        Image(uiImage: av).resizable().scaledToFill()
                            .frame(width: 28, height: 28).clipShape(Circle())
                        if AvatarStore.exists() {
                            Button("调整") { vm.adjustAvatar() }
                                .font(typo.sans(13)).foregroundColor(P.accent)
                        }
                        Button("移除") { vm.removeAvatar() }
                            .font(typo.sans(13)).foregroundColor(P.err)
                    } else {
                        Text("选择").font(typo.sans(13.5)).foregroundColor(P.accent)
                    }
                }
            }

            SettingsRow(icon: "moon", title: "主题配色") {
                Picker("", selection: Binding(get: { vm.themeMode }, set: { vm.changeTheme($0) })) {
                    Text("自动").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)
                .frame(width: 155)
            }

            SettingsRow(icon: "moon_star", title: "纯黑深色 (OLED)", subtitle: "深色模式下背景改用纯粹的黑色，更省电", subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.darkOled }, set: { vm.changeOled($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "type", title: "正文字号 · \(vm.fontScale)%") {
                Slider(
                    value: Binding(get: { Double(vm.fontScale) }, set: { vm.changeFontScale(Int($0.rounded())) }),
                    in: 80...160,
                    step: 5
                )
                .frame(width: 140)
                .tint(P.brand)
            }

            SettingsRow(icon: "sidebar", title: "侧边栏字号 · \(vm.sideFontScale)%") {
                Slider(
                    value: Binding(get: { Double(vm.sideFontScale) }, set: { vm.changeSideFontScale(Int($0.rounded())) }),
                    in: 80...160,
                    step: 5
                )
                .frame(width: 140)
                .tint(P.brand)
            }

            fontRow(kind: "sans", title: "界面字体 (Sans)")
            fontRow(kind: "serif", title: "问候语字体 (Serif)")

            SettingsRow(
                icon: "info",
                title: "显示功能说明",
                subtitle: "关闭后隐藏设置项下方解释性的提示小字，状态与报错依然显示",
                divider: false,
                subtitleIsTip: true
            ) {
                Toggle("", isOn: Binding(get: { vm.showTips }, set: { vm.changeShowTips($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }
        }
    }

    @ViewBuilder
    private func fontRow(kind: String, title: String) -> some View {
        let curName = vm.fontNames[kind] ?? ""
        SettingsRow(
            icon: "type",
            title: title,
            subtitle: curName.isEmpty ? "默认自带字体（支持导入 .ttf / .otf）" : "已选用：\(curName)",
            onClick: { pickingFontKind = kind }
        ) {
            HStack(spacing: 8) {
                if !curName.isEmpty {
                    Button("恢复") { vm.resetFont(kind: kind) }
                        .font(typo.sans(13))
                        .foregroundColor(P.text3)
                }
                Text("换字体").font(typo.sans(13.5)).foregroundColor(P.accent)
            }
        }
    }

    private var downloadAndMediaSection: some View {
        SettingsGroup(title: "下载与媒体") {
            SettingsRow(icon: "film", title: "默认清晰度") {
                Menu {
                    ForEach([(2160, "4K 超清"), (1440, "2K 超清"), (1080, "1080P 高清"), (720, "720P"), (480, "480P"), (0, "最高可用")], id: \.0) { pair in
                        Button(pair.1) { vm.chooseDefaultRes(pair.0) }
                    }
                } label: {
                    let txt = vm.defaultRes == 0 ? "最高" : "\(vm.defaultRes)P"
                    Text(txt).font(typo.sans(13.5)).foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "folder", title: "视频分类文件夹", subtitle: "在「文件」App → 链接解析下载器 里的整理方式", subtitleIsTip: true) {
                Menu {
                    Button("按平台分组 (如 B站/)") { vm.chooseFolderMode("platform") }
                    Button("按平台 + 作者 (如 B站/UP主/)") { vm.chooseFolderMode("uploader") }
                    Button("全放在根目录") { vm.chooseFolderMode("flat") }
                } label: {
                    let lbl = vm.folderMode == "uploader" ? "平台+作者" : (vm.folderMode == "flat" ? "根目录" : "按平台")
                    Text(lbl).font(typo.sans(13.5)).foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "image", title: "同时存入系统「照片」", subtitle: "保存视频与封面到相册「链接解析下载器」，也会留在「文件」App里", subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.saveToPhotos }, set: { vm.toggleSaveToPhotos($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "music", title: "仅下载音频", subtitle: "优先选择纯音频轨道，或自动导出为 M4A", subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.audioOnly }, set: { vm.toggleAudioOnly($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "subtitles", title: "同时下载字幕 (.srt)", subtitle: "自动下载B站/YouTube中文及原文字幕", subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.wantSubs }, set: { vm.toggleSubs($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "image", title: "下载时保存封面图") {
                Toggle("", isOn: Binding(get: { vm.wantCover }, set: { vm.toggleCover($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "link", title: "直链并发连接数 · \(vm.connections)", subtitle: "单文件分段下载连接数，不稳定时可调小", subtitleIsTip: true) {
                Stepper("", value: Binding(get: { vm.connections }, set: { vm.chooseConnections($0) }), in: 1...32)
                    .labelsHidden()
            }

            SettingsRow(icon: "cube", title: "编码偏好") {
                Menu {
                    Button("兼容优先 (H.264，任何设备通用)") { vm.chooseCodecPref("compat") }
                    Button("指定 H.264") { vm.chooseCodecPref("h264") }
                    Button("指定 H.265 / HEVC") { vm.chooseCodecPref("h265") }
                    Button("指定 AV1 (硬件支持机型)") { vm.chooseCodecPref("av1") }
                    Button("体积优先 (AV1 / H.265 更小)") { vm.chooseCodecPref("quality") }
                    Button("画质优先 (选码率最高)") { vm.chooseCodecPref("best") }
                } label: {
                    let lbl: String = {
                        switch vm.codecPref {
                        case "quality": return "体积优先"
                        case "best": return "画质优先"
                        case "h264": return "H.264"
                        case "h265": return "H.265"
                        case "av1": return "AV1"
                        default: return "兼容优先"
                        }
                    }()
                    Text(lbl).font(typo.sans(13.5)).foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "signal", title: "移动数据下载限制", subtitle: "切换到蜂窝网络时的下载策略", subtitleIsTip: true) {
                Menu {
                    Button("每次询问") { vm.changeNetMode("ask") }
                    Button("始终允许流量下载") { vm.changeNetMode("continue") }
                    Button("仅在 Wi-Fi 下下载") { vm.changeNetMode("wifi") }
                } label: {
                    let lbl = vm.netMode == "continue" ? "允许流量" : (vm.netMode == "wifi" ? "仅 Wi-Fi" : "每次询问")
                    Text(lbl).font(typo.sans(13.5)).foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "sparkle", title: "列出 HDR / 杜比视界版本", divider: false) {
                Toggle("", isOn: Binding(get: { vm.showHdr }, set: { vm.toggleShowHdr($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }
        }
    }

    private var danmakuSection: some View {
        SettingsGroup(title: "B站弹幕版") {
            SettingsRow(
                icon: "danmaku",
                title: "下载 B站弹幕版视频",
                subtitle: "下载完在手机端硬件合成 60/120 帧内嵌弹幕视频，流畅无残影",
                subtitleIsTip: true
            ) {
                Toggle("", isOn: Binding(get: { vm.wantDanmaku }, set: { vm.toggleDanmaku($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "tv", title: "弹幕合成帧率") {
                Picker("", selection: Binding(get: { vm.danmakuFps }, set: { vm.chooseDanmakuFps($0) })) {
                    Text("60 帧").tag(60)
                    Text("120 帧").tag(120)
                }
                .pickerStyle(.segmented)
                .frame(width: 130)
            }

            SettingsRow(icon: "monitor", title: "弹幕显示区域") {
                Menu {
                    ForEach([(10, "10% · 极简顶部"), (25, "1/4 · 顶部四分之一"), (50, "半屏 (50%)"), (75, "3/4 屏 (75%)"), (100, "全屏 (100%)")], id: \.0) { opt in
                        Button(opt.1) { vm.chooseDanmakuArea(opt.0) }
                    }
                } label: {
                    let lbl: String = {
                        switch vm.danmakuArea {
                        case 10: return "10%"
                        case 25: return "1/4 屏"
                        case 50: return "半屏"
                        case 100: return "全屏"
                        default: return "3/4 屏"
                        }
                    }()
                    Text(lbl).font(typo.sans(13.5)).foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "film", title: "高分辨率允许用 H.265 编码", subtitle: "iPhone 在 4K 高帧率下会自动开启硬编 H.265", subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.danmakuHevc }, set: { vm.chooseDanmakuHevc($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(icon: "play_circle", title: "超限时优先保持 120 帧率", subtitle: "关 = 优先保持原分辨率（必要时降 60 帧）；开 = 保持 120 帧", divider: false, subtitleIsTip: true) {
                Toggle("", isOn: Binding(get: { vm.danmakuPreferFps }, set: { vm.chooseDanmakuPreferFps($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }
        }
    }

    private var panEngineSection: some View {
        SettingsGroup(title: "网盘与 BT 下载设置") {
            PanSettingRows(vm: vm)
        }
    }

    private var coreUpdateSection: some View {
        SettingsGroup(title: "解析内核（yt-dlp）") {
            let ver = vm.core.ytDlpVersion.isEmpty ? "加载中…" : vm.core.ytDlpVersion
            let ejs = vm.core.ejsVersion.isEmpty ? "" : " · EJS \(vm.core.ejsVersion)"
            let srcTag = vm.core.updated ? "（已在线更新）" : "（内置）"
            SettingsRow(
                icon: "code",
                title: "当前内核：\(ver)\(ejs)",
                subtitle: vm.core.note.isEmpty ? "引擎：嵌入式 CPython 3.13 + JavaScriptCore + Go PanEngine \(srcTag)" : vm.core.note,
                subtitleColor: vm.core.note.isEmpty ? nil : P.accent
            ) {
                if vm.core.updating {
                    ProgressView().tint(P.brand)
                } else {
                    Button("更新") { vm.checkCoreLatest(silent: false, autoApply: true) }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.accent)
                }
            }

            SettingsRow(icon: "refresh", title: "更新通道") {
                Picker("", selection: Binding(get: { vm.coreChannel }, set: { vm.changeCoreChannel($0) })) {
                    Text("稳定版").tag("stable")
                    Text("每日预览版").tag("nightly")
                }
                .pickerStyle(.segmented)
                .frame(width: 155)
            }

            SettingsRow(
                icon: "download",
                title: "启动时自动更新解析内核",
                divider: vm.core.canReset
            ) {
                Toggle("", isOn: Binding(get: { vm.autoCoreUpdate }, set: { vm.changeAutoCoreUpdate($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            if vm.core.canReset {
                SettingsRow(
                    icon: "alert",
                    title: "恢复为内置内核",
                    subtitle: "在线更新版出现问题时使用",
                    divider: false,
                    onClick: { confirmResetCore = true }
                ) {
                    Text("恢复").font(typo.sans(13.5)).foregroundColor(P.err)
                }
            }
        }
    }

    private var aboutSection: some View {
        SettingsGroup(title: "存储与关于") {
            SettingsRow(
                icon: "folder",
                title: "文件保存位置",
                subtitle: "打开 iOS「文件」App → 浏览 → 我的 iPhone → 链接解析下载器"
            )

            SettingsRow(
                icon: "help",
                title: "使用帮助与新手引导",
                subtitle: "查看常见问题或重播引导步骤",
                onClick: { vm.showHelp = true }
            ) {
                LIcon("chevron_right", tint: P.text3, size: 17)
            }

            SettingsRow(
                icon: "bell",
                title: "软件版本 · v\(vm.appVersion) (\(vm.appBuild))",
                subtitle: vm.appUpdate != nil ? "有新版本 \(vm.appUpdate!.version) 可用" : "已是最新版本",
                subtitleColor: vm.appUpdate != nil ? P.accent : nil,
                onClick: { vm.checkAppUpdateNow(silent: false) }
            ) {
                Text("检查更新").font(typo.sans(13.5)).foregroundColor(P.accent)
            }

            SettingsRow(icon: "refresh", title: "启动时检查应用新版本") {
                Toggle("", isOn: Binding(get: { vm.checkAppUpdate }, set: { vm.changeCheckAppUpdate($0) }))
                    .labelsHidden()
                    .tint(P.brand)
            }

            SettingsRow(
                icon: "github",
                title: "iOS 开源仓库",
                subtitle: "github.com/StarrySkyehk/link-downloader-iOS (GPL-3.0)",
                divider: false,
                onClick: { openWebURL("https://github.com/StarrySkyehk/link-downloader-iOS") }
            ) {
                LIcon("external", tint: P.text3, size: 17)
            }
        }
    }
}
