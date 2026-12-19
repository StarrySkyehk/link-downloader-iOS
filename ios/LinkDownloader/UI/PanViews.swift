import SwiftUI
import UIKit

private func batchStatusInfo(_ st: BatchStats, alive: Bool) -> (String, String) {
    if st.total == 0 {
        return (alive ? "任务已删除" : "等待中", "muted")
    }
    if st.active > 0 {
        let pct = "\(Int(st.progress * 100))%" + (st.phase.isEmpty ? "" : " · \(st.phase)")
        return (pct, "brand")
    }
    if st.failed > 0 {
        return (st.total > 1 ? "\(st.failed) 个文件失败" : "下载失败", "err")
    }
    if st.paused > 0 {
        return ("已暂停", "muted")
    }
    return (st.verified == st.total ? "已完成 · ✓ 校验通过" : "已完成", "ok")
}

private func batchDetailText(_ st: BatchStats) -> String {
    var parts: [String] = []
    if st.total > 1 { parts.append("\(st.done)/\(st.total) 个文件") }
    if st.size > 0 && st.active > 0 {
        let dl = fmtSize(st.downloaded)
        parts.append("\(dl.isEmpty ? "0 MB" : dl) / \(fmtSize(st.size))")
    } else if st.size > 0 {
        parts.append(fmtSize(st.size))
    }
    if st.speed > 0 { parts.append("\(fmtSize(st.speed))/s") }
    return parts.joined(separator: " · ")
}

struct TriCheckbox: View {
    let state: TriState
    let action: () -> Void
    @Environment(\.palette) private var P

