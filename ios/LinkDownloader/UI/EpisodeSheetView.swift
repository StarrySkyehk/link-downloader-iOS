import SwiftUI

struct EpisodeSheetView: View {
    @ObservedObject var sheet: EpisodeSheet
    @ObservedObject var vm: AppViewModel

    @State private var query: String = ""
    @State private var picked: Set<Int> = []
    @State private var autoDownload: Bool = true
    @State private var targetRes: Int = 1080

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private var filtered: [Episode] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return sheet.episodes }
        return sheet.episodes.filter { $0.title.lowercased().contains(q) }
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if !sheet.sources.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(sheet.sources) { src in
                                let on = src.key == sheet.source
                                Button {
                                    vm.switchSource(sheet, key: src.key)
                                } label: {
                                    let countStr = src.count > 0 ? " \(src.count)" : ""
                                    Text("\(src.label)\(countStr)")
                                        .font(typo.sans(12.5, weight: on ? .semibold : .regular))
                                        .foregroundColor(on ? P.accent : P.text2)
                                        .padding(.horizontal, 12)
                                        .padding(.vertical, 6)
                                        .background(Capsule().fill(on ? P.tintAccent : P.subtle))
                                }
                                .buttonStyle(.plain)
                                .disabled(sheet.switching)
                            }
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                    }
                }

                // Search & Quick selection
                VStack(spacing: 8) {
                    HStack(spacing: 8) {
                        LIcon("search", tint: P.text3, size: 15)
                        TextField("搜索标题…", text: $query)
                            .font(typo.sans(14))
                            .foregroundColor(P.text)
                        if !query.isEmpty {
                            RoundIcon(icon: "x", size: 22, iconSize: 13) { query = "" }
                        }
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 8)
                    .background(RoundedRectangle(cornerRadius: 11).fill(P.surface2))
                    .overlay(RoundedRectangle(cornerRadius: 11).stroke(P.border, lineWidth: 1))

                    HStack(spacing: 12) {
                        Button("全选") {
                            for ep in filtered where !ep.invalid { picked.insert(ep.index) }
                        }
                        .font(typo.sans(12.5))
                        .foregroundColor(P.accent)

                        Button("反选") {
                            for ep in filtered where !ep.invalid {
                                if picked.contains(ep.index) { picked.remove(ep.index) }
                                else { picked.insert(ep.index) }
                            }
                        }
                        .font(typo.sans(12.5))
                        .foregroundColor(P.text2)

                        if sheet.current >= 0 {
                            Button("当前之后全部") {
                                for ep in sheet.episodes where ep.index >= sheet.current && !ep.invalid {
                                    picked.insert(ep.index)
                                }
                            }
                            .font(typo.sans(12.5))
                            .foregroundColor(P.accent)
                        }

                        Spacer()

                        Button("全不选") {
                            picked.removeAll()
                        }
                        .font(typo.sans(12.5))
                        .foregroundColor(P.text3)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 6)

                if sheet.switching {
                    VStack(spacing: 10) {
                        Spacer()
                        SparkView(size: 30, busy: true)
                        Text("正在读取列表…").font(typo.sans(13.5)).foregroundColor(P.text3)
                        Spacer()
                    }
                } else {
                    List(filtered) { ep in
                        let on = picked.contains(ep.index)
                        HStack(spacing: 10) {
                            Image(systemName: on ? "checkmark.circle.fill" : "circle")
                                .foregroundColor(ep.invalid ? P.text4 : (on ? P.primary : P.text3))
                                .font(.system(size: 19))

                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 6) {
                                    Text("\(ep.index + 1).")
                                        .font(typo.mono(12))
                                        .foregroundColor(ep.index == sheet.current ? P.brand : P.text3)
                                    Text(ep.title.isEmpty ? "第 \(ep.index + 1) 个视频" : ep.title)
                                        .font(typo.sans(14))
                                        .foregroundColor(ep.invalid ? P.text4 : P.text)
                                        .lineLimit(2)
                                }
                                let meta = [fmtDuration(ep.duration), ep.invalid ? "已失效" : ""].filter { !$0.isEmpty }.joined(separator: " · ")
                                if !meta.isEmpty {
                                    Text(meta)
                                        .font(typo.sans(11.5))
                                        .foregroundColor(ep.invalid ? P.err : P.text3)
                                }
                            }
                            Spacer()
                        }
                        .contentShape(Rectangle())
                        .onTapGesture {
                            guard !ep.invalid else { return }
                            if on { picked.remove(ep.index) }
                            else { picked.insert(ep.index) }
                        }
                        .listRowBackground(ep.index == sheet.current ? P.tintAccent : P.bg)
                    }
                    .listStyle(.plain)
                }

                // Bottom footer bar
                VStack(spacing: 10) {
                    Rectangle().fill(P.border).frame(height: 1)

                    HStack {
                        Toggle("解析完自动下载", isOn: $autoDownload)
                            .font(typo.sans(13.5))
                            .tint(P.brand)

                        if autoDownload {
                            Menu {
                                ForEach([(2160, "4K"), (1440, "2K"), (1080, "1080P"), (720, "720P"), (480, "480P"), (0, "最高画质")], id: \.0) { pair in
                                    Button(pair.1) { targetRes = pair.0 }
                                }
                            } label: {
                                Text(resName(targetRes))
                                    .font(typo.sans(13, weight: .medium))
                                    .foregroundColor(P.accent)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(Capsule().fill(P.tintAccent))
                            }
                        }
                    }

                    PrimaryButton(
                        "加入解析 (\(picked.count))",
                        icon: "download",
                        enabled: !picked.isEmpty,
                        fillWidth: true
                    ) {
                        let chosen = sheet.episodes.filter { picked.contains($0.index) }
                        vm.addEpisodes(chosen, autoDownload: autoDownload, res: targetRes)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.bottom, 12)
                .background(P.surface)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle(sheet.title.isEmpty ? sheet.kind : sheet.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { vm.episodeSheet = nil }
                }
            }
        }
        .onAppear {
            targetRes = vm.defaultRes
            if sheet.current >= 0 {
                picked.insert(sheet.current)
            } else if sheet.episodes.count == 1, let first = sheet.episodes.first, !first.invalid {
                picked.insert(first.index)
            }
        }
        .onChange(of: sheet.source) { _ in
            picked.removeAll()
        }
    }

    private func resName(_ r: Int) -> String {
        switch r {
        case 2160: return "4K"
        case 1440: return "2K"
        case 1080: return "1080P"
        case 720: return "720P"
        case 480: return "480P"
        default: return "最高"
        }
    }
}
