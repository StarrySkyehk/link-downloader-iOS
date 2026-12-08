import Foundation
import JavaScriptCore

/// 给 yt-dlp 解 YouTube 的 JS 验证用：直接调用系统内置 JavaScriptCore（JSContext）。
/// 所有执行都在专属串行队列完成，保证线程安全且隔离每次执行的上下文。
final class JsEngine {
    static let shared = JsEngine()

    private let queue = DispatchQueue(label: "com.videodl.ios.jsc", qos: .userInitiated)
    private let vm = JSVirtualMachine()

    private init() {}

    func available() -> Bool {
        true
    }

    func evaluate(_ code: String) -> String? {
        queue.sync {
            autoreleasepool {
                guard let ctx = JSContext(virtualMachine: vm) else { return nil }
                var jsError: String?
                ctx.exceptionHandler = { _, exc in
                    jsError = exc?.toString() ?? "JS exception"
                }
                let val = ctx.evaluateScript(code)
                if let err = jsError {
                    NSLog("[JsEngine] script error: %@", err)
                    return nil
                }
                guard let val, !val.isUndefined, !val.isNull else {
                    return nil
                }
                return val.toString()
            }
        }
    }
}