    var body: some View {
        Button(action: action) {
            ZStack {
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(state == .off ? Color.clear : P.primary)
                    .frame(width: 18, height: 18)
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .stroke(state == .off ? P.borderStrong : P.primary, lineWidth: 1.5)
                    .frame(width: 18, height: 18)
                if state == .on {
                    LIcon("check", tint: P.onPrimary, size: 12)
                } else if state == .indeterminate {
                    Rectangle().fill(P.onPrimary).frame(width: 9, height: 2)
                }
            }
            .frame(width: 30, height: 32)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

struct PanShareCard: View {
    @ObservedObject var share: PanShare
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared

    @State private var passCode: String = ""
    @State private var limit: Int = 500
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        CardBox(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                headerRow

                switch share.state {
                case "opening":
                    HStack(spacing: 10) {
                        SparkView(size: 22, busy: true)
                        Text(eng.alive ? "正在打开分享…" : "等待网盘引擎启动…")
                            .font(typo.sans(13.5))
                            .foregroundColor(P.text2)
                    }
                    .padding(.vertical, 6)

                case "password":
                    if !share.error.isEmpty {
                        Text(share.error).font(typo.sans(13)).foregroundColor(P.err)
                    }
                    HStack(spacing: 8) {
                        TextField("输入提取码", text: $passCode)
                            .textFieldStyle(.plain)
                            .font(typo.sans(14))
                            .padding(.horizontal, 12)
                            .padding(.vertical, 9)
                            .background(RoundedRectangle(cornerRadius: 11).fill(P.surface2))
                            .overlay(RoundedRectangle(cornerRadius: 11).stroke(P.borderStrong, lineWidth: 1))
                        PrimaryButton("打开", enabled: !passCode.trimmingCharacters(in: .whitespaces).isEmpty) {
                            vm.pan.open(share, withCode: passCode.trimmingCharacters(in: .whitespaces))
                        }
                    }

                case "login":
                    Text(share.error.isEmpty ? "需要登录\(share.providerName)后才能查看或下载" : share.error)
                        .font(typo.sans(13.5))
                        .foregroundColor(P.err)
                    HStack(spacing: 8) {
                        PrimaryButton("去登录\(share.providerName)", icon: "user") {
                            vm.pan.startLogin(share.provider)
                        }
                        OutlineButton("重试", icon: "refresh") {
                            vm.pan.open(share)
                        }
                    }

                case "error":
                    Text(share.error.isEmpty ? "打开失败" : share.error)
                        .font(typo.sans(13.5))
                        .foregroundColor(P.err)
                    HStack(spacing: 8) {
                        OutlineButton("重试", icon: "refresh") {
                            vm.pan.open(share)
                        }
                    }

                default:
                    listBody
                }

                // Linked download batches inside card
                let activeBatches = share.batchIds.compactMap { bid in vm.pan.batches.first(where: { $0.id == bid }) }
                ForEach(activeBatches) { b in
                    PanBatchLine(batch: b, vm: vm)
                }
            }
        }
    }

    private var headerRow: some View {
        HStack(spacing: 10) {
            ProviderTile(provider: share.provider, width: 46, height: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text(share.title.isEmpty ? share.providerName : share.title)
                    .font(typo.sans(14.5, weight: .semibold))
                    .foregroundColor(P.text)
                    .lineLimit(2)
                PlatformTag(text: share.providerName)
            }
            Spacer()
            RoundIcon(icon: "x", size: 32, iconSize: 17) { vm.pan.remove(share) }
        }
    }

    @ViewBuilder
    private var listBody: some View {
        if !share.note.isEmpty {
            HStack(spacing: 8) {
                Text(share.note)
                    .font(typo.sans(12.5))
                    .foregroundColor(P.err)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if PAN_LOGIN_PROVIDERS.contains(share.provider) {
                    OutlineButton("登录", color: P.accent) {
                        vm.pan.startLogin(share.provider)
                    }
                }
            }
            .padding(8)
            .background(RoundedRectangle(cornerRadius: 10).fill(P.err.opacity(0.08)))
        }

        // Search & quick selection controls
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                HStack(spacing: 6) {
                    LIcon("search", tint: P.text3, size: 15)
                    TextField("搜索文件…", text: Binding(
                        get: { share.query },
                        set: { vm.pan.search(share, text: $0) }
                    ))
                    .font(typo.sans(13.5))
                    .foregroundColor(P.text)
                    if !share.query.isEmpty {
                        RoundIcon(icon: "x", size: 22, iconSize: 13) { vm.pan.search(share, text: "") }
                    }
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(RoundedRectangle(cornerRadius: 11).fill(P.surface2))
                .overlay(RoundedRectangle(cornerRadius: 11).stroke(P.border, lineWidth: 1))

                Button("全选") { vm.pan.setAll(share, true) }
                    .font(typo.sans(12.5))
                    .foregroundColor(P.accent)
                Button("清空") { vm.pan.setAll(share, false) }
                    .font(typo.sans(12.5))
                    .foregroundColor(P.text3)
            }

            if !share.q.isEmpty {
                HStack(spacing: 8) {
                    let count = vm.pan.hitCount(share)
                    Text(share.treeLoading ? share.treeNote : "搜到 \(count) 个")
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                    if !share.treeNote.isEmpty && !share.treeLoading {
                        Text(share.treeNote).font(typo.sans(12)).foregroundColor(P.err)
                    }
                    Spacer()
                    if count > 0 {
                        Button("只选这些") { vm.pan.selectOnly(share) }
                            .font(typo.sans(12, weight: .medium))
                            .foregroundColor(P.accent)
                    }
                }
            }
        }

        // Tree rows
        let rows = vm.pan.visible(share)
        let picked = vm.pan.picked(share)

        VStack(spacing: 0) {
            ForEach(Array(rows.prefix(limit)), id: \.uid) { node in
                PanTreeRow(share: share, node: node, vm: vm)
            }
            if rows.count > limit {
                Button("还有 \(rows.count - limit) 项，显示更多") {
                    limit += 500
                }
                .font(typo.sans(13))
                .foregroundColor(P.text2)
                .padding(.vertical, 8)
            }
        }
        .padding(.vertical, 2)

        HStack(spacing: 8) {
            if share.adding {
                Text(share.addNote)
                    .font(typo.sans(12))
                    .foregroundColor(P.brand)
                    .lineLimit(2)
            } else {
                Text("已选 \(picked.count) 项")
                    .font(typo.sans(12.5))
                    .foregroundColor(P.text3)
            }
            Spacer()
            PrimaryButton("下载", icon: "download", enabled: !picked.isEmpty && !share.adding && share.note.isEmpty) {
                vm.pan.download(share)
            }
        }
    }
}

