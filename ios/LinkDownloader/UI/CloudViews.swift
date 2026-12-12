import SwiftUI
import UniformTypeIdentifiers

struct CloudRows: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject var cloud: CloudModel

    @State private var confirmLogout: Bool = false
    @State private var showKeyPicker: Bool = false
    @Environment(\.palette) private var P

    var body: some View {
        SettingsRow(
            icon: "cloud_up",
            title: cloud.hasKey ? "密钥文件：已导入" : "密钥文件：未导入",
            subtitle: cloud.hasKey
                ? "想换一个 Google Cloud 项目的密钥，可以重新导入（需要重新连接）"
                : "先看下面的「使用教程」，在 Google Cloud 创建「桌面应用」密钥，下载 JSON 后在这里导入",
            subtitleIsTip: !cloud.hasKey,
            onClick: { showKeyPicker = true }
        ) {
            Text(cloud.hasKey ? "重新导入" : "导入")
                .font(.system(size: 13.5))
                .foregroundColor(P.accent)
        }

        let accTitle = cloud.loggedIn ? "已连接：\(cloud.email.isEmpty ? "谷歌账号" : cloud.email)" : "谷歌账号：未连接"
        let accSub: String = {
            if cloud.busy { return "已在浏览器里打开授权页：登录谷歌账号并允许访问，完成后回到这里" }
            if cloud.loggedIn { return "软件只能看到、管理它自己上传的文件，碰不到你云盘里的其它内容" }
            if cloud.hasKey { return "点「连接」会打开浏览器，登录谷歌账号并允许访问即可" }
            return "导入密钥文件后才能连接"
        }()

        SettingsRow(
            title: accTitle,
            subtitle: accSub,
            subtitleColor: cloud.loggedIn ? P.ok : nil,
            onClick: (!cloud.hasKey || cloud.busy) ? nil : {
                if cloud.loggedIn { confirmLogout = true }
                else { cloud.login() }
            }
        ) {
            if cloud.busy {
                ProgressView().tint(P.text3)
            } else {
                Text(cloud.loggedIn ? "断开" : "连接")
                    .font(.system(size: 13.5))
                    .foregroundColor(cloud.hasKey ? P.accent : P.text3)
            }
        }

        if cloud.loggedIn {
            SettingsRow(
                title: "下载后自动上传",
                subtitle: "也能在首页输入区开关。已下好的视频，在历史记录长按选「上传到谷歌云盘」",
                subtitleIsTip: true
            ) {
                Toggle("", isOn: Binding(
                    get: { cloud.uploadOnDownload },
                    set: { cloud.chooseUploadOnDownload($0) }
                ))
                .labelsHidden()
                .tint(P.brand)
            }

            SettingsRow(
                title: "上传后保留手机上的文件",
                subtitle: cloud.keepLocal ? "开：上传后手机里的文件还在" : "关：上传成功后删除手机里的原文件节省空间"
            ) {
                Toggle("", isOn: Binding(
                    get: { cloud.keepLocal },
                    set: { cloud.chooseKeepLocal($0) }
                ))
                .labelsHidden()
                .tint(P.brand)
            }
        }

        SettingsRow(
            icon: "help",
            title: "使用教程与常见问题",
            subtitle: "第一次用要先在 Google Cloud 创建一个自己的密钥（免费，约 10 分钟，只需做一次）",
            divider: false,
            subtitleIsTip: true,
            onClick: { cloud.showGuide = true }
        ) {
            LIcon("chevron_right", tint: P.text3, size: 17)
        }
        .sheet(isPresented: $showKeyPicker) {
            DocumentPickerSheet(types: [.json, .plainText, .data]) { url in
                cloud.importKey(from: url)
            }
        }
        .alert("断开谷歌账号？", isPresented: $confirmLogout) {
            Button("断开", role: .destructive) { cloud.logout() }
            Button("取消", role: .cancel) {}
        } message: {
            Text("已经上传的文件不受影响；没传完的会暂停，重新连接后继续。")
        }
    }
}

struct CloudGuideSheet: View {
    @ObservedObject var vm: AppViewModel
    @State private var guide: [String: Any] = [:]

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("谷歌云盘 · 使用教程")
                        .font(typo.sans(20, weight: .semibold))
                        .foregroundColor(P.text)

                    if let intro = guide["intro"] as? String, !intro.isEmpty {
                        Text(intro)
                            .font(typo.sans(14))
                            .foregroundColor(P.text2)
                            .lineSpacing(3)
                    }

                    let steps = (guide["steps"] as? [[String]]) ?? []
                    ForEach(steps.indices, id: \.self) { i in
                        let s = steps[i]
                        if s.count >= 2 {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("第 \(i + 1) 步  \(s[0])")
                                    .font(typo.sans(16, weight: .semibold))
                                    .foregroundColor(P.text)
                                    .padding(.top, 8)
                                Text(s[1])
                                    .font(typo.sans(14))
                                    .foregroundColor(P.text2)
                                    .lineSpacing(3)

                                if s.count >= 3 && !s[2].isEmpty {
                                    let link = s[2]
                                    Text(link)
                                        .font(typo.mono(11.5))
                                        .foregroundColor(P.text3)
                                    HStack(spacing: 8) {
                                        OutlineButton("复制", icon: "copy") {
                                            copyText(link)
                                            vm.toast("已复制链接")
                                        }
                                        OutlineButton("打开", icon: "external") {
                                            openWebURL(link)
                                        }
                                    }
                                    .padding(.top, 2)
                                }
                            }
                        }
                    }

                    let faq = (guide["faq"] as? [[String]]) ?? []
                    if !faq.isEmpty {
                        Text("常见问题")
                            .font(typo.sans(18, weight: .semibold))
                            .foregroundColor(P.text)
                            .padding(.top, 14)

                        ForEach(faq.indices, id: \.self) { i in
                            let q = faq[i]
                            if q.count >= 2 {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(q[0])
                                        .font(typo.sans(15, weight: .semibold))
                                        .foregroundColor(P.text)
                                        .padding(.top, 6)
                                    Text(q[1])
                                        .font(typo.sans(14))
                                        .foregroundColor(P.text2)
                                        .lineSpacing(3)
                                }
                            }
                        }
                    }
                }
                .padding(20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("使用教程")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("知道了") { vm.cloud.showGuide = false }
                }
            }
        }
        .onAppear {
            Task.detached(priority: .userInitiated) {
                let g = await MainActor.run { vm.cloud.guide() }
                await MainActor.run { guide = g }
            }
        }
    }
}
