import UIKit
import UserNotifications

/// JARVIS for iPhone: your own JARVIS's phone screen in an app, with the phone's
/// microphone, location, camera and notifications handed to it natively.
///
/// Nothing about your JARVIS is built in. On first launch you type its address
/// (for example http://100.64.0.10:8000 over Tailscale); it is kept on this phone only.
@main
final class AppDelegate: UIResponder, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    var window: UIWindow?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.backgroundColor = .black
        window.rootViewController = RootViewController()
        window.makeKeyAndVisible()
        self.window = window
        return true
    }

    // Notifications JARVIS sends while the app is open still show as banners.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound, .list])
    }
}

/// Shows the address screen until there's an address, then JARVIS itself.
final class RootViewController: UIViewController {
    private var current: UIViewController?

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }
    override var childForStatusBarStyle: UIViewController? { current }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        if let address = Settings.address {
            showJarvis(at: address)
        } else {
            showAddress()
        }
    }

    func showAddress() {
        let screen = AddressViewController()
        screen.onConnected = { [weak self] address in self?.showJarvis(at: address) }
        swap(to: screen)
    }

    func showJarvis(at address: URL) {
        let screen = WebViewController(address: address)
        screen.onChangeAddress = { [weak self] in self?.showAddress() }
        swap(to: screen)
    }

    private func swap(to next: UIViewController) {
        if let old = current {
            old.willMove(toParent: nil)
            old.view.removeFromSuperview()
            old.removeFromParent()
        }
        addChild(next)
        next.view.frame = view.bounds
        next.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(next.view)
        next.didMove(toParent: self)
        current = next
        setNeedsStatusBarAppearanceUpdate()
    }
}

/// The one thing this app remembers: where your JARVIS is.
enum Settings {
    private static let key = "jarvis.address"

    static var address: URL? {
        get { UserDefaults.standard.string(forKey: key).flatMap(URL.init(string:)) }
        set { UserDefaults.standard.set(newValue?.absoluteString, forKey: key) }
    }

    /// "100.64.0.10" -> http://100.64.0.10:8000 ; anything with a scheme or port is kept as typed.
    static func normalise(_ typed: String) -> URL? {
        var text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return nil }
        if !text.contains("://") { text = "http://" + text }
        guard var parts = URLComponents(string: text), let host = parts.host, !host.isEmpty else { return nil }
        guard parts.scheme == "http" || parts.scheme == "https" else { return nil }
        if parts.port == nil && parts.scheme == "http" { parts.port = 8000 }
        parts.path = ""
        parts.query = nil
        parts.fragment = nil
        return parts.url
    }
}
