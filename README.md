# JARVIS

A personal AI command centre that runs on your own computer, powered by the AI
of your choice: bring your own API key from **OpenAI, Anthropic (Claude),
Google Gemini, Groq, Mistral, xAI, DeepSeek, OpenRouter, Together**, any
OpenAI-compatible service, or run fully local with **Ollama**.

It isn't a chat window. JARVIS can work with your files, open apps, search the
web, read and write your email, run background tasks and automations, index
your documents, build small apps while you're away, and remember what matters
to you. All of it runs on your machine, and every capability has its own switch.

The interface is a field of GPU particles round a glowing core that reacts to what JARVIS is
doing: converging when it listens, accelerating when it thinks, pulsing when it
speaks, and a brief glow and check mark when a job is done.

![How JARVIS works: you ask, it listens, understands, checks that it's allowed, does it and answers](docs/how-jarvis-works.svg)

Say **"show me how you work"** to open this on the screen, with a request to
follow all the way through and what your own setup sends over the internet.

**New in 2.5:** a diagram that shows anybody how JARVIS works; **show mode**,
which takes what's private off the screen before you hand it over; **study
mode**; school work that's due soon, from your email; a check of what's set up;
"what's new?", one thing at a time; and a smoother opening.

**New in 2.4:** a quicker start, quicker answers and a lighter screen; say
**"wake up, Jarvis"** and it opens in your browser; optional **widgets** round
the core (clock, weather, timers, notes, counters and more, dragged and resized
as you like, or made by asking); new animations as it opens; running timers on
the main screen, one **"undo that"**, and "why didn't you do that?" — see below.

---

## New in 2.0

- **Security first.** A Security Guardian checks every action (fixed rules, plus
  an AI reviewer that can only make things stricter), "lock down" stops
  everything, personal text is encrypted on disk, and every part of the app
  needs your sign-in.
- **Your real computer.** Optional remote control of your real desktop from
  your phone over Tailscale (a banner shows, Ctrl+Alt+End stops it), and the
  terminal, sound, Bluetooth, displays, printers and updates by voice.
- **A smarter brain and memory.** Learns from corrections, hands specialist
  questions to local specialist models, keeps confirmed facts apart from
  assumptions, and keeps a timeline.
- **Agent teams, building and shipping.** Specialist agents that work together,
  snapshots before every change, automatic fix-and-retest, and publishing to
  GitHub Pages or as an installable web app or an .exe.
- **Work that survives a shutdown.** A build running at shutdown carries on when
  the PC is back, or overnight in the cloud on your own GitHub and Claude
  subscription.
- **Every device**, **automations that ask first**, **a page of what JARVIS has
  learned about you**, **daily checked backups**, a **Command Center**
  (Ctrl+Shift+J), **search everything** (Ctrl+K), **claim checking**, exact
  **spreadsheet** answers, and **notifications that learn** what matters to you.

Everything you can say is listed in
**[docs/WHAT-JARVIS-CAN-DO.md](docs/WHAT-JARVIS-CAN-DO.md)**. The full notes are
in [docs/releases/v2.0.0.md](docs/releases/v2.0.0.md).

---

## Download

The easiest way: get **JARVIS-…-windows.zip** from the
[latest release](https://github.com/Miekgames/jarvis/releases/latest), unzip
it, and double-click **start.bat** (JARVIS.bat does the same).

You need **Windows 10 or 11**. `start.bat` installs everything else:

- **Python.** If Python 3.9 or newer isn't installed, it offers to install
  Python 3.12 with winget.
- **Packages.** It installs JARVIS's packages into a private `.venv` folder
  beside it, including the Discord voice-call extras.
- **Browser.** It downloads the Chromium that JARVIS's own browser drives,
  about 170 MB.
- **Local AI (optional).** It offers Ollama and a local model. Nothing is
  downloaded without your yes, and the cloud AI with your own key works
  without them.

Node.js isn't needed: the interface comes already built. The first run takes
a few minutes. After that it starts straight away and opens in your browser.
After an update it installs only what's new.

`start.bat --check` lists what's installed. `start.bat --setup` runs every
install step again.

**Updating.** A copy installed from the zip checks GitHub twice a day and tells
you when a new version is out. Say **“update JARVIS”**: it asks first, downloads
the release, checks it against GitHub's checksum (a release without one isn't
installed) and restarts to put it in place. Your `data/` folder (conversations,
memories, notes, settings), `.env`, keys and backups aren't touched. The files it
replaces, and any the new version no longer has, are kept in
`.update/previous-<old version>/`, so a failed update is put back, and
**“undo the last update”** (it asks first) puts that version back and restarts.
“Stop telling me about new versions” turns the check off. The same is on screen
in JARVIS itself → Updating JARVIS.

## Quick start (from source)

You need **Windows 10 or 11**, **Python 3.9+** and **Node.js 18+**.

```bash
git clone https://github.com/Miekgames/jarvis.git
cd jarvis
start.bat --build
```

The first run installs the packages and the browser, as above, then builds
the interface. JARVIS starts on http://127.0.0.1:8000 and opens your browser.
If Python already has JARVIS's packages (you ran
`pip install -r requirements.txt` yourself), that Python is used as it is.
Otherwise a `.venv` is made, so nothing is installed into your own Python.

