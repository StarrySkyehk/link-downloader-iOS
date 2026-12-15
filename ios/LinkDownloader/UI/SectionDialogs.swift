import SwiftUI

struct RenameRecordDialog: View {
    let record: HistoryRecord
    @ObservedObject var vm: AppViewModel
    @State private var name: String = ""

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 14) {
                Text("只改 App 里显示的名字，不会改动手机里的视频文件。留空 = 恢复成原标题。")
                    .font(typo.sans(13))
                    .foregroundColor(P.text3)
                    .lineSpacing(3)

                TextField(record.origTitle, text: $name)
                    .font(typo.sans(15))
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                Spacer()
            }
            .padding(20)
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("重命名")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { vm.renaming = nil }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        vm.renameRecord(record, name)
                        vm.renaming = nil
                    }
                    .foregroundColor(P.accent)
                }
            }
        }
        .onAppear { name = record.title }
    }
}

struct RenameParseDialog: View {
    let record: ParseRecord
    @ObservedObject var vm: AppViewModel
    @State private var name: String = ""

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 14) {
                Text("只改 App 里显示的名字。留空 = 恢复原来的标题。")
                    .font(typo.sans(13))
                    .foregroundColor(P.text3)
                    .lineSpacing(3)

                TextField(record.origTitle, text: $name)
                    .font(typo.sans(15))
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                Spacer()
            }
            .padding(20)
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("重命名")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { vm.renamingParse = nil }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        vm.renameParse(record, name)
                        vm.renamingParse = nil
                    }
                    .foregroundColor(P.accent)
                }
            }
        }
        .onAppear { name = record.title }
    }
}

struct MoveRecordDialog: View {
    let record: HistoryRecord?
    let parseRecord: ParseRecord?
    @ObservedObject var vm: AppViewModel

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private var kind: String {
        parseRecord != nil ? "pan" : "video"
    }

    private var currentSecId: Int64 {
        record?.sectionId ?? parseRecord?.sectionId ?? -1
    }

    private var titleText: String {
        record?.title ?? parseRecord?.title ?? ""
    }

    private func dismiss() {
        vm.moving = nil
        vm.movingParse = nil
    }

    var body: some View {
        NavigationStack {
            List {
                if !titleText.isEmpty {
                    Text(titleText)
                        .font(typo.sans(13))
                        .foregroundColor(P.text3)
                        .listRowBackground(P.bg)
                }

                ForEach(vm.sections.filter { $0.kind == kind }) { sec in
                    let here = sec.id == currentSecId
                    Button {
                        if let rec = record { vm.moveRecord(rec, sectionId: sec.id) }
                        else if let p = parseRecord { vm.moveParse(p, sectionId: sec.id) }
                        dismiss()
                    } label: {
                        HStack(spacing: 12) {
                            LIcon(sec.icon, tint: P.text2, size: 19)
                            Text(sec.name).font(typo.sans(15)).foregroundColor(P.text)
                            Spacer()
                            if here { Text("当前").font(typo.sans(12.5)).foregroundColor(P.text3) }
                        }
                    }
                    .disabled(here)
                    .listRowBackground(here ? P.selected : P.surface)
                }

                Button {
                    let r = record
                    let p = parseRecord
                    let k = kind
                    dismiss()
                    vm.sectionEditor = SectionEdit(section: nil, moveIn: r, kind: k, moveParse: p)
                } label: {
                    HStack(spacing: 12) {
                        LIcon("folder_plus", tint: P.accent, size: 19)
                        Text("新建分区…").font(typo.sans(15)).foregroundColor(P.accent)
                    }
                }
                .listRowBackground(P.surface)

                if currentSecId >= 0 {
                    Button {
                        if let rec = record { vm.moveRecord(rec, sectionId: -1) }
                        else if let p = parseRecord { vm.moveParse(p, sectionId: -1) }
                        dismiss()
                    } label: {
                        HStack(spacing: 12) {
                            LIcon("x", tint: P.err, size: 19)
                            Text("移出分区").font(typo.sans(15)).foregroundColor(P.err)
                        }
                    }
                    .listRowBackground(P.surface)
                }
            }
            .scrollContentBackground(.hidden)
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("移至分区")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
        }
    }
}

