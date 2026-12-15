import SwiftUI

struct HistoryView: View {
    @ObservedObject var vm: AppViewModel
    @State private var confirmClear: Bool = false

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private var currentSectionObj: AppSection? {
        guard vm.historySection >= 0 else { return nil }
        return vm.sections.first { $0.id == vm.historySection }
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar(currentSectionObj?.name ?? "历史记录", onBack: {
                if vm.historySection >= 0 { vm.showSection(-1) }
                else { vm.page = .home }
            }) {
                HStack(spacing: 4) {
                    if vm.historyMode == "downloads" {
                        RoundIcon(icon: vm.libraryView == "grid" ? "list" : "grid", size: 34, iconSize: 17, tint: P.text2) {
                            vm.changeLibraryView(vm.libraryView == "grid" ? "list" : "grid")
                        }
                    }
                    if let sec = currentSectionObj {
                        RoundIcon(icon: "edit", size: 34, iconSize: 17) {
                            vm.sectionEditor = SectionEdit(section: sec, moveIn: nil, kind: sec.kind, moveParse: nil)
                        }
                    } else {
                        RoundIcon(icon: "trash", size: 34, iconSize: 17, tint: P.text3) {
                            confirmClear = true
                        }
                    }
                }
            }

            if vm.historySection < 0 {
                modeAndFilterBar
            }

            // Search bar
            HStack(spacing: 8) {
                LIcon("search", tint: P.text3, size: 16)
                TextField("搜索标题、平台或链接…", text: $vm.historySearch)
                    .font(typo.sans(14))
                    .foregroundColor(P.text)
                    .onChange(of: vm.historySearch) { newVal in
                        vm.loadHistory(search: newVal)
                    }
                if !vm.historySearch.isEmpty {
                    RoundIcon(icon: "x", size: 22, iconSize: 14) {
                        vm.historySearch = ""
                        vm.loadHistory(search: "")
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.border, lineWidth: 1))
            .padding(.horizontal, 14)
            .padding(.vertical, 8)

            // List content
            if vm.historyMode == "downloads" {
                downloadsList
            } else {
                parsesList
            }
        }
        .background(P.bg.ignoresSafeArea())
        .confirmationDialog(
            vm.historyMode == "downloads" ? "清空所有下载记录？" : "清空解析记录？",
            isPresented: $confirmClear,
            titleVisibility: .visible
        ) {
            Button("清空记录（保留本地文件）", role: .destructive) { vm.clearHistory() }
            Button("取消", role: .cancel) {}
        }
    }

