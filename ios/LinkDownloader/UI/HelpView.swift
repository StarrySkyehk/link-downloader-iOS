import SwiftUI

private let fallbackTourSteps: [HelpGuideStep] = [
    HelpGuideStep(
        icon: "link",
        title: "粘贴链接即可下载",
        body: "支持 B站、YouTube、抖音、小红书、TikTok、X/Twitter、Instagram、图文实况照片、网盘分享、磁力与 Telegram 频道。"
    ),
    HelpGuideStep(
        icon: "sliders",
        title: "按需选画质、字幕与片段",
        body: "解析后可切换清晰度、挑出多图中的几张图片，或截取视频中的一段，并同步裁剪 B站 弹幕与字幕。"
    ),
    HelpGuideStep(
        icon: "photo.on.rectangle",
        title: "自动保存到相册与文件",
        body: "视频、动图与实况照片会自动存进系统相册「链接解析下载器」；文件、字幕与评论也可在「文件」App 里随时分享。"
    ),
    HelpGuideStep(
        icon: "person.crop.circle",
        title: "登录解锁高画质与网盘",
        body: "遇到需要登录或 4K/HDR 的站点，可在「设置 → 网站账号管理」中扫码或网页登录，Cookie 仅保存在本机钥匙串。"
    ),
]

struct TourModalView: View {
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    @State private var index: Int = 0

    private var steps: [HelpGuideStep] {
        if let s = vm.helpData?.steps, !s.isEmpty { return s }
        return fallbackTourSteps
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 24) {
                Spacer(minLength: 10)

                TabView(selection: $index) {
                    ForEach(Array(steps.enumerated()), id: \.offset) { idx, step in
                        VStack(spacing: 16) {
                            ZStack {
                                Circle()
                                    .fill(P.tintAccent)
                                    .frame(width: 74, height: 74)
                                Image(systemName: sfIcon(for: step.icon))
                                    .font(.system(size: 30, weight: .semibold))
                                    .foregroundColor(P.accent)
                            }
                            Text(step.title)
                                .font(typo.sans(20, weight: .semibold))
                                .foregroundColor(P.text)
                                .multilineTextAlignment(.center)
                            Text(step.body)
                                .font(typo.sans(14.5))
                                .foregroundColor(P.text2)
                                .multilineTextAlignment(.center)
                                .lineSpacing(4)
                                .padding(.horizontal, 24)
                        }
                        .tag(idx)
                    }
                }
                .tabViewStyle(.page(indexDisplayMode: .never))
                .frame(height: 280)

                // Dots
                HStack(spacing: 8) {
                    ForEach(0..<steps.count, id: \.self) { i in
                        Capsule()
                            .fill(i == index ? P.accent : P.borderStrong)
                            .frame(width: i == index ? 20 : 7, height: 7)
                            .animation(.easeInOut(duration: 0.2), value: index)
                    }
                }

                Spacer()

                HStack(spacing: 12) {
                    if index < steps.count - 1 {
                        Button("跳过") {
                            vm.markTourShown()
                            dismiss()
                        }
                        .font(typo.sans(14, weight: .medium))
                        .foregroundColor(P.text3)
                        .padding(.horizontal, 14)

                        PrimaryButton("下一步", fillWidth: true) {
                            withAnimation { index += 1 }
                        }
                    } else {
                        PrimaryButton("开始使用", fillWidth: true) {
                            vm.markTourShown()
                            dismiss()
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("新手引导")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") {
                        vm.markTourShown()
                        dismiss()
                    }
                }
            }
            .onAppear {
                if vm.helpData == nil { vm.loadHelpGuide() }
            }
        }
    }

    private func sfIcon(for name: String) -> String {
        switch name {
        case "link", "clipboard": return "link.badge.plus"
        case "sliders", "tune", "cut": return "slider.horizontal.3"
        case "photo", "photo.on.rectangle", "folder", "download": return "arrow.down.circle.fill"
        case "user", "login", "person.crop.circle": return "person.crop.circle.badge.checkmark"
        default: return "sparkles"
        }
    }
}

struct HelpView: View {
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    @State private var query: String = ""
    @State private var expanded: Set<String> = []