struct SectionEditorDialog: View {
    let edit: SectionEdit
    @ObservedObject var vm: AppViewModel

    @State private var name: String = ""
    @State private var icon: String = "folder"
    @State private var confirmDelete: Bool = false

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private let columns = Array(repeating: GridItem(.adaptive(minimum: 42), spacing: 8), count: 6)

    var body: some View {
        let s = edit.section
        let hiddenBuiltins = s == nil ? vm.sections.filter { $0.kind == edit.kind && $0.hidden } : []

        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    TextField("例如：收藏、学习、音乐、动漫", text: $name)
                        .font(typo.sans(15))
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))
                        .onChange(of: name) { val in
                            if val.count > 20 { name = String(val.prefix(20)) }
                        }

                    if !hiddenBuiltins.isEmpty {
                        Menu {
                            ForEach(hiddenBuiltins) { h in
                                Button(h.name) {
                                    vm.hideSection(h, hidden: false)
                                }
                            }
                        } label: {
                            HStack(spacing: 6) {
                                LIcon("refresh", tint: P.accent, size: 15)
                                Text("已移除 \(hiddenBuiltins.count) 个内置分区（点此放回）")
                                    .font(typo.sans(13.5))
                                    .foregroundColor(P.accent)
                            }
                        }
                    }

                    if let s, s.builtin {
                        Text(s.kind == "pan" ? "解析过的\(s.name)分享会自动放进这个分区。" : "\(s.name)的视频下载后会自动放进这个分区。")
                            .font(typo.sans(13))
                            .foregroundColor(P.text3)

                        Button("从侧边栏移除（记录保留）") {
                            vm.hideSection(s, hidden: true)
                            if vm.historySection == s.id { vm.showSection(-1) }
                            vm.sectionEditor = nil
                        }
                        .font(typo.sans(14))
                        .foregroundColor(P.err)
                    } else {
                        Text("图标")
                            .font(typo.sans(13, weight: .medium))
                            .foregroundColor(P.text3)

                        LazyVGrid(columns: columns, spacing: 8) {
                            ForEach(LineIcons.sectionIcons, id: \.self) { k in
                                Button {
                                    icon = k
                                } label: {
                                    ZStack {
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .fill(icon == k ? P.selected : P.subtle)
                                            .frame(width: 44, height: 44)
                                        LIcon(k, tint: icon == k ? P.text : P.text3, size: 20)
                                    }
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10, style: .continuous)
                                            .stroke(icon == k ? P.accent : Color.clear, lineWidth: 1.5)
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                        }

                        if s != nil {
                            Button("删除这个自定义分区") {
                                confirmDelete = true
                            }
                            .font(typo.sans(14))
                            .foregroundColor(P.err)
                            .padding(.top, 8)
                        }
                    }
                }
                .padding(20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle(s == nil ? (edit.kind == "pan" ? "新建网盘分区" : "新建视频分区") : (s!.builtin ? "重命名分区" : "编辑分区"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { vm.sectionEditor = nil }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(s == nil ? "创建" : "保存") {
                        if let s {
                            vm.updateSection(s, name: name, icon: icon)
                        } else {
                            vm.createSection(name: name, icon: icon, moveIn: edit.moveIn, kind: edit.kind, moveParse: edit.moveParse)
                        }
                        vm.sectionEditor = nil
                    }
                    .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                    .foregroundColor(P.accent)
                }
            }
        }
        .onAppear {
            name = s?.name ?? ""
            icon = s?.icon ?? "folder"
        }
        .alert("删除分区？", isPresented: $confirmDelete) {
            Button("删除", role: .destructive) {
                if let s {
                    vm.deleteSection(s)
                    if vm.historySection == s.id { vm.showSection(-1) }
                }
                vm.sectionEditor = nil
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("里面的记录不会被删掉，会回到默认列表。")
        }
    }
}

