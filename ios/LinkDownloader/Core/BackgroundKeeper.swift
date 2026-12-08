import Foundation
import UIKit
import UserNotifications

/// 负责切后台保活（beginBackgroundTask）、常亮控制和下载完成/失败的本地通知。
final class BackgroundKeeper {
    static let shared = BackgroundKeeper()

    private var bgTaskId: UIBackgroundTaskIdentifier = .invalid
    private let lock = NSLock()
    private var requestedNotifyPermission = false

    private init() {}

    func requestNotificationPermissionIfNeeded() {
        guard !requestedNotifyPermission else { return }
        requestedNotifyPermission = true
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { _, _ in }
    }

    func updateActiveState(hasActiveWork: Bool, keepAwake: Bool = false) {
        DispatchQueue.main.async {
            UIApplication.shared.isIdleTimerDisabled = hasActiveWork && keepAwake
        }
        lock.lock()
        defer { lock.unlock() }
        if hasActiveWork && bgTaskId == .invalid {
            bgTaskId = UIApplication.shared.beginBackgroundTask(withName: "com.videodl.ios.download") { [weak self] in
                self?.endBackgroundTask()
            }
        } else if !hasActiveWork && bgTaskId != .invalid {
            let id = bgTaskId
            bgTaskId = .invalid
            UIApplication.shared.endBackgroundTask(id)
        }
    }

    func endBackgroundTask() {
        lock.lock()
        let id = bgTaskId
        bgTaskId = .invalid
        lock.unlock()
        if id != .invalid {
            DispatchQueue.main.async {
                UIApplication.shared.endBackgroundTask(id)
            }
        }
    }

    func notifyDone(title: String, detail: String) {
        postNotification(id: "dl_done_\(UUID().uuidString)", title: "下载完成：\(title)", body: detail)
    }

    func notifyFailed(title: String, error: String) {
        postNotification(id: "dl_fail_\(UUID().uuidString)", title: "下载失败：\(title)", body: error)
    }

    private func postNotification(id: String, title: String, body: String) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.sound = .default
        let req = UNNotificationRequest(identifier: id, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req, withCompletionHandler: nil)
    }
}