    private var filteredFaq: [HelpGuideQA] {
        let items = vm.helpData?.faq ?? []
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return items }
        return items.filter {
            $0.q.lowercased().contains(q) || $0.a.lowercased().contains(q) || $0.group.lowercased().contains(q)
        }
    }

    private var groupedFaq: [(String, [HelpGuideQA])] {
        var order: [String] = []
        var map: [String: [HelpGuideQA]] = [:]
        for qa in filteredFaq {
            let g = qa.group.isEmpty ? "常见问题" : qa.group
            if map[g] == nil {
                order.append(g)
                map[g] = []
            }
            map[g]?.append(qa)
        }
        return order.map { ($0, map[$0] ?? []) }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    // Tour replay card
                    Button {
                        dismiss()
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) {
                            vm.showTour = true
                        }
                    } label: {
                        HStack(spacing: 12) {
                            SparkView(size: 24)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("查看新手引导")
                                    .font(typo.sans(14.5, weight: .semibold))
                                    .foregroundColor(P.text)
                                Text("了解粘贴解析、图文精选、片段截取与登录设置")
                                    .font(typo.sans(12))
                                    .foregroundColor(P.text3)
                            }
                            Spacer()
                            Image(systemName: "chevron.right")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundColor(P.text3)
                        }
                        .padding(14)
                        .background(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .fill(P.surface)
                                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(P.border, lineWidth: 1))
                        )
                    }
                    .buttonStyle(.plain)

                    // Search box
                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass")
                            .foregroundColor(P.text3)
                        TextField("搜索问题关键字…", text: $query)
                            .font(typo.sans(14))
                        if !query.isEmpty {
                            Button { query = "" } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .foregroundColor(P.text3)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(
                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                            .fill(P.surface)
                            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(P.border, lineWidth: 1))
                    )

                    if groupedFaq.isEmpty {
                        VStack(spacing: 8) {
                            if vm.helpData == nil {
                                ProgressView().tint(P.text3)
                                Text("正在加载帮助内容…")
                                    .font(typo.sans(13))
                                    .foregroundColor(P.text3)
                            } else {
                                Text("没有匹配「\(query)」的帮助条目")
                                    .font(typo.sans(13.5))
                                    .foregroundColor(P.text3)
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 32)
                    } else {
                        ForEach(groupedFaq, id: \.0) { groupName, items in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(groupName)
                                    .font(typo.sans(12.5, weight: .semibold))
                                    .foregroundColor(P.text3)
                                    .padding(.leading, 4)

                                VStack(spacing: 0) {
                                    ForEach(Array(items.enumerated()), id: \.element.id) { idx, qa in
                                        let isOpen = expanded.contains(qa.q) || !query.isEmpty
                                        VStack(alignment: .leading, spacing: 6) {
                                            Button {
                                                withAnimation(.easeInOut(duration: 0.18)) {
                                                    if expanded.contains(qa.q) {
                                                        expanded.remove(qa.q)
                                                    } else {
                                                        expanded.insert(qa.q)
                                                    }
                                                }
                                            } label: {
                                                HStack(spacing: 8) {
                                                    Text(qa.q)
                                                        .font(typo.sans(14, weight: .medium))
                                                        .foregroundColor(P.text)
                                                        .multilineTextAlignment(.leading)
                                                    Spacer()
                                                    Image(systemName: isOpen ? "chevron.up" : "chevron.down")
                                                        .font(.system(size: 12, weight: .semibold))
                                                        .foregroundColor(P.text3)
                                                }
                                            }
                                            .buttonStyle(.plain)

                                            if isOpen {
                                                Text(qa.a)
                                                    .font(typo.sans(13))
                                                    .foregroundColor(P.text2)
                                                    .lineSpacing(3)
                                                    .textSelection(.enabled)
                                                    .padding(.top, 2)
                                            }
                                        }
                                        .padding(14)
                                        if idx < items.count - 1 {
                                            Divider().background(P.border)
                                        }
                                    }
                                }
                                .background(
                                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                                        .fill(P.surface)
                                        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(P.border, lineWidth: 1))
                                )
                            }
                        }
                    }
                }
                .padding(16)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("使用帮助")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("关闭") { dismiss() }
                }
            }
            .onAppear {
                if vm.helpData == nil { vm.loadHelpGuide() }
            }
        }
    }
}
