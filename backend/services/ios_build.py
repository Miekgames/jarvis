"""Native iPhone apps (.ipa), built on GitHub's Mac computers.

The owner's choices (2026-12-05): native iPhone apps as .ipa files, built on
GitHub's free macOS runners from a PUBLIC repository, then sideloaded with
Sideloadly or AltStore (which sign it with the owner's own Apple ID). ORION
never signs in to GitHub or Apple: it uses the token the owner added at the
PC, and every build asks first.

What gets built: a small native app (SwiftUI + WKWebView) that carries the
web app's files inside it and serves them from an app:// address, so saved
data and everything else behaves like a website, with the phone's microphone,
camera and location available when the app asks. The same builder makes the
stage 8 phone shell: give it a start address instead of files.

What's checked: GitHub's build must finish successfully and the release must
hold a non-empty .ipa. Whether it installs on the owner's phone can only be
seen on the phone; the report says so.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .pages import Pages, PagesError, collect, repo_name, scan, site_root

logger = logging.getLogger("orion.ios")

RECORD = ".orion-ios.json"
BUILD_WAIT_S = 40 * 60

PROJECT_YML = """name: App
options:
  bundleIdPrefix: com.orion
  deploymentTarget:
    iOS: "15.0"
targets:
  App:
    type: application
    platform: iOS
    sources:
      - path: App
      - path: www
        type: folder
    settings:
      base:
        PRODUCT_BUNDLE_IDENTIFIER: __BUNDLE__
        PRODUCT_NAME: App
        MARKETING_VERSION: "1.0"
        CURRENT_PROJECT_VERSION: "__BUILD__"
        GENERATE_INFOPLIST_FILE: YES
        INFOPLIST_KEY_CFBundleDisplayName: "__NAME__"
        INFOPLIST_KEY_UILaunchScreen_Generation: YES
        INFOPLIST_KEY_UIApplicationSceneManifest_Generation: YES
        INFOPLIST_KEY_UIApplicationSupportsIndirectInputEvents: YES
        INFOPLIST_KEY_UISupportedInterfaceOrientations_iPhone: "UIInterfaceOrientationPortrait UIInterfaceOrientationLandscapeLeft UIInterfaceOrientationLandscapeRight"
        INFOPLIST_KEY_UISupportedInterfaceOrientations_iPad: "UIInterfaceOrientationPortrait UIInterfaceOrientationPortraitUpsideDown UIInterfaceOrientationLandscapeLeft UIInterfaceOrientationLandscapeRight"
        INFOPLIST_KEY_NSMicrophoneUsageDescription: "__NAME__ uses the microphone when you ask it to listen."
        INFOPLIST_KEY_NSCameraUsageDescription: "__NAME__ uses the camera when you ask it to."
        INFOPLIST_KEY_NSLocationWhenInUseUsageDescription: "__NAME__ uses your location when you ask for it."
        ASSETCATALOG_COMPILER_APPICON_NAME: AppIcon
        TARGETED_DEVICE_FAMILY: "1,2"
        CODE_SIGNING_ALLOWED: NO
        CODE_SIGNING_REQUIRED: NO
        CODE_SIGN_IDENTITY: ""
"""

WORKFLOW = """name: Build the iPhone app
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: write
jobs:
  build:
    runs-on: macos-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - name: Make the Xcode project
        run: brew install xcodegen && xcodegen generate
      - name: Build it (unsigned; Sideloadly or AltStore signs it with your Apple ID)
        run: >
          xcodebuild -project App.xcodeproj -target App -configuration Release -sdk iphoneos
          CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" build
      - name: Pack the .ipa
        run: |
          mkdir -p Payload
          cp -R build/Release-iphoneos/App.app Payload/
          zip -qry "__IPA__" Payload
      - name: Post it as a release
        env:
          GH_TOKEN: ${{ github.token }}
        run: >
          gh release create "build-${{ github.run_number }}" "__IPA__"
          --title "__NAME__ (build ${{ github.run_number }})"
          --notes "Unsigned. Install it with Sideloadly or AltStore, which sign it with your own Apple ID."