private struct PanTreeRow: View {
    @ObservedObject var share: PanShare
    @ObservedObject var node: PanNode
    @ObservedObject var vm: AppViewModel

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let info: String = {
            if node.loading { return node.loadNote.isEmpty ? "读取中…" : node.loadNote }
            if node.isDir && node.loaded && node.children.isEmpty { return "空文件夹" }
            if node.isDir { return "" }
            return fmtSize(node.size)
        }()

        HStack(spacing: 4) {
            Spacer().frame(width: CGFloat(node.depth) * 14)

            if node.isDir {
                LIcon(node.expanded ? "chevron_down" : "chevron_right", tint: P.text3, size: 15)
                    .frame(width: 20, height: 28)
            } else {
                Spacer().frame(width: 20)
            }

            TriCheckbox(state: node.state) {
                vm.pan.toggle(node, in: share)
            }

            LIcon(fileIcon(node.name, isDir: node.isDir), tint: P.text3, size: 17)

            VStack(alignment: .leading, spacing: 2) {
                Text(node.name)
                    .font(typo.sans(13.5))
                    .foregroundColor(P.text)
                    .lineLimit(node.nameOpen || (node.isDir && node.expanded) ? 6 : 1)
                    .truncationMode(.middle)
                if node.nameOpen && !node.isDir && !info.isEmpty {
                    Text(info).font(typo.sans(11.5)).foregroundColor(P.text3)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            if !node.nameOpen && !info.isEmpty {
                Text(info)
                    .font(typo.sans(11.5))
                    .foregroundColor(P.text3)
                    .lineLimit(1)
            }
        }
        .padding(.vertical, 4)
        .padding(.trailing, 4)
        .contentShape(Rectangle())
        .onTapGesture {
            if node.isDir {
                vm.pan.expand(share, node)
            } else {
                node.nameOpen.toggle()
            }
        }
    }
}

struct PanBatchLine: View {
    let batch: PanBatch
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let st = vm.pan.stats(batch)
        let (statusText, tone) = batchStatusInfo(st, alive: eng.alive)
        let toneColor: Color = {
            switch tone {
            case "brand": return P.brand
            case "err": return P.err
            case "ok": return P.ok
            default: return P.text3
            }
        }()
        VStack(spacing: 6) {
            Rectangle().fill(P.border).frame(height: 1)
            HStack(spacing: 6) {
                Text(statusText).font(typo.sans(12.5, weight: .medium)).foregroundColor(toneColor).lineLimit(1)
                let det = batchDetailText(st)
                if !det.isEmpty {
                    Text(det).font(typo.sans(12)).foregroundColor(P.text3).lineLimit(1)
                }
                Spacer()
                if st.active > 0 {
                    RoundIcon(icon: "pause", size: 30, iconSize: 16) { vm.pan.pause(batch) }
                } else if st.failed > 0 {
                    RoundIcon(icon: "refresh", size: 30, iconSize: 16) { vm.pan.resume(batch) }
                } else if st.paused > 0 {
                    RoundIcon(icon: "play", size: 30, iconSize: 16) { vm.pan.resume(batch) }
                } else if st.total > 0 {
                    RoundIcon(icon: "play_circle", size: 30, iconSize: 18, tint: P.ok) {
                        openBatch(batch)
                    }
                }
            }
            ProgressLine(progress: st.progress, color: toneColor)
        }
        .padding(.top, 4)
    }

