import AVFoundation
import CoreLocation
import UIKit
import UserNotifications
import WebKit

/// What the phone itself does for the page (bridge.js is the page's side).
///
/// JARVIS is reached at a plain http:// address over Tailscale, and iOS only lets
/// web pages use the microphone and location on https. So the app does those
/// natively and hands the page the results:
///
///   listen          record one thing said (starts when you speak, ends when you pause);
///                   the page sends the audio to JARVIS's own Whisper on the PC
///   location.*      one fix, or follow along (directions)
///   keepAwake       the screen stays on (directions)
///   notify          a notification banner
///   haptic          a tap you can feel
///   menu / info     the app's own menu; its version and address
///
/// Every message is {id, cmd, args}; every answer goes back through
/// window.__jarvisNative.reply(id, ok, value).
final class NativeBridge: NSObject, WKScriptMessageHandler, CLLocationManagerDelegate {
    weak var webView: WKWebView?
    weak var host: WebViewController?

    // MARK: messages from the page

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let cmd = body["cmd"] as? String else { return }
        let id = (body["id"] as? NSNumber)?.intValue ?? 0
        let args = body["args"] as? [String: Any] ?? [:]
        switch cmd {
        case "listen": listen(id: id, args: args)
        case "stopListening": stopListening()
        case "finishListening": finishListening(said: true)     // tapped again: that's all of it
        case "location.get": locationOnce(id: id)
        case "location.watch": locationWatch(id: id, args: args)
        case "location.clear": locationClear(args: args)
        case "keepAwake":
            UIApplication.shared.isIdleTimerDisabled = (args["on"] as? Bool) ?? false
            reply(id, ok: true, value: true)
        case "notify": notify(id: id, args: args)
        case "haptic":
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            reply(id, ok: true, value: true)
        case "menu":
            host?.showMenu()
            reply(id, ok: true, value: true)
        case "info":
            let info = Bundle.main.infoDictionary ?? [:]
            reply(id, ok: true, value: ["version": info["CFBundleShortVersionString"] ?? "",
                                        "build": info["CFBundleVersion"] ?? "",
                                        "address": Settings.address?.absoluteString ?? ""])
        default:
            reply(id, ok: false, value: "This app doesn't know \(cmd).")
        }
    }

    private func reply(_ id: Int, ok: Bool, value: Any?) {
        send("window.__jarvisNative && window.__jarvisNative.reply(\(id), \(ok ? "true" : "false"), \(json(value)))")
    }

    private func send(_ script: String) {
        DispatchQueue.main.async { [weak self] in
            self?.webView?.evaluateJavaScript(script, completionHandler: nil)
        }
    }

    private func json(_ value: Any?) -> String {
        guard let value = value else { return "null" }
        if let text = value as? String {
            let data = (try? JSONSerialization.data(withJSONObject: [text])) ?? Data("[\"\"]".utf8)
            let wrapped = String(data: data, encoding: .utf8) ?? "[\"\"]"
            return String(wrapped.dropFirst().dropLast())
        }
        if JSONSerialization.isValidJSONObject(value),
           let data = try? JSONSerialization.data(withJSONObject: value),
           let text = String(data: data, encoding: .utf8) {
            return text
        }
        if let number = value as? NSNumber { return number.stringValue }
        return "null"
    }

    // MARK: the microphone

    private var recorder: AVAudioRecorder?
    private var meter: Timer?
    private var listening: (id: Int, file: URL)?

    private func listen(id: Int, args: [String: Any]) {
        if listening != nil { finishListening(said: false) }
        let session = AVAudioSession.sharedInstance()
        session.requestRecordPermission { [weak self] allowed in
            DispatchQueue.main.async {
                guard let self = self else { return }
                guard allowed else {
                    self.reply(id, ok: false, value: "The microphone is off for JARVIS. Turn it on in Settings → JARVIS.")
                    return
                }
                self.startRecording(id: id, args: args)
            }
        }
    }

    private func startRecording(id: Int, args: [String: Any]) {
        let waitMs = (args["waitMs"] as? NSNumber)?.doubleValue ?? 9000
        let silenceMs = (args["silenceMs"] as? NSNumber)?.doubleValue ?? 1100
        let maxMs = (args["maxMs"] as? NSNumber)?.doubleValue ?? 30000
        let session = AVAudioSession.sharedInstance()
        do {
            try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth])
            try session.setActive(true)
        } catch {
            reply(id, ok: false, value: "The microphone couldn't start: \(error.localizedDescription)")
            return
        }
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("jarvis-\(id).m4a")
        try? FileManager.default.removeItem(at: file)
        let settings: [String: Any] = [AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 44100,
                                       AVNumberOfChannelsKey: 1,
                                       AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue]
        guard let recorder = try? AVAudioRecorder(url: file, settings: settings) else {
            reply(id, ok: false, value: "The microphone couldn't start.")
            return
        }
        recorder.isMeteringEnabled = true
        guard recorder.record() else {
            reply(id, ok: false, value: "The microphone couldn't start. Is another app or a call using it?")
            return
        }
        self.recorder = recorder
        listening = (id, file)

        // The same "when did they start and stop talking" rule the web page uses (SpeechWatch in talk.ts): the
        // room's noise is the quiet end of the last three seconds, so talking straight away still counts, and how
        // loud counts as talking goes by how loud they've been, so softer talk is heard (2.5.1).
        let started = Date()
        var recent: [Double] = []
        var voiced: [Bool] = []
        var spokeAt: Date?
        var lastVoice = Date()
        meter = Timer.scheduledTimer(withTimeInterval: 0.06, repeats: true) { [weak self] _ in
            guard let self = self, let recorder = self.recorder else { return }
            recorder.updateMeters()
            let level = pow(10, Double(recorder.averagePower(forChannel: 0)) / 20)
            self.send("window.__jarvisNative && window.__jarvisNative.level(\(id), \(level))")
            let now = Date()
            let elapsed = now.timeIntervalSince(started) * 1000
            recent.append(level)
            if recent.count > 50 { recent.removeFirst() }
            let sorted = recent.sorted()
            let room = sorted[recent.count / 10]
            let loud = sorted[recent.count * 9 / 10]
            let voice = level > max(0.005, room * 2.5, loud * 0.15)
            voiced.append(voice)
            if voiced.count > 8 { voiced.removeFirst() }
            // Three of the last eight: a word, not the tap on the button.
            if spokeAt == nil && voiced.filter({ $0 }).count >= 3 { spokeAt = now; lastVoice = now }
            if voice && spokeAt != nil { lastVoice = now }
            if spokeAt == nil && elapsed > waitMs {
                self.finishListening(said: false)
            } else if spokeAt != nil && now.timeIntervalSince(lastVoice) * 1000 > silenceMs {
                self.finishListening(said: true)
            } else if let spoke = spokeAt, now.timeIntervalSince(spoke) * 1000 > maxMs {
                self.finishListening(said: true)
            }
        }
    }

    private func stopListening() {
        finishListening(said: false)
    }

    private func finishListening(said: Bool) {
        guard let current = listening else { return }      // nothing was being recorded: leave the sound alone
        meter?.invalidate()
        meter = nil
        recorder?.stop()
        recorder = nil
        // Back to playing: the reply is spoken out loud next.
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .spokenAudio, options: [])
        let id = current.id
        let file = current.file
        listening = nil
        if said, let data = try? Data(contentsOf: file) {
            reply(id, ok: true, value: ["base64": data.base64EncodedString(), "mime": "audio/mp4"])
        } else {
            reply(id, ok: true, value: nil)
        }
        try? FileManager.default.removeItem(at: file)
    }

    // MARK: location

    private lazy var locations: CLLocationManager = {
        let manager = CLLocationManager()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyBestForNavigation
        manager.activityType = .automotiveNavigation
        return manager
    }()
    private var waitingOnce: [Int] = []
    private var watchers: Set<Int> = []

    private func locationOnce(id: Int) {
        if let denied = locationRefused() { reply(id, ok: false, value: denied); return }
        waitingOnce.append(id)
        locations.requestWhenInUseAuthorization()
        locations.requestLocation()
    }

    private func locationWatch(id: Int, args: [String: Any]) {
        if let denied = locationRefused() { reply(id, ok: false, value: denied); return }
        watchers.insert(id)
        locations.requestWhenInUseAuthorization()
        locations.startUpdatingLocation()
        locations.startUpdatingHeading()
        reply(id, ok: true, value: id)
    }

    private func locationClear(args: [String: Any]) {
        if let watch = (args["watch"] as? NSNumber)?.intValue { watchers.remove(watch) }
        if watchers.isEmpty {
            locations.stopUpdatingLocation()
            locations.stopUpdatingHeading()
        }
    }

    private func locationRefused() -> String? {
        switch locations.authorizationStatus {
        case .denied: return "Location is off for JARVIS. Turn it on in Settings → JARVIS → Location."
        case .restricted: return "Location isn't allowed on this phone."
        default: return nil
        }
    }

    private func position(_ fix: CLLocation) -> [String: Any] {
        var coords: [String: Any] = ["latitude": fix.coordinate.latitude, "longitude": fix.coordinate.longitude,
                                     "accuracy": fix.horizontalAccuracy]
        if fix.verticalAccuracy >= 0 { coords["altitude"] = fix.altitude; coords["altitudeAccuracy"] = fix.verticalAccuracy }
        if fix.course >= 0 { coords["heading"] = fix.course }
        if fix.speed >= 0 { coords["speed"] = fix.speed }
        return ["coords": coords, "timestamp": fix.timestamp.timeIntervalSince1970 * 1000]
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations fixes: [CLLocation]) {
        guard let fix = fixes.last else { return }
        let value = position(fix)
        for id in waitingOnce { reply(id, ok: true, value: value) }
        waitingOnce.removeAll()
        for watch in watchers {
            send("window.__jarvisNative && window.__jarvisNative.location(\(watch), \(json(value)))")
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        let message = (error as? CLError)?.code == .denied
            ? "Location is off for JARVIS. Turn it on in Settings → JARVIS → Location."
            : "Couldn't get a location fix: \(error.localizedDescription)"
        for id in waitingOnce { reply(id, ok: false, value: message) }
        waitingOnce.removeAll()
        for watch in watchers {
            send("window.__jarvisNative && window.__jarvisNative.locationError(\(watch), \(json(message)))")
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        if let denied = locationRefused() {
            for id in waitingOnce { reply(id, ok: false, value: denied) }
            waitingOnce.removeAll()
        } else if !watchers.isEmpty {
            manager.startUpdatingLocation()
        } else if !waitingOnce.isEmpty {
            manager.requestLocation()
        }
    }

    // MARK: notifications

    private func notify(id: Int, args: [String: Any]) {
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { [weak self] allowed, _ in
            guard allowed else {
                self?.reply(id, ok: false, value: "Notifications are off for JARVIS in Settings.")
                return
            }
            let content = UNMutableNotificationContent()
            content.title = (args["title"] as? String) ?? "JARVIS"
            content.body = (args["body"] as? String) ?? ""
            content.sound = .default
            let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
            center.add(request) { error in
                self?.reply(id, ok: error == nil, value: error?.localizedDescription ?? true)
            }
        }
    }
}
