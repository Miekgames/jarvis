import UIKit
import WebKit

/// Your JARVIS's phone screen, full screen, with the native bridge (NativeBridge.swift) inside it.
///
/// Links to anywhere else open in Safari. Shake the phone for Reload / Change address.
final class WebViewController: UIViewController, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var onChangeAddress: (() -> Void)?

    private let address: URL
    private var webView: WKWebView!
    private var bridge: NativeBridge!
    private let problem = UIView()
    private let problemText = UILabel()
    private var failed = false
    private var downloads: [WKDownload: URL] = [:]

    init(address: URL) {
        self.address = address
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }
    override var canBecomeFirstResponder: Bool { true }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black

        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()          // keeps the sign-in and device pairing
        configuration.allowsInlineMediaPlayback = true
        configuration.mediaTypesRequiringUserActionForPlayback = []   // spoken replies play by themselves
        // Looks like Safari to the page, plus a marker so JARVIS knows it's in the app.
        configuration.applicationNameForUserAgent = "Version/17.0 Mobile/15E148 Safari/604.1 JarvisiOS/1.0"

        bridge = NativeBridge()
        let controller = configuration.userContentController
        controller.add(WeakHandler(bridge), name: "jarvis")
        if let url = Bundle.main.url(forResource: "bridge", withExtension: "js"),
           let source = try? String(contentsOf: url) {
            controller.addUserScript(WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }

        webView = WKWebView(frame: view.bounds, configuration: configuration)
        webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.isOpaque = false
        webView.backgroundColor = .black
        webView.scrollView.backgroundColor = .black
        webView.allowsBackForwardNavigationGestures = false
        if #available(iOS 16.4, *) { webView.isInspectable = true }
        view.addSubview(webView)
        bridge.webView = webView
        bridge.host = self

        buildProblemView()
        load()

        NotificationCenter.default.addObserver(self, selector: #selector(cameBack),
                                               name: UIApplication.didBecomeActiveNotification, object: nil)
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        becomeFirstResponder()
    }

    private func load() {
        failed = false
        problem.isHidden = true
        webView.load(URLRequest(url: address))
    }

    @objc private func cameBack() {
        if failed {
            load()
        } else {
            webView.evaluateJavaScript("window.dispatchEvent(new Event('jarvis:native-foreground'))", completionHandler: nil)
        }
    }

    // MARK: shake for the menu

    override func motionEnded(_ motion: UIEvent.EventSubtype, with event: UIEvent?) {
        guard motion == .motionShake else { return }
        showMenu()
    }

    func showMenu() {
        let menu = UIAlertController(title: "JARVIS", message: address.absoluteString, preferredStyle: .actionSheet)
        menu.addAction(UIAlertAction(title: "Reload", style: .default) { [weak self] _ in self?.load() })
        menu.addAction(UIAlertAction(title: "Change address", style: .default) { [weak self] _ in
            self?.onChangeAddress?()
        })
        menu.addAction(UIAlertAction(title: "Cancel", style: .cancel))
        menu.popoverPresentationController?.sourceView = view
        menu.popoverPresentationController?.sourceRect = CGRect(x: view.bounds.midX, y: view.bounds.midY, width: 1, height: 1)
        present(menu, animated: true)
    }

    // MARK: when JARVIS can't be reached

    private func buildProblemView() {
        problem.backgroundColor = UIColor(red: 0.01, green: 0.03, blue: 0.05, alpha: 1)
        problem.frame = view.bounds
        problem.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        problem.isHidden = true

        problemText.numberOfLines = 0
        problemText.textAlignment = .center
        problemText.textColor = UIColor(white: 0.8, alpha: 1)
        problemText.font = .preferredFont(forTextStyle: .body)

        let retry = UIButton(type: .system)
        retry.setTitle("Try again", for: .normal)
        retry.titleLabel?.font = .preferredFont(forTextStyle: .headline)
        retry.addTarget(self, action: #selector(tryAgain), for: .touchUpInside)
        let change = UIButton(type: .system)
        change.setTitle("Change address", for: .normal)
        change.addTarget(self, action: #selector(changeAddress), for: .touchUpInside)

        let stack = UIStackView(arrangedSubviews: [problemText, retry, change])
        stack.axis = .vertical
        stack.spacing = 16
        stack.translatesAutoresizingMaskIntoConstraints = false
        problem.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: problem.layoutMarginsGuide.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: problem.layoutMarginsGuide.trailingAnchor, constant: -16),
            stack.centerYAnchor.constraint(equalTo: problem.centerYAnchor),
        ])
        view.addSubview(problem)
    }

    @objc private func tryAgain() { load() }
    @objc private func changeAddress() { onChangeAddress?() }

    private func show(problem error: Error) {
        let code = (error as NSError).code
        if code == NSURLErrorCancelled || code == 102 { return }   // a redirect or a download, not a failure
        failed = true
        problemText.text = "Can't reach JARVIS at \(address.absoluteString).\n\n\(error.localizedDescription)\n\n"
            + "Check that Tailscale is on on this phone and JARVIS is running on the PC."
        problem.isHidden = false
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        show(problem: error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        show(problem: error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.reload()                                   // iOS reclaimed it while in the background
    }

    // MARK: where links go

    private func isJarvis(_ url: URL?) -> Bool {
        guard let url = url else { return false }
        if url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" { return true }
        return url.host == address.host && (url.port ?? 80) == (address.port ?? 80)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = navigationAction.request.url
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        if isJarvis(url) || navigationAction.targetFrame?.isMainFrame == false {
            decisionHandler(.allow)
            return
        }
        if let url = url, ["http", "https", "mailto", "tel", "maps"].contains(url.scheme ?? "") {
            UIApplication.shared.open(url)                 // anywhere else: Safari, Mail, Phone, Maps
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (navigationResponse.response as? HTTPURLResponse)?
            .value(forHTTPHeaderField: "Content-Disposition") ?? ""
        if !navigationResponse.canShowMIMEType || disposition.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    // target="_blank": JARVIS's own pages here, anything else in Safari.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isJarvis(url) { webView.load(navigationAction.request) } else { UIApplication.shared.open(url) }
        }
        return nil
    }

    // MARK: downloads -> the share sheet (save to Files, Photos, AirDrop...)

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let target = folder.appendingPathComponent(suggestedFilename.isEmpty ? "download" : suggestedFilename)
        downloads[download] = target
        completionHandler(target)
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let file = downloads.removeValue(forKey: download) else { return }
        share([file])
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloads.removeValue(forKey: download)
        alert("The download didn't finish: \(error.localizedDescription)")
    }

    func share(_ items: [Any]) {
        let sheet = UIActivityViewController(activityItems: items, applicationActivities: nil)
        sheet.popoverPresentationController?.sourceView = view
        sheet.popoverPresentationController?.sourceRect = CGRect(x: view.bounds.midX, y: view.bounds.maxY - 40, width: 1, height: 1)
        present(sheet, animated: true)
    }

    // MARK: alert / confirm / prompt (a web view without these just answers "no")

    private func alert(_ text: String) {
        let box = UIAlertController(title: nil, message: text, preferredStyle: .alert)
        box.addAction(UIAlertAction(title: "OK", style: .default))
        present(box, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let box = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        box.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
        present(box, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let box = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        box.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
        box.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
        present(box, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let box = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
        box.addTextField { $0.text = defaultText }
        box.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(nil) })
        box.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(box.textFields?.first?.text) })
        present(box, animated: true)
    }
}

/// WKUserContentController holds its handlers strongly; this stops it keeping the bridge alive forever.
final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(controller, didReceive: message)
    }
}