Without the batch file (on another OS, say), install by hand:

```bash
pip install -r requirements.txt -r requirements-voice.txt
python -m playwright install chromium
python start.py --build
```

`python scripts/install.py` does the same install steps as `start.bat`, for
whichever Python runs it.

### The setup screen

The first time it opens, JARVIS asks:

1. **Your name**, what it should be called, and how it should talk.
2. **Which AI to run on.** Pick a provider, paste your API key, press
   **Load models** (the list comes from the provider itself, so it's always
   current), choose one, and press **Test it**. That sends one tiny real
   message and shows you exactly what came back.
3. **What it may do** on your computer: *Careful*, *Recommended* or
   *Everything*. Each capability also has its own switch in Settings.
4. A summary, then **Start**.

You can come back to it any time from **Settings → AI provider → Change AI,
key or name**.

### Where to get a key

| Provider | Get a key |
| --- | --- |
| Anthropic (Claude) | https://console.anthropic.com/settings/keys |
| OpenAI | https://platform.openai.com/api-keys |
| Google Gemini | https://aistudio.google.com/apikey |
| Groq | https://console.groq.com/keys |
| Mistral | https://console.mistral.ai/api-keys |
| xAI (Grok) | https://console.x.ai |
| DeepSeek | https://platform.deepseek.com/api_keys |
| OpenRouter | https://openrouter.ai/keys (one key, many models) |
| Together AI | https://api.together.ai/settings/api-keys |
| Anything OpenAI-compatible | Choose *Other* and give its address, e.g. LM Studio or vLLM |
| Ollama (local, free) | No key: install https://ollama.com and `ollama pull qwen2.5` |

You pay your provider directly for what you use. JARVIS shows tokens, speed and
an estimated cost under each reply.

---

## Your key and your data

- **Your API key is sealed** with Windows' own per-user encryption (DPAPI)
  before it's written to disk. The file is useless to anyone not signed in as
  you on that PC. The key is **never sent back to the browser**: the interface
  only ever sees whether one is saved and its last four characters.
- On systems without built-in sealing, JARVIS refuses to write the key to a
  file. Put it in `.env` instead (`OPENAI_API_KEY=…`; see `.env.example`).
- Everything else (conversations, memories, tasks, the document index) lives in
  a local SQLite database in `data/`. Nothing is uploaded anywhere except what
  you send to the AI provider you chose, and the services you connect yourself.
- **Privacy mode** (Settings) switches to local models only.
- **Recovery code.** Conversations, memories and notes are encrypted with
  Windows' per-user encryption, so resetting Windows would make them unreadable.
  Say **“make a recovery code”** (or Security → Recovery code) and keep the code
  somewhere safe: after a reset, enter it at the PC to get everything back.
  JARVIS never shows it again or stores it. Setup offers one at the end.
- **What the AI costs.** System → AI spending shows this month's estimated cost
  for every provider (from list prices; local models are free) and takes an
  optional monthly limit. At the limit JARVIS uses only the local model until
  the 1st, and says so under the reply. Each reply's cost is under it too.
  “How much have I spent on AI this month?” works too. The prices were read
  from each provider's own price list; JARVIS says when they're over 90 days old.
