import SwiftUI
import UIKit

struct TgShareCard: View {
    @ObservedObject var share: TgShare
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared

    @State private var limit: Int = 80
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private let tabs: [(String, String)] = [
        ("video", "视频"),
        ("audio", "音频"),
        ("photo", "图片"),
        ("animation", "动图"),
        ("file", "文件"),
        ("post", "帖子"),
    ]

    var body: some View {
        CardBox(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                headerRow

                switch share.state {
                case "opening":
                    HStack(spacing: 10) {
                        SparkView(size: 22, busy: true)
                        Text(eng.alive ? "正在打开频道…" : "等待组件启动…")
                            .font(typo.sans(13.5))
                            .foregroundColor(P.text2)
                    }
                    .padding(.vertical, 6)

                case "login":
                    Text(share.error.isEmpty ? "需要登录 Telegram 后才能读取频道内容" : share.error)
                        .font(typo.sans(13.5))
                        .foregroundColor(P.err)
                    HStack(spacing: 8) {
                        PrimaryButton("登录 Telegram", icon: "brand_telegram") {
                            vm.tg.startLogin { vm.tg.open(share) }
                        }
                        OutlineButton("重试", icon: "refresh") {
                            vm.tg.open(share)
                        }
                    }

                case "error":
                    Text(share.error.isEmpty ? "打开失败" : share.error)
                        .font(typo.sans(13.5))
                        .foregroundColor(P.err)
                    OutlineButton("重试", icon: "refresh") { vm.tg.open(share) }

                default:
                    listBody
                }

                let linkedBatches = share.batchIds.compactMap { bid in vm.pan.batches.first(where: { $0.id == bid }) }
                ForEach(linkedBatches) { b in
                    PanBatchLine(batch: b, vm: vm)
                }
            }
        }
    }

    private var headerRow: some View {
        HStack(spacing: 10) {
            ProviderTile(provider: TG_PROVIDER, width: 46, height: 34)
            VStack(alignment: .leading, spacing: 2) {
                Text(share.title)
                    .font(typo.sans(14.5, weight: .semibold))
                    .foregroundColor(P.text)
                    .lineLimit(2)
                HStack(spacing: 6) {
                    PlatformTag(text: TG_PEER_KINDS[share.peerKind] ?? "频道")
                    if share.members > 0 {
                        Text("\(tgFmtCount(share.members)) 人")
                            .font(typo.sans(12))
                            .foregroundColor(P.text3)
                    }
                    if !share.username.isEmpty {
                        Text("@\(share.username)")
                            .font(typo.sans(12))
                            .foregroundColor(P.text3)
                    }
                }
            }
            Spacer()
            RoundIcon(icon: "x", size: 32, iconSize: 17) { vm.tg.remove(share) }
        }
    }

    @ViewBuilder
    private var listBody: some View {
        // Kind filter tabs
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(tabs, id: \.0) { k, title in
                    let on = share.kind == k
                    let cnt = share.counts[k]
                    let label = cnt != nil && cnt! > 0 ? "\(title) \(cnt!)" : title
                    Button {
                        vm.tg.switchKind(share, kind: k)
                    } label: {
                        Text(label)
                            .font(typo.sans(12.5, weight: on ? .medium : .regular))
                            .foregroundColor(on ? P.accent : P.text2)
                            .padding(.horizontal, 11)
                            .padding(.vertical, 5.5)
                            .background(Capsule().fill(on ? P.tintAccent : P.subtle))
                    }
                    .buttonStyle(.plain)
                }
            }
        }

        // Search + Select all
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                LIcon("search", tint: P.text3, size: 15)
                TextField("搜索标题或文件名…", text: $share.query)
                    .font(typo.sans(13.5))
                    .foregroundColor(P.text)
                if !share.query.isEmpty {
                    RoundIcon(icon: "x", size: 22, iconSize: 13) { share.query = "" }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(RoundedRectangle(cornerRadius: 11).fill(P.surface2))
            .overlay(RoundedRectangle(cornerRadius: 11).stroke(P.border, lineWidth: 1))

            Button("全选") { vm.tg.setAll(share, true) }
                .font(typo.sans(12.5))
                .foregroundColor(P.accent)
            Button("清空") { vm.tg.setAll(share, false) }
                .font(typo.sans(12.5))
                .foregroundColor(P.text3)
        }

        let scan = share.scans[share.kind]
        let visible = share.visible()
        let picked = share.picked()

        if share.scanning && visible.isEmpty {
            HStack(spacing: 10) {
                SparkView(size: 20, busy: true)
                Text(share.scanProgress.isEmpty ? "正在扫描…" : share.scanProgress)
                    .font(typo.sans(13))
                    .foregroundColor(P.text2)
            }
            .padding(.vertical, 8)
        } else if visible.isEmpty {
            Text(share.query.isEmpty ? "这个分类里还没有扫描到内容" : "没有找到匹配的结果")
                .font(typo.sans(13))
                .foregroundColor(P.text3)
                .padding(.vertical, 8)
        } else {
            VStack(spacing: 4) {
                ForEach(Array(visible.prefix(limit))) { item in
                    TgItemRow(share: share, item: item, vm: vm)
                }
                if visible.count > limit {
                    Button("还有 \(visible.count - limit) 个，显示更多") {
                        limit += 80
                    }
                    .font(typo.sans(13))
                    .foregroundColor(P.text2)
                    .padding(.vertical, 6)
                }
            }
        }

        // Scan more / Stop scan
        if let scan {
            HStack(spacing: 8) {
                if share.scanning {
                    SparkView(size: 16, busy: true)
                    Text(share.scanProgress.isEmpty ? "正在扫描…" : share.scanProgress)
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                    Spacer()
                    Button("停止") { vm.tg.stopScan(share) }
                        .font(typo.sans(12.5))
                        .foregroundColor(P.err)
                } else if scan.hasMore {
                    Text("已加载 \(scan.items.count) 个")
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                    Spacer()
                    OutlineButton("继续加载", icon: "refresh") {
                        vm.tg.scanMore(share)
                    }
                } else if scan.items.count > 0 {
                    Text("已扫描全部 \(scan.items.count) 个")
                        .font(typo.sans(12))
                        .foregroundColor(P.text3)
                }
            }
        }

        // Bottom bar
        HStack(spacing: 8) {
            Text(share.adding ? "正在添加…" : "存到「文件」App · 链接解析下载器/Telegram")
                .font(typo.sans(12))
                .foregroundColor(share.adding ? P.brand : P.text4)
                .lineLimit(1)
            Spacer()
            PrimaryButton(
                picked.count > 1 ? "下载 \(picked.count) 个" : "下载",
                icon: "download",
                enabled: !picked.isEmpty && !share.adding
            ) {
                vm.tg.download(share)
            }
        }
    }
}

