import AVKit
import QuickLook
import SwiftUI
import UIKit
import UniformTypeIdentifiers

// MARK: - Basic Actions & Helpers

func copyText(_ text: String) {
    UIPasteboard.general.string = text
}

func openWebURL(_ raw: String) {
    guard let url = URL(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)) else { return }
    UIApplication.shared.open(url)
}

struct MediaPresentation: Identifiable {
    let id = UUID().uuidString
    let url: URL
    let title: String
}

struct PreviewPresentation: Identifiable {
    let id = UUID().uuidString
    let url: URL
}

struct SharePresentation: Identifiable {
    let id = UUID().uuidString
    let items: [Any]
}

// MARK: - Native UIKit Sheet Bridges

struct MediaPlayerSheet: UIViewControllerRepresentable {
    let url: URL

    func makeUIViewController(context: Context) -> AVPlayerViewController {
        let ctrl = AVPlayerViewController()
        let player = AVPlayer(url: url)
        ctrl.player = player
        ctrl.allowsPictureInPicturePlayback = true
        player.play()
        return ctrl
    }

    func updateUIViewController(_ uiViewController: AVPlayerViewController, context: Context) {}

    static func dismantleUIViewController(_ uiViewController: AVPlayerViewController, coordinator: ()) {
        uiViewController.player?.pause()
        uiViewController.player = nil
    }
}

struct QuickLookSheet: UIViewControllerRepresentable {
    let url: URL

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> UINavigationController {
        let ql = QLPreviewController()
        ql.dataSource = context.coordinator
        return UINavigationController(rootViewController: ql)
    }

    func updateUIViewController(_ uiViewController: UINavigationController, context: Context) {}

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        let url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            url as NSURL
        }
    }
}

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

struct DocumentPickerSheet: UIViewControllerRepresentable {
    let types: [UTType]
    let onPick: (URL) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onPick: onPick) }

    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let picker = UIDocumentPickerViewController(forOpeningContentTypes: types, asCopy: true)
        picker.allowsMultipleSelection = false
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ uiViewController: UIDocumentPickerViewController, context: Context) {}

    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let onPick: (URL) -> Void
        init(onPick: @escaping (URL) -> Void) { self.onPick = onPick }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            if let first = urls.first { onPick(first) }
        }
    }
}

// MARK: - Reusable Claude UI Components

struct TopBar<Trailing: View>: View {
    let title: String
    let onBack: () -> Void
    @ViewBuilder let trailing: () -> Trailing

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    init(_ title: String, onBack: @escaping () -> Void, @ViewBuilder trailing: @escaping () -> Trailing = { EmptyView() }) {
        self.title = title
        self.onBack = onBack
        self.trailing = trailing
    }

    var body: some View {
        HStack(spacing: 8) {
            RoundIcon(icon: "arrow_left", size: 38, iconSize: 20, tint: P.text, action: onBack)
            Text(title)
                .font(typo.sans(18, weight: .semibold))
                .foregroundColor(P.text)
                .lineLimit(1)
            Spacer(minLength: 4)
            trailing()
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }
}

struct RoundIcon: View {
    let icon: String
    var size: CGFloat = 36
    var iconSize: CGFloat = 18
    var tint: Color?
    var bg: Color?
    var enabled: Bool = true
    let action: () -> Void

    @Environment(\.palette) private var P

    var body: some View {
        Button(action: action) {
            ZStack {
                Circle()
                    .fill(bg ?? Color.clear)
                    .frame(width: size, height: size)
                LIcon(icon, tint: enabled ? (tint ?? P.text2) : P.text4, size: iconSize)
            }
            .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
    }
}

struct PrimaryButton: View {
    let title: String
    let icon: String?
    let enabled: Bool
    let fillWidth: Bool
    let action: () -> Void

    init(
        _ title: String,
        icon: String? = nil,
        enabled: Bool = true,
        fillWidth: Bool = false,
        action: @escaping () -> Void
    ) {
        self.title = title
        self.icon = icon
        self.enabled = enabled
        self.fillWidth = fillWidth
        self.action = action
    }

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        Button(action: action) {
            HStack(spacing: 6) {
                if let icon {
                    LIcon(icon, tint: P.onPrimary, size: 16)
                }
                Text(title)
                    .font(typo.sans(14, weight: .medium))
                    .lineLimit(1)
            }
            .foregroundColor(P.onPrimary)
            .frame(maxWidth: fillWidth ? .infinity : nil)
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .background(
                Capsule()
                    .fill(enabled ? P.primary : P.text4)
            )
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
    }
}

struct OutlineButton: View {
    let title: String
    let icon: String?
    let color: Color?
    let enabled: Bool
    let action: () -> Void