    private var modeAndFilterBar: some View {
        VStack(spacing: 8) {
            HStack(spacing: 8) {
                modePill(title: "解析记录", active: vm.historyMode == "parses") {
                    vm.filterKind("")
                }
                modePill(title: "已下载的视频", active: vm.historyMode == "downloads") {
                    vm.showDownloads()
                }
                Spacer()
            }

            if vm.historyMode == "parses" {
                HStack(spacing: 6) {
                    subFilterPill("全部", count: vm.parseCounts["all"], on: vm.historyKind == "") { vm.filterKind("") }
                    subFilterPill("视频", count: vm.parseCounts["video"], on: vm.historyKind == "video") { vm.filterKind("video") }
                    subFilterPill("网盘", count: vm.parseCounts["pan"], on: vm.historyKind == "pan") { vm.filterKind("pan") }
                    Spacer()
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 4)
    }

    @ViewBuilder
    private func modePill(title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(typo.sans(13.5, weight: active ? .semibold : .regular))
                .foregroundColor(active ? P.onPrimary : P.text2)
                .padding(.horizontal, 14)
                .padding(.vertical, 7)
                .background(Capsule().fill(active ? P.primary : P.subtle))
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func subFilterPill(_ title: String, count: Int?, on: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            let txt = count != nil && count! > 0 ? "\(title) \(count!)" : title
            Text(txt)
                .font(typo.sans(12, weight: on ? .medium : .regular))
                .foregroundColor(on ? P.accent : P.text3)
                .padding(.horizontal, 11)
                .padding(.vertical, 5)
                .background(Capsule().fill(on ? P.tintAccent : P.subtle))
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private var downloadsList: some View {
        if vm.history.isEmpty {
            VStack(spacing: 10) {
                Spacer()
                LIcon("film", tint: P.text4, size: 34)
                Text("还没有下载完成的视频").font(typo.sans(14.5)).foregroundColor(P.text3)
                Spacer()
            }
            .frame(maxWidth: .infinity)
        } else if vm.libraryView == "grid" {
            let cols = [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)]
            ScrollView {
                LazyVGrid(columns: cols, spacing: 10) {
                    ForEach(vm.history) { rec in
                        downloadGridCard(rec)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            }
        } else {
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(vm.history) { rec in
                        downloadRow(rec)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            }
        }
    }

    private func downloadGridCard(_ rec: HistoryRecord) -> some View {
        CardBox(padding: 10) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .top) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 8).fill(P.subtle).frame(width: 34, height: 34)
                        LIcon(rec.exists ? "film" : "eye_off", tint: rec.exists ? P.text2 : P.text4, size: 17)
                    }
                    Spacer()
                    RoundIcon(icon: "info", size: 28, iconSize: 14, tint: P.text3) {
                        vm.openDetails(for: rec)
                    }
                }

                Text(rec.title)
                    .font(typo.sans(13.5, weight: .medium))
                    .foregroundColor(rec.exists ? P.text : P.text3)
                    .lineLimit(2)
                    .frame(minHeight: 36, alignment: .topLeading)

                HStack(spacing: 4) {
                    PlatformTag(text: rec.platform)
                    PlatformTag(text: rec.quality)
                }

                let meta = [fmtSize(rec.size), fmtDateShort(rec.ts)].filter { !$0.isEmpty }.joined(separator: " · ")
                Text(!rec.exists ? "本地文件已删除" : (meta.isEmpty ? "已下载" : meta))
                    .font(typo.sans(11))
                    .foregroundColor(!rec.exists ? P.err : P.text3)
                    .lineLimit(1)
            }
            .contentShape(Rectangle())
            .onTapGesture {
                openHistoryRecord(rec)
            }
            .contextMenu {
                historyContextMenu(rec)
            }
        }
    }

    private func downloadRow(_ rec: HistoryRecord) -> some View {
        CardBox(padding: 12) {
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10).fill(P.subtle).frame(width: 40, height: 40)
                    LIcon(rec.exists ? "film" : "eye_off", tint: rec.exists ? P.text2 : P.text4, size: 19)
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(rec.title)
                        .font(typo.sans(14, weight: .medium))
                        .foregroundColor(rec.exists ? P.text : P.text3)
                        .lineLimit(2)

                    HStack(spacing: 6) {
                        PlatformTag(text: rec.platform)
                        PlatformTag(text: rec.quality)
                        let meta = [fmtSize(rec.size), fmtDateShort(rec.ts)].filter { !$0.isEmpty }.joined(separator: " · ")
                        if !meta.isEmpty {
                            Text(meta).font(typo.sans(11.5)).foregroundColor(P.text3)
                        }
                    }

                    if !rec.exists {
                        Text("文件已从本地删除").font(typo.sans(11.5)).foregroundColor(P.err)
                    }
                }
                Spacer()
                RoundIcon(icon: "info", size: 30, iconSize: 15, tint: P.text3) {
                    vm.openDetails(for: rec)
                }
            }
            .contentShape(Rectangle())
            .onTapGesture {
                openHistoryRecord(rec)
            }
            .contextMenu {
                historyContextMenu(rec)
            }
        }
    }

    private func openHistoryRecord(_ rec: HistoryRecord) {
        if rec.exists {
            MediaOverlay.shared.openRef(rec.filepath, title: rec.title, toast: { vm.toast($0) })
        } else if !rec.url.isEmpty {
            vm.reparse(rec.url)
        } else {
            vm.toast("本地文件已不在")
        }
    }

    @ViewBuilder
    private func historyContextMenu(_ rec: HistoryRecord) -> some View {
        if rec.exists {
            Button {
                MediaOverlay.shared.openRef(rec.filepath, title: rec.title, toast: { vm.toast($0) })
            } label: { Label("播放 / 打开", systemImage: "play.circle") }
            Button {
                MediaOverlay.shared.shareRef(rec.filepath, toast: { vm.toast($0) })
            } label: { Label("分享", systemImage: "square.and.arrow.up") }
            if vm.cloud.loggedIn {
                Button {
                    vm.cloud.uploadRecord(rec)
                } label: { Label("上传到谷歌云盘", systemImage: "icloud.and.arrow.up") }
            }
        }
        Button { vm.openDetails(for: rec) } label: { Label("详细信息", systemImage: "info.circle") }
        Button { vm.renaming = rec } label: { Label("重命名", systemImage: "pencil") }
        Button { vm.moving = rec } label: { Label("移至分区", systemImage: "folder") }
        if !rec.url.isEmpty {
            Button { vm.reparse(rec.url) } label: { Label("重新解析", systemImage: "arrow.clockwise") }
            Button { copyText(rec.url); vm.toast("已复制链接") } label: { Label("复制链接", systemImage: "doc.on.doc") }
        }
        Button(role: .destructive) { vm.deleteHistory(rec) } label: { Label("删除记录", systemImage: "trash") }
    }

    @ViewBuilder
    private var parsesList: some View {
        if vm.parses.isEmpty {
            VStack(spacing: 10) {
                Spacer()
                LIcon("clock", tint: P.text4, size: 34)
                Text("还没有解析记录").font(typo.sans(14.5)).foregroundColor(P.text3)
                Spacer()
            }
            .frame(maxWidth: .infinity)
        } else {
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(vm.parses) { rec in
                        parseRow(rec)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
            }
        }
    }

    private func parseRow(_ rec: ParseRecord) -> some View {
        CardBox(padding: 12) {
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10).fill(P.subtle).frame(width: 40, height: 40)
                    LIcon(rec.kind == "pan" ? "folder" : "link", tint: P.text2, size: 18)
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(rec.title)
                        .font(typo.sans(14, weight: .medium))
                        .foregroundColor(P.text)
                        .lineLimit(2)
                    HStack(spacing: 6) {
                        PlatformTag(text: rec.platform)
                        let meta = [rec.info, fmtDateShort(rec.ts)].filter { !$0.isEmpty }.joined(separator: " · ")
                        if !meta.isEmpty {
                            Text(meta).font(typo.sans(11.5)).foregroundColor(P.text3)
                        }
                    }
                }
                Spacer()
                LIcon("refresh", tint: P.accent, size: 16)
            }
            .contentShape(Rectangle())
            .onTapGesture {
                vm.reparse(rec.url)
            }
            .contextMenu {
                Button { vm.reparse(rec.url) } label: { Label("重新解析", systemImage: "arrow.clockwise") }
                Button { copyText(rec.url); vm.toast("已复制链接") } label: { Label("复制链接", systemImage: "doc.on.doc") }
                Button { vm.renamingParse = rec } label: { Label("重命名", systemImage: "pencil") }
                if rec.kind == "pan" {
                    Button { vm.movingParse = rec } label: { Label("移至分区", systemImage: "folder") }
                }
                Button(role: .destructive) { vm.deleteParse(rec) } label: { Label("删除", systemImage: "trash") }
            }
        }
    }
}