private struct TgItemRow: View {
    let share: TgShare
    @ObservedObject var item: TgItem
    @ObservedObject var vm: AppViewModel

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let dim = (item.state == "done" || item.state == "queued" || item.protected)
        HStack(spacing: 10) {
            Button {
                if !item.protected { item.checked.toggle() }
            } label: {
                ZStack {
                    if item.protected {
                        LIcon("lock", tint: P.text4, size: 15)
                    } else {
                        RoundedRectangle(cornerRadius: 5, style: .continuous)
                            .fill(item.checked ? P.primary : Color.clear)
                            .frame(width: 18, height: 18)
                        RoundedRectangle(cornerRadius: 5, style: .continuous)
                            .stroke(item.checked ? P.primary : P.borderStrong, lineWidth: 1.5)
                            .frame(width: 18, height: 18)
                        if item.checked { LIcon("check", tint: P.onPrimary, size: 12) }
                    }
                }
                .frame(width: 18, height: 18)
            }
            .buttonStyle(.plain)
            .disabled(item.protected)

            ZStack {
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(P.subtle)
                    .frame(width: 66, height: 40)
                if let img = item.thumb {
                    Image(uiImage: img)
                        .resizable()
                        .scaledToFill()
                        .frame(width: 66, height: 40)
                        .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                } else {
                    LIcon(tgKindIcon(item.kind, item.name), tint: P.text3, size: 18)
                }
            }

            VStack(alignment: .leading, spacing: 3) {
                Text(item.open && !item.caption.isEmpty ? item.caption : item.title)
                    .font(typo.sans(13.5))
                    .foregroundColor(dim ? P.text3 : P.text)
                    .lineLimit(item.open ? 12 : 2)

                let resText: String = {
                    guard item.height > 0, ["video", "round", "file"].contains(item.kind) else { return "" }
                    return "\(min(item.height, item.width > 0 ? item.width : item.height))p"
                }()
                let meta = [tgDur(item.duration), resText, fmtSize(item.size), tgDate(item.date)]
                    .filter { !$0.isEmpty }
                    .joined(separator: " · ")

                HStack(spacing: 6) {
                    if !meta.isEmpty {
                        Text(meta).font(typo.sans(11.5)).foregroundColor(P.text3).lineLimit(1)
                    }
                    if item.protected {
                        Text("禁止保存").font(typo.sans(11.5, weight: .medium)).foregroundColor(P.text4)
                    } else if item.state == "done" {
                        Text("已下载").font(typo.sans(11.5, weight: .medium)).foregroundColor(P.ok)
                    } else if item.state == "queued" {
                        Text("已加入下载").font(typo.sans(11.5, weight: .medium)).foregroundColor(P.brand)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .onTapGesture {
            if !item.protected { item.checked.toggle() }
        }
        .contextMenu {
            let msgUrl = share.messageUrl(item)
            Button {
                vm.tg.only(share, item: item)
            } label: {
                Label("只勾选这一个", systemImage: "checkmark")
            }
            if !item.caption.isEmpty {
                Button {
                    item.open.toggle()
                } label: {
                    Label(item.open ? "收起说明文字" : "展开说明文字", systemImage: "doc.text")
                }
            }
            Button {
                copyText(msgUrl)
                vm.toast("已复制消息链接")
            } label: {
                Label("复制消息链接", systemImage: "doc.on.doc")
            }
            Button {
                openWebURL(msgUrl)
            } label: {
                Label("在 Telegram 里打开", systemImage: "arrow.up.right.square")
            }
        }
    }
}

// MARK: - Telegram Login & Channel Picker Sheets

struct TgLoginSheet: View {
    @ObservedObject var login: TgLogin
    @ObservedObject var vm: AppViewModel

    @State private var phone: String = ""
    @State private var code: String = ""
    @State private var pw: String = ""
    @State private var apiId: String = ""
    @State private var apiHash: String = ""

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private let timer = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if login.stage == "password" {
                        Text("这个账号开了两步验证，请输入密码" + (login.hint.isEmpty ? "" : "（提示：\(login.hint)）"))
                            .font(typo.sans(14))
                            .foregroundColor(P.text2)
                        SecureField("两步验证密码", text: $pw)
                            .textFieldStyle(.plain)
                            .padding(12)
                            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))
                        PrimaryButton("确定", enabled: !pw.isEmpty && !login.busy, fillWidth: true) {
                            vm.tg.password(login, pw: pw)
                        }
                    } else if login.mode == "api" {
                        let st = vm.tg.status
                        let builtin = (st["builtinApi"] as? Bool) ?? false
                        let custom = (st["customApi"] as? Bool) ?? false
                        Text((builtin ? "软件已内置 API 凭据，一般不用改。" : "请在 my.telegram.org 申请个人 API 凭据（免费）：")
                             + "\n登录 my.telegram.org → API development tools → 创建应用 → 复制 api_id 和 api_hash。")
                            .font(typo.sans(13))
                            .foregroundColor(P.text2)
                            .lineSpacing(3)

                        TextField("api_id（数字）", text: $apiId)
                            .keyboardType(.numberPad)
                            .padding(12)
                            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                        TextField("api_hash（32 位）", text: $apiHash)
                            .padding(12)
                            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                        HStack {
                            Button("打开 my.telegram.org") {
                                openWebURL("https://my.telegram.org/apps")
                            }
                            .font(typo.sans(13))
                            .foregroundColor(P.accent)

                            Spacer()

                            if builtin && custom {
                                Button("改回内置") {
                                    vm.tg.setApi(login, id: "", hash: "", reset: true)
                                }
                                .font(typo.sans(13))
                                .foregroundColor(P.text2)
                            }
                        }

                        PrimaryButton("保存 API 凭据", enabled: !apiId.isEmpty && apiHash.count >= 32, fillWidth: true) {
                            vm.tg.setApi(login, id: apiId, hash: apiHash)
                        }
                    } else if login.mode == "qr" {
                        HStack {
                            Spacer()
                            ZStack {
                                RoundedRectangle(cornerRadius: 14).fill(Color.white).frame(width: 220, height: 220)
                                if let img = login.qr {
                                    Image(uiImage: img)
                                        .interpolation(.none)
                                        .resizable()
                                        .scaledToFit()
                                        .frame(width: 196, height: 196)
                                } else {
                                    SparkView(size: 36, busy: true)
                                }
                            }
                            Spacer()
                        }
                        Text("用另一台已经登录 Telegram 的设备扫码：设置 → 设备 → 连接桌面设备。同一台手机上建议用手机号登录。")
                            .font(typo.sans(13))
                            .foregroundColor(P.text3)
                            .lineSpacing(3)
                        if login.error {
                            PrimaryButton("重试获取二维码", icon: "refresh", fillWidth: true) {
                                vm.tg.requestQr(login)
                            }
                        }
                    } else {
                        Text("手机号（带国家代码，中国大陆 11 位号码可直接填）")
                            .font(typo.sans(13))
                            .foregroundColor(P.text3)
                        TextField("+86 138 0000 0000", text: $phone)
                            .keyboardType(.phonePad)
                            .disabled(login.stage == "code")
                            .padding(12)
                            .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                        if login.stage == "code" {
                            let viaMsg: String = {
                                switch login.codeVia {
                                case "sms": return "验证码已通过短信发到这个号码"
                                case "call": return "Telegram 会打电话告诉你验证码"
                                case "email": return "验证码已发到绑定邮箱"
                                case "fragment": return "验证码已发到 Fragment 匿名号码"
                                default: return "验证码已发到这个号码登录着的 Telegram App 里（不是短信），请查看消息并填写"
                                }
                            }()
                            Text(viaMsg + (login.codeLen > 0 ? "（\(login.codeLen) 位）" : ""))
                                .font(typo.sans(13))
                                .foregroundColor(P.text2)
                                .lineSpacing(3)

                            TextField("验证码", text: $code)
                                .keyboardType(.numberPad)
                                .padding(12)
                                .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                                .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.borderStrong, lineWidth: 1))

                            if !login.nextVia.isEmpty {
                                Button(login.nextVia == "sms" ? "改发短信" : (login.nextVia == "call" ? "改打电话" : "重新发送")) {
                                    vm.tg.resendCode(login)
                                }
                                .font(typo.sans(13))
                                .foregroundColor(P.accent)
                            }

                            PrimaryButton("登录", enabled: !code.isEmpty && !login.busy, fillWidth: true) {
                                vm.tg.signIn(login, code: code)
                            }
                        } else {
                            PrimaryButton("发送验证码", enabled: !phone.trimmingCharacters(in: .whitespaces).isEmpty && !login.busy, fillWidth: true) {
                                vm.tg.sendCode(login, phone: phone)
                            }
                        }
                    }

                    if !login.status.isEmpty {
                        Text(login.status)
                            .font(typo.sans(13))
                            .foregroundColor(login.error ? P.err : P.text2)
                    }

                    Text("登录信息加密保存在本机 Keychain 中，仅用于读取频道列表与下载文件，不会发送消息或改动账号。")
                        .font(typo.sans(12))
                        .foregroundColor(P.text4)
                        .lineSpacing(2)

                    if login.stage != "password" {
                        HStack(spacing: 16) {
                            if login.mode != "phone" {
                                Button("手机号登录") { vm.tg.setMode(login, mode: "phone") }
                                    .font(typo.sans(13)).foregroundColor(P.text2)
                            }
                            if login.mode != "qr" {
                                Button("扫码登录") { vm.tg.setMode(login, mode: "qr") }
                                    .font(typo.sans(13)).foregroundColor(P.text2)
                            }
                            if login.mode != "api" {
                                Button("API 凭据") { vm.tg.setMode(login, mode: "api") }
                                    .font(typo.sans(13)).foregroundColor(P.text2)
                            }
                        }
                        .padding(.top, 4)
                    }
                }
                .padding(20)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("登录 Telegram")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { vm.tg.cancelLogin() }
                }
            }
        }
        .onReceive(timer) { _ in
            vm.tg.poll(login)
        }
    }
}