struct AppUpdateModalView: View {
    let info: AppUpdateInfo
    @ObservedObject var vm: AppViewModel

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo
    @State private var shareURL: SharePresentation?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 10) {
                        SparkView(size: 28)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("发现新版本 \(info.version)")
                                .font(typo.sans(18, weight: .semibold))
                                .foregroundColor(P.text)
                            let sizeNote = info.size > 0 ? " · \(fmtSize(info.size))" : ""
                            Text("当前版本 \(vm.appVersion)\(sizeNote)")
                                .font(typo.sans(13))
                                .foregroundColor(P.text3)
                        }
                    }

                    if !info.groups.isEmpty {
                        ForEach(info.groups) { grp in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(grp.title)
                                    .font(typo.sans(15, weight: .semibold))
                                    .foregroundColor(P.accent)
                                ForEach(grp.items, id: \.self) { line in
                                    HStack(alignment: .top, spacing: 6) {
                                        Text("•").foregroundColor(P.text3)
                                        Text(line).font(typo.sans(13.5)).foregroundColor(P.text2).lineSpacing(2)
                                    }
                                }
                            }
                            .padding(.top, 4)
                        }
                    } else if !info.body.isEmpty {
                        Text(info.body)
                            .font(typo.sans(13.5))
                            .foregroundColor(P.text2)
                            .lineSpacing(3)
                    }

                    if vm.appDlActive {
                        VStack(alignment: .leading, spacing: 8) {
                            ProgressLine(progress: vm.appDlProgress, indeterminate: vm.appDlProgress <= 0)
                            HStack {
                                Text(vm.appDlStage.isEmpty ? "正在下载安装包…" : vm.appDlStage)
                                    .font(typo.sans(12.5))
                                    .foregroundColor(P.text2)
                                Spacer()
                                if !vm.appDlSpeed.isEmpty {
                                    Text(vm.appDlSpeed)
                                        .font(typo.mono(12))
                                        .foregroundColor(P.text3)
                                }
                            }
                            OutlineButton("取消下载", color: P.err) {
                                vm.cancelAppDownload()
                            }
                        }
                        .padding(12)
                        .background(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .fill(P.surface)
                                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(P.border, lineWidth: 1))
                        )
                        .padding(.top, 6)
                    } else if let path = vm.appDlPath {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("✓ 安装包已就绪（可在文件 App 的「安装包」目录找到，或直接通过旁加载工具安装）")
                                .font(typo.sans(13))
                                .foregroundColor(P.ok)
                            PrimaryButton("导出 / 分享安装包 (.ipa)", icon: "external", fillWidth: true) {
                                shareURL = SharePresentation(items: [path])
                            }
                        }
                        .padding(.top, 8)
                    } else {
                        if !vm.appDlError.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                Text(vm.appDlError)
                                    .font(typo.sans(13))
                                    .foregroundColor(P.err)
                                if vm.appDlBad {
                                    OutlineButton("换用 GitHub 原站重试下载") {
                                        vm.startAppDownload(info: info, mirror: false)
                                    }
                                }
                            }
                            .padding(.top, 6)
                        }

                        if !info.downloadUrl.isEmpty {
                            PrimaryButton(
                                vm.appDlError.isEmpty ? "应用内下载新 IPA" : "重新下载新 IPA",
                                icon: "download",
                                fillWidth: true
                            ) {
                                vm.startAppDownload(info: info, mirror: true)
                            }
                            .padding(.top, 8)
                        }

                        if !info.url.isEmpty {
                            OutlineButton("在浏览器中打开发布页", icon: "external") {
                                openWebURL(info.url)
                                vm.appUpdateModal = nil
                            }
                            .padding(.top, 4)
                        }
                    }

                    HStack {
                        Button("跳过此版本") {
                            vm.skipAppVersion(info.version)
                        }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.text3)
                        Spacer()
                        Button("以后再说") {
                            vm.appUpdateModal = nil
                        }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.text2)
                    }
                    .padding(.top, 4)
                }
                .padding(20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("软件更新")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { vm.appUpdateModal = nil }
                }
            }
            .sheet(item: $shareURL) { pres in
                ShareSheet(items: pres.items)
            }
        }
    }
}
