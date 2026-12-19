import PhotosUI
import SwiftUI

struct RootView: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var mediaOverlay = MediaOverlay.shared
    @ObservedObject private var netGuard = NetGuard.shared
    @Environment(\.colorScheme) private var systemScheme

    @State private var showAvatarReplacementPicker: Bool = false
    @State private var replacementPhotoItem: PhotosPickerItem?

    var body: some View {
        let P = AppPalette.resolve(mode: vm.themeMode, systemScheme: systemScheme, oled: vm.darkOled)
        let typo = AppTypography(
            mainScale: CGFloat(vm.fontScale) / 100.0,
            sideScale: CGFloat(vm.sideFontScale) / 100.0,
            generation: vm.fontGeneration
        )
        let preferredScheme: ColorScheme? = {
            switch vm.themeMode {
            case "dark": return .dark
            case "light": return .light
            default: return nil
            }
        }()

        GeometryReader { geo in
            let drawerWidth = min(320, geo.size.width * 0.84)

            ZStack(alignment: .leading) {
                // Active main screen
                Group {
                    switch vm.page {
                    case .home: HomeView(vm: vm)
                    case .tasks: TasksView(vm: vm)
                    case .history: HistoryView(vm: vm)
                    case .search: SearchView(vm: vm)
                    case .settings: SettingsView(vm: vm)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .disabled(vm.drawerOpen)

                // Scrim & Drawer overlay
                if vm.drawerOpen {
                    Color.black.opacity(0.36)
                        .ignoresSafeArea()
                        .onTapGesture {
                            withAnimation(.easeOut(duration: 0.22)) { vm.drawerOpen = false }
                        }
                        .zIndex(10)

                    DrawerView(vm: vm)
                        .frame(width: drawerWidth)
                        .frame(maxHeight: .infinity)
                        .shadow(color: Color.black.opacity(0.25), radius: 16, x: 4)
                        .transition(.move(edge: .leading))
                        .zIndex(11)
                }

                // Bottom pill toast
                ToastHost(message: vm.message, seq: vm.toastSeq)
                    .zIndex(50)
            }
            .animation(.easeOut(duration: 0.22), value: vm.drawerOpen)
            .gesture(
                DragGesture(minimumDistance: 24)
                    .onEnded { val in
                        if !vm.drawerOpen && val.startLocation.x < 36 && val.translation.width > 60 {
                            withAnimation(.easeOut(duration: 0.22)) { vm.drawerOpen = true }
                        } else if vm.drawerOpen && val.translation.width < -60 {
                            withAnimation(.easeOut(duration: 0.22)) { vm.drawerOpen = false }
                        }
                    }
            )
        }
        .preferredColorScheme(preferredScheme)
        .environment(\.palette, P)
        .environment(\.showTips, vm.showTips)
        .environment(\.typo, typo)
        // Sheets & Modals
        .sheet(item: $vm.episodeSheet) { sheet in
            EpisodeSheetView(sheet: sheet, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo).environment(\.showTips, vm.showTips)
        }
        .sheet(
            isPresented: Binding(
                get: { vm.commentJob?.shown == true },
                set: { if !$0 { vm.closeComments() } }
            )
        ) {
            if let job = vm.commentJob {
                CommentSheetView(job: job, vm: vm)
                    .environment(\.palette, P).environment(\.typo, typo).environment(\.showTips, vm.showTips)
            }
        }
        .sheet(isPresented: $vm.showBiliLogin) {
            BiliLoginSheet(
                vm: vm,
                onSuccess: {
                    vm.showBiliLogin = false
                    vm.onBiliLoggedIn()
                },
                onDismiss: { vm.showBiliLogin = false }
            )
            .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.siteLoginTarget) { target in
            SiteLoginSheet(
                site: target,
                vm: vm,
                onSuccess: {
                    let name = target.name
                    vm.siteLoginTarget = nil
                    vm.onSiteLoggedIn(name: name)
                },
                onDismiss: { vm.siteLoginTarget = nil }
            )
            .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: $vm.showCookieManager) {
            CookieManagerSheet(vm: vm) { vm.showCookieManager = false }
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: $vm.showCookieHelp) {
            CookieHelpSheet { vm.showCookieHelp = false }
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: Binding(get: { vm.pan.login }, set: { vm.pan.login = $0 })) { login in
            PanLoginSheet(login: login, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: Binding(get: { vm.pan.captcha }, set: { vm.pan.captcha = $0 })) { cap in
            PanCaptchaSheet(captcha: cap, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: Binding(get: { vm.tg.login }, set: { vm.tg.login = $0 })) { login in
            TgLoginSheet(login: login, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: Binding(get: { vm.tg.picker }, set: { vm.tg.picker = $0 })) { picker in
            TgPickerSheet(picker: picker, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: Binding(get: { vm.cloud.showGuide }, set: { vm.cloud.showGuide = $0 })) {
            CloudGuideSheet(vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .fullScreenCover(
            isPresented: Binding(
                get: { vm.avatarEdit != nil },
                set: { if !$0 { vm.avatarEdit = nil } }
            )
        ) {
            if let edit = vm.avatarEdit {
                AvatarEditorView(
                    edit: edit,
                    onCancel: { vm.avatarEdit = nil },
                    onPickOther: { showAvatarReplacementPicker = true },
                    onSave: { res, state, src in vm.saveAvatar(result: res, state: state, source: src) }
                )
                .environment(\.palette, P).environment(\.typo, typo)
                .photosPicker(isPresented: $showAvatarReplacementPicker, selection: $replacementPhotoItem, matching: .images)
                .onChange(of: replacementPhotoItem) { newItem in
                    guard let newItem else { return }
                    Task {
                        if let data = try? await newItem.loadTransferable(type: Data.self) {
                            vm.openAvatarData(data)
                        }
                        replacementPhotoItem = nil
                    }
                }
            }
        }
        .sheet(item: $vm.appUpdateModal) { info in
            AppUpdateModalView(info: info, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.renaming) { rec in
            RenameRecordDialog(record: rec, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.renamingParse) { rec in
            RenameParseDialog(record: rec, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.moving) { rec in
            MoveRecordDialog(record: rec, parseRecord: nil, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.movingParse) { rec in
            MoveRecordDialog(record: nil, parseRecord: rec, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.sectionEditor) { edit in
            SectionEditorDialog(edit: edit, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.galleryItem) { item in
            GalleryPickerView(item: item, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.clipItem) { item in
            ClipSheetView(item: item, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(item: $vm.detailsSheet) { details in
            DetailsSheetView(data: details, vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: $vm.showHelp) {
            HelpView(vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: $vm.showTour) {
            TourModalView(vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        .sheet(isPresented: $vm.showQrScanner) {
            QrScannerView(vm: vm)
                .environment(\.palette, P).environment(\.typo, typo)
        }
        // Native playback, quick look & sharing
        .fullScreenCover(item: $mediaOverlay.playerItem) { item in
            MediaPlayerSheet(url: item.url).ignoresSafeArea()
        }
        .sheet(item: $mediaOverlay.quickLookItem) { item in
            QuickLookSheet(url: item.url)
        }
        .sheet(item: $mediaOverlay.shareItem) { item in
            ShareSheet(items: item.items)
        }
        // Cellular network confirmation
        .alert(
            "当前正在使用移动数据",
            isPresented: Binding(
                get: { netGuard.asking },
                set: { if !$0 && netGuard.asking { netGuard.chooseWifi() } }
            )
        ) {
            Button("继续用流量下载") {
                netGuard.chooseContinue()
            }
            Button("等连上 Wi-Fi", role: .cancel) {
                netGuard.chooseWifi()
            }
        } message: {
            Text("系统检测到正在使用蜂窝网络，是否继续下载？可在「设置」中调整下载网络策略。")
        }
        // Duplicate download confirmation
        .alert(
            "这个清晰度已经下载过了",
            isPresented: Binding(get: { vm.duplicate != nil }, set: { if !$0 { vm.duplicate = nil } })
        ) {
            Button("打开已有文件") {
                if let pair = vm.duplicate {
                    MediaOverlay.shared.openRef(pair.1.uri, title: pair.0.title, toast: { vm.toast($0) })
                }
                vm.duplicate = nil
            }
            Button("重新下载") {
                if let pair = vm.duplicate {
                    vm.startDownload(pair.0)
                    vm.toast("✓ 已加入重新下载")
                }
                vm.duplicate = nil
            }
            Button("取消", role: .cancel) { vm.duplicate = nil }
        } message: {
            if let pair = vm.duplicate {
                Text("「\(pair.0.title)」(\(pair.1.quality)) 已于 \(fmtDateShort(pair.1.ts)) 下载过。")
            }
        }
        // Duplicate pan / Telegram batch confirmation
        .alert(
            vm.pan.duplicatePrompt?.title ?? "这批文件已在下载列表中",
            isPresented: Binding(get: { vm.pan.duplicatePrompt != nil }, set: { if !$0 { vm.pan.duplicatePrompt = nil } })
        ) {
            Button("再下一份") {
                let prompt = vm.pan.duplicatePrompt
                vm.pan.duplicatePrompt = nil
                prompt?.onConfirm()
            }
            Button("取消", role: .cancel) {
                vm.pan.duplicatePrompt = nil
            }
        } message: {
            Text(vm.pan.duplicatePrompt?.message ?? "")
        }
    }
}
