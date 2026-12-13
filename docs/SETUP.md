# Getting JARVIS running

A step by step guide for getting JARVIS, a personal AI assistant that runs on your own computer, up and running. Most of the time goes on the first install, which runs by itself.

## What you need

- **A Windows 10 or 11 PC.** JARVIS is built and tested on Windows. The core may run on macOS or Linux, but those aren't tested yet.
- **An AI to run on.** Either an API key from a provider such as Anthropic (Claude), OpenAI, Google Gemini, Groq, Mistral, xAI, DeepSeek, OpenRouter or Together, or Ollama for free local AI with no key. With a key, you pay the provider directly for what you use, and JARVIS shows an estimated cost under each reply.
- **An internet connection** for the first install.

You don't need Node.js for the download. The interface comes already built.

## Step 1: Download JARVIS

1. Open the JARVIS repository on GitHub and go to **Releases**, then the latest release.
2. Download the file named **JARVIS-(version)-windows.zip**, for example JARVIS-v2.0.4-windows.zip.
3. Unzip it into a folder you'll keep, such as Documents\\JARVIS.

## Step 2: Start it

1. Open the folder and double-click **start.bat**. (JARVIS.bat does exactly the same thing.)
2. If Python 3.9 or newer isn't installed, it offers to install Python 3.12 for you with winget. Press **Y**.
   - If it can't do that, install Python from python.org, tick **Add python.exe to PATH** in the installer, then double-click start.bat again.
3. The first run then sets itself up. It installs JARVIS's packages into a private **.venv** folder (nothing goes into your own Python) and downloads the browser JARVIS drives, about 170 MB. This takes a few minutes.
4. It offers to install **Ollama** and a local model. This is optional and downloads gigabytes. If you're using a cloud API key, you can say no. Nothing is downloaded without your yes.
5. When it's ready, JARVIS opens in your web browser at http://127.0.0.1:8000. Leave the black start.bat window open while you use JARVIS.

## Step 3: Get an API key

Skip this if you chose Ollama.

For Claude: sign in to the **Anthropic Console**, open **Settings**, then **API keys**, and create a key. Copy it somewhere safe for the next step.

Other providers each have an API keys page in their own console. The [JARVIS README](../README.md#where-to-get-a-key) has a table with the place to get a key for each one. If you use OpenRouter, one key gives you many models.

## Step 4: The setup screen

The first time JARVIS opens, it walks you through four screens:

1. **About you.** Your name, what JARVIS should call you, and how it should talk.
2. **Which AI to run on.** Pick your provider, paste your API key, press **Load models**, choose a model, and press **Test it**. That sends one tiny real message and shows you exactly what came back, so you know the key works.
3. **What it may do** on your computer: **Careful**, **Recommended** or **Everything**. Each capability also has its own switch in Settings, and the risky ones (deleting files, running commands, sending email) always ask you first.
4. **A summary**, then press **Start**.

You can change any of this later in **Settings, AI provider, Change AI, key or name**.

Your key is sealed with Windows' own encryption before it's saved, and the interface only ever sees its last four characters.

## Step 5: Every time after that

Double-click **start.bat** again. After the first run it starts straight away and opens in your browser. After an update it installs only what's new.

To get started, type **/help** in JARVIS for a list of things you can say.

## Optional extras

- **Spotify.** Say "connect Spotify" and JARVIS walks you through it:
  1. On the Spotify developer dashboard, sign in and create an app (any name). Tick **Web API**, and add the Redirect URI that JARVIS shows you.
  2. Copy the app's **Client ID** and tell JARVIS: "my Spotify client id is ...".
  3. Open the sign-in link JARVIS gives you and allow it. On the PC, the page then says Spotify is connected. On your phone, the last page won't load; that's expected, so copy that page's address and paste it into JARVIS. The app is free, but starting music from JARVIS needs Spotify Premium, with Spotify open on a device such as your phone.
- **Voice.** Turn it on in Settings, Voice. The microphone works in Chrome or Edge; allow microphone access when the browser asks.
- **Discord.** You can chat with JARVIS from Discord through your own bot. The [README](../README.md) explains how to make the bot and pair it.
- **Your phone.** You can open JARVIS from your phone's browser. The safest route is Tailscale; see [REMOTE-ACCESS.md](REMOTE-ACCESS.md). Don't expose JARVIS to the open internet.

## If something goes wrong

- **See what's installed:** run start.bat --check. To run every install step again: start.bat --setup.
- **Check everything at once:** ask JARVIS "run diagnostics", or open http://127.0.0.1:8000/api/health/full. It says which part is unhappy.
- **"Anthropic auth failed: 401 invalid x-api-key":** the key is wrong, expired, or has a stray space or quote. Make a fresh key and enter it again.
- **Port 8000 is already in use:** copy .env.example to .env in the JARVIS folder and set JARVIS\_PORT to another number, such as 8010.
- **The microphone button does nothing:** use Chrome or Edge, and allow the microphone from the padlock icon in the address bar.
- **Blank page:** the backend probably isn't running. Check the start.bat window for an error.
- **Logs** are in data\\logs\\jarvis.log inside the JARVIS folder.

More fixes are in [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## For tinkerers: running from source

You need Windows 10 or 11, Python 3.9 or newer, and Node.js 18 or newer.

```
git clone https://github.com/Miekgames/jarvis.git
cd jarvis
start.bat --build
```

On another operating system, install by hand:

```
pip install -r requirements.txt -r requirements-voice.txt
python -m playwright install chromium
python start.py --build
```
