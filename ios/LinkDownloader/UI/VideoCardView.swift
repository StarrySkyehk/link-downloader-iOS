import SwiftUI

struct VideoCardView: View {
    @ObservedObject var item: VideoItem
    @ObservedObject var vm: AppViewModel
    @ObservedObject var repo = DownloadRepo.shared

    @State private var titleExpanded: Bool = false
    @State private var detailExpanded: Bool = false

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        CardBox(padding: 14) {
            switch item.state {
            case "parsing": parsingBody
            case "error": errorBody
            case "list": listBody
            default: okBody
            }
        }
    }

    private var parsingBody: some View {
        HStack(spacing: 12) {
            SparkView(size: 24, busy: true)
            VStack(alignment: .leading, spacing: 3) {
                Text(item.parseNote.isEmpty ? "正在解析链接…" : item.parseNote)
                    .font(typo.sans(14, weight: .medium))
                    .foregroundColor(item.parseNote.isEmpty ? P.text : P.accent)
                Text(item.url)
                    .font(typo.sans(12))
                    .foregroundColor(P.text3)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer()
            RoundIcon(icon: "x", size: 32, iconSize: 17) { vm.remove(item) }
        }
    }

    private var errorBody: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 8) {
                LIcon("alert", tint: P.err, size: 19)
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.error.isEmpty ? "解析失败" : item.error)
                        .font(typo.sans(14, weight: .medium))
                        .foregroundColor(P.err)
                    if !item.explainBody.isEmpty {
                        Text(item.explainBody)
                            .font(typo.sans(12.5))
                            .foregroundColor(P.text2)
                            .lineSpacing(2)
                    }
                    if !item.latestError.isEmpty {
                        Text(item.latestError)
                            .font(typo.sans(12))
                            .foregroundColor(P.accent)
                    }
                    Text(item.url)
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Spacer()
                RoundIcon(icon: "x", size: 30, iconSize: 16) { vm.remove(item) }
            }

            let rawDetails = [item.detail, item.logText].filter { !$0.isEmpty }.joined(separator: "\n---\n")
            if !rawDetails.isEmpty {
                Button {
                    withAnimation { detailExpanded.toggle() }
                } label: {
                    Text(detailExpanded ? "收起详情" : "查看详情")
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                }
                .buttonStyle(.plain)

                if detailExpanded {
                    Text(rawDetails)
                        .font(typo.mono(11))
                        .foregroundColor(P.text2)
                        .textSelection(.enabled)
                        .padding(8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 8).fill(P.subtle))
                }
            }

            HStack(spacing: 8) {
                if item.outdated {
                    PrimaryButton("更新内核后重试", icon: "refresh", enabled: !vm.core.updating) {
                        vm.updateCoreNow(silent: false, retryItem: item)
                    }
                }
                if item.needLogin || item.explainAct == "login" {
                    OutlineButton("去登录\(item.loginSite.isEmpty ? "" : " \(item.loginSite)")", icon: "user", color: P.accent) {
                        openLoginHelper(siteHint: item.loginSite)
                    }
                }
                if item.explainAct == "help" || !item.explainHelp.isEmpty {
                    OutlineButton("查看帮助", icon: "help") {
                        vm.showHelp = true
                    }
                }
                if !item.explainDead {
                    OutlineButton("重试", icon: "refresh") {
                        vm.reparseVideoItem(item)
                    }
                }
                Spacer()
            }
        }
    }

    private var listBody: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                if !item.platform.isEmpty {
                    PlatformTag(text: item.platform)
                }
                Text(item.title.isEmpty ? item.url : item.title)
                    .font(typo.sans(14.5, weight: .semibold))
                    .foregroundColor(P.text)
                    .lineLimit(2)
            }
            Spacer()
            PrimaryButton("选择视频…", icon: "list") {
                vm.openList(item)
            }
            RoundIcon(icon: "x", size: 32, iconSize: 17) { vm.remove(item) }
        }
    }

    private var okBody: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 12) {
                thumbnailView
                VStack(alignment: .leading, spacing: 5) {
                    Text(item.title)
                        .font(typo.sans(14.5, weight: .semibold))
                        .foregroundColor(P.text)
                        .lineLimit(titleExpanded ? 8 : 2)
                        .onTapGesture {
                            withAnimation { titleExpanded.toggle() }
                        }

                    HStack(spacing: 6) {
                        PlatformTag(text: item.platform)
                        if !item.uploader.isEmpty {
                            Text(item.uploader)
                                .font(typo.sans(12))
                                .foregroundColor(P.text3)
                                .lineLimit(1)
                        }
                    }

                    HStack(spacing: 6) {
                        if item.danmaku {
                            PlatformTag(text: "弹幕", color: P.accent, bg: P.tintAccent)
                        }
                        if !item.galleryText.isEmpty {
                            let label: String = {
                                if item.pick.isEmpty || item.images.isEmpty { return item.galleryText }
                                let n = GalleryPickerView.parsePick(item.pick, items: item.images).count
                                return "已选 \(n)/\(item.images.count) 张"
                            }()
                            PlatformTag(text: label)
                        }
                        if !item.subtitleText.isEmpty {
                            PlatformTag(text: "字幕 \(item.subtitleText)")
                        }
                        if let firstHit = item.history.first {
                            Button {
                                MediaOverlay.shared.openRef(firstHit.uri, title: item.title, toast: { vm.toast($0) })
                            } label: {
                                PlatformTag(text: "已下载", color: P.ok, bg: P.ok.opacity(0.14))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }

            if let col = item.collection {
                Button {
                    vm.openCollection(item)
                } label: {
                    HStack(spacing: 6) {
                        LIcon("list", tint: P.accent, size: 15)
                        let idxText = col.count > 0 && col.current >= 0 ? " \(col.current + 1)/\(col.count)" : (col.count > 0 ? " 共\(col.count)个" : "")
                        Text("\(col.kind)\(idxText) · 选集…")
                            .font(typo.sans(13, weight: .medium))
                            .foregroundColor(P.accent)
                        Spacer()
                        LIcon("chevron_right", tint: P.accent, size: 14)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(RoundedRectangle(cornerRadius: 10).fill(P.tintAccent))
                }
                .buttonStyle(.plain)
            }

            // Quality Selector
            if !item.options.isEmpty {
                let currentOpt = item.options[min(max(0, item.selected), item.options.count - 1)]
                Menu {
                    ForEach(item.options) { opt in
                        Button {
                            if opt.locked {
                                openLoginHelper(siteHint: item.platform)
                            } else {
                                item.selected = opt.index
                            }
                        } label: {
                            let sz = opt.sizeText.isEmpty ? "" : " · \(opt.sizeText)"
                            let prev = opt.preview ? " · 预览" : ""
                            let txt = (opt.locked ? "🔒 " : "") + "\(opt.label)\(prev)\(sz)"
                            if opt.index == item.selected {
                                Label(txt, systemImage: "checkmark")
                            } else {
                                Text(txt)
                            }
                        }
                    }
                } label: {
                    HStack(spacing: 6) {
                        if currentOpt.locked {
                            LIcon("lock", tint: P.text3, size: 14)
                        }
                        Text(currentOpt.label)
                            .font(typo.sans(13.5, weight: .medium))
                            .foregroundColor(P.text)
                            .lineLimit(1)
                        if currentOpt.preview {
                            PlatformTag(text: "预览", color: P.accent, bg: P.tintAccent)
                        }
                        if !currentOpt.sizeText.isEmpty {
                            Text("· \(currentOpt.sizeText)")
                                .font(typo.sans(12.5))
                                .foregroundColor(P.text3)
                        }
                        Spacer()
                        LIcon("chevron_down", tint: P.text3, size: 15)
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(RoundedRectangle(cornerRadius: 11).fill(P.surface2))
                    .overlay(RoundedRectangle(cornerRadius: 11).stroke(P.border, lineWidth: 1))
                }
            }

            if item.danmaku && vm.wantDanmaku {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        Text("弹幕范围")
                            .font(typo.sans(11.5))
                            .foregroundColor(P.text3)
                        ForEach([(10, "10%"), (25, "1/4"), (50, "半屏"), (75, "3/4"), (100, "全屏")], id: \.0) { area in
                            let active = vm.danmakuArea == area.0
                            Button {
                                vm.chooseDanmakuArea(area.0)
                            } label: {
                                Text(area.1)
                                    .font(typo.sans(11.5, weight: active ? .semibold : .regular))
                                    .foregroundColor(active ? P.accent : P.text3)
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 4)
                                    .background(Capsule().fill(active ? P.tintAccent : P.subtle))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }

            let dmHint = vm.danmakuHint(for: item)
            if !dmHint.isEmpty {
                Text(dmHint)
                    .font(typo.sans(12))
                    .foregroundColor(P.accent)
            }

            // Active task preview if one matches this item & selection
            if let task = matchingTask {
                VStack(spacing: 6) {
                    ProgressLine(progress: task.progress, color: task.status == "failed" ? P.err : (task.status == "done" ? P.ok : (task.status == "paused" ? P.accent : P.brand)))
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(task.phase)
                                .font(typo.sans(12))
                                .foregroundColor(task.status == "failed" ? P.err : P.text2)
                            if !task.note.isEmpty {
                                Text(task.note)
                                    .font(typo.sans(11))
                                    .foregroundColor(P.accent)
                            }
                        }
                        Spacer()
                        if !task.speedText.isEmpty && task.isActive {
                            Text(task.speedText)
                                .font(typo.sans(12))
                                .foregroundColor(P.text3)
                        }
                        if task.status == "done", let ref = task.savedRef {
                            Button("打开") {
                                MediaOverlay.shared.openRef(ref, title: task.title, toast: { vm.toast($0) })
                            }
                            .font(typo.sans(12.5, weight: .medium))
                            .foregroundColor(P.ok)
                        } else if task.isActive {
                            HStack(spacing: 10) {
                                if task.status == "running" || task.status == "queued" {
                                    Button("暂停") { repo.pause(task) }
                                        .font(typo.sans(12))
                                        .foregroundColor(P.accent)
                                }
                                Button("取消") { repo.cancel(task) }
                                    .font(typo.sans(12))
                                    .foregroundColor(P.text3)
                            }
                        } else if task.status == "paused" {
                            HStack(spacing: 10) {
                                Button("继续") { repo.resume(task) }
                                    .font(typo.sans(12, weight: .medium))
                                    .foregroundColor(P.accent)
                                Button("取消") { repo.cancel(task) }
                                    .font(typo.sans(12))
                                    .foregroundColor(P.text3)
                            }
                        }
                    }
                }
            }

            // Actions row
            HStack(spacing: 8) {
                RoundIcon(icon: "x", size: 36, iconSize: 18) { vm.remove(item) }

                if !item.images.isEmpty {
                    let countLabel = item.pick.isEmpty ? "选图" : "已选 \(GalleryPickerView.parsePick(item.pick, items: item.images).count)"
                    OutlineButton(countLabel, icon: "grid") {
                        vm.galleryItem = item
                    }
                } else if item.duration >= 3 && !item.options.isEmpty {
                    OutlineButton("截取", icon: "scissors") {
                        vm.clipItem = item
                    }
                }

                if !item.thumbURL.isEmpty && item.images.isEmpty {
                    OutlineButton("封面", icon: "image") {
                        vm.saveCoverNow(item)
                    }
                }

                if commentSupported(item.url) {
                    OutlineButton(item.commentCount > 0 ? "评论 \(tgFmtCount(item.commentCount))" : "评论", icon: "chat") {
                        vm.openComments(url: item.url, title: item.title, count: item.commentCount)
                    }
                }

                Spacer()

                PrimaryButton("下载", icon: "download") {
                    vm.download(item)
                }
            }
        }
    }

    private var thumbnailView: some View {
        ZStack(alignment: .bottomTrailing) {
            if let u = URL(string: item.thumbURL), !item.thumbURL.isEmpty {
                AsyncImage(url: u) { phase in
                    switch phase {
                    case .success(let image):
                        image.resizable().scaledToFill()
                    default:
                        P.subtle.overlay(LIcon("film", tint: P.text3, size: 22))
                    }
                }
                .frame(width: 108, height: 64)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            } else {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(P.subtle)
                    .frame(width: 108, height: 64)
                    .overlay(LIcon("film", tint: P.text3, size: 22))
            }

            let dur = fmtDuration(item.duration)
            if !dur.isEmpty {
                Text(dur)
                    .font(typo.sans(10.5, weight: .medium))
                    .foregroundColor(.white)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 2)
                    .background(RoundedRectangle(cornerRadius: 5).fill(Color.black.opacity(0.68)))
                    .padding(4)
            }
        }
    }

    private var matchingTask: DownloadTask? {
        repo.tasks.first { $0.item.id == item.id && $0.optIndex == item.selected }
    }

    private func openLoginHelper(siteHint: String) {
        let lower = (siteHint + " " + item.platform + " " + item.url).lowercased()
        if lower.contains("bilibili") || lower.contains("b23") || lower.contains("b站") {
            vm.showBiliLogin = true
            return
        }
        if let match = SiteLoginTarget.presets.first(where: { lower.contains($0.key) || lower.contains($0.name.lowercased()) }) {
            vm.siteLoginTarget = match
        } else {
            vm.showCookieManager = true
        }
    }
}