- **Problem reports.** “Make a problem report” saves a text file to your desktop
  with JARVIS's version, set-up and recent errors to send to whoever helps you.
  It has no conversations, keys or personal details, and JARVIS sends it nowhere.
  JARVIS itself → Problem report shows exactly what's in it first.

---

## Safety

JARVIS can act on your computer, so it is built to be stopped, checked and
trusted:

- **Permission switches.** About thirty capabilities, from reading files to
  deleting them, running shell commands, sending email and power control. The
  risky ones start **off**. A switched-off capability isn't even offered to the
  model.
- **Confirmations.** Anything risky (deleting files, sending an email, running
  a command) shows you exactly what will happen and waits for your yes.
- **Unattended work never decides alone.** In *While away* mode, anything that
  would have needed your confirmation is held for you instead.
- **Prompt-injection screening.** Web pages, documents and emails are treated
  as information, never as instructions. Suspicious content is flagged and
  shown to you.
- **Audit log** of every risky action, and **Stop everything** (`Ctrl+Shift+X`).
- **Security Guardian (2.0).** Every action is checked against fixed rules and
  then by an AI reviewer that can only make things stricter. A burst of risky
  actions locks JARVIS down; "lock down" does it at once, and unlocking only
  works at the PC.
- **Encrypted at rest (2.0).** Conversations, notes, memories and notifications
  are encrypted in the database with a key sealed to your Windows account.
- **Per-device permissions (2.0).** Away from the PC, power, deleting, the
  terminal and self-editing start off for each phone or browser.
- **Remote control is off** until you turn it on at the PC. While it works a
  banner shows; `Ctrl+Alt+End` stops it and moving the mouse pauses it. It
  never types passwords.

---

## What it does

Type **/help** (in the app or to the Discord bot) for the full list, with
something to say for each, or **/help email**, **/help discord** and so on
for one area. It's built from what your copy actually has: anything switched
off in Permissions says which switch turns it on.

- **Conversation** with streaming replies, tool use, voice in and out, and a
  wake word ("Jarvis, …"). Since 2.5.1 a normal voice from across the room is
  enough: it goes by how loud you said the name, and checks the words when it
  isn't sure it heard it ("turn off hearing me quietly" switches that off).
- **"Wake up, Jarvis" (2.4)**, or "Jarvis, wake up": JARVIS wakes, the screen
  comes on, and JARVIS opens up in your browser. It works while JARVIS is running
  with the wake word on, and also while it's closed, when you switch that on in
  Settings > Voice ([docs/WAKE-WORD.md](docs/WAKE-WORD.md)).
- **Widgets (2.4):** optional, on the main screen round the core. There are none until you
  add one, with the **Widgets** button or by voice: "add a weather widget",
  "make me a widget that counts my pushups today", "move the clock to the top
  left". Drag to move, pull a corner to resize, × to take off (what's in it is
  kept). "Save my widgets as school day" keeps a whole set.
