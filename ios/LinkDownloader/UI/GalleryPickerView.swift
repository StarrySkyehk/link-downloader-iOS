import SwiftUI

struct GalleryPickerView: View {
    @ObservedObject var item: VideoItem
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    @State private var picked: Set<Int> = []
    @State private var selectedOptionIdx: Int = 0
    @State private var previewImage: GalleryImageItem?

    private var galleryOptions: [FormatOption] {
        item.options.filter { $0.kind == "gallery" }
    }

    private let columns = [
        GridItem(.flexible(), spacing: 8),
        GridItem(.flexible(), spacing: 8),
        GridItem(.flexible(), spacing: 8),
    ]

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                // Toolbar header: select all / invert / count
                HStack(spacing: 12) {
                    Text("已选 \(picked.count) / \(item.images.count) 张")
                        .font(typo.sans(13.5, weight: .semibold))
                        .foregroundColor(P.text)
                    Spacer()
                    Button("全选") {
                        picked = Set(item.images.map(\.id))
                    }
                    .font(typo.sans(13, weight: .medium))
                    .foregroundColor(P.accent)

                    Button("反选") {
                        let all = Set(item.images.map(\.id))
                        picked = all.subtracting(picked)
                    }
                    .font(typo.sans(13, weight: .medium))
                    .foregroundColor(P.text2)

                    Button("清空") {
                        picked.removeAll()
                    }
                    .font(typo.sans(13, weight: .medium))
                    .foregroundColor(P.text3)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .background(P.surface)
                .overlay(alignment: .bottom) { Divider().background(P.border) }

                // Image grid
                ScrollView {
                    LazyVGrid(columns: columns, spacing: 8) {
                        ForEach(item.images) { img in
                            let isPicked = picked.contains(img.id)
                            ZStack(alignment: .topTrailing) {
                                Button {
                                    if isPicked {
                                        picked.remove(img.id)
                                    } else {
                                        picked.insert(img.id)
                                    }
                                } label: {
                                    ZStack(alignment: .bottomLeading) {
                                        AsyncImage(url: URL(string: img.thumbURL)) { phase in
                                            switch phase {
                                            case .success(let image):
                                                image
                                                    .resizable()
                                                    .scaledToFill()
                                            default:
                                                Rectangle()
                                                    .fill(P.surface2)
                                                    .overlay(ProgressView().tint(P.text3))
                                            }
                                        }
                                        .frame(minWidth: 0, maxWidth: .infinity)
                                        .aspectRatio(1, contentMode: .fill)
                                        .clipped()
                                        .opacity(isPicked ? 1.0 : 0.45)

                                        HStack(spacing: 4) {
                                            Text("#\(img.id)")
                                                .font(typo.mono(10.5, weight: .semibold))
                                                .foregroundColor(.white)
                                                .padding(.horizontal, 5)
                                                .padding(.vertical, 2)
                                                .background(Color.black.opacity(0.62))
                                                .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))

                                            if img.live {
                                                Text("实况")
                                                    .font(typo.sans(10, weight: .semibold))
                                                    .foregroundColor(.white)
                                                    .padding(.horizontal, 5)
                                                    .padding(.vertical, 2)
                                                    .background(P.brand.opacity(0.92))
                                                    .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))
                                            }
                                            Spacer()
                                            Button {
                                                previewImage = img
                                            } label: {
                                                Image(systemName: "arrow.up.left.and.arrow.down.right")
                                                    .font(.system(size: 11, weight: .semibold))
                                                    .foregroundColor(.white)
                                                    .padding(4)
                                                    .background(Color.black.opacity(0.6))
                                                    .clipShape(Circle())
                                            }
                                            .buttonStyle(.plain)
                                        }
                                        .padding(6)
                                    }
                                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .stroke(isPicked ? P.accent : P.border, lineWidth: isPicked ? 2.5 : 1)
                                    )
                                }
                                .buttonStyle(.plain)