"""

APP_SWIFT = """import SwiftUI
import WebKit

// Made by ORION: __NAME__ as an iPhone app.
let startAddress = "__START__"

@main
struct BuiltApp: App {
    var body: some Scene {
        WindowGroup {
            WebView().ignoresSafeArea(.container, edges: .bottom)
        }
    }
}

struct WebView: UIViewRepresentable {
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.setURLSchemeHandler(context.coordinator.files, forURLScheme: "app")
        let view = WKWebView(frame: .zero, configuration: config)
        view.uiDelegate = context.coordinator
        view.allowsBackForwardNavigationGestures = true
        if let url = URL(string: startAddress) {
            view.load(URLRequest(url: url))
        }
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKUIDelegate {
        let files = BundledFiles()

        // The microphone and camera: iOS asks the owner the first time, as it does for any app.
        func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                     initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                     decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            decisionHandler(.prompt)
        }

        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            if !present(alert) { completionHandler() }
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
            if !present(alert) { completionHandler(false) }
        }

        private func present(_ alert: UIAlertController) -> Bool {
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            var top = scene?.windows.first(where: { $0.isKeyWindow })?.rootViewController
            while let next = top?.presentedViewController { top = next }
            guard let shown = top else { return false }
            shown.present(alert, animated: true)
            return true
        }
    }
}

// The app's own files, served from app://localhost/ so it behaves like a website.
final class BundledFiles: NSObject, WKURLSchemeHandler {
    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        guard let url = task.request.url,
              let root = Bundle.main.resourceURL?.appendingPathComponent("www", isDirectory: true) else {
            task.didFailWithError(URLError(.badURL))
            return
        }
        var path = url.path
        if path.isEmpty || path.hasSuffix("/") { path += "index.html" }
        let file = root.appendingPathComponent(String(path.drop(while: { $0 == "/" })))
        let inside = file.standardizedFileURL.path.hasPrefix(root.standardizedFileURL.path)
        guard inside, let data = try? Data(contentsOf: file) else {
            task.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        let headers = ["Content-Type": mimeType(file.pathExtension), "Content-Length": String(data.count)]
        if let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: headers) {
            task.didReceive(response)
        }
        task.didReceive(data)
        task.didFinish()
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {}

    private func mimeType(_ ext: String) -> String {
        switch ext.lowercased() {
        case "html", "htm": return "text/html; charset=utf-8"
        case "js", "mjs": return "text/javascript"
        case "css": return "text/css"
        case "json", "map": return "application/json"
        case "webmanifest": return "application/manifest+json"
        case "svg": return "image/svg+xml"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "gif": return "image/gif"
        case "webp": return "image/webp"
        case "ico": return "image/x-icon"
        case "mp3": return "audio/mpeg"
        case "wav": return "audio/wav"
        case "ogg": return "audio/ogg"
        case "m4a": return "audio/mp4"
        case "mp4": return "video/mp4"
        case "woff": return "font/woff"
        case "woff2": return "font/woff2"
        case "ttf": return "font/ttf"
        case "wasm": return "application/wasm"
        case "txt": return "text/plain; charset=utf-8"
        default: return "application/octet-stream"
        }
    }
}
"""

ICON_CONTENTS = {"images": [{"filename": "icon-1024.png", "idiom": "universal", "platform": "ios",
                             "size": "1024x1024"}], "info": {"author": "xcode", "version": 1}}
CATALOG_CONTENTS = {"info": {"author": "xcode", "version": 1}}


def bundle_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", name.lower())[:40] or "app"
    return f"com.orion.{slug}"


def _swift_string(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _yaml_string(text: str) -> str:
    return re.sub(r'["\\\n\r]', "", text)[:40]


def _icon_png(title: str, www: Optional[Path]) -> bytes:
    """1024 x 1024: the app's own largest icon if it has one, otherwise its first letter."""
    import io

    from PIL import Image

    from .packaging import _icon

    buffer = io.BytesIO()
    found = None
    if www is not None:
        for name in ("icon-512.png", "icon-192.png", "apple-touch-icon.png", "favicon.png"):
            if (www / name).is_file():
                found = www / name
                break
    if found is not None:
        try:
            image = Image.open(found).convert("RGB").resize((1024, 1024))
            image.save(buffer, "PNG")
            return buffer.getvalue()
        except Exception:
            buffer = io.BytesIO()
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "icon.png"
        _icon(path, 1024, (title[:1] or "A").upper(), "#1f6feb")
        return path.read_bytes()


