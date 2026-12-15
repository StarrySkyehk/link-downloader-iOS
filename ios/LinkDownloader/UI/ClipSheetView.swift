import SwiftUI

struct ClipSheetView: View {
    @ObservedObject var item: VideoItem
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    @State private var fromSec: Double = 0
    @State private var toSec: Double = 30
    @State private var fromText: String = "0:00"
    @State private var toText: String = "0:30"

    private var totalDuration: Double {
        max(1.0, item.duration)
    }

    private var clipDuration: Double {
        max(0, toSec - fromSec)
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(item.title)
                            .font(typo.sans(15, weight: .semibold))
                            .foregroundColor(P.text)
                            .lineLimit(2)
                        HStack(spacing: 8) {
                            Text("总时长 \(ClipEngine.label(seconds: totalDuration))")
                            Text("·")
                            Text("当前选取 \(ClipEngine.label(seconds: clipDuration))")
                                .foregroundColor(P.accent)
                        }
                        .font(typo.sans(12.5))
                        .foregroundColor(P.text3)
                    }
                    .padding(14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(P.surface)
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(P.border, lineWidth: 1))
                    )

                    // Time controls
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("开始时间")
                                    .font(typo.sans(12.5, weight: .medium))
                                    .foregroundColor(P.text2)
                                TextField("0:00", text: $fromText)
                                    .font(typo.mono(15, weight: .medium))
                                    .keyboardType(.numbersAndPunctuation)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 9)
                                    .background(RoundedRectangle(cornerRadius: 10).fill(P.bg))
                                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(P.borderStrong, lineWidth: 1))
                                    .onSubmit { applyTextTimes() }
                            }
                            VStack(alignment: .leading, spacing: 6) {
                                Text("结束时间")
                                    .font(typo.sans(12.5, weight: .medium))
                                    .foregroundColor(P.text2)
                                TextField("0:30", text: $toText)
                                    .font(typo.mono(15, weight: .medium))
                                    .keyboardType(.numbersAndPunctuation)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 9)
                                    .background(RoundedRectangle(cornerRadius: 10).fill(P.bg))
                                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(P.borderStrong, lineWidth: 1))
                                    .onSubmit { applyTextTimes() }
                            }
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text("起点：\(ClipEngine.clock(seconds: fromSec))")
                                    .font(typo.mono(12))
                                    .foregroundColor(P.text2)
                                Spacer()
                            }
                            Slider(value: Binding(
                                get: { fromSec },
                                set: { v in
                                    fromSec = min(max(0, v), max(0, toSec - 1))
                                    fromText = ClipEngine.clock(seconds: fromSec)
                                }
                            ), in: 0...totalDuration, step: 1)
                            .tint(P.accent)
                        }

                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text("终点：\(ClipEngine.clock(seconds: toSec))")
                                    .font(typo.mono(12))
                                    .foregroundColor(P.text2)
                                Spacer()
                            }
                            Slider(value: Binding(
                                get: { toSec },
                                set: { v in
                                    toSec = max(min(totalDuration, v), min(totalDuration, fromSec + 1))
                                    toText = ClipEngine.clock(seconds: toSec)
                                }
                            ), in: 0...totalDuration, step: 1)
                            .tint(P.accent)
                        }

                        // Quick presets
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                presetChip("前 30 秒") { setRange(0, min(30, totalDuration)) }
                                presetChip("前 1 分钟") { setRange(0, min(60, totalDuration)) }
                                if totalDuration > 90 {
                                    presetChip("中间 1 分钟") {
                                        let mid = (totalDuration / 2).rounded()
                                        setRange(max(0, mid - 30), min(totalDuration, mid + 30))
                                    }
                                }
                                if totalDuration > 30 {
                                    presetChip("后 30 秒") {
                                        setRange(max(0, totalDuration - 30), totalDuration)
                                    }
                                }
                                presetChip("整段") { setRange(0, totalDuration) }
                            }
                        }
                    }
                    .padding(14)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(P.surface)
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(P.border, lineWidth: 1))
                    )

                    Text("提示：截取位置会自动对齐到最近关键帧，实际时长可能多 1–2 秒；弹幕与字幕会按选定区间同步裁剪。")
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                        .lineSpacing(3)

                    PrimaryButton(
                        "截取并下载（\(ClipEngine.label(seconds: clipDuration))）",
                        icon: "download",
                        enabled: clipDuration >= 1.0,
                        fillWidth: true
                    ) {
                        applyTextTimes()
                        guard toSec - fromSec >= 1.0 else {
                            vm.toast("结束时间需要大于开始时间")
                            return
                        }
                        vm.startDownload(item, section: (fromSec, toSec))
                        dismiss()
                    }
                }
                .padding(16)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("截取片段")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
            .onAppear {
                let end = min(totalDuration, max(10, totalDuration))
                setRange(0, end)
            }
        }
    }

    @ViewBuilder
    private func presetChip(_ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label)
                .font(typo.sans(12.5, weight: .medium))
                .foregroundColor(P.text2)
                .padding(.horizontal, 11)
                .padding(.vertical, 6)
                .background(Capsule().fill(P.surface2))
                .overlay(Capsule().stroke(P.border, lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    private func setRange(_ start: Double, _ end: Double) {
        let s = max(0, min(start, totalDuration - 1))
        let e = max(s + 1, min(end, totalDuration))
        fromSec = s
        toSec = e
        fromText = ClipEngine.clock(seconds: s)
        toText = ClipEngine.clock(seconds: e)
    }

    private func applyTextTimes() {
        if let f = parseClock(fromText) {
            fromSec = max(0, min(f, totalDuration - 1))
        }
        if let t = parseClock(toText) {
            toSec = max(fromSec + 1, min(t, totalDuration))
        }
        fromText = ClipEngine.clock(seconds: fromSec)
        toText = ClipEngine.clock(seconds: toSec)
    }

    private func parseClock(_ text: String) -> Double? {
        let parts = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(separator: ":")
            .compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
        switch parts.count {
        case 1: return parts[0]
        case 2: return parts[0] * 60 + parts[1]
        case 3: return parts[0] * 3600 + parts[1] * 60 + parts[2]
        default: return nil
        }
    }
}
