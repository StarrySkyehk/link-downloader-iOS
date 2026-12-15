import Foundation
import WebKit

/// 用不可见的 WKWebView 打开网页，拿到运行脚本后的 DOM（如抖音实况图），或在后台自动播放嗅探视频直链。
/// 由 Python 后台线程通过 `_ios_native.page_fetch` / `_ios_native.page_watch` 同步调用。
final class PageFetcher: NSObject, @unchecked Sendable {
    static let shared = PageFetcher()

    private let fetchLock = NSLock()
    private let watchLock = NSLock()

    @MainActor private var activeWatchSession: WatchSession?
    private(set) var watchingUrl: String = ""

    private override init() {
        super.init()
    }

    // MARK: - 抓取源码（fetch）

    func fetch(url urlStr: String, marks: String, timeoutSec: TimeInterval = 12.0) -> String {
        fetchLock.lock()
        defer { fetchLock.unlock() }

        guard let url = URL(string: urlStr) else { return "" }
        let want = marks.split(separator: "\n").map(String.init).filter { !$0.isEmpty }
        let sem = DispatchSemaphore(value: 0)
        let box = ResultBox<String>("")

        DispatchQueue.main.async {
            let session = FetchSession(url: url, want: want, timeoutSec: timeoutSec) { html in
                box.set(html)
                sem.signal()
            }
            session.start()
        }

        _ = sem.wait(timeout: .now() + timeoutSec + 1.5)
        return box.get()
    }

    // MARK: - 后台播放嗅探（watch）

    func watch(url urlStr: String, playJs: String, timeoutSec: TimeInterval = 25.0) -> String {
        watchLock.lock()
        defer { watchLock.unlock() }

        guard let url = URL(string: urlStr) else { return "{}" }
        watchingUrl = urlStr
        defer { watchingUrl = "" }

        let sem = DispatchSemaphore(value: 0)
        let box = ResultBox<String>("{}")

        DispatchQueue.main.async { [weak self] in
            let session = WatchSession(url: url, playJs: playJs, timeoutSec: timeoutSec) { json in
                box.set(json)
                self?.activeWatchSession = nil
                sem.signal()
            }
            self?.activeWatchSession = session
            session.start()
        }

        _ = sem.wait(timeout: .now() + timeoutSec + 3.0)
        return box.get()
    }
}

// MARK: - Thread-safe box

private final class ResultBox<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var value: T
    private var finished = false

    init(_ initial: T) { self.value = initial }

    func set(_ newValue: T) {
        lock.lock()
        if !finished {
            value = newValue
            finished = true
        }
        lock.unlock()
    }

    func get() -> T {
        lock.lock()
        defer { lock.unlock() }
        return value
    }
}

// MARK: - FetchSession

@MainActor
private final class FetchSession: NSObject, WKNavigationDelegate {
    private let url: URL
    private let want: [String]
    private let timeoutSec: TimeInterval
    private let onDone: (String) -> Void

    private var webView: WKWebView?
    private var pollTimer: Timer?
    private var timeoutTimer: Timer?
    private var finished = false

    init(url: URL, want: [String], timeoutSec: TimeInterval, onDone: @escaping (String) -> Void) {
        self.url = url
        self.want = want
        self.timeoutSec = timeoutSec
        self.onDone = onDone
    }

    func start() {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        cfg.suppressesIncrementalRendering = true
        let wv = WKWebView(frame: CGRect(x: 0, y: 0, width: 1280, height: 800), configuration: cfg)
        wv.customUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15"
        wv.navigationDelegate = self
        self.webView = wv

        wv.load(URLRequest(url: url))

        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.45, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.checkDOM() }
        }
        timeoutTimer = Timer.scheduledTimer(withTimeInterval: timeoutSec, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.complete(with: "") }
        }
    }

    private func checkDOM() {
        guard !finished, let wv = webView else { return }
        wv.evaluateJavaScript("document.documentElement ? document.documentElement.outerHTML : ''") { [weak self] res, _ in
            guard let self, !self.finished, let src = res as? String, !src.isEmpty else { return }
            if self.want.isEmpty || self.want.allSatisfy({ src.contains($0) }) {
                self.complete(with: src)
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        checkDOM()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        complete(with: "")
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let scheme = navigationAction.request.url?.scheme?.lowercased() ?? ""
        if scheme == "http" || scheme == "https" || scheme == "about" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
        }
    }

    private func complete(with html: String) {
        guard !finished else { return }
        finished = true
        pollTimer?.invalidate()
        timeoutTimer?.invalidate()
        pollTimer = nil
        timeoutTimer = nil
        webView?.stopLoading()
        webView?.navigationDelegate = nil
        webView = nil
        onDone(html)
    }
}

// MARK: - WatchSession

