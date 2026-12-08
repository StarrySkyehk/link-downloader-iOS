import SwiftUI

struct SearchView: View {
    @ObservedObject var vm: AppViewModel
    @FocusState private var focused: Bool

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        VStack(spacing: 0) {
            TopBar("搜索历史与下载", onBack: { vm.page = .home })

            HStack(spacing: 8) {
                LIcon("search", tint: P.text3, size: 17)
                TextField("输入关键词搜解析记录或已下载文件…", text: $vm.searchQuery)
                    .font(typo.sans(14.5))
                    .foregroundColor(P.text)
                    .focused($focused)
                    .onChange(of: vm.searchQuery) { q in
                        vm.performSearch(q)
                    }
                if !vm.searchQuery.isEmpty {
                    RoundIcon(icon: "x", size: 24, iconSize: 14) {
                        vm.performSearch("")
                    }
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))
            .padding(.horizontal, 14)
            .padding(.vertical, 8)

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    if !vm.searchResults.isEmpty {
                        Text("已下载的视频")
                            .font(typo.sans(12.5, weight: .semibold))
                            .foregroundColor(P.text3)
                            .padding(.horizontal, 6)

                        ForEach(vm.searchResults) { rec in
                            CardBox(padding: 12) {
                                HStack(spacing: 10) {
                                    LIcon(rec.exists ? "film" : "eye_off", tint: rec.exists ? P.text2 : P.text4, size: 18)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(rec.title).font(typo.sans(14, weight: .medium)).foregroundColor(P.text).lineLimit(1)
                                        Text([rec.platform, rec.quality, fmtSize(rec.size)].filter { !$0.isEmpty }.joined(separator: " · "))
                                            .font(typo.sans(12)).foregroundColor(P.text3)
                                    }
                                    Spacer()
                                }
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    if rec.exists {
                                        MediaOverlay.shared.openRef(rec.filepath, title: rec.title, toast: { vm.toast($0) })
                                    } else {
                                        vm.reparse(rec.url)
                                    }
                                }
                            }
                        }
                    }

                    if !vm.searchParses.isEmpty {
                        Text("解析记录")
                            .font(typo.sans(12.5, weight: .semibold))
                            .foregroundColor(P.text3)
                            .padding(.horizontal, 6)

                        ForEach(vm.searchParses) { rec in
                            CardBox(padding: 12) {
                                HStack(spacing: 10) {
                                    LIcon(rec.kind == "pan" ? "folder" : "link", tint: P.text2, size: 18)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(rec.title).font(typo.sans(14, weight: .medium)).foregroundColor(P.text).lineLimit(1)
                                        Text([rec.platform, rec.info, fmtDateShort(rec.ts)].filter { !$0.isEmpty }.joined(separator: " · "))
                                            .font(typo.sans(12)).foregroundColor(P.text3)
                                    }
                                    Spacer()
                                }
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    vm.reparse(rec.url)
                                }
                            }
                        }
                    }

                    if vm.searchResults.isEmpty && vm.searchParses.isEmpty {
                        Text(vm.searchQuery.isEmpty ? "没有记录" : "没有找到与「\(vm.searchQuery)」相关的记录")
                            .font(typo.sans(14))
                            .foregroundColor(P.text3)
                            .padding(.top, 40)
                            .frame(maxWidth: .infinity)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 16)
            }
        }
        .background(P.bg.ignoresSafeArea())
        .onAppear {
            focused = true
            vm.performSearch(vm.searchQuery)
        }
    }
}