    private func openBatch(_ b: PanBatch) {
        let done = b.tasks().filter { $0.status == "completed" && !$0.filePath.isEmpty }
        if done.count == 1 {
            MediaOverlay.shared.openPath(done[0].filePath, title: done[0].name, toast: { vm.toast($0) })
        } else {
            vm.toast("已保存到「文件」App → 链接解析下载器")
        }
    }
}

struct PanBatchCard: View {
    let batch: PanBatch
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared

    @State private var showFiles: Bool = false
    @State private var confirmDelete: Bool = false

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let st = vm.pan.stats(batch)
        let (statusText, tone) = batchStatusInfo(st, alive: eng.alive)
        let toneColor: Color = {
            switch tone {
            case "brand": return P.brand
            case "err": return P.err
            case "ok": return P.ok
            default: return P.text3
            }
        }()

        CardBox(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top, spacing: 12) {
                    ProviderTile(provider: batch.provider, width: 78, height: 46)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(batch.title)
                            .font(typo.sans(14, weight: .semibold))
                            .foregroundColor(P.text)
                            .lineLimit(2)
                        HStack(spacing: 6) {
                            PlatformTag(text: batch.name)
                            let sz = st.size > 0 ? " · \(fmtSize(st.size))" : ""
                            Text("\(st.files) 个文件\(sz)")
                                .font(typo.sans(12))
                                .foregroundColor(P.text3)
                        }
                    }
                    Spacer()
                }

                ProgressLine(progress: st.progress, color: toneColor, height: 6)

                HStack(alignment: .center) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(statusText).font(typo.sans(13, weight: .medium)).foregroundColor(toneColor)
                        let det = (st.active == 0 && st.failed == 0 && st.paused == 0 && st.total > 0)
                            ? "已保存到「文件」App · \(URL(fileURLWithPath: batch.saveDir).lastPathComponent)"
                            : batchDetailText(st)
                        if !det.isEmpty {
                            Text(det).font(typo.sans(12)).foregroundColor(P.text3).lineLimit(2)
                        }
                        if let cs = vm.cloud.statusInfo(for: "batch:\(batch.id)") {
                            Text(cs.text).font(typo.sans(12)).foregroundColor(cloudColor(cs.tone))
                        } else if vm.cloud.isFlagged(batch.id) && st.active > 0 {
                            Text("下完后上传云盘").font(typo.sans(12)).foregroundColor(P.text3)
                        }
                        if vm.cloud.groups["batch:\(batch.id)"]?.state == "failed" {
                            Button("重传云盘") { vm.cloud.retry(group: "batch:\(batch.id)") }
                                .font(typo.sans(12.5, weight: .medium))
                                .foregroundColor(P.err)
                        } else if vm.cloud.loggedIn && st.total > 0 && st.active == 0 && st.done > 0 && vm.cloud.groups["batch:\(batch.id)"] == nil {
                            Button("传到云盘") { vm.cloud.uploadBatch(batch) }
                                .font(typo.sans(12.5, weight: .medium))
                                .foregroundColor(P.accent)
                        }
                    }
                    Spacer()

                    Button(st.active > 0 ? "删除" : "移除") {
                        confirmDelete = true
                    }
                    .font(typo.sans(13))
                    .foregroundColor(P.text3)
                    .padding(.horizontal, 6)

                    if st.active == 0 && st.needLogin && PAN_LOGIN_PROVIDERS.contains(batch.provider) {
                        OutlineButton("登录", color: P.accent) { vm.pan.startLogin(batch.provider) }
                    }
                    if st.active > 0 {
                        OutlineButton("暂停") { vm.pan.pause(batch) }
                    } else if st.failed > 0 {
                        OutlineButton("重试", icon: "refresh") { vm.pan.resume(batch) }
                    } else if st.paused > 0 {
                        OutlineButton("继续", icon: "play") { vm.pan.resume(batch) }
                    } else if st.total > 0 {
                        PrimaryButton("打开", icon: "play_circle") {
                            let done = batch.tasks().filter { $0.status == "completed" && !$0.filePath.isEmpty }
                            if done.count == 1 {
                                MediaOverlay.shared.openPath(done[0].filePath, title: done[0].name, toast: { vm.toast($0) })
                            } else {
                                vm.toast("共 \(done.count) 个文件，请在「文件」App → 链接解析下载器 查看")
                            }
                        }
                    }
                }

                if st.total > 1 || st.failed > 0 {
                    Button {
                        withAnimation { showFiles.toggle() }
                    } label: {
                        HStack(spacing: 4) {
                            Text(showFiles ? "收起" : "查看每个文件").font(typo.sans(12.5)).foregroundColor(P.text2)
                            LIcon(showFiles ? "chevron_up" : "chevron_down", tint: P.text3, size: 14)
                        }
                    }
                    .buttonStyle(.plain)

                    if showFiles {
                        let order: [String: Int] = ["failed": 0, "running": 1, "queued": 2, "paused": 3, "completed": 4]
                        let sorted = batch.tasks().sorted {
                            let o1 = order[$0.status] ?? 5
                            let o2 = order[$1.status] ?? 5
                            return o1 != o2 ? o1 < o2 : $0.name < $1.name
                        }
                        ForEach(Array(sorted.prefix(100)), id: \.id) { t in
                            PanFileRow(task: t, vm: vm)
                        }
                        if sorted.count > 100 {
                            Text("…还有 \(sorted.count - 100) 个文件").font(typo.sans(12)).foregroundColor(P.text3)
                        }
                    }
                }
            }
        }
        .confirmationDialog(
            st.active > 0 || st.total > st.done ? "删除这些下载任务？" : "从列表移除？",
            isPresented: $confirmDelete,
            titleVisibility: .visible
        ) {
            Button("删除任务，保留文件") { vm.pan.delete(batch, deleteFiles: false) }
            Button("连同文件一起删除", role: .destructive) { vm.pan.delete(batch, deleteFiles: true) }
            Button("取消", role: .cancel) {}
        } message: {
            Text("「\(batch.title)」共 \(st.files) 个文件。")
        }
    }

    private func cloudColor(_ tone: String) -> Color {
        switch tone {
        case "ok": return P.ok
        case "err": return P.err
        case "accent": return P.accent
        default: return P.text3
        }
    }
}

