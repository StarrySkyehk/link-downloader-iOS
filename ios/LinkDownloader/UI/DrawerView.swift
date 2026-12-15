import SwiftUI

struct DrawerView: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var panEngine = PanEngine.shared
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private var activeDownloadCount: Int {
        let dl = vm.repo.activeCount
        let pan = panEngine.activeCount
        let cloud = vm.cloud.groups.values.filter { $0.state == "running" || $0.state == "queued" }.count
        return dl + pan + cloud
    }

    var body: some View {
        VStack(spacing: 0) {
            // Top bar inside drawer
            HStack(spacing: 10) {
                SparkView(size: 20)
                Text("链接解析下载器")
                    .font(typo.sans(16, weight: .semibold, sidebar: true))
                    .foregroundColor(P.text)
                    .lineLimit(1)
                Spacer()
                RoundIcon(icon: "search", size: 34, iconSize: 18, tint: P.text2) {
                    vm.drawerOpen = false
                    vm.page = .search
                }
                RoundIcon(icon: "sidebar", size: 34, iconSize: 18, tint: P.text2) {
                    vm.drawerOpen = false
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 10)
            .padding(.bottom, 8)

            // Primary navigation
            VStack(spacing: 2) {
                drawerNavRow(icon: "home", title: "首页", active: vm.page == .home) {
                    vm.page = .home
                    vm.drawerOpen = false
                }
                drawerNavRow(
                    icon: "download",
                    title: "下载任务",
                    badge: activeDownloadCount > 0 ? "\(activeDownloadCount)" : nil,
                    badgeColor: P.brand,
                    active: vm.page == .tasks
                ) {
                    vm.page = .tasks
                    vm.drawerOpen = false
                }
                drawerNavRow(
                    icon: "clock",
                    title: "历史记录",
                    active: vm.page == .history && vm.historySection < 0
                ) {
                    vm.historySection = -1
                    vm.page = .history
                    vm.loadHistory()
                    vm.drawerOpen = false
                }
                drawerNavRow(
                    icon: "help",
                    title: "新手帮助",
                    active: false
                ) {
                    vm.drawerOpen = false
                    vm.showHelp = true
                }
            }
            .padding(.horizontal, 8)

            Rectangle().fill(P.border).frame(height: 1).padding(.vertical, 8)

            // Scrollable Sections & Recent Downloads
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    // Video sections
                    sectionGroup(
                        header: "视频分区",
                        kind: "video",
                        list: vm.sections.filter { $0.kind == "video" && !$0.hidden }
                    )

                    // Netdisk sections
                    sectionGroup(
                        header: "网盘分区",
                        kind: "pan",
                        list: vm.sections.filter { $0.kind == "pan" && !$0.hidden }
                    )

                    // Recent downloads
                    if !vm.recent.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("最近下载")
                                .font(typo.sans(12, weight: .medium, sidebar: true))
                                .foregroundColor(P.text3)
                                .padding(.horizontal, 14)

                            ForEach(Array(vm.recent.prefix(16))) { rec in
                                Button {
                                    vm.drawerOpen = false
                                    if rec.exists {
                                        MediaOverlay.shared.openRef(rec.filepath, title: rec.title, toast: { vm.toast($0) })
                                    } else if !rec.url.isEmpty {
                                        vm.reparse(rec.url)
                                    } else {
                                        vm.toast("本地文件已不在")
                                    }
                                } label: {
                                    HStack(spacing: 10) {
                                        LIcon(rec.exists ? "film" : "eye_off", tint: rec.exists ? P.text2 : P.text4, size: 17)
                                        VStack(alignment: .leading, spacing: 1) {
                                            Text(rec.title)
                                                .font(typo.sans(13.5, sidebar: true))
                                                .foregroundColor(rec.exists ? P.text : P.text3)
                                                .lineLimit(1)
                                            let meta = [rec.platform, rec.quality, fmtSize(rec.size)].filter { !$0.isEmpty }.joined(separator: " · ")
                                            if !meta.isEmpty {
                                                Text(meta)
                                                    .font(typo.sans(11, sidebar: true))
                                                    .foregroundColor(P.text3)
                                                    .lineLimit(1)
                                            }
                                        }
                                        Spacer()
                                    }
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 7)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)
                                .contextMenu {
                                    if rec.exists {
                                        Button {
                                            vm.drawerOpen = false
                                            MediaOverlay.shared.openRef(rec.filepath, title: rec.title, toast: { vm.toast($0) })
                                        } label: {
                                            Label("播放 / 打开", systemImage: "play.circle")
                                        }
                                        Button {
                                            MediaOverlay.shared.shareRef(rec.filepath, toast: { vm.toast($0) })
                                        } label: {
                                            Label("分享文件", systemImage: "square.and.arrow.up")
                                        }
                                        if vm.cloud.loggedIn {
                                            Button {
                                                vm.cloud.uploadRecord(rec)
                                            } label: {
                                                Label("上传到谷歌云盘", systemImage: "icloud.and.arrow.up")
                                            }
                                        }
                                    }
                                    Button {
                                        vm.renaming = rec
                                    } label: {
                                        Label("重命名", systemImage: "pencil")
                                    }
                                    Button {
                                        vm.moving = rec
                                    } label: {
                                        Label("移至分区", systemImage: "folder")
                                    }
                                    if !rec.url.isEmpty {
                                        Button {
                                            vm.drawerOpen = false
                                            vm.reparse(rec.url)
                                        } label: {
                                            Label("重新解析", systemImage: "arrow.clockwise")
                                        }
                                    }
                                    Button(role: .destructive) {
                                        vm.deleteHistory(rec)
                                    } label: {
                                        Label("从记录中删除", systemImage: "trash")
                                    }
                                }
                            }
                        }
                    }
                }
                .padding(.vertical, 4)
            }

            // Bottom update banner + Profile row
            VStack(spacing: 0) {
                if let up = vm.showUpdateBanner {
                    HStack(spacing: 8) {
                        Button {
                            vm.drawerOpen = false
                            vm.appUpdateModal = up
                        } label: {
                            HStack(spacing: 6) {
                                Circle().fill(P.brand).frame(width: 7, height: 7)
                                Text("新版本 \(up.version) · 查看")
                                    .font(typo.sans(12.5, weight: .medium, sidebar: true))
                                    .foregroundColor(P.accent)
                                Spacer()
                            }
                        }
                        .buttonStyle(.plain)
                        RoundIcon(icon: "x", size: 24, iconSize: 13, tint: P.text3) {
                            vm.dismissAppBanner()
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(P.tintAccent)
                }

                Rectangle().fill(P.border).frame(height: 1)

                Button {
                    vm.drawerOpen = false
                    vm.page = .settings
                } label: {
                    HStack(spacing: 10) {
                        if let avatar = vm.avatar {
                            Image(uiImage: avatar)
                                .resizable()
                                .scaledToFill()
                                .frame(width: 34, height: 34)
                                .clipShape(Circle())
                                .overlay(Circle().stroke(P.border, lineWidth: 1))
                        } else {
                            ZStack {
                                Circle().fill(P.subtle).frame(width: 34, height: 34)
                                LIcon("user", tint: P.text2, size: 17)
                            }
                        }

                        VStack(alignment: .leading, spacing: 2) {
                            let primaryName = !vm.nickname.isEmpty
                                ? vm.nickname
                                : (vm.bili?.loggedIn == true && !(vm.bili?.name.isEmpty ?? true) ? vm.bili!.name : "账号与设置")
                            Text(primaryName)
                                .font(typo.sans(14, weight: .medium, sidebar: true))
                                .foregroundColor(P.text)
                                .lineLimit(1)

                            if let bili = vm.bili, bili.loggedIn {
                                let sub = bili.expired ? "B站登录已失效" : (!bili.vipLabel.isEmpty ? bili.vipLabel : "B站已登录")
                                Text(sub)
                                    .font(typo.sans(11.5, sidebar: true))
                                    .foregroundColor(bili.expired ? P.err : P.brand)
                                    .lineLimit(1)
                            } else {
                                Text("偏好 · 登录 · 内核")
                                    .font(typo.sans(11.5, sidebar: true))
                                    .foregroundColor(P.text3)
                                    .lineLimit(1)
                            }
                        }
                        Spacer()
                        LIcon("settings", tint: P.text2, size: 19)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .background(P.sidebar.ignoresSafeArea())
    }

    @ViewBuilder
    private func drawerNavRow(
        icon: String,
        title: String,
        badge: String? = nil,
        badgeColor: Color? = nil,
        active: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                LIcon(icon, tint: active ? P.text : P.text2, size: 19)
                Text(title)
                    .font(typo.sans(14.5, weight: active ? .semibold : .regular, sidebar: true))
                    .foregroundColor(P.text)
                Spacer()
                if let badge, !badge.isEmpty {
                    Text(badge)
                        .font(typo.sans(11, weight: .semibold, sidebar: true))
                        .foregroundColor(.white)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(badgeColor ?? P.brand))
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(active ? P.selected : Color.clear)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func sectionGroup(header: String, kind: String, list: [AppSection]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text(header)
                    .font(typo.sans(12, weight: .medium, sidebar: true))
                    .foregroundColor(P.text3)
                Spacer()
                RoundIcon(icon: "plus", size: 26, iconSize: 15, tint: P.text3) {
                    vm.sectionEditor = SectionEdit(section: nil, moveIn: nil, kind: kind, moveParse: nil)
                }
            }
            .padding(.horizontal, 14)

            ForEach(list) { s in
                let active = vm.page == .history && vm.historySection == s.id
                Button {
                    vm.showSection(s.id)
                    vm.drawerOpen = false
                } label: {
                    HStack(spacing: 10) {
                        LIcon(s.icon, tint: active ? P.text : P.text2, size: 17)
                        Text(s.name)
                            .font(typo.sans(14, weight: active ? .medium : .regular, sidebar: true))
                            .foregroundColor(P.text)
                            .lineLimit(1)
                        Spacer()
                        if s.count > 0 {
                            Text("\(s.count)")
                                .font(typo.sans(12, sidebar: true))
                                .foregroundColor(P.text3)
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .background(
                        RoundedRectangle(cornerRadius: 11, style: .continuous)
                            .fill(active ? P.selected : Color.clear)
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.horizontal, 6)
                .contextMenu {
                    Button {
                        vm.sectionEditor = SectionEdit(section: s, moveIn: nil, kind: s.kind, moveParse: nil)
                    } label: {
                        Label(s.builtin ? "重命名" : "编辑分区", systemImage: "pencil")
                    }
                    if s.builtin {
                        Button(role: .destructive) {
                            vm.hideSection(s, hidden: true)
                            if vm.historySection == s.id { vm.showSection(-1) }
                        } label: {
                            Label("从侧边栏移除", systemImage: "eye.slash")
                        }
                    } else {
                        Button(role: .destructive) {
                            vm.deleteSection(s)
                            if vm.historySection == s.id { vm.showSection(-1) }
                        } label: {
                            Label("删除分区", systemImage: "trash")
                        }
                    }
                }
            }
        }
    }
}