    init(
        _ title: String,
        icon: String? = nil,
        color: Color? = nil,
        enabled: Bool = true,
        action: @escaping () -> Void
    ) {
        self.title = title
        self.icon = icon
        self.color = color
        self.enabled = enabled
        self.action = action
    }

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                if let icon {
                    LIcon(icon, tint: enabled ? (color ?? P.text2) : P.text4, size: 15)
                }
                Text(title)
                    .font(typo.sans(13, weight: .medium))
                    .foregroundColor(enabled ? (color ?? P.text) : P.text4)
                    .lineLimit(1)
            }
            .padding(.horizontal, 13)
            .padding(.vertical, 8)
            .background(
                Capsule()
                    .stroke(P.borderStrong, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
    }
}

struct CardBox<Content: View>: View {
    var padding: CGFloat = 14
    var background: Color? = nil
    @ViewBuilder let content: () -> Content

    @Environment(\.palette) private var P

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            content()
        }
        .padding(padding)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(background ?? P.surface)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(P.border, lineWidth: 1)
        )
    }
}

struct PlatformTag: View {
    let text: String
    var color: Color? = nil
    var bg: Color? = nil

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        if !text.isEmpty {
            Text(text)
                .font(typo.sans(11, weight: .medium))
                .foregroundColor(color ?? P.text2)
                .padding(.horizontal, 7)
                .padding(.vertical, 2.5)
                .background(
                    Capsule().fill(bg ?? P.subtle)
                )
        }
    }
}

struct ProviderTile: View {
    let provider: String
    var width: CGFloat = 96
    var height: CGFloat = 54

    @Environment(\.palette) private var P

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(P.subtle)
            let iconName = provider == TG_PROVIDER ? "brand_telegram" : (PAN_LOGOS[provider] ?? "folder")
            LIcon(iconName, tint: P.text2, size: min(width, height) * 0.48)
        }
        .frame(width: width, height: height)
    }
}

struct ProgressLine: View {
    let progress: Double // 0...1, <0 indeterminate
    var color: Color? = nil
    var height: CGFloat = 4

    @Environment(\.palette) private var P
    @State private var shimmerX: CGFloat = -0.5

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            ZStack(alignment: .leading) {
                Capsule().fill(P.subtle)
                if progress >= 0 {
                    Capsule()
                        .fill(color ?? P.brand)
                        .frame(width: max(0, min(1, progress)) * w)
                } else {
                    Capsule()
                        .fill(color ?? P.brand)
                        .frame(width: w * 0.35)
                        .offset(x: shimmerX * w)
                        .onAppear {
                            withAnimation(.easeInOut(duration: 1.0).repeatForever(autoreverses: true)) {
                                shimmerX = 0.65
                            }
                        }
                }
            }
            .clipped()
        }
        .frame(height: height)
    }
}

struct SettingsGroup<Content: View>: View {
    var title: String? = nil
    @ViewBuilder let content: () -> Content

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let title {
                Text(title)
                    .font(typo.sans(13, weight: .medium))
                    .foregroundColor(P.text3)
                    .padding(.leading, 6)
            }
            VStack(spacing: 0) {
                content()
            }
            .background(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .fill(P.surface)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(P.border, lineWidth: 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        }
    }
}

struct SettingsRow<Trailing: View>: View {
    let icon: String?
    let title: String
    var subtitle: String? = nil
    var subtitleColor: Color? = nil
    var divider: Bool = true
    var subtitleIsTip: Bool = false
    var onClick: (() -> Void)? = nil
    @ViewBuilder let trailing: () -> Trailing

    @Environment(\.palette) private var P
    @Environment(\.showTips) private var showTips
    @Environment(\.typo) private var typo

    init(
        icon: String? = nil,
        title: String,
        subtitle: String? = nil,
        subtitleColor: Color? = nil,
        divider: Bool = true,
        subtitleIsTip: Bool = false,
        onClick: (() -> Void)? = nil,
        @ViewBuilder trailing: @escaping () -> Trailing = { EmptyView() }
    ) {
        self.icon = icon
        self.title = title
        self.subtitle = subtitle
        self.subtitleColor = subtitleColor
        self.divider = divider
        self.subtitleIsTip = subtitleIsTip
        self.onClick = onClick
        self.trailing = trailing
    }