private struct PanFileRow: View {
    let task: PanTask
    @ObservedObject var vm: AppViewModel
    @State private var open: Bool = false
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                LIcon(fileIcon(task.name), tint: P.text3, size: 15)
                Text(task.name)
                    .font(typo.sans(12.5))
                    .foregroundColor(P.text2)
                    .lineLimit(open ? 5 : 1)
                    .truncationMode(.middle)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .onTapGesture { open.toggle() }

                let (txt, col): (String, Color) = {
                    switch task.status {
                    case "completed": return ("完成", P.ok)
                    case "failed": return ("失败", P.err)
                    case "running": return (task.size > 0 ? "\(task.downloaded * 100 / task.size)%" : "下载中", P.brand)
                    case "paused": return ("已暂停", P.text3)
                    default: return ("等待中", P.text3)
                    }
                }()
                Text(txt).font(typo.sans(12)).foregroundColor(col)

                if task.status == "failed" {
                    RoundIcon(icon: "refresh", size: 28, iconSize: 14) { vm.pan.retryTask(task) }
                } else if task.status == "completed" {
                    RoundIcon(icon: "play_circle", size: 28, iconSize: 15, tint: P.ok) {
                        MediaOverlay.shared.openPath(task.filePath, title: task.name, toast: { vm.toast($0) })
                    }
                }
            }
            if task.status == "failed" && !task.error.isEmpty {
                Text(task.error)
                    .font(typo.sans(11))
                    .foregroundColor(P.err)
                    .lineLimit(2)
                    .padding(.leading, 22)
            }
        }
        .padding(.vertical, 3)
    }
}

// MARK: - Pan QR / Browser Login Sheet & Captcha Sheet