@MainActor
private final class WatchSession: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    private let url: URL
    private let playJs: String
    private let timeoutSec: TimeInterval
    private let onDone: (String) -> Void

    private var webView: WKWebView?
    private var tickTimer: Timer?
    private var timeoutTimer: Timer?
    private var finished = false
    private let startTime = Date()
    private var lastHitTime: Date?
    private var hits: [[String: String]] = []
    private var seenKeys: Set<String> = []
    private var drmDetected = false

    private static let videoExts: Set<String> = ["m3u8", "mpd", "mp4", "m4v", "webm", "flv", "mov", "mkv"]
    private static let licenseRegex = try! NSRegularExpression(
        pattern: "widevine|playready|fairplay|/license|licen[cs]e[_-]?server|/drm[/?]|getlicense",
        options: [.caseInsensitive]
    )

    init(url: URL, playJs: String, timeoutSec: TimeInterval, onDone: @escaping (String) -> Void) {
        self.url = url
        self.playJs = playJs
        self.timeoutSec = timeoutSec
        self.onDone = onDone
    }

    func start() {
        let cfg = WKWebViewConfiguration()
        cfg.websiteDataStore = .nonPersistent()
        cfg.allowsInlineMediaPlayback = true
        cfg.mediaTypesRequiringUserActionForPlayback = []

        let ucc = WKUserContentController()
        ucc.add(self, name: "vdSniff")

        // 注入网络与媒体元素监听，静音 autoplay 以免后台发出声音
        let hookScript = """
        (() => {
          if (window.__vdSniffHooked) return;
          window.__vdSniffHooked = true;
          const post = (kind, u) => {
            try {
              if (u && typeof u === 'string' && /^https?:/i.test(u)) {
                window.webkit.messageHandlers.vdSniff.postMessage({kind, url: u, referer: location.href});
              }
            } catch (e) {}
          };
          const origFetch = window.fetch;
          if (origFetch) {
            window.fetch = function(input) {
              try {
                const u = typeof input === 'string' ? input : (input && input.url);
                post('req', u);
              } catch (e) {}
              return origFetch.apply(this, arguments);
            };
          }
          const origOpen = XMLHttpRequest.prototype.open;
          XMLHttpRequest.prototype.open = function(method, u) {
            try { post(String(method).toUpperCase() === 'POST' ? 'post' : 'req', u); } catch (e) {}
            return origOpen.apply(this, arguments);
          };
          const muteAll = () => {
            document.querySelectorAll('video,audio').forEach(m => {
              m.muted = true;
              m.volume = 0;
              if (m.currentSrc) post('media', m.currentSrc);
              if (m.src) post('media', m.src);
            });
          };
          let n = 0;
          const t = setInterval(() => {
            muteAll();
            try { \(playJs) } catch (e) {}
            try {
              (performance.getEntriesByType('resource') || []).forEach(r => post('res', r.name));
            } catch (e) {}
            if (++n > 16) clearInterval(t);
          }, 1500);
        })();
        """
        ucc.addUserScript(WKUserScript(source: hookScript, injectionTime: .atDocumentStart, forMainFrameOnly: false))
        cfg.userContentController = ucc

        let wv = WKWebView(frame: CGRect(x: 0, y: 0, width: 1280, height: 800), configuration: cfg)
        wv.navigationDelegate = self
        self.webView = wv
        wv.load(URLRequest(url: url))

        tickTimer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
        timeoutTimer = Timer.scheduledTimer(withTimeInterval: timeoutSec, repeats: false) { [weak self] _ in
            Task { @MainActor in self?.finish() }
        }
    }

    private func tick() {
        guard !finished, let wv = webView else { return }
        if !hits.isEmpty, let last = lastHitTime, Date().timeIntervalSince(last) > 4.0 {
            finish()
            return
        }
        if !playJs.isEmpty {
            wv.evaluateJavaScript(playJs, completionHandler: nil)
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let dict = message.body as? [String: Any],
              let rawUrl = dict["url"] as? String,
              let parsed = URL(string: rawUrl) else { return }

        let kind = dict["kind"] as? String ?? ""
        let referer = dict["referer"] as? String ?? ""
        let range = NSRange(location: 0, length: rawUrl.utf16.count)
        if kind == "post" && Self.licenseRegex.firstMatch(in: rawUrl, range: range) != nil {
            drmDetected = true
            return
        }
        let ext = parsed.pathExtension.lowercased()
        guard Self.videoExts.contains(ext) || kind == "media" else { return }
        let key = "\(parsed.host ?? "")\(parsed.path)"
        if hits.count < 60 && !seenKeys.contains(key) {
            seenKeys.insert(key)
            hits.append(["url": rawUrl, "referer": referer])
            lastHitTime = Date()
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let scheme = navigationAction.request.url?.scheme?.lowercased() ?? ""
        if scheme == "http" || scheme == "https" || scheme == "about" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
        }
    }

    private func finish() {
        guard !finished else { return }
        finished = true
        tickTimer?.invalidate()
        timeoutTimer?.invalidate()
        tickTimer = nil
        timeoutTimer = nil

        guard let wv = webView else {
            onDone("{}")
            return
        }
        let js = "JSON.stringify({title: document.title, url: location.href, html: (document.documentElement ? document.documentElement.outerHTML : '').slice(0, 3000000)})"
        wv.evaluateJavaScript(js) { [weak self] res, _ in
            guard let self else { return }
            let raw = res as? String ?? "{}"
            var page = (try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any]) ?? [:]
            page["ua"] = wv.value(forKey: "userAgent") as? String ?? ""
            page["drm"] = self.drmDetected
            page["hits"] = self.hits

            wv.stopLoading()
            wv.configuration.userContentController.removeScriptMessageHandler(forName: "vdSniff")
            wv.navigationDelegate = nil
            self.webView = nil

            if let data = try? JSONSerialization.data(withJSONObject: page),
               let json = String(data: data, encoding: .utf8) {
                self.onDone(json)
            } else {
                self.onDone("{}")
            }
        }
    }
}
