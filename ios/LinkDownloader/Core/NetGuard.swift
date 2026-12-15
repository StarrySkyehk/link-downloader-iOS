import Foundation
import Network

/// 流量保护：监听系统网络（Wi-Fi / 有线 vs 移动数据 / 个人热点）。
/// 切换为移动数据时按设置「用移动数据时」暂停活跃任务，连回 Wi-Fi 后自动继续。
@MainActor
final class NetGuard: ObservableObject {
    static let shared = NetGuard()

    @Published private(set) var metered: Bool = false
    @Published var mode: String = "ask" // ask / continue / wifi
    @Published private(set) var allowMetered: Bool = false
    @Published var asking: Bool = false
    @Published var appUpdateHeld: Bool = false

    private var heldPan: Set<String> = []
    private var exemptPan: Set<String> = []
    private var monitor: NWPathMonitor?
    private let monitorQueue = DispatchQueue(label: "com.videodl.ios.netguard", qos: .utility)
    private var forgetTask: Task<Void, Never>?
    private var started = false
    private var told = false

    var onMessage: ((String) -> Void)?
    var onResumeAppUpdate: (() -> Void)?

    private init() {}

    var blocked: Bool {
        metered && (mode == "wifi" || (mode == "ask" && !allowMetered))
    }

    var holding: Bool {
        DownloadRepo.shared.tasks.contains { $0.status == "paused" && $0.heldByNet }
            || heldPan.contains { PanEngine.shared.tasks[$0]?.status == "paused" }
            || appUpdateHeld
    }

    func start() {
        guard !started else { return }
        started = true
        let m = NWPathMonitor()
        m.pathUpdateHandler = { [weak self] path in
            guard path.status == .satisfied else { return }
            let isFree = path.usesInterfaceType(.wifi) || path.usesInterfaceType(.wiredEthernet)
            let isMetered = path.usesInterfaceType(.cellular) || (path.isExpensive && !isFree)
            Task { @MainActor in
                self?.onMetered(isMetered)
            }
        }
        m.start(queue: monitorQueue)
        self.monitor = m
    }

    func changeMode(_ newMode: String) {
        let wasBlocked = blocked
        mode = newMode
        if wasBlocked && !blocked {
            release()
        } else if !wasBlocked && blocked {
            check()
        }
    }

    func forgetConsentNow() {
        allowMetered = false
        exemptPan.removeAll()
        for t in DownloadRepo.shared.tasks {
            t.exemptNet = false
        }
    }

    private func onMetered(_ isMetered: Bool) {
        if isMetered {
            forgetTask?.cancel()
            forgetTask = nil
        } else {
            scheduleForgetConsent()
        }
        if metered == isMetered { return }
        metered = isMetered
        if isMetered {
            check()
        } else {
            asking = false
            release()
        }
    }

    private func scheduleForgetConsent() {
        forgetTask?.cancel()
        forgetTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 60_000_000_000)
            guard !Task.isCancelled else { return }
            self?.forgetConsentNow()
        }
    }

    func check() {
        guard blocked else { return }

        var pausedCount = 0
        for t in DownloadRepo.shared.tasks where t.isActive && !t.exemptNet {
            DownloadRepo.shared.pause(t, byNet: true)
            pausedCount += 1
        }

        let panToHold = PanEngine.shared.tasks.values
            .filter { $0.active && !exemptPan.contains($0.id) }
            .map(\.id)
        if !panToHold.isEmpty {
            heldPan.formUnion(panToHold)
            _ = PanEngine.shared.call("pauseMany", params: ["ids": panToHold])
            pausedCount += panToHold.count
        }

        if mode == "ask" {
            if pausedCount > 0 {
                asking = true
            }
        } else if pausedCount > 0 && !told {
            told = true
            onMessage?("已切换为移动数据，下载已暂停，连回 Wi-Fi 自动继续")
        }
    }

    func promptIfBlocked() {
        if blocked && mode == "ask" {
            asking = true
        }
    }

    func allowPanTask(_ id: String) {
        if metered { exemptPan.insert(id) }
        heldPan.remove(id)
    }

    func chooseContinue() {
        allowMetered = true
        asking = false
        release()
    }

    func chooseWifi() {
        asking = false
        if !told {
            told = true
            onMessage?("下载已暂停，连回 Wi-Fi 自动继续")
        }
    }

    func release() {
        told = false
        for t in DownloadRepo.shared.tasks where t.status == "paused" && t.heldByNet {
            DownloadRepo.shared.resume(t)
        }
        if !heldPan.isEmpty {
            let ids = Array(heldPan)
            heldPan.removeAll()
            _ = PanEngine.shared.call("resumeMany", params: ["ids": ids])
        }
        if appUpdateHeld {
            appUpdateHeld = false
            onResumeAppUpdate?()
        }
    }
}
