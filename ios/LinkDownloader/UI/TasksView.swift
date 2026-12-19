import SwiftUI

struct TasksView: View {
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var repo = DownloadRepo.shared
    @ObservedObject private var panEngine = PanEngine.shared
    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    private var hasFinished: Bool {
        repo.tasks.contains { !$0.isActive } || vm.pan.batches.contains { $0.state == "done" }
    }

    private var hasActiveVideo: Bool {
        repo.tasks.contains { $0.status == "running" || $0.status == "queued" }
    }

    private var hasPausedVideo: Bool {
        repo.tasks.contains { $0.status == "paused" }
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar("下载任务", onBack: { vm.page = .home }) {
                HStack(spacing: 10) {
                    if hasActiveVideo {
                        Button("全部暂停") {
                            repo.pauseAll()
                        }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.accent)
                    } else if hasPausedVideo {
                        Button("全部继续") {
                            repo.resumeAll()
                        }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.accent)
                    }
                    if hasFinished {
                        Button("清除已结束") {
                            repo.clearFinished()
                            vm.pan.clearFinished()
                        }
                        .font(typo.sans(13.5))
                        .foregroundColor(P.accent)
                    }
                }
            }

            if !panEngine.startupWarning.isEmpty {
                HStack(alignment: .top, spacing: 8) {
                    LIcon("alert", tint: P.accent, size: 16)
                    Text(panEngine.startupWarning)
                        .font(typo.sans(12.5))
                        .foregroundColor(P.accent)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(P.tintAccent))
                .padding(.horizontal, 12)
                .padding(.top, 6)
            }

            if repo.tasks.isEmpty && vm.pan.batches.isEmpty {
                VStack(spacing: 12) {
                    Spacer()
                    LIcon("download", tint: P.text4, size: 36)
                    Text("还没有下载任务")
                        .font(typo.sans(15))
                        .foregroundColor(P.text3)
                    Spacer()
                }
                .frame(maxWidth: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(vm.pan.batches) { batch in
                            PanBatchCard(batch: batch, vm: vm)
                        }

                        ForEach(repo.tasks) { task in
                            VideoTaskCard(task: task, vm: vm)
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                }
            }
        }
        .background(P.bg.ignoresSafeArea())
    }
}

private struct VideoTaskCard: View {
    @ObservedObject var task: DownloadTask
    @ObservedObject var vm: AppViewModel
    @ObservedObject private var repo = DownloadRepo.shared

    @Environment(\.palette) private var P
    @Environment(\.typo) private var typo

    var body: some View {
        let toneColor: Color = {
            switch task.status {
            case "done": return P.ok
            case "failed": return P.err
            case "paused": return P.accent
            case "cancelled": return P.text4
            default: return P.brand
            }
        }()

        CardBox(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .top, spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(task.title)
                            .font(typo.sans(14, weight: .semibold))
                            .foregroundColor(P.text)
                            .lineLimit(2)

                        HStack(spacing: 6) {
                            PlatformTag(text: task.platform)
                            PlatformTag(text: task.option.tag + (task.burned ? DownloadTask.danmakuSuffix : ""))
                            if !task.sizeText.isEmpty {
                                Text(task.sizeText)
                                    .font(typo.sans(12))
                                    .foregroundColor(P.text3)
                            }
                        }
                    }
                    Spacer()
                    if !task.isActive {
                        RoundIcon(icon: "x", size: 30, iconSize: 16) { repo.remove(task) }
                    }
                }

                ProgressLine(progress: task.status == "done" ? 1.0 : task.progress, color: toneColor, height: 6)

                HStack(alignment: .center) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(task.phase)
                            .font(typo.sans(13, weight: .medium))
                            .foregroundColor(toneColor)
                        if !task.error.isEmpty {
                            Text(task.error)
                                .font(typo.sans(12))
                                .foregroundColor(P.err)
                                .lineLimit(2)
                        } else if !task.note.isEmpty {
                            Text(task.note)
                                .font(typo.sans(12))
                                .foregroundColor(P.accent)
                                .lineLimit(2)
                        } else if !task.speedText.isEmpty && task.isActive {
                            Text(task.speedText)
                                .font(typo.sans(12))
                                .foregroundColor(P.text3)
                        }

                        if let cs = vm.cloud.statusInfo(for: "task:\(task.id)") {
                            Text(cs.text)
                                .font(typo.sans(12))
                                .foregroundColor(cs.tone == "ok" ? P.ok : (cs.tone == "err" ? P.err : P.accent))
                        }
                    }

                    Spacer()

                    if task.isActive {
                        HStack(spacing: 6) {
                            if task.status == "running" || task.status == "queued" {
                                RoundIcon(icon: "pause", size: 32, iconSize: 16) { repo.pause(task) }
                            }
                            OutlineButton("取消") { repo.cancel(task) }
                        }
                    } else if task.status == "paused" {
                        HStack(spacing: 6) {
                            PrimaryButton("继续", icon: "play") { repo.resume(task) }
                            OutlineButton("取消") { repo.cancel(task) }
                        }
                    } else if task.status == "failed" || task.status == "cancelled" {
                        OutlineButton("重试", icon: "refresh") { repo.resume(task) }
                    } else if task.status == "done", let ref = task.savedRef {
                        HStack(spacing: 6) {
                            RoundIcon(icon: "external", size: 34, iconSize: 17) {
                                MediaOverlay.shared.shareRef(ref, toast: { vm.toast($0) })
                            }
                            if vm.cloud.loggedIn && vm.cloud.groups["task:\(task.id)"] == nil {
                                OutlineButton("云盘", icon: "cloud_up") {
                                    vm.cloud.uploadTask(task)
                                }
                            } else if vm.cloud.groups["task:\(task.id)"]?.state == "failed" {
                                OutlineButton("重传", icon: "refresh", color: P.err) {
                                    vm.cloud.retry(group: "task:\(task.id)")
                                }
                            }
                            PrimaryButton("打开", icon: "play_circle") {
                                MediaOverlay.shared.openRef(ref, title: task.title, toast: { vm.toast($0) })
                            }
                        }
                    }
                }
            }
        }
    }
}