    var body: some View {
        let effectiveSub = (subtitleIsTip && !showTips) ? nil : subtitle
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if let icon {
                    LIcon(icon, tint: P.text, size: 21)
                        .frame(width: 24)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .font(typo.sans(15, weight: .regular))
                        .foregroundColor(P.text)
                    if let effectiveSub, !effectiveSub.isEmpty {
                        Text(effectiveSub)
                            .font(typo.sans(12))
                            .foregroundColor(subtitleColor ?? P.text3)
                            .lineSpacing(2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 8)
                trailing()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 13)
            .contentShape(Rectangle())
            .onTapGesture {
                onClick?()
            }

            if divider {
                Rectangle()
                    .fill(P.border)
                    .frame(height: 1)
                    .padding(.leading, icon != nil ? 52 : 16)
            }
        }
    }
}

struct ToastHost: View {
    let message: String
    let seq: Int

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo
    @State private var shown: String = ""
    @State private var visible: Bool = false
    @State private var dismissTask: Task<Void, Never>?

    var body: some View {
        VStack {
            Spacer()
            if visible {
                let err = ["失败", "错误", "没有", "无法", "不能", "无效"].contains { shown.contains($0) }
                HStack(spacing: 10) {
                    LIcon(
                        err ? "alert" : "check_circle",
                        tint: err ? (P.dark ? P.err : Color(hex: 0xF08C78)) : (P.dark ? P.ok : Color(hex: 0xA7C785)),
                        size: 18
                    )
                    Text(shown)
                        .font(typo.sans(13.5))
                        .foregroundColor(P.onTooltip)
                        .multilineTextAlignment(.leading)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 11)
                .background(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(P.tooltip)
                        .shadow(color: Color.black.opacity(0.18), radius: 10, y: 4)
                )
                .padding(.horizontal, 24)
                .padding(.bottom, 22)
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .allowsHitTesting(false)
        .animation(.easeOut(duration: 0.22), value: visible)
        .onChange(of: seq) { newSeq in
            guard newSeq > 0, !message.isEmpty else { return }
            shown = message.replacingOccurrences(of: "✓", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
            visible = true
            dismissTask?.cancel()
            let durNs = UInt64((2.4 + min(2.4, Double(shown.count) * 0.04)) * 1_000_000_000)
            dismissTask = Task {
                try? await Task.sleep(nanoseconds: durNs)
                if !Task.isCancelled { visible = false }
            }
        }
    }
}


@MainActor
final class MediaOverlay: ObservableObject {
    static let shared = MediaOverlay()

    @Published var playerItem: MediaPresentation?
    @Published var quickLookItem: PreviewPresentation?
    @Published var shareItem: SharePresentation?

    private init() {}

    func openRef(_ ref: String, title: String = "", toast: ((String) -> Void)? = nil) {
        if let url = StorageManager.resolveURL(ref), FileManager.default.fileExists(atPath: url.path) {
            openFileURL(url, title: title, toast: toast)
            return
        }
        if ref.hasPrefix("ph://") {
            toast?("这个文件存在系统相册「链接解析下载器」里，请在「照片」App 打开")
            return
        }
        toast?("找不到本地文件，可能已经被删掉了")
    }

    func openPath(_ path: String, title: String = "", toast: ((String) -> Void)? = nil) {
        guard !path.isEmpty else {
            toast?("文件路径为空")
            return
        }
        let url = URL(fileURLWithPath: path)
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir) else {
            toast?("找不到本地文件")
            return
        }
        if isDir.boolValue {
            toast?("已保存到「文件」App → 我的 iPhone → 链接解析下载器")
            return
        }
        openFileURL(url, title: title, toast: toast)
    }

    func openFileURL(_ url: URL, title: String = "", toast: ((String) -> Void)? = nil) {
        let ext = url.pathExtension.lowercased()
        let audioExts: Set<String> = ["mp3", "m4a", "aac", "wav", "flac", "opus"]
        let videoExts: Set<String> = ["mp4", "mov", "m4v"]
        if videoExts.contains(ext) || audioExts.contains(ext) {
            playerItem = MediaPresentation(url: url, title: title.isEmpty ? url.lastPathComponent : title)
        } else {
            quickLookItem = PreviewPresentation(url: url)
        }
    }

    func shareRef(_ ref: String, toast: ((String) -> Void)? = nil) {
        if let url = StorageManager.resolveURL(ref), FileManager.default.fileExists(atPath: url.path) {
            shareItem = SharePresentation(items: [url])
        } else {
            toast?("找不到可分享的本地文件")
        }
    }

    func sharePath(_ path: String, toast: ((String) -> Void)? = nil) {
        let url = URL(fileURLWithPath: path)
        if FileManager.default.fileExists(atPath: path) {
            shareItem = SharePresentation(items: [url])
        } else {
            toast?("找不到可分享的本地文件")
        }
    }
}