                                Image(systemName: isPicked ? "checkmark.circle.fill" : "circle")
                                    .font(.system(size: 20, weight: .semibold))
                                    .foregroundColor(isPicked ? P.accent : .white.opacity(0.85))
                                    .background(
                                        Circle()
                                            .fill(isPicked ? Color.white : Color.black.opacity(0.35))
                                            .padding(2)
                                    )
                                    .padding(6)
                                    .allowsHitTesting(false)
                            }
                        }
                    }
                    .padding(12)
                }

                // Bottom save mode & download dock
                VStack(spacing: 10) {
                    if !galleryOptions.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                ForEach(galleryOptions) { opt in
                                    let active = opt.index == selectedOptionIdx
                                    let title = opt.save.isEmpty ? opt.label : opt.save
                                    Button {
                                        selectedOptionIdx = opt.index
                                    } label: {
                                        Text(title)
                                            .font(typo.sans(12.5, weight: active ? .semibold : .regular))
                                            .foregroundColor(active ? P.onPrimary : P.text2)
                                            .padding(.horizontal, 12)
                                            .padding(.vertical, 6)
                                            .background(Capsule().fill(active ? P.primary : P.surface2))
                                            .overlay(Capsule().stroke(active ? Color.clear : P.border, lineWidth: 1))
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .padding(.horizontal, 16)
                        }
                    }

                    HStack(spacing: 10) {
                        OutlineButton("仅保存选择", enabled: !picked.isEmpty) {
                            applySelection()
                            dismiss()
                        }
                        PrimaryButton(
                            picked.count == item.images.count
                                ? "下载全部 \(item.images.count) 张"
                                : "下载所选 \(picked.count) 张",
                            icon: "download",
                            enabled: !picked.isEmpty,
                            fillWidth: true
                        ) {
                            applySelection()
                            vm.startDownload(item)
                            dismiss()
                        }
                    }
                    .padding(.horizontal, 16)
                }
                .padding(.vertical, 12)
                .background(P.surface)
                .overlay(alignment: .top) { Divider().background(P.border) }
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("挑选图片")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
            .onAppear {
                selectedOptionIdx = item.selected
                picked = Self.parsePick(item.pick, items: item.images)
            }
            .sheet(item: $previewImage) { img in
                GalleryPreviewModal(image: img)
            }
        }
    }

    private func applySelection() {
        item.selected = selectedOptionIdx
        let allIds = Set(item.images.map(\.id))
        if picked == allIds || picked.isEmpty {
            item.pick = ""
        } else {
            item.pick = Self.formatPick(picked)
        }
    }

    static func parsePick(_ pick: String, items: [GalleryImageItem]) -> Set<Int> {
        let allIds = Set(items.map(\.id))
        let trimmed = pick.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return allIds }
        var out: Set<Int> = []
        for token in trimmed.split(separator: ",") {
            let part = token.trimmingCharacters(in: .whitespaces)
            if part.contains("-") {
                let bounds = part.split(separator: "-").compactMap { Int($0.trimmingCharacters(in: .whitespaces)) }
                if bounds.count == 2, bounds[0] <= bounds[1] {
                    for idx in bounds[0]...bounds[1] where allIds.contains(idx) {
                        out.insert(idx)
                    }
                }
            } else if let idx = Int(part), allIds.contains(idx) {
                out.insert(idx)
            }
        }
        return out.isEmpty ? allIds : out
    }

    static func formatPick(_ picked: Set<Int>) -> String {
        let sorted = picked.sorted()
        guard let first = sorted.first else { return "" }
        var ranges: [String] = []
        var start = first
        var prev = first
        for cur in sorted.dropFirst() {
            if cur == prev + 1 {
                prev = cur
            } else {
                ranges.append(start == prev ? "\(start)" : "\(start)-\(prev)")
                start = cur
                prev = cur
            }
        }
        ranges.append(start == prev ? "\(start)" : "\(start)-\(prev)")
        return ranges.joined(separator: ",")
    }
}

private struct GalleryPreviewModal: View {
    let image: GalleryImageItem
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                AsyncImage(url: URL(string: image.originalURL.isEmpty ? image.thumbURL : image.originalURL)) { phase in
                    switch phase {
                    case .success(let img):
                        img
                            .resizable()
                            .scaledToFit()
                    case .failure:
                        VStack(spacing: 8) {
                            Image(systemName: "photo")
                                .font(.system(size: 36))
                                .foregroundColor(.white.opacity(0.6))
                            Text("原图加载失败")
                                .foregroundColor(.white.opacity(0.7))
                        }
                    default:
                        ProgressView().tint(.white)
                    }
                }
            }
            .navigationTitle("第 \(image.id) 张\(image.live ? " · 实况" : "")")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarColorScheme(.dark, for: .navigationBar)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                        .foregroundColor(.white)
                }
            }
        }
    }
}