def app_files(name: str, www: Optional[Path] = None, start: str = "", build: int = 1) -> List[Tuple[str, bytes]]:
    """Everything the repository holds: the iPhone wrapper, the workflow, and the web app's files."""
    if www is None and not start:
        raise ValueError("An iPhone app needs its web files or a start address.")
    start = start or "app://localhost/index.html"
    slug = repo_name(Path(name))
    shown = _yaml_string(name) or "App"
    files: List[Tuple[str, bytes]] = [
        ("project.yml", PROJECT_YML.replace("__BUNDLE__", bundle_id(name)).replace("__NAME__", shown)
         .replace("__BUILD__", str(build)).encode()),
        (".github/workflows/build.yml", WORKFLOW.replace("__IPA__", f"{slug}.ipa").replace("__NAME__", shown).encode()),
        ("App/App.swift", APP_SWIFT.replace("__NAME__", shown).replace("__START__", _swift_string(start)).encode()),
        ("App/Assets.xcassets/Contents.json", json.dumps(CATALOG_CONTENTS, indent=2).encode()),
        ("App/Assets.xcassets/AppIcon.appiconset/Contents.json", json.dumps(ICON_CONTENTS, indent=2).encode()),
        ("App/Assets.xcassets/AppIcon.appiconset/icon-1024.png", _icon_png(name, www)),
        ("README.md", (f"# {shown}\n\nAn iPhone app made by ORION. GitHub builds it on a Mac each time this "
                       "repository changes and posts the unsigned `.ipa` under Releases. Install it with Sideloadly "
                       "or AltStore, which sign it with your own Apple ID.\n").encode()),
    ]
    if www is not None:
        for path in collect(www):
            files.append((f"www/{path.relative_to(www).as_posix()}", path.read_bytes()))
    else:
        files.append(("www/.keep", b""))
    return files