struct PanLoginSheet: View {
    @ObservedObject var login: PanLogin
    @ObservedObject var vm: AppViewModel
    @State private var showTokenPaste: Bool = false
    @State private var tokenValue: String = ""

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private let timer = Timer.publish(every: 2, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    if login.web {
                        if !login.hint.isEmpty {
                            Text("\(login.hint)。授权完回到这里就行，浏览器停在打不开的页面也没关系。")
                                .font(typo.sans(13.5))
                                .foregroundColor(P.text2)
                                .lineSpacing(3)
                                .multilineTextAlignment(.center)
                        }

                        HStack(spacing: 8) {
                            if !login.expired {
                                SparkView(size: 18, busy: true)
                            }
                            Text(login.status)
                                .font(typo.sans(14, weight: .medium))
                                .foregroundColor(login.expired ? P.err : P.text2)
                        }
                        .padding(.vertical, 4)

                        if login.expired {
                            PrimaryButton("重新开始", icon: "refresh") {
                                vm.pan.requestQr(login)
                            }
                        } else {
                            PrimaryButton("在浏览器里登录", icon: "globe", enabled: !login.link.isEmpty) {
                                vm.pan.openLogin(login, url: login.link)
                            }
                            if !login.link2.isEmpty {
                                Button("授权完这里没反应？换一种方式") {
                                    vm.pan.openLogin(login, url: login.link2)
                                }
                                .font(typo.sans(13))
                                .foregroundColor(P.text2)
                            }
                        }

                        Text("授权是在 \(login.name) 自己的网页上点的，本软件看不到你的密码。网页上会写这不是 \(login.name) 发布的应用、没有核实过：第三方软件都这样，不是出错。登录信息使用 iOS Keychain 加密保存，只用于下载网盘分享。")
                            .font(typo.sans(12))
                            .foregroundColor(P.text3)
                            .lineSpacing(3)
                    } else {
                        ZStack {
                            RoundedRectangle(cornerRadius: 16).fill(Color.white).frame(width: 220, height: 220)
                            if let img = login.image {
                                Image(uiImage: img)
                                    .interpolation(.none)
                                    .resizable()
                                    .scaledToFit()
                                    .frame(width: 196, height: 196)
                            } else {
                                SparkView(size: 36, busy: true)
                            }
                        }

                        Text(login.status)
                            .font(typo.sans(14, weight: .medium))
                            .foregroundColor(login.expired ? P.err : P.text2)

                        let hintPrefix = login.hint.isEmpty ? "请用\(login.name) App 扫码" : login.hint
                        Text("\(hintPrefix)。\n先点「保存二维码」到相册，再去\(login.name) App 扫一扫选相册图片确认，然后回到这里。")
                            .font(typo.sans(13))
                            .foregroundColor(P.text3)
                            .lineSpacing(3)
                            .multilineTextAlignment(.center)
                            .padding(.horizontal, 12)

                        HStack(spacing: 12) {
                            if login.expired {
                                PrimaryButton("刷新二维码", icon: "refresh") {
                                    vm.pan.requestQr(login)
                                }
                            } else {
                                PrimaryButton("保存二维码到相册", icon: "image", enabled: login.image != nil) {
                                    guard let img = login.image else { return }
                                    Task {
                                        do {
                                            _ = try await StorageManager.saveImageToPhotos(img)
                                            vm.toast("✓ 已保存到相册「链接解析下载器」，去\(login.name) App 扫一扫选这张图")
                                        } catch {
                                            vm.toast("保存失败：\(error.localizedDescription)，可以直接截屏")
                                        }
                                    }
                                }
                            }
                        }

                        Button("粘贴凭证登录（备用）") {
                            showTokenPaste = true
                        }
                        .font(typo.sans(13))
                        .foregroundColor(P.accent)

                        Text("登录信息使用 iOS Keychain 加密保存，只用于下载网盘分享。")
                            .font(typo.sans(12))
                            .foregroundColor(P.text4)
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle(login.title)
            .navigationBarTitleDisplayMode(.inline)
            .interactiveDismissDisabled(login.web)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { vm.pan.login = nil }
                }
            }
        }
        .onReceive(timer) { _ in
            vm.pan.pollQr(login)
        }
        .alert("粘贴\(login.name)登录凭证", isPresented: $showTokenPaste) {
            TextField("粘贴 Cookie / Token", text: $tokenValue)
            Button("登录") {
                vm.pan.loginToken(provider: login.provider, token: tokenValue)
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text(tokenHelp(login.provider))
        }
    }

    private func tokenHelp(_ p: String) -> String {
        switch p {
        case "pan123": return "在电脑浏览器登录 123云盘网页版，开发者工具 → 本地存储 → 复制 authorToken。"
        case "baidu": return "在电脑浏览器登录百度网盘网页版，复制 BDUSS 和 STOKEN，按「BDUSS=…; STOKEN=…」粘贴。"
        case "quark": return "在电脑浏览器登录夸克网盘网页版，复制 drive-pc.quark.cn 请求头里的整段 Cookie。"
        default: return "粘贴网页版登录凭证。"
        }
    }
}