struct TgPickerSheet: View {
    @ObservedObject var picker: TgPicker
    @ObservedObject var vm: AppViewModel

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let isPrivateTab = picker.tab == "private"
        let activeList = isPrivateTab ? picker.privateDialogs : picker.dialogs
        let activeError = isPrivateTab ? picker.privateError : picker.error
        let totalPicked = picker.checked.count + picker.checkedPrivate.count

        NavigationStack {
            VStack(spacing: 0) {
                Picker("", selection: $picker.tab) {
                    Text("频道 / 群组").tag("group")
                    Text("私聊").tag("private")
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 14)
                .padding(.top, 8)
                .onChange(of: picker.tab) { newTab in
                    if newTab == "private" {
                        vm.tg.loadPrivateDialogs(picker)
                    }
                }

                HStack(spacing: 8) {
                    LIcon("search", tint: P.text3, size: 16)
                    TextField("搜索名称或 @用户名", text: $picker.search)
                        .font(typo.sans(14))
                        .foregroundColor(P.text)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(RoundedRectangle(cornerRadius: 12).fill(P.surface2))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(P.border, lineWidth: 1))
                .padding(.horizontal, 14)
                .padding(.vertical, 8)

                Group {
                    if !activeError.isEmpty {
                        Text(activeError).foregroundColor(P.err).padding(20)
                        Spacer()
                    } else if activeList == nil {
                        VStack(spacing: 12) {
                            Spacer()
                            SparkView(size: 32, busy: true)
                            Text("正在读取…").font(typo.sans(14)).foregroundColor(P.text3)
                            Spacer()
                        }
                    } else if activeList!.isEmpty {
                        Text(isPrivateTab ? "没有找到一对一私聊对话" : "这个账号还没有加入任何频道或群组").foregroundColor(P.text3).padding(20)
                        Spacer()
                    } else {
                        let q = picker.search.trimmingCharacters(in: .whitespacesAndNewlines)
                            .lowercased()
                            .replacingOccurrences(of: "@", with: "")
                        let shown = activeList!.filter { d in
                            if q.isEmpty { return true }
                            let hay = "\((d["title"] as? String) ?? "") \((d["username"] as? String) ?? "")".lowercased()
                            return hay.contains(q)
                        }
                        List(shown.indices, id: \.self) { i in
                            let d = shown[i]
                            let key = isPrivateTab ? ((d["token"] as? String) ?? "") : ((d["url"] as? String) ?? "")
                            let on = isPrivateTab ? picker.checkedPrivate.contains(key) : picker.checked.contains(key)
                            HStack(spacing: 12) {
                                Image(systemName: on ? "checkmark.circle.fill" : "circle")
                                    .foregroundColor(on ? P.primary : P.text4)
                                    .font(.system(size: 20))

                                ZStack {
                                    Circle().fill(P.subtle).frame(width: 38, height: 38)
                                    let b64 = ((d["avatar"] as? String) ?? "").components(separatedBy: ",").last ?? ""
                                    if let data = Data(base64Encoded: b64, options: .ignoreUnknownCharacters),
                                       let uiImg = UIImage(data: data) {
                                        Image(uiImage: uiImg).resizable().scaledToFill()
                                            .frame(width: 38, height: 38).clipShape(Circle())
                                    } else {
                                        LIcon("brand_telegram", tint: P.text3, size: 20)
                                    }
                                }

                                VStack(alignment: .leading, spacing: 2) {
                                    Text((d["title"] as? String) ?? key)
                                        .font(typo.sans(14.5))
                                        .foregroundColor(P.text)
                                        .lineLimit(1)
                                    let user = (d["username"] as? String) ?? ""
                                    let rawKind = (d["kind"] as? String) ?? (isPrivateTab ? "user" : "")
                                    let isSaved = ((d["saved"] as? Bool) ?? false) || key == TG_SAVED_URL || rawKind == "saved"
                                    let kindKey = isSaved ? "saved" : rawKind
                                    let priv = (!isPrivateTab && user.isEmpty && !TG_PRIVATE_KINDS.contains(kindKey)) ? "私有" : ""
                                    let kindStr = priv + (TG_PEER_KINDS[kindKey] ?? (isPrivateTab ? "私聊" : "频道"))
                                    let mem = (d["members"] as? NSNumber)?.intValue ?? 0
                                    let memStr = mem > 0 ? "\(tgFmtCount(mem)) 人" : ""
                                    let bits = [kindStr, memStr, user.isEmpty ? "" : "@\(user)"].filter { !$0.isEmpty }
                                    Text(bits.joined(separator: " · "))
                                        .font(typo.sans(12))
                                        .foregroundColor(P.text3)
                                        .lineLimit(1)
                                }
                            }
                            .contentShape(Rectangle())
                            .onTapGesture {
                                guard !key.isEmpty else { return }
                                if isPrivateTab {
                                    if on { picker.checkedPrivate.remove(key) }
                                    else { picker.checkedPrivate.insert(key) }
                                } else {
                                    if on { picker.checked.remove(key) }
                                    else { picker.checked.insert(key) }
                                }
                            }
                            .listRowBackground(P.bg)
                        }
                        .listStyle(.plain)
                    }
                }

                HStack {
                    if let list = activeList {
                        Text("共 \(list.count) 个").font(typo.sans(13)).foregroundColor(P.text3)
                    }
                    Spacer()
                    PrimaryButton(
                        totalPicked > 1 ? "打开 \(totalPicked) 个" : "打开",
                        enabled: totalPicked > 0
                    ) {
                        vm.tg.openPicked(picker)
                    }
                }
                .padding(14)
                .background(P.surface)
            }
            .background(P.bg.ignoresSafeArea())
            .navigationTitle("我加入的频道、群组和机器人")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { vm.tg.picker = nil }
                }
            }
        }
    }
}

