import SwiftUI
import UIKit

struct DetailsSheetView: View {
    let data: DetailsSheetData
    @ObservedObject var vm: AppViewModel

    @Environment(\.dismiss) private var dismiss
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if !data.title.isEmpty {
                        Text(data.title)
                            .font(typo.sans(16, weight: .semibold))
                            .foregroundColor(P.text)
                            .textSelection(.enabled)
                    }

                    VStack(spacing: 0) {
                        ForEach(Array(data.rows.enumerated()), id: \.offset) { idx, row in
                            let label = row.count > 0 ? row[0] : ""
                            let value = row.count > 1 ? row[1] : ""
                            let kind = row.count > 2 ? row[2] : ""

                            VStack(alignment: .leading, spacing: 6) {
                                HStack(alignment: .top, spacing: 10) {
                                    Text(label)
                                        .font(typo.sans(13))
                                        .foregroundColor(P.text3)
                                        .frame(width: 84, alignment: .leading)

                                    if kind == "long" {
                                        Spacer()
                                        Button {
                                            UIPasteboard.general.string = value
                                            vm.toast("已复制\(label)")
                                        } label: {
                                            Text("复制")
                                                .font(typo.sans(12, weight: .medium))
                                                .foregroundColor(P.accent)
                                        }
                                        .buttonStyle(.plain)
                                    } else if kind == "url" {
                                        Button {
                                            openWebURL(value)
                                        } label: {
                                            Text(value)
                                                .font(typo.sans(13))
                                                .foregroundColor(P.accent)
                                                .multilineTextAlignment(.leading)
                                                .frame(maxWidth: .infinity, alignment: .leading)
                                        }
                                        .buttonStyle(.plain)
                                    } else {
                                        Text(value)
                                            .font(typo.sans(13.5))
                                            .foregroundColor(P.text)
                                            .textSelection(.enabled)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                    }
                                }

                                if kind == "long" {
                                    Text(value)
                                        .font(typo.sans(12.5))
                                        .foregroundColor(P.text2)
                                        .textSelection(.enabled)
                                        .lineSpacing(3)
                                        .padding(10)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .background(RoundedRectangle(cornerRadius: 8).fill(P.bg))
                                }
                            }
                            .padding(.horizontal, 14)
                            .padding(.vertical, 11)

                            if idx < data.rows.count - 1 {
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
                .padding(16)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("详细信息")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}