class IosBuilder:
    def __init__(self, pages: Pages, audit=None):
        self.pages = pages
        self.audit = audit

    @staticmethod
    def record(folder: Path) -> Dict[str, Any]:
        try:
            from ..core.rebrand import adopt

            return json.loads(adopt(Path(folder) / RECORD, ".jarvis-ios.json").read_text(encoding="utf-8"))   # kept as JARVIS: renamed
        except (OSError, ValueError):
            return {}

    async def plan(self, folder: Path, wanted: str = "") -> Dict[str, Any]:
        """What the owner is asked about. Nothing is sent if a secret is found."""
        folder = Path(folder)
        built = await self.pages._build(folder)
        www = site_root(folder)
        if www is None:
            raise PagesError(f"{folder.name} has no index.html, so there's no web app to put in an iPhone app.")
        files = collect(www)
        found = scan(www, files)
        title = _title_of(www / "index.html") or re.sub(r"-\d{8}-\d{4}$", "", folder.name).replace("-", " ").title()
        if found:
            return {"folder": str(folder), "www": str(www), "files": len(files), "secrets": found, "repo": "",
                    "update": False, "name": title, "built": built}
        record = self.record(folder)
        login = await self.pages.login()
        repo_short = record.get("repo", "").split("/", 1)[-1] if record and not wanted else \
            f"{repo_name(folder, wanted)}-ios"
        repo = f"{login}/{repo_short}"
        exists = await self.pages._call("GET", f"/repos/{repo}", ok=(200, 404))
        if exists and exists.get("full_name") and record.get("repo") != repo:
            raise PagesError(f"You already have a repository called {repo_short} that I didn't build this app in, "
                             "so I won't overwrite it. Give the app another name.")
        return {"folder": str(folder), "www": str(www), "files": len(files), "secrets": [], "repo": repo,
                "update": bool(exists and exists.get("full_name")), "name": title, "built": built,
                "build": int(record.get("build", 0)) + 1}

    async def start(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        """Push the app and its workflow; GitHub starts building it straight away."""
        if plan.get("secrets"):
            raise PagesError("Not built: secrets were found in " + "; ".join(plan["secrets"]))
        folder, www = Path(plan["folder"]), Path(plan["www"])
        if scan(www, collect(www)):
            raise PagesError("Not built: the files changed and now contain something secret-looking.")
        files = app_files(plan["name"], www=www, build=plan.get("build", 1))
        pushed = await self.pages.push(plan["repo"], files,
                                       f"Build {plan['name']} for iPhone ({datetime.now().strftime('%Y-%m-%d %H:%M')})",
                                       create=not plan.get("update"),
                                       description="An iPhone app made by ORION (built by GitHub Actions).")
        (folder / RECORD).write_text(json.dumps({"repo": plan["repo"], "commit": pushed["commit"],
                                                 "build": plan.get("build", 1),
                                                 "when": datetime.now().astimezone().isoformat(timespec="seconds")},
                                                indent=2), encoding="utf-8")
        if self.audit is not None:
            try:
                await self.audit.record("project.ios_build", subject=plan["repo"],
                                        detail={"folder": str(folder), "commit": pushed["commit"]})
            except Exception:
                logger.debug("audit failed", exc_info=True)
        return {"repo": plan["repo"], "commit": pushed["commit"], "repo_url": f"https://github.com/{plan['repo']}",
                "actions_url": f"https://github.com/{plan['repo']}/actions"}

    async def wait(self, repo: str, commit: str, wait_s: float = BUILD_WAIT_S, every: float = 30) -> Dict[str, Any]:
        """Until GitHub's build of that commit finishes: success with a non-empty .ipa, or why not."""
        loop = asyncio.get_running_loop()
        started = loop.time()
        run: Dict[str, Any] = {}
        while loop.time() - started < wait_s:
            runs = (await self.pages._call("GET", f"/repos/{repo}/actions/runs",
                                           params={"head_sha": commit})).get("workflow_runs") or []
            run = runs[0] if runs else {}
            if run.get("status") == "completed":
                break
            await asyncio.sleep(every)
        else:
            return {"done": False, "why": f"GitHub's build was still {run.get('status') or 'not started'} after "
                                          f"{int(wait_s // 60)} minutes", "run_url": run.get("html_url", "")}
        if run.get("conclusion") != "success":
            failed = ""
            jobs = (await self.pages._call("GET", f"/repos/{repo}/actions/runs/{run['id']}/jobs")).get("jobs") or []
            for job in jobs:
                for step in job.get("steps") or []:
                    if step.get("conclusion") == "failure":
                        failed = step.get("name", "")
                        break
            return {"done": False, "why": f"GitHub's build {run.get('conclusion') or 'stopped'}"
                    + (f" at “{failed}”" if failed else ""), "run_url": run.get("html_url", "")}
        release = await self.pages._call("GET", f"/repos/{repo}/releases/latest", ok=(200, 404))
        asset = next((a for a in release.get("assets") or [] if a.get("name", "").endswith(".ipa")), None)
        if not asset or not asset.get("size"):
            return {"done": False, "why": "the build passed but no .ipa was posted", "run_url": run.get("html_url", "")}
        return {"done": True, "release_url": release.get("html_url", ""), "ipa": asset["name"],
                "ipa_url": asset.get("browser_download_url", ""), "size_mb": round(asset["size"] / 1048576, 1),
                "run_url": run.get("html_url", "")}


def _title_of(index: Path) -> str:
    import html

    try:
        found = re.search(r"<title>(.*?)</title>", index.read_text(encoding="utf-8", errors="ignore"), re.I | re.S)
    except OSError:
        return ""
    return html.unescape(found.group(1).strip())[:40] if found else ""