struct TgAccountRows: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var eng = PanEngine.shared
    @State private var confirmLogout: Bool = false

    @Environment(\.palette) private var P

    var body: some View {
        let st = vm.tg.status
        let user = st["user"] as? [String: Any]
        let logged = ((st["loggedIn"] as? Bool) ?? false) && user != nil
        let sub: String = {
            if !eng.alive { return eng.error.isEmpty ? "解析组件正在启动…" : eng.error }
            if let user, logged {
                let name = (user["name"] as? String) ?? ""
                let uname = (user["username"] as? String).map { $0.isEmpty ? "" : "@\($0)" } ?? ""
                let phone = (user["phone"] as? String) ?? ""
                let prem = ((user["premium"] as? Bool) ?? false) ? "Premium 会员" : ""
                let bits = [name, uname, phone, prem].filter { !$0.isEmpty }
                return "已登录：" + bits.joined(separator: " · ")
            }
            return "解析频道、群组里的视频和音频要先登录（公开频道也要）"
        }()

        SettingsRow(
            icon: "brand_telegram",
            title: "Telegram",
            subtitle: sub,
            subtitleColor: logged ? P.ok : nil,
            divider: logged,
            onClick: {
                if logged { confirmLogout = true }
                else { vm.tg.startLogin() }
            }
        ) {
            Text(logged ? "退出" : "登录")
                .font(.system(size: 13.5))
                .foregroundColor(logged ? P.text3 : P.accent)
        }

        if logged {
            SettingsRow(
                icon: "list",
                title: "我加入的频道和群组",
                subtitle: "私有频道没有公开链接：在这里直接选",
                divider: false,
                subtitleIsTip: true,
                onClick: { vm.tg.openPicker() }
            ) {
                LIcon("chevron_right", tint: P.text3, size: 17)
            }
        }

        Color.clear.frame(height: 0)
            .alert("退出 Telegram 登录？", isPresented: $confirmLogout) {
                Button("退出", role: .destructive) { vm.tg.logout() }
                Button("取消", role: .cancel) {}
            } message: {
                Text("本机保存的登录信息会被删除，正在下载的 Telegram 文件会暂停，重新登录后可继续。")
            }
            .onAppear {
                if eng.alive { vm.tg.refreshStatus() }
            }
    }
}