struct PanCaptchaSheet: View {
    let captcha: PanCaptcha
    @ObservedObject var vm: AppViewModel
    @State private var code: String = ""

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            VStack(spacing: 14) {
                if !captcha.prompt.isEmpty {
                    Text(captcha.prompt).font(typo.sans(13.5)).foregroundColor(P.text2)
                }
                if let img = captcha.image {
                    Image(uiImage: img)
                        .resizable()
                        .scaledToFit()
                        .frame(height: 80)
                        .background(Color.white)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(P.border, lineWidth: 1))
                        .onTapGesture {
                            if !vm.pan.captchaBusy { vm.pan.refreshCaptcha() }
                        }
                }
                Button(vm.pan.captchaBusy ? "正在换一张…" : "看不清，换一张") {
                    vm.pan.refreshCaptcha()
                }
                .disabled(vm.pan.captchaBusy)
                .font(typo.sans(13))
                .foregroundColor(vm.pan.captchaBusy ? P.text4 : P.accent)

                TextField("图片里的字符", text: $code)
                    .font(typo.sans(16))
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))
                HStack(spacing: 12) {
                    OutlineButton("取消") { vm.pan.answerCaptcha(nil) }
                    PrimaryButton("提交", enabled: !code.trimmingCharacters(in: .whitespaces).isEmpty) {
                        vm.pan.answerCaptcha(code)
                    }
                }
                Spacer()
            }
            .padding(20)
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("\(PAN_PROVIDERS[captcha.provider] ?? "网盘")验证码")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}

// MARK: - Settings Groups for Pan

