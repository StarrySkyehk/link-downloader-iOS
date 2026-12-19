import SwiftUI
import UIKit

struct HomeView: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var panEngine = PanEngine.shared
    @FocusState private var inputFocused: Bool

    @Environment(\.palette) private var P
    @Environment(\.showTips) private var showTips
    @Environment(\.typo) private var typo

    private var hasAnyCards: Bool {
        !vm.items.isEmpty || !vm.pan.shares.isEmpty || !vm.tg.shares.isEmpty
    }

    private var activeCount: Int {
        vm.repo.activeCount + panEngine.activeCount
    }

    private var showEmptyHero: Bool {
        !hasAnyCards || vm.fresh
    }

    var body: some View {
        VStack(spacing: 0) {
            topBar

            if showEmptyHero {
                heroView
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .onTapGesture { inputFocused = false }
            } else {
                resultsScrollView
            }

            composerDock
        }
        .background(P.bg)
    }

    private var topBar: some View {
        HStack(spacing: 8) {
            ZStack(alignment: .topTrailing) {
                RoundIcon(icon: "menu", size: 38, iconSize: 20, tint: P.text) {
                    inputFocused = false
                    vm.drawerOpen = true
                }
                if activeCount > 0 {
                    Circle()
                        .fill(P.brand)
                        .frame(width: 8, height: 8)
                        .offset(x: -5, y: 6)
                }
            }

            Text("链接解析下载器")
                .font(typo.sans(17, weight: .semibold))
                .foregroundColor(P.text)
                .lineLimit(1)

            Spacer(minLength: 4)

            if hasAnyCards && !vm.fresh {
                OutlineButton("新解析", icon: "plus") {
                    vm.newSession()
                }
                PrimaryButton("全部下载", icon: "download") {
                    vm.downloadAll()
                }
            } else if vm.fresh && hasAnyCards {
                OutlineButton("回到结果", icon: "arrow_left") {
                    vm.backToResults()
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }

    private var heroView: some View {
        ScrollView {
            VStack(spacing: 18) {
                Spacer(minLength: 36)

                SparkView(size: 46, busy: !vm.ready && vm.initError.isEmpty)

                Text(vm.greeting)
                    .font(typo.serif(27, weight: .regular))
                    .foregroundColor(P.text)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 28)

                if !vm.ready && vm.initError.isEmpty {
                    Text("正在准备解析引擎…")
                        .font(typo.sans(13))
                        .foregroundColor(P.text3)
                } else if !vm.initError.isEmpty {
                    Text(vm.initError)
                        .font(typo.sans(13))
                        .foregroundColor(P.err)
                        .padding(.horizontal, 24)
                }

                if showTips {
                    Text("支持 B站 · YouTube · X · 抖音 · 快手 · 百度 / 夸克 / 123 / Mega 网盘 · 磁力与种子 · Telegram 频道")
                        .font(typo.sans(12.5))
                        .foregroundColor(P.text3)
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 32)
                        .lineSpacing(3)
                }

                HStack(spacing: 10) {
                    OutlineButton("粘贴链接并解析", icon: "clipboard") {
                        if let str = UIPasteboard.general.string?.trimmingCharacters(in: .whitespacesAndNewlines), !str.isEmpty {
                            vm.submit(str)
                        } else {
                            vm.toast("剪贴板里还没有文字")
                        }
                    }

                    if vm.bili?.loggedIn == true {
                        OutlineButton("B站收藏夹", icon: "star") {
                            vm.openBiliFavorites()
                        }
                    }
                    if (vm.tg.status["loggedIn"] as? Bool) == true {
                        OutlineButton("TG 频道", icon: "brand_telegram") {
                            vm.tg.openPicker()
                        }
                    }
                }
                .padding(.top, 4)

                Spacer(minLength: 30)
            }
            .frame(maxWidth: .infinity)
        }
    }

    private var resultsScrollView: some View {
        ScrollView {
            LazyVStack(spacing: 12) {
                if vm.core.updating {
                    CardBox(padding: 12) {
                        HStack {
                            SparkView(size: 18, busy: true)
                            Spacer().frame(width: 8)
                            Text("正在更新解析内核… \(Int(vm.core.progress * 100))%")
                                .font(typo.sans(13, weight: .medium))
                                .foregroundColor(P.text)
                            Spacer()
                        }
                        Spacer().frame(height: 8)
                        ProgressLine(progress: vm.core.progress, color: P.brand)
                    }
                }

                ForEach(vm.tg.shares) { share in
                    TgShareCard(share: share, vm: vm)
                }

                ForEach(vm.pan.shares) { share in
                    PanShareCard(share: share, vm: vm)
                }

                ForEach(vm.items) { item in
                    VideoCardView(item: item, vm: vm)
                }
            }
            .padding(.horizontal, 12)
            .padding(.top, 4)
            .padding(.bottom, 16)
        }
    }

    private var composerDock: some View {
        VStack(spacing: 8) {
            VStack(spacing: 10) {
                HStack(alignment: .bottom, spacing: 8) {
                    TextField("粘贴视频、网盘、磁力或 Telegram 链接…", text: $vm.inputText, axis: .vertical)
                        .lineLimit(1...5)
                        .font(typo.sans(15))
                        .foregroundColor(P.text)
                        .focused($inputFocused)
                        .submitLabel(.go)
                        .onSubmit {
                            submitInput()
                        }

                    if !vm.inputText.isEmpty {
                        RoundIcon(icon: "x", size: 30, iconSize: 16, tint: P.text3) {
                            vm.inputText = ""
                        }
                    } else {
                        RoundIcon(icon: "qr", size: 32, iconSize: 17, tint: P.text2, bg: P.subtle) {
                            inputFocused = false
                            vm.showQrScanner = true
                        }
                        RoundIcon(icon: "clipboard", size: 32, iconSize: 17, tint: P.text2, bg: P.subtle) {
                            if let s = UIPasteboard.general.string {
                                vm.inputText = s
                            } else {
                                vm.toast("剪贴板里没有文字")
                            }
                        }
                    }

                    Button {
                        submitInput()
                    } label: {
                        ZStack {
                            Circle()
                                .fill(vm.inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? P.text4 : P.primary)
                                .frame(width: 34, height: 34)
                            LIcon("arrow_up", tint: P.onPrimary, size: 17)
                        }
                    }
                    .buttonStyle(.plain)
                    .disabled(vm.inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }

                // Quick options strip
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 7) {
                        Menu {
                            ForEach([(2160, "4K 超清"), (1440, "2K 超清"), (1080, "1080P 高清"), (720, "720P"), (480, "480P"), (0, "最高画质")], id: \.0) { pair in
                                Button {
                                    vm.chooseDefaultRes(pair.0)
                                } label: {
                                    if vm.defaultRes == pair.0 {
                                        Label(pair.1, systemImage: "checkmark")
                                    } else {
                                        Text(pair.1)
                                    }
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text(resLabel(vm.defaultRes))
                                    .font(typo.sans(12, weight: .medium))
                                LIcon("chevron_down", tint: P.text3, size: 13)
                            }
                            .foregroundColor(P.text2)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(Capsule().fill(P.subtle))
                        }

                        optionChip(icon: "music", title: "仅音频", on: vm.audioOnly) {
                            vm.toggleAudioOnly(!vm.audioOnly)
                        }
                        optionChip(icon: "danmaku", title: "弹幕版", on: vm.wantDanmaku) {
                            vm.toggleDanmaku(!vm.wantDanmaku)
                        }
                        optionChip(icon: "subtitles", title: "字幕", on: vm.wantSubs) {
                            vm.toggleSubs(!vm.wantSubs)
                        }
                        optionChip(icon: "image", title: "封面", on: vm.wantCover) {
                            vm.toggleCover(!vm.wantCover)
                        }
                        if vm.cloud.loggedIn {
                            optionChip(icon: "cloud_up", title: "云盘", on: vm.cloud.uploadOnDownload) {
                                vm.cloud.chooseUploadOnDownload(!vm.cloud.uploadOnDownload)
                            }
                        }
                    }
                }
            }
            .padding(12)
            .background(
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .fill(P.surface)
                    .shadow(color: Color.black.opacity(P.dark ? 0.28 : 0.06), radius: 12, y: 2)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .stroke(P.borderStrong, lineWidth: 1)
            )
        }
        .padding(.horizontal, 12)
        .padding(.top, 4)
        .padding(.bottom, 10)
    }

    @ViewBuilder
    private func optionChip(icon: String, title: String, on: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 4) {
                LIcon(icon, tint: on ? P.accent : P.text3, size: 14)
                Text(title)
                    .font(typo.sans(12, weight: on ? .medium : .regular))
                    .foregroundColor(on ? P.accent : P.text3)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(Capsule().fill(on ? P.tintAccent : P.subtle))
            .overlay(Capsule().stroke(on ? P.accent.opacity(0.35) : Color.clear, lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    private func resLabel(_ res: Int) -> String {
        switch res {
        case 2160: return "4K"
        case 1440: return "2K"
        case 1080: return "1080P"
        case 720: return "720P"
        case 480: return "480P"
        default: return "最高画质"
        }
    }

    private func submitInput() {
        inputFocused = false
        vm.submit(vm.inputText)
    }
}
