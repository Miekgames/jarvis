# JARVIS v3-alpha2

The second test build of JARVIS 3.0. Like alpha1 it's a pre-release: copies on 2.5.2 aren't offered it, and a copy
installed from a test build is offered 3.0.0 when it comes out. **On alpha1? Download this one**: test builds aren't
offered to each other.

Download `JARVIS-v3-alpha2-windows.zip` below, unzip it and double-click `JARVIS.bat`, the same as before. Your own
conversations, settings and keys aren't in the download.

Everything in [v3-alpha1](https://github.com/Miekgames/jarvis/releases/tag/v3-alpha1) is here too. New since then:

## Smart plugs

- **Smart Life and Tuya plugs** (Aoycocr and many others): say “connect my smart plugs” for the steps. You make a
  free Tuya developer project, link your Smart Life app to it, and paste its Access ID and Secret into
  Integrations > Smart plugs. You can only paste them at the PC itself, and they're kept encrypted.
- **By name**: “turn off the desk lamp”, “turn everything off”, “is the heater on?”, using the names the plugs have in
  the app.
- **Timers**: “turn off the lamp in 30 minutes”, “…at 11”, “…every night at 11”, “…every weekday at 7”, “turn on the
  fan for an hour”. A timer the PC was off for (more than half an hour late) is said to be missed, not run late.
- **Routines**: “turn off the lamp when I leave”, “…when I go to bed”, “turn on the lamp when I wake up”.
  “I'm leaving”, “goodnight” and the wake-up alarm do them and say so.
- **Scenes**: “save this as movie time” keeps how every plug is, and “movie time” puts them back that way.
- **Power**: “how much power is the heater using?” for plugs that measure it.
- **Safety**: anything whose name says it heats (heater, iron, kettle and so on) asks before it's turned on from
  afar or set to come on by itself. It's mentioned when you leave or say goodnight if it's still on, and once if it's
  been on for 2 hours (you can change that on the card). “Is anything still on?” lists what's on.
- **A smart plugs widget**: a switch for each plug and the next timer (“add a smart plugs widget”).
- Everything that switches by itself needs **Control smart home** in Permissions, and turning that off stops it at once.

## Your hands

- **Easier to track**: works in a dimmer room, with a finger pointed at the camera, and with two hands in view.
- **The virtual desk** opens on a closed hand instead of a pinch, and your hand is a cursor: close it over a button on
  the JARVIS screen to click it.
- **Your hand as the mouse**: “use my hand as the mouse” moves the PC's real pointer in every app. Hold up an open
  hand to start and close it to click. Touching the real mouse takes over again. It needs Camera mode and
  Remote control allowed, and only works at the PC itself.

## More new things

- **Sound**: “switch to my headphones” moves the sound to another speaker or headset the PC has, connecting a paired
  Bluetooth one first.
- **Screen recorder**: “record my screen” … “stop recording” makes an MP4 in Videos (no sound, an hour at most). A sign
  shows on every screen while it records.
- **Read it to me**: the open page read out loud, in parts. Saying “stop”, pressing Esc or saying “Jarvis” stops it.
- **Tabs**: “close my YouTube tabs”, “reopen what I closed” (browser extension 1.3.0).
- **Phone alerts**: notifications from Phone Link pop up on the JARVIS screen. They're off until you turn them on,
  and never saved.
- **Downloads cleaner**: sorts Downloads by type every week when it's on. It asks first when you ask for it now,
  leaves the last day's files alone, and can be undone.
- **Quick search**: “search YouTube for …” opens the results at once.
- **A scores widget** for the teams you follow.
- **The weather in Fahrenheit** for US places (°F and mph). Say “use Celsius” or “use Fahrenheit” to change it.
- “What can I say?”, “cyan” for the Arc Reactor look, New Year's Eve fireworks in Christmas mode, and the setup check
  now covers seeing, Claude Code and ships.

## Fixes in this build

- “Activate sleep mode” said out loud: the screen went dark before JARVIS said goodbye, and when the sound comes out
  of the monitor the goodbye was lost. The screen now waits for the reply.
- Right after the local AI loaded a model, its first answer could come back empty (“I didn't manage to put an answer
  together”). JARVIS now asks it once more first.
- The globe works offline, using the last satellite orbits it kept, and says so. The connection check works when DNS
  is blocked.
- “Back to normal” undoes a style, “reset your personality” resets it, and undo puts it back.
- Timers, countdowns, alarms, gaming mode, double clap, “remember that”, PC status, updates, weather, batteries,
  live TV and “watch …” go straight to their tools instead of the AI guessing. A ringing alarm stops on “stop”.
- In camera mode, a question about what's in front of it (“what am I holding up?”, “what am I pointing at?”, “how
  many fingers am I holding up?”) is answered from the camera's latest picture instead of the AI guessing. It still
  never asks about what it sees by itself. “Deactivate camera mode” turns it off too.
- “Press F11”, “hit enter”, “press ctrl plus s” press the key (with Remote control allowed; closing keys ask first),
  “why is my PC so slow right now?” runs the troubleshooter, “do I have any reminders?” lists them, and
  “God's view” opens the globe.
- **Skip just tonight's restart**: “skip tonight's restart” (or “don't restart my PC tonight”) skips only the next
  nightly restart, and the nights after are as usual. “Cancel the restart” calls off a restart that's waiting
  without asking first, and if none is waiting it says how to skip tonight's. Before, it could turn the nightly
  restart off for good.
- “Restart my PC” and “shut down my PC” work (they ask first), and so do “tell me my CPU usage”, “any new emails?”,
  “play my playlist called …”, “check pull-downs off my checklist” and “ultra mode” for Ultron mode. A command
  after a lead-in (“never mind, just turn on camera mode”) is understood too.
- Smaller things: 12-hour times, dates written out (“Wednesday, December 23”), a preview says it's a preview, an
  unreachable place search isn't called “not found”, the file finder says what it looked for, add-on names drop
  the verb, and highlight says why it can't.