struct PanAccountRows: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared
    @State private var confirmLogoutProvider: String?

    @Environment(\.palette) private var P

    var body: some View {
        ForEach(PAN_LOGIN_PROVIDERS, id: \.self) { p in
            let acc = vm.pan.accounts.first(where: { $0.provider == p })
            let name = PAN_PROVIDERS[p] ?? p
            let sub: String = {
                if !eng.alive { return eng.error.isEmpty ? "网盘解析组件正在启动…" : eng.error }
                if let acc, acc.loggedIn {
                    if acc.expired {
                        return "登录已失效，点这里重新登录"
                    }
                    let bits = [acc.nickname.isEmpty ? "已登录" : acc.nickname, acc.vip].filter { !$0.isEmpty }
                    let stateTag = acc.offline ? "（没连上，待核验）" : (acc.checked ? " · ✓ 有效" : "")
                    return "已登录：" + bits.joined(separator: " · ") + stateTag
                }
                return acc?.note.isEmpty == false ? acc!.note : (PAN_BROWSER_LOGIN.contains(p) ? "在浏览器里授权登录后即可下载" : "扫码登录后才能下载")
            }()
            let subColor: Color? = {
                guard let acc, acc.loggedIn else { return nil }
                return acc.expired ? P.err : P.ok
            }()
            let actionLabel: String = {
                guard let acc, acc.loggedIn else { return PAN_BROWSER_LOGIN.contains(p) ? "去登录" : "扫码登录" }
                return acc.expired ? "重新登录" : "退出"
            }()
            SettingsRow(
                icon: PAN_LOGOS[p] ?? "folder",
                title: name,
                subtitle: sub,
                subtitleColor: subColor,
                divider: true,
                onClick: {
                    if let acc, acc.loggedIn {
                        if acc.expired {
                            vm.pan.startLogin(p)
                        } else {
                            confirmLogoutProvider = p
                        }
                    } else {
                        vm.pan.startLogin(p)
                    }
                }
            ) {
                HStack(spacing: 10) {
                    if let acc, acc.loggedIn {
                        Button("检测") {
                            vm.pan.checkAccount(p, force: true, manual: true)
                        }
                        .font(.system(size: 13))
                        .foregroundColor(P.accent)
                    }
                    Text(actionLabel)
                        .font(.system(size: 13.5))
                        .foregroundColor(acc?.loggedIn == true && acc?.expired == false ? P.text3 : P.accent)
                }
            }
        }
        SettingsRow(
            icon: "brand_mega",
            title: "Mega",
            subtitle: "Mega 的分享链接不需要登录就能下载",
            divider: false,
            subtitleIsTip: true
        )
        .alert(
            "退出\(PAN_PROVIDERS[confirmLogoutProvider ?? ""] ?? "网盘")？",
            isPresented: Binding(get: { confirmLogoutProvider != nil }, set: { if !$0 { confirmLogoutProvider = nil } })
        ) {
            Button("退出", role: .destructive) {
                if let p = confirmLogoutProvider { vm.pan.logout(p) }
                confirmLogoutProvider = nil
            }
            Button("取消", role: .cancel) { confirmLogoutProvider = nil }
        } message: {
            Text("本机保存的登录信息会被删除，下次下载该网盘分享要重新扫码。")
        }
    }
}

struct PanSettingRows: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared
    @Environment(\.palette) private var P

    var body: some View {
        let maxC = vm.pan.setting("maxConcurrent", default: 3)
        let conns = vm.pan.setting("connsPerTask", default: 8)
        let speedKB = vm.pan.setting("speedLimitKB", default: 0)

        SettingsRow(icon: "download", title: "同时下载几个文件", subtitle: "一批网盘文件里同时下载的个数", subtitleIsTip: true) {
            Stepper("", value: Binding(
                get: { maxC },
                set: { vm.pan.changeSetting("maxConcurrent", value: min(10, max(1, $0))) }
            ), in: 1...10)
            .labelsHidden()
            Text("\(maxC)").font(.system(size: 14, weight: .medium)).foregroundColor(P.text)
        }

        SettingsRow(icon: "link", title: "单文件连接数", subtitle: "百度网盘非会员会自动只用 1 条，防止限速", subtitleIsTip: true) {
            Stepper("", value: Binding(
                get: { conns },
                set: { vm.pan.changeSetting("connsPerTask", value: min(16, max(1, $0))) }
            ), in: 1...16)
            .labelsHidden()
            Text("\(conns)").font(.system(size: 14, weight: .medium)).foregroundColor(P.text)
        }

        SettingsRow(icon: "clock", title: "网盘下载限速", subtitle: speedKB == 0 ? "不限速" : "总限速 \(fmtSize(Int64(speedKB) * 1024))/s", divider: false) {
            Menu {
                ForEach([0, 1024, 2048, 5120, 10240, 20480], id: \.self) { kb in
                    Button(kb == 0 ? "不限速" : "\(fmtSize(Int64(kb) * 1024))/s") {
                        vm.pan.changeSetting("speedLimitKB", value: kb)
                    }
                }
            } label: {
                Text(speedKB == 0 ? "不限速" : "\(fmtSize(Int64(speedKB) * 1024))/s")
                    .font(.system(size: 13.5))
                    .foregroundColor(P.accent)
            }
        }
    }
}
