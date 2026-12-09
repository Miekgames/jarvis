# JARVIS for iPhone

A small app that opens **your own JARVIS** (running on your PC) full screen on your iPhone. It gives the phone screen the things iOS won't give a web page on a plain `http://` address:

| | |
|---|---|
| 🎤 Microphone | Talk mode records natively; JARVIS's own Whisper on your PC writes it down. |
| 📍 Location | Directions start from where you are and follow you along the route. |
| 💡 Screen stays on | While directions are showing. |
| 📷 Camera and photos | "What's this?" photos and picking pictures. |
| ⬇️ Downloads | Anything JARVIS hands you opens the share sheet (Files, Photos, AirDrop). |
| 🔔 Notifications | Banners while the app is open. |
| 🔗 Links | Anything that isn't your JARVIS opens in Safari. |

Nothing about your JARVIS is built in. On first launch you type its address, for example `100.64.0.10:8000` (your PC's Tailscale address). It's kept on the phone only. **Shake the phone** for *Reload* and *Change address*.

This repository holds only this app's shell. JARVIS itself runs on your computer.

## Getting the .ipa

Every push builds `JARVIS.ipa` on GitHub's macOS machines (*Actions → Build JARVIS.ipa → the run → Artifacts*). A tag like `v1.0.0` also makes a release with the `.ipa` attached.

## Installing it

The `.ipa` is unsigned. Sideloadly or AltStore signs it with your own Apple ID as it installs:

1. Install [Sideloadly](https://sideloadly.io) (or AltStore) on your computer.
2. Connect the iPhone, drop `JARVIS.ipa` onto Sideloadly, sign in with your Apple ID, and press Start.
3. On the iPhone: *Settings → General → VPN & Device Management*, trust your Apple ID.
4. *Settings → Privacy & Security → Developer Mode* must be on (iOS 16 and later).

With a free Apple ID, apps installed this way stop opening after **7 days**. Install it again (or let AltStore refresh it) to reset that.

## First run

1. Make sure Tailscale is on on the phone.
2. Open JARVIS and type the address of your JARVIS.
3. To give the phone its own permissions, pair it: at the PC, open **Devices** and press *Show a pairing code*. On the phone, open **Devices** and enter the code.

## What it can't do

- **Notifications when the app is closed.** That needs Apple's push service, which needs a paid Apple developer account. JARVIS's Discord messages still reach you when it's closed.
- **Run in the background.** iOS pauses the app when you leave it. Directions keep the screen on while they're showing.

## Building it yourself

You need a Mac with Xcode 15 or later. Run `brew install xcodegen`, then `xcodegen generate`, then open `JARVIS.xcodeproj`.