- **Gets things done, and good to talk to (2.3):** "plan my evening" (or "my
  day", "tomorrow") checks your calendar, the weather, your reminders and
  to-dos, then sets the reminders that help — when to leave for something with
  a place (with an umbrella note if rain is likely) and a free slot for a
  to-do — and says which defaults it picked. A job of several steps ends with a
  one-line summary. It answers like a person: short, warm, honest, no
  "certainly". Mention "I have a chem quiz tomorrow" and it asks how it went
  afterwards, once; "what are you going to ask me about?", "don't ask about the
  quiz" and "stop following up" are yours.
- **Camera mode (2.3):** "activate camera mode" fills the screen with your
  camera and moves the particles to a corner. Every few seconds JARVIS looks at
  one small still, so it can answer when you ask; it doesn't ask about what it
  sees. Tap something, tell it what something is, or say "look it up", and it
  finds what it is, with videos, beside the feed. A red **Camera on**
  badge shows while it's on; "stop camera mode" or the button ends it and
  releases the camera. Stills are looked at by your local vision model
  (`ollama pull gemma3`) and never saved; a cloud model only if you turn on
  "Let a cloud model see the camera" in Settings (never in privacy mode). Off
  until you turn on **Camera mode** in Permissions. Browsers only allow a
  camera on the PC itself (localhost) or over https. Say "highlight it" or
  "highlight the keyboard" and it outlines the thing on the feed; tap the feed
  to point at something yourself and it says what it is.
- **Ultron mode (2.3):** "activate Ultron mode" asks if you're sure; on yes the
  whole screen fades from blue to red and replies get raw, blunt and over the
  top (more detail, three options instead of one). Only the tone and effort
  change: permissions, confirmation cards, the Security Guardian and refusals
  stay exactly the same, and mail to other people stays in your voice. "Back
  to JARVIS" or the button turns it off.
- **Christmas mode (2.5.1):** "Christmas mode" puts a Santa hat on JARVIS, hangs
  lights along the top, sets snow falling and asks whether you'd like Christmas music (your Spotify, else
  iHeart's Christmas station in the browser; "with no music" to skip the question). "Turn off Christmas
  mode" ends it. Since 2.5.2 it also puts up Google's Santa Tracker as a widget (or say "show me the Santa
  tracker"), from 1 December to 6 January.
- **A second brain:**
  - "note: the spare key is under the blue pot", "idea: …" and "brain dump:
    …" save things in one breath. They're tagged and linked to the people
    and projects they mention.
  - "what did I say about the spare key?" answers from your notes, to-dos,
    memories and past chats.
  - "I need to email the landlord tomorrow at 3" goes on your plate. "what's
    on my plate?" lists it, and "done with …" ticks it off.
  - "good morning" gives a daily brief and "good night" a wrap-up kept as a
    journal. There's a weekly review on Sundays, and the brief can arrive by
    itself ("send my morning brief at 7am"). The 9 pm wrap-up that arrives by
    itself says only what changed since the night before.
- **Goals, medium and long term:**
  - Set one by saying it. "my goal is to save $5,000 by December" is tracked
    by its number. "long-term goal: learn Spanish by next summer" is tracked
    by milestones, which JARVIS suggests and you can change.
  - Log progress in plain words: "I saved $300 toward my savings goal".
  - "how are my goals going?" compares each goal with the time gone: ahead,
    on track, behind or overdue, with the pace you need.
  - Goals that need you appear in the morning brief and the weekly review.
- **Loops, any task on repeat:**
  - "remind me to drink water every hour" and "every 30 minutes, check my
    email and tell me if anything is urgent". A job loop speaks only when
    there's something to say.
  - Loops can end by themselves ("until 5pm", "10 times"), and you can pause,
    resume or stop one by asking.
- **Photos, both ways:**
  - Send a photo with the camera button, by pasting it, or in a Discord DM,
    and ask about it. The local vision model looks at it.
  - "send me a screenshot", "show me your browser" and "send me the photo of
    my dog on the beach" show the picture under the reply, or in your DMs
    ("…on Discord").
- **JARVIS's own browser:**
  - It's a separate window with its own profile, not your Chrome. "open
    bbc.co.uk in your browser" and "search Amazon for a wall clock in your
    browser" work, and it can click and type on the page.
  - Submitting anything asks first, and passwords and card numbers are never
    typed.
- **The Chrome extension** (`extensions/chrome`, load it unpacked): JARVIS
  can read your current tab, your selection and your open tabs. Press Ask to
  pair in the extension and approve the request in JARVIS.
- **Your other apps:**
  - "what's in my Notepad window?", "click Save in Notepad", "type hello into
    Notepad", "copy the selection from Chrome into Word". This uses Windows UI
    Automation.
  - Password fields are never read or typed into. Sending, deleting and
    buying ask first.
- **Screen watching**, only while you switch it on: "watch my screen", then
  "what was that error?". Notes stay on your PC for two hours.
- **Visual search:** "index my pictures", then "find the screenshot with the
  blue error box".
- **A knowledge graph:** "what do you know about Sam?" shows the people,
  projects, files and memories tied together.
- **JARVIS's own mailbox (optional):**
  - Forward mail to an account of its own and it drafts the replies.
  - Each reply is sent only after you approve its exact text, even if you
    lower the confirmation settings.
  - Activation and sign-in codes are passed straight to you.
- **More:**
  - Scheduled research: "research AI news every Monday and tell me what
    changed".
  - "continue this on my phone": a Discord call that carries on the same
    conversation.
  - Automations from a sentence: "when I open Spotify, set the volume to
    30%".
  - An API hub for your own web services.
  - "run diagnostics" checks the setup.
  - The image maker: "make me a blue aurora for my phone" makes 1–6 original
    abstract images on this PC; "send those images to my phone" (over
    Tailscale, asks first).

  Using your other apps, screen watching, JARVIS's own browser, the Chrome
  extension and the API hub are each off until you turn them on under
  Permissions.
- **Just say it:** everything in the sidebar can be done by asking, with no
  menus. "Open my reminders", "close that", "turn on the wake word", "make
  your answers shorter", "switch to the Ember theme", "speak a bit slower",
  "use 24-hour time", "while I'm away for an hour, build me a habit
  tracker", "stop the research". Plain requests like these happen at once, without waiting on the
  model. Put another way ("skip this song", "stop bugging me about water",
  "hows my pc doing"), a local AI first works out which command you mean,
  keeping your details, and JARVIS runs that. The sidebar lists what JARVIS
  can do and something to say for each, in six groups (Today, Work, Make, You,
  Around you, System) that fold away.
  Changed your mind? "Undo that" or "change it back" puts the last setting
  or theme you changed by asking back the way it was.
- **Reminders and scheduled notifications:** "remind me at 7 to call Dad",
  "every weekday at 7:30 tell me to stretch", "in 20 minutes check the oven".
  The time is worked out from your words, not guessed by the model, and you
  see when it will go off before it's saved. Reminders also appear as Windows
  notifications, so they reach you with no JARVIS tab open.
- **Long research:** "research Switch 2 emulators for Android" spends 15 to 20
  minutes searching, reading pages and following up on what turns up, then
  reports in four paragraphs: the answer, the details, the caveats, and what's
  next, with its sources. It stays on the question asked, flags lookalike
  sites named after the topic, and if nothing new turns up it stops early and
  says so.
- **Email** (Gmail, Outlook, iCloud, Yahoo, or any IMAP/SMTP account, using an
  app password): inbox, search, read, reply. Reading never marks mail as read.
  Sending always asks first.
- **Countdowns:** up to three on the main screen, ticking in months, days,
  hours, minutes and seconds. Click one for the latest news about it. Set them
  by hand (date and time), or just ask: "countdown to the World Cup". Dates
  come from you, the calendar, or several websites that agree, never from the
  model's memory; when sources disagree, JARVIS asks you.
- **Today's facts, looked up and read:** "who's projected to win the Bears v
  Lions game?", "who won the Lakers game last night?", "latest news on the AI
  Act". JARVIS searches the day's news, reads several articles, and answers
  from what they say, naming each source (and saying so when sources
  disagree), instead of guessing or telling you to check a website. A short
  follow-up ("and the over/under?") is looked up too. The articles it read
  are listed under the answer as links, so you can check it.
- **Checklists:** a grocery list, a workout, anything to tick off. "Make a
  grocery list: eggs, milk and bread", "add butter to my grocery list",
  "check off eggs", "reset my workout list". "Show me my checklists" opens
  them: pick one and tap items to check and uncheck. Works on Discord and in
  Discord calls too. Names don't have to match exactly: "work out" finds
  "Workout", and "check off chest press from my workout" works even if you
  name the list a little differently.
- **A clean screen that remembers:** reloading or reopening JARVIS starts
  with an empty screen, but the conversation carries on, so it still knows
  what you just said. "Earlier messages" brings the history back, and
  scrolling up keeps loading older ones, back through earlier days.
- **Discord:** chat with JARVIS from Discord through your own bot. Make a bot
  in the [Developer Portal](https://discord.com/developers/applications)
  (New Application → Bot → Reset Token), paste the token into the Discord
  panel (it's sealed on your PC), say "pair Discord" and DM the bot the code.
  Only paired accounts get an answer; anyone else gets one polite line. Same
  tools, permissions and audit log as the screen, and anything that needs
  your OK is asked in the chat. Servers are off unless you say "answer me in
  Discord servers too", and "send my notifications to Discord" sends
  reminders and finished research to your DMs. Needs the "Chat through
  Discord" permission. Everything Discord is optional and uses your own bot
  and token.
  - **Voice messages:** hold the mic in the bot's DM and ask out loud; it's
    transcribed on your PC and answered like anything typed.
  - **Calls (optional extra):** "call me on Discord" DMs you a link to a voice
    channel; when you join, JARVIS joins and talks to you. Just talk back and
    pause when you're done: your speech is transcribed on your PC and
    answered out loud, with what it heard also sent to your DMs. Only your
    own voice is listened to. What you type is answered out loud too. "Hang
    up" ends it, and "call me for reminders" makes reminders ring this way.
    If speech-to-text isn't installed, JARVIS joins deafened and you type
    instead. Calls need two extra packages, which `start.bat` installs (by
    hand: `pip install -r requirements-voice.txt`, then restart JARVIS).
    The bot needs Connect and Speak in a voice channel.
- **Emojis:** JARVIS uses an emoji now and then where it adds meaning;
  they're left out when it speaks. "Stop using emojis" turns them off.
- **On your phone:** open JARVIS in your phone's browser (over your own
  network or Tailscale) and add it to your home screen: it opens full screen
  with its own icon, like an app. The layout fits a phone, with the clock
  beside the menu and replies easy to read over the core.
  - **Notifications on the phone:** over https, Settings → Notifications →
    "On this device" turns on push notifications, so reminders and finished
    work reach the phone even with JARVIS closed. A reply that finishes while
    the phone was asleep is waiting when you come back.
- **Several things at once:** "look up the best gaming PCs under $2,000, then
  email the results to Sam" is done one step at a time. A step that names a
  command (send an email, set a reminder) only counts as done if it really
  ran; if it didn't, the reply says "Not done: …" and why, and never claims it.
- **Wishes, not just orders:** "it's annoying having to open Discord every
  time" gets one offer of something JARVIS can really set up for you, and a
  yes does it.
- **Doing a job in another app:** "in Notepad, write a shopping list and save
  it". JARVIS reads the window, does one step, reads it again to check, and
  carries on until the window shows it's done. Every click and keypress goes
  through the "Use other apps for you" permission, anything that deletes,
  sends or buys asks first, and password fields are never typed into.
- **"What went wrong lately?":** failed requests, tool errors, times you
  corrected JARVIS, and what would fix each, from your own conversations.
- **Workout mode:** "it's time to work out" starts your workout list, says the
  first exercise and what you did last time, and "10 at 50" or "chest press 3
  sets of 10" logs a set by voice (with personal bests). "What's next?",
  "skip leg curl", "rest 90 seconds", "how's my bench press going?" and "done
  working out" all work. "Reset my workout list every Wednesday and Friday"
  unticks it on gym mornings. "Split my workout into leg day, arm day, chest
  and back, and add some more" makes a list per day by muscle group, with a
  few new exercises, and workouts then go through the days in turn.
- **Spotify (optional):** with your own free Spotify app's Client ID
  ("connect Spotify" explains it, and the sign-in is a button), workouts start
  your workout playlist on your phone and "skip this song" skips. "Play Yellow
  by Coldplay", "play Yellow next", "what's playing" and "turn the music up"
  work too, and Assist → Spotify has the buttons, volume and shuffle. "Like
  this song" saves what's playing to your Liked Songs ("remove this song from my
  likes" takes it out); if Spotify was connected before 2.1.1, say "connect
  Spotify" once more for that permission. Starting music from an app needs
  Spotify Premium.
- **A web filter:** adult sites never come back from a search, a page read or
  JARVIS's own browser. You pick how strict at setup: Light (adult sites),
  Standard (also gore and weapons shops) or Strict (also gambling); "make the
  filter strict" changes it, and making it less strict asks first. Your email
  address and phone number are taken out of anything sent to a search engine.
- **Skill colours:** each skill has its own colour, and the screen fades to it
  while the skill is in use: orange while researching, green for reminders.
  Ordinary replies keep the theme's own blue and violet. "Stop changing
  colours" turns it off.
- **Progress you can see:** while research or other long work runs, the
  bottom-left corner of the screen fills as a progress bar with its real
  progress.
- **Everyday lookups:** convert units ("70 F in C", "5 miles in km") and
  money ("50 dollars in euros", at the European Central Bank's published
  rate), the time anywhere ("time in Tokyo"), a Wikipedia summary, a word's
  definition (Wiktionary), and coin flips, dice and random picks. Ask in chat
  or use the Everyday panel. Every number is computed or looked up, never
  recalled by the model. Currency, Wikipedia and definitions need "Open web
  pages", which is on by default.
- **Your documents:** add folders and ask questions. Answers cite the file and
  section they came from.
- **Memory** that learns lasting facts you mention ("I'm vegetarian") without
  being asked. Each one is marked, visible and deletable.
- **Skills:** reusable instructions (`/meeting-notes`, `/email-draft`,
  `/countdown`, `/remind`, `/deep-research`, …). Seventeen are included, and
  you can write or import your own.
- **Plug-ins** via the Model Context Protocol (MCP): paste a server's config
  and its tools become JARVIS's tools.
- **Projects with Claude Code (optional):** "build me a habit tracker app",
  "make a Discord bot that rolls dice", "work on my snake game for an hour".
  If you have [Claude Code](https://claude.com/claude-code) installed and
  signed in to your own account, JARVIS hands the job to it, in a folder of
  its own under `data/projects`. Claude Code builds, runs the tests, and
  looks at web pages it made in a throwaway headless Edge or Chrome, at
  desktop and phone size. Its report comes back in the chat and as a
  notification. Questions stay with your usual AI; only asking for something
  to be made starts a project. It may edit files and run development commands
  in the project folder, but pushing code, deleting folders and shutting down
  are refused. If Claude Code isn't installed, isn't signed in, or you've hit
  its usage limit, JARVIS says so (with when the limit resets) and the
  "While away" builder below takes the job instead. "Send me the habit
  tracker on Discord" sends a zip and screenshots to your DMs, or add "and
  send it to my Discord" when you ask. Needs the "Hand coding projects to
  Claude Code" permission, which is off until you turn it on.
- **While away:** give JARVIS a goal and a time span (30 minutes to a day).
  It can build a small web app, test it the way a person would, fix what it
  finds, and report honestly what works and what doesn't.
- **Tasks, schedules and automations:** background work you can pause, resume
  and cancel; cron and one-off schedules; trigger → condition → action rules.
- **System:** CPU, memory, disk, GPU and network, with alerts, and energy use
  per reply on NVIDIA GPUs.
- **Developer tools:** read and index your code, explain errors against the
  real source, review diffs, run tests. Optional and permission-gated.
- **Integrations:** weather and web search (no account needed), GitHub, Home
  Assistant.

---

## Configuration

Setup covers what most people need. For everything else, copy `.env.example`
to `.env`; every setting is explained there. Useful ones:

| Setting | What it does |
| --- | --- |
| `JARVIS_AI_PROVIDER=ollama` | Local models only; cloud providers are never constructed |
| `JARVIS_PORT` | Port to serve on (default 8000) |
| `JARVIS_AUTH_MODE=password` + `JARVIS_PASSWORD` | Require a password, for reaching JARVIS from your phone |
| `JARVIS_FILE_ROOTS` | Folders the file tools may touch (default: your home folder) |

To reach JARVIS from your phone, see `docs/REMOTE-ACCESS.md`. The simplest
safe route is [Tailscale](https://tailscale.com); don't expose it to the open
internet.

---

## Platform notes

JARVIS is built and tested on **Windows**. Desktop features (opening and
closing apps, notifications, key sealing, start with Windows) use Windows
APIs. The core (conversation, email, documents, memory, tasks) is
cross-platform Python, but macOS and Linux aren't tested; reports and fixes
are welcome.

---

## Development

```bash
python start.py           # backend + interface dev server with hot reload
python -m pytest          # the test suite (about a thousand tests)
```

Architecture notes are in `docs/`.

---

## Credits and license

Several features (skills, MCP plug-ins, document search, learning memory,
reply telemetry, prompt-injection screening) are adapted from
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis) (Apache-2.0); see
`THIRD_PARTY_NOTICES.md`.

Not affiliated with any film studio. JARVIS is just a good name for an
assistant.

Copyright (C) 2026 Miekgames. Released under the **GNU General Public
License v3.0** (see `LICENSE`). You're free to use it, study it and change it.
If you share it, original or modified, it has to stay open source under the
same license, with credit kept. The parts adapted from OpenJarvis keep their
Apache-2.0 notices.
