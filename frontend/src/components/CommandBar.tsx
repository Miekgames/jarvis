import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';
import { useStore } from '../state/store';
import { claimUtterance, speakerLease } from '../lib/leader';
import { loadDraft, recallList, rememberSent, saveDraft } from '../lib/recall';
import { showing } from '../lib/showing';
import { FOLLOW_UPS_IN_A_ROW, speakable, voice, wantsAnswer } from '../lib/voice';
import { canRecord, endsTalk, isHandheld, listenOnce, releaseMicrophone, secureOrWhy, transcribe, wakeAudio, waitForBargeIn } from '../lib/talk';
import { matchWakeWord } from '../lib/wakeword';
import { holdRecoveryCode, recoveryCodeIn } from '../lib/recovery';

// 3.0 (85): the line that starts a reading out loud (read_aloud_tools.py); it's never spoken itself.
const isReadingNote = (text: string) => /^📖 Reading /u.test(text.trim());

/**
 * The command interface: text, voice, push-to-talk and wake word, in a shell
 * that sits inside the particle environment rather than looking like a form.
 */
/** How long after a trigger to ignore further matches of the same utterance. */
const WAKE_COOLDOWN_MS = 2500;

/** How long after ORION stops speaking to distrust the microphone.
 *  Recognition delivers buffered audio late, so the tail of a spoken reply
 *  can arrive as a "new" transcript a second after the speakers go quiet. */
const ECHO_WINDOW_MS = 1800;

/** More triggers than this inside the window means something is feeding the
 *  microphone, not that you said the wake word five times. */
const RUNAWAY_LIMIT = 4;
const RUNAWAY_WINDOW_MS = 20000;

/**
 * Does this transcript look like ORION hearing its own last reply?
 *
 * Compared word-by-word rather than as a substring: recognition of speech
 * played through speakers is lossy, so the transcript is never an exact match
 * for what was said. A high overlap of distinctive words is the usable signal.
 */
function echoesOwnSpeech(transcript: string, spoken: string): boolean {
  if (!spoken || !transcript) return false;
  const words = (text: string) =>
    text.toLowerCase().replace(/[^\w\s]/g, ' ').split(/\s+/).filter((w) => w.length > 3);

  const heard = words(transcript);
  if (heard.length < 3) return false;          // too short to judge
  const said = new Set(words(spoken));
  if (!said.size) return false;

  const shared = heard.filter((word) => said.has(word)).length;
  return shared / heard.length >= 0.6;
}

/**
 * A short rising two-tone chirp, so you know the wake word registered without
 * having to watch the screen. Synthesised rather than loaded: no asset, no
 * network, and it cannot fail to decode.
 */
function cue() {
  try {
    const Ctx = window.AudioContext ?? (window as any).webkitAudioContext;
    if (!Ctx) return;
    const context = new Ctx();
    const gain = context.createGain();
    gain.connect(context.destination);
    gain.gain.setValueAtTime(0.0001, context.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.09, context.currentTime + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.22);

    const tone = context.createOscillator();
    tone.type = 'sine';
    tone.frequency.setValueAtTime(660, context.currentTime);
    tone.frequency.linearRampToValueAtTime(990, context.currentTime + 0.18);
    tone.connect(gain);
    tone.start();
    tone.stop(context.currentTime + 0.24);
    tone.onended = () => void context.close();
  } catch {
    /* audio is a courtesy — never let it break the wake word */
  }
}

export function CommandBar() {
  // Whatever was half-typed when the page was closed or reloaded -- ORION
  // restarting reloads the page, and losing a long message to that is
  // exactly the kind of small cruelty an interface should not commit.
  const [text, setTextState] = useState(loadDraft);
  const setText = useCallback((value: string) => {
    setTextState(value);
    saveDraft(value);
  }, []);
  // Stepping back through earlier messages with ↑ / ↓, like a terminal.
  // -1 means "not recalling"; `draftRef` is what ↓ returns to at the end.
  const recallRef = useRef(-1);
  const draftRef = useRef('');
  const [interim, setInterim] = useState('');
  const [listening, setListening] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const wakeRef = useRef(false);
  // Interim results repeat for the same utterance, so a trigger has to be
  // rate-limited or one "Orion, open X" fires several times.
  const lastTriggerRef = useRef(0);
  const recentTriggersRef = useRef<number[]>([]);
  // Whether the last thing the user sent was spoken rather than typed.
  const lastInputWasSpokenRef = useRef(false);
  // Lets the onEnd closure retry without startListening depending on itself.
  const startListeningRef = useRef<
    ((continuous?: boolean, isRetry?: boolean) => Promise<void>) | null>(null);
  // Serialises wake-word start/stop so overlapping effect runs cannot fight.
  const syncRef = useRef<Promise<void>>(Promise.resolve());
  // Identifies one run of the browser fallback loop, so a superseded run
  // cannot keep listening alongside its replacement.
  const generationRef = useRef(0);

  const send = useStore((s) => s.send);
  const sendPhoto = useStore((s) => s.sendPhoto);
  const photoInputRef = useRef<HTMLInputElement | null>(null);

  // A photo, picked or pasted: what's typed in the box is the question about it.
  const attach = useCallback((file: File | null | undefined) => {
    if (!file || !file.type.startsWith('image/')) return;
    const question = text;
    setText('');
    void sendPhoto(file, question);
  }, [sendPhoto, text]);
  const busy = useStore((s) => s.busy);
  const setState = useStore((s) => s.setState);
  const setAmplitude = useStore((s) => s.setAmplitude);
  const settings = useStore((s) => s.settings);
  const utterances = useStore((s) => s.utterances);
  const sleeping = useStore((s) => s.sleeping);
  const hotword = useStore((s) => s.hotword);

  const voiceSettings = settings.voice ?? {};
  const shortcuts = settings.shortcuts ?? {};
  const voiceEnabled = voiceSettings.enabled !== false;
  /** Have settings actually arrived? Until they do, `wake_word_enabled` is
   *  undefined, which is not the same as false -- acting on it stops a
   *  detector the backend started on purpose. */
  const settingsReady = Object.keys(settings).length > 0;
  const wakeWanted = voiceEnabled && !!voiceSettings.wake_word_enabled && !sleeping;

  /** Is the local keyword spotter the thing currently listening for the wake
   *  word? If so the browser fallback must stay out of the way entirely. */
  const localWakeActive = !!hotword?.running && hotword.phase !== 'failed';

  /** Is this screen on the PC ORION runs on? On a phone, the PC's microphone is somewhere else entirely:
   *  its button used to open the one on the desk, and nothing said to the phone was heard. */
  const atPc = hotword?.here ?? /^(?:localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname);

  const atPcRef = useRef(atPc);
  atPcRef.current = atPc;

  /** Is the backend also capturing and transcribing the command itself? */
  const localCommands = atPc && localWakeActive && !!hotword?.local_commands;

  // -- particle amplitude comes from the real audio ------------------------
  useEffect(() => {
    voice.setAmplitudeCallback((level) => setAmplitude(level));
    return () => voice.setAmplitudeCallback(null);
  }, [setAmplitude]);

  // -- only one tab owns the speakers ---------------------------------------
  // Spoken replies are broadcast to every page, so without a lease three open
  // tabs answer out loud in chorus.
  useEffect(() => { speakerLease.start(); }, []);

  // -- one place decides whether ORION speaks ------------------------------
  //
  // There used to be three. A reply could reach all of them -- the new
  // utterance, the broadcast of the same message, and the automation
  // channel -- and only one of the three checked whether this tab owned the
  // speakers. With a few tabs open that is a room full of assistants all
  // answering at once, in whatever voice each had resolved.
  //
  // Everything that wants speech now goes through `say`, which is the single
  // gate: voice on, awake, this tab holds the lease, and not the same line
  // twice.
  const lastSaidRef = useRef<{ text: string; at: number }>({ text: '', at: 0 });
  // Listening for the answer when a reply ends with a question (2.1). With the PC's microphone the backend
  // does it; with only this browser's, this page does -- after the whole reply was read out, at most three
  // times in a row, and only when it was spoken to.
  const followUpsRef = useRef(0);
  // The phone's way of listening (record here, ORION writes it down): set once `talk` exists, below.
  const talkRef = useRef<((once?: boolean) => Promise<void>) | null>(null);
  // 3.0: camera mode's question about what was pointed at wants an answer though it was a tap, not words, and its
  // last sentence ("If so, I can look it up.") isn't a question. The store says which line; it's kept a moment.
  const answerWantedRef = useRef<{ text: string; at: number }>({ text: '', at: 0 });
  useEffect(() => {
    const wanted = (event: Event) => {
      answerWantedRef.current = { text: speakable(String((event as CustomEvent).detail ?? '')), at: Date.now() };
    };
    window.addEventListener('orion:answer-wanted', wanted);
    return () => window.removeEventListener('orion:answer-wanted', wanted);
  }, []);
  const say = useCallback((text: string, reply = false) => {
    if (!voiceEnabled || sleeping) return;
    if (!speakerLease.shouldSpeak) return;

    const clean = speakable(text);
    if (!clean.trim()) return;

    // The same line arriving by two routes within a moment is one reply, not
    // two. (The controller guards this as well; doing it here keeps the
    // second request from ever reaching it.)
    const now = Date.now();
    if (clean === lastSaidRef.current.text && now - lastSaidRef.current.at < 4000) return;
    lastSaidRef.current = { text: clean, at: now };

    // And nobody else is already saying it. The lease should have settled
    // this, but a lease can be briefly wrong -- two tabs claiming in the same
    // instant, or one opened while another was mid-reply -- and the cost of
    // being wrong is the chorus this is here to stop.
    if (!claimUtterance(clean)) return;

    void voice.speak(clean, {
      engine: voiceSettings.tts_engine === 'browser' ? 'browser' : 'edge',
      voice: voiceSettings.voice,
      rate: voiceSettings.rate ?? 1,
    }).then((spoken) => {
      if (!spoken) return;              // 3.0: cut short or replaced by a newer line: nothing to answer
      const wanted = answerWantedRef.current.text === clean && Date.now() - answerWantedRef.current.at < 60_000;
      if (wanted) answerWantedRef.current = { text: '', at: 0 };
      if ((!reply && !wanted) || localCommands || voice.lastSpeakInterrupted
          || (!lastInputWasSpokenRef.current && !wanted)) return;
      if (voiceSettings.follow_up === false || (!wanted && !wantsAnswer(clean))
          || followUpsRef.current >= FOLLOW_UPS_IN_A_ROW) {
        followUpsRef.current = 0;
        return;
      }
      followUpsRef.current += 1;
      // The same way the microphone button listens here: the browser's own speech recognition at the PC,
      // otherwise (a phone, or a browser without it) recording that ORION writes down (2.1).
      window.setTimeout(() => {
        if (atPcRef.current && voice.recognitionSupported) void startListeningRef.current?.(false);
        else void talkRef.current?.(true);
      }, 400);
    });
  }, [voiceEnabled, sleeping, voiceSettings.tts_engine, voiceSettings.voice,
      voiceSettings.rate, voiceSettings.follow_up, localCommands]);

  // -- speak new ORION replies, but only to spoken input -------------------
  //
  // Answer in the mode you were addressed in: type and you get text back,
  // speak and you get speech back. Reading every typed reply aloud is the
  // fastest way to make an assistant something you turn off.
  const spokenRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const last = utterances[utterances.length - 1];
    if (!last || last.role !== 'orion' || last.streaming || last.error) return;
    if (spokenRef.current.has(last.id) || !last.text.trim()) return;

    // Marked either way, so a later re-render cannot speak it belatedly.
    spokenRef.current.add(last.id);
    // "Tell me more" brought the long answer to read: it's never spoken.
    if (!lastInputWasSpokenRef.current || last.quiet) return;
    // 3.0 (85): "Reading X out loud" -- the reading itself is the answer; saying this line would cut it off.
    if (isReadingNote(last.text)) return;
    say(last.text, true);
  }, [utterances, say]);

  // -- "read it to me" (3.0, 85): a page read out in parts, so it starts at once ------------------------------
  //
  // Each part is its own short request to the voice. Pressing stop, Esc, or saying "Orion" stops the part
  // being said, and the rest isn't read. A newer reading replaces this one.
  const readingRef = useRef(0);
  useEffect(() => {
    const onRead = (event: Event) => {
      const parts = ((event as CustomEvent<{ parts?: string[] }>).detail?.parts ?? [])
        .map((part) => speakable(String(part))).filter((part) => part.trim());
      if (!parts.length) return;
      if (!voiceEnabled) {
        useStore.getState().notify('Voice replies are off on this screen, so I can\'t read it out loud. Turn them on in Settings → Voice.');
        return;
      }
      if (sleeping || !speakerLease.shouldSpeak) return;
      const mine = ++readingRef.current;
      void (async () => {
        for (const part of parts) {
          if (mine !== readingRef.current) return;
          await voice.speak(part, {
            engine: voiceSettings.tts_engine === 'browser' ? 'browser' : 'edge',
            voice: voiceSettings.voice,
            rate: voiceSettings.rate ?? 1,
          });
          if (voice.lastSpeakInterrupted) return;
        }
      })();
    };
    window.addEventListener('orion:read-aloud', onRead);
    return () => window.removeEventListener('orion:read-aloud', onRead);
  }, [voiceEnabled, sleeping, voiceSettings.tts_engine, voiceSettings.voice, voiceSettings.rate]);

  // -- automations, schedules, and replies the backend produced -------------
  //
  // `orion:speak` is an automation asking for something to be said.
  // `orion:spoke` is a reply to a spoken command that the backend ran, so it
  // did not come through this tab's own stream.
  useEffect(() => {
    const onAutomation = (event: Event) => {
      const detail = (event as CustomEvent<string>).detail;
      if (detail) say(detail);
    };
    const onReply = (event: Event) => {
      if (!lastInputWasSpokenRef.current) return;
      const detail = (event as CustomEvent<string>).detail;
      if (detail && !isReadingNote(detail)) say(detail, true);
    };
    window.addEventListener('orion:speak', onAutomation);
    // Speaking up unasked: away from the PC only a phone says it, not an ORION page left open on the desk.
    const onAnnounce = (event: Event) => {
      const detail = (event as CustomEvent<{ text: string; pcToo: boolean }>).detail;
      if (detail?.text && (detail.pcToo || !atPcRef.current)) say(detail.text);
    };
    window.addEventListener('orion:announce', onAnnounce);
    const onCompose = (event: Event) => {
      const wanted = String((event as CustomEvent).detail ?? '');
      setText(wanted);
      window.setTimeout(() => {
        const box = inputRef.current;
        if (box) { box.focus(); box.setSelectionRange(wanted.length, wanted.length); }
      }, 0);
    };
    window.addEventListener('orion:compose', onCompose);
    window.addEventListener('orion:spoke', onReply);
    return () => {
      window.removeEventListener('orion:speak', onAutomation);
      window.removeEventListener('orion:announce', onAnnounce);
      window.removeEventListener('orion:compose', onCompose);
      window.removeEventListener('orion:spoke', onReply);
    };
  }, [say]);

  // ======================================================================
  const submit = useCallback(
    (value: string, source = 'text') => {
      const trimmed = value.trim();
      if (!trimmed) return;
      // A recovery code is never sent as a chat message: the Security screen takes it instead.
      const code = recoveryCodeIn(trimmed);
      if (code && source === 'text') {
        holdRecoveryCode(code);
        setText('');
        useStore.setState({ panel: 'security' });
        return;
      }
      // Decides whether the reply is spoken. Recorded at submit time rather
      // than read later, because by the time the answer arrives the input
      // field has been cleared and the source is gone.
      lastInputWasSpokenRef.current = source === 'voice' || source === 'wake_word';
      rememberSent(trimmed);
      recallRef.current = -1;
      setText('');
      setInterim('');
      void send(trimmed, source);
    },
    [send, setText],
  );

  /** ↑ and ↓ in the message box: step through what was asked before. */
  const recall = useCallback((step: -1 | 1, current: string): boolean => {
    const asked = useStore.getState().utterances
      .filter((u) => u.role === 'user').map((u) => u.text);
    // Show mode: only what was asked since it came on, not the owner's earlier messages.
    const list = showing(useStore.getState().settings) ? [...new Set(asked)] : recallList(asked);
    if (!list.length) return false;

    let index = recallRef.current;
    if (index === -1) {
      // Only start recalling from an empty box, so ↑ never throws away
      // something being written.
      if (step === 1 || current.trim()) return false;
      draftRef.current = current;
      index = list.length;
    }
    index += step;
    if (index < 0) index = 0;
    if (index >= list.length) {
      recallRef.current = -1;
      setText(draftRef.current);
      return true;
    }
    recallRef.current = index;
    setText(list[index]);
    return true;
  }, [setText]);

  const startListening = useCallback(
    async (continuous = false, isRetry = false) => {
      const notify = useStore.getState().notify;
      const openedAt = Date.now();
      let heardAnything = false;

      // Prefer the backend's microphone.
      //
      // The browser records through whatever input Chrome considers the
      // default, which is not necessarily one that works -- on this machine
      // 25 of 26 inputs, the default among them, return silence. The backend
      // has already measured which device carries audio and is holding it
      // open, so pressing the button should use that, exactly as the wake
      // word does. Falling back to the browser if it declines.
      if (localCommands && !isRetry) {
        try {
          await api.post('/voice/listen', {});
          lastInputWasSpokenRef.current = true;
          setListening(true);
          setState('listening');
          return;
        } catch (error) {
          // A 409 means "not available, use the browser" -- expected, not a
          // failure worth showing. Anything else is worth saying.
          const message = (error as Error).message ?? '';
          if (!message.includes('409')) console.warn('[voice] local capture declined:', message);
        }
      }

      if (!voice.recognitionSupported) {
        notify('Speech recognition needs Chrome or Edge. Text input works everywhere.');
        return;
      }

      // Ask for the microphone explicitly first. Recognition on its own fails
      // silently when permission is blocked, which looks like "nothing happens".
      const microphone = await voice.checkMicrophone();
      if (!microphone.ok) {
        notify(microphone.detail ?? 'The microphone is unavailable.');
        return;
      }

      // Interrupting ORION mid-sentence is expected behaviour, not an error.
      if (voice.isSpeaking) voice.stopSpeaking();

      const started = voice.startListening(
        (transcript, final) => {
          heardAnything = true;
          if (final) {
            setInterim('');
            submit(transcript, 'voice');
          } else {
            setInterim(transcript);
          }
        },
        () => {
          // A session that dies in under a second and a half without hearing
          // anything did not time out -- something took the microphone. Try
          // once more rather than dropping the user back to standby with no
          // explanation. Exactly once: a retry loop would be worse than the
          // bug it is covering.
          if (!heardAnything && !isRetry && Date.now() - openedAt < 1500) {
            window.setTimeout(() => void startListeningRef.current?.(continuous, true), 180);
            return;
          }
          setListening(false);
          setInterim('');
          if (useStore.getState().state === 'listening') setState('idle');
        },
        continuous,
        'command',
        (message) => {
          notify(message);
          setListening(false);
          setInterim('');
          setState('idle');
        },
      );
      if (started) {
        setListening(true);
        setState('listening');
      } else if (voice.lastError) {
        notify(voice.lastError);
      }
    },
    [setState, submit, localCommands],
  );

  // Keep the ref pointing at the current callback.
  useEffect(() => { startListeningRef.current = startListening; }, [startListening]);

  const stopListening = useCallback(() => {
    voice.stopListening();
    setListening(false);
    setInterim('');
    setState('idle');
  }, [setState]);

  // -- talk mode: a spoken conversation, in any browser ----------------------
  //
  // Records you, has ORION's own Whisper write it down, speaks the reply,
  // then listens again -- until you say "that's all", stay quiet twice, or
  // tap the button. This is what makes voice work on a phone, where the
  // browser's own recognition is missing.
  const [talking, setTalking] = useState(false);
  const talkingRef = useRef(false);
  const onceRef = useRef(false);          // one thing said, not a conversation
  const finishedRef = useRef(false);      // they tapped again: that's all of it
  const stopTalking = useCallback(() => {
    talkingRef.current = false;
    onceRef.current = false;
    setTalking(false);
    setListening(false);
    releaseMicrophone();
    if (useStore.getState().state === 'listening') setState('idle');
  }, [setState]);

  const talk = useCallback(async (once = false) => {
    const notify = useStore.getState().notify;
    const why = secureOrWhy();
    if (why) { notify(why); return; }
    if (!canRecord()) {
      notify('This browser can’t record audio. Type instead, or use Discord voice messages.');
      return;
    }
    wakeAudio();                            // in the tap itself, or an iPhone never lets it run
    if (voice.isSpeaking) voice.stopSpeaking();
    talkingRef.current = true;
    onceRef.current = once;
    finishedRef.current = false;
    setTalking(!once);
    if (once) setListening(true);
    let quiet = 0;
    let barged = false;
    try {
      while (talkingRef.current) {
        setState('listening');
        setInterim('Listening…');
        const audio = await listenOnce({
          onLevel: setAmplitude, stopped: () => !talkingRef.current, primed: barged,
          finished: () => once && finishedRef.current,
          onNoMeter: () => setInterim(once ? 'Listening… tap the microphone when you’re done' : 'Listening…'),
        });
        barged = false;
        if (!talkingRef.current) break;
        if (!audio) {
          setInterim('');
          quiet += 1;
          if (once) notify('I didn’t hear anything. Tap the microphone and try again.');
          if (once || quiet >= 2) break;            // nobody's talking: stop holding the mic
          continue;
        }
        quiet = 0;
        if (once) setListening(false);
        setInterim('Writing it down…');
        setState('thinking');
        const words = await transcribe(audio);
        setInterim('');
        if (!words) {
          if (!once) continue;
          notify('I couldn’t make out any words. Try again, a little closer.');
          break;
        }
        if (endsTalk(words)) { say('Okay.'); break; }
        submit(words, 'voice');
        if (once) break;
        // Wait for the answer, and for it to be spoken, before listening again -- unless
        // they talk over it (2.0): then it stops speaking and listens to them at once.
        const asked = Date.now();
        let watching = false;
        await new Promise<void>((resolve) => {
          let done = false;
          const finish = () => { if (!done) { done = true; resolve(); } };
          const check = () => {
            if (done) return;
            const s = useStore.getState();
            const answered = s.state !== 'thinking' && s.state !== 'working' && !voice.isSpeaking
              && Date.now() - asked > 1500;
            if (!talkingRef.current || answered || Date.now() - asked > 120000) { finish(); return; }
            const interruptible = (useStore.getState().settings.voice ?? {}).interruptible !== false;
            if (interruptible && voice.isSpeaking && !watching) {
              watching = true;
              void waitForBargeIn({ speaking: () => voice.isSpeaking && !done,
                                    stopped: () => !talkingRef.current })
                .then((spoke) => {
                  watching = false;
                  if (spoke && !done) { voice.stopSpeaking(); barged = true; finish(); }
                })
                .catch(() => { watching = false; });
            }
            window.setTimeout(check, 250);
          };
          window.setTimeout(check, 800);
        });
        if (!barged) await new Promise((r) => window.setTimeout(r, 350));   // let the speakers go quiet
      }
    } catch (error) {
      const name = (error as Error).name;
      notify(name === 'NotAllowedError'
        ? (isHandheld()
          ? 'The microphone is blocked for ORION. Allow it in the phone’s settings (on an iPhone: Settings → Apps → Safari → Microphone), then try again.'
          : 'The microphone is blocked for this page. Allow it in the browser’s site settings.')
        : `Talk mode stopped: ${(error as Error).message}`);
    } finally {
      setInterim('');
      stopTalking();
    }
  }, [setState, setAmplitude, submit, say, stopTalking]);

  useEffect(() => { talkRef.current = talk; }, [talk]);

  const toggleListening = useCallback(() => {
    if (talkingRef.current) {
      if (onceRef.current) finishedRef.current = true;          // "that's all": send it
      else stopTalking();
      return;
    }
    if (listening) stopListening();
    // Not at the PC (a phone), or no speech recognition and the PC isn't listening for us: record here
    // and let ORION's own Whisper write it down. An iPhone says it has speech recognition, but a
    // home-screen app's doesn't work.
    else if (!atPc || (!voice.recognitionSupported && !localCommands)) void talk(true);
    else void startListening(false);
  }, [listening, startListening, stopListening, localCommands, atPc, talk, stopTalking]);

  // "Continue on my computer": the conversation arrives here; say so, then listen.
  useEffect(() => {
    const onHandoff = (event: Event) => {
      const line = String((event as CustomEvent).detail ?? '');
      lastInputWasSpokenRef.current = true;
      if (line) say(line);
      window.setTimeout(() => {
        if (localCommands || (atPc && voice.recognitionSupported)) void startListeningRef.current?.(false);
        else void talk(true);
      }, line ? 1800 : 200);
    };
    window.addEventListener('orion:handoff', onHandoff);
    return () => window.removeEventListener('orion:handoff', onHandoff);
  }, [say, talk, localCommands, atPc]);

  // -- keep the local engine in step with the setting ------------------------
  //
  // The switch in Settings is the single source of truth: turning it on starts
  // the detector, turning it off stops capturing. Sleep stops it too — an
  // assistant that is asleep must not be holding the microphone open.
  useEffect(() => {
    if (!settingsReady) return;
    const { refreshHotword, startHotword, stopHotword } = useStore.getState();
    let cancelled = false;

    // Serialised. React runs effects twice in development, and two
    // overlapping syncs produce a start/stop/stop/start churn that leaves a
    // couple of seconds where nothing is listening.
    syncRef.current = syncRef.current.then(async () => {
      const status = await refreshHotword();
      if (cancelled || !status?.available) return;
      if (wakeWanted && !status.running && !status.held) await startHotword();   // a pause is kept
      else if (!wakeWanted && status.running) await stopHotword();
    }).catch(() => { /* reported by the actions themselves */ });

    return () => { cancelled = true; };
  }, [wakeWanted, settingsReady]);

  // While it is meant to be listening, poll its status. This is what makes the
  // level meter live and what turns "open but deaf" from an invisible failure
  // into something the interface can state out loud.
  useEffect(() => {
    if (!wakeWanted) return;
    const refresh = useStore.getState().refreshHotword;
    const timer = window.setInterval(() => { void refresh(); }, 2000);
    return () => window.clearInterval(timer);
  }, [wakeWanted]);

  // -- wake word, local engine ----------------------------------------------
  //
  // The backend runs a real keyword spotter (openWakeWord) against the
  // microphone directly. It fires this event; the page's only job is to open a
  // command session, exactly as if the microphone button had been pressed.
  // Nothing is transcribed or recorded until that session opens.
  useEffect(() => {
    const onWake = (event: Event) => {
      if (!voiceEnabled || sleeping || !atPc) return;      // said at the PC: not to this phone
      const detail = (event as CustomEvent<{ interrupted?: boolean; pc_speaks?: boolean; follow_up?: boolean }>)
        .detail ?? {};
      // The PC is listening for the answer to the question it just asked: it starts the moment the reply
      // ends, so neither the echo window nor the cooldown applies.
      if (detail.follow_up) {
        if (localCommands) {
          setListening(true);
          setState('listening');
        }
        return;
      }
      followUpsRef.current = 0;

      // Interrupting a reply.
      //
      // This used to stop the reply and then stop, full stop -- so saying
      // the wake word over the top silenced ORION and left it waiting for
      // nothing. Cutting it off is only half of what you meant: the other
      // half is that it should now be listening.
      //
      // The backend decides whether a detection during playback is really
      // you or ORION hearing its own voice, because it knows what is coming
      // out of the speakers. Here we simply act on the verdict.
      const speaking = voice.isSpeaking;
      if (speaking) voice.stopSpeaking();

      // The echo window exists to ignore the tail of a reply arriving late.
      // A detection the backend has already judged to be an interruption is
      // exactly the case it must not swallow.
      if (!speaking && !detail.interrupted
          && Date.now() - voice.lastSpokeEndedAt < ECHO_WINDOW_MS) return;

      const now = Date.now();
      if (now - lastTriggerRef.current < WAKE_COOLDOWN_MS) return;
      lastTriggerRef.current = now;

      // The PC chimes and answers out loud itself; a tab doing it too doubles it.
      if (speakerLease.shouldSpeak && !detail.pc_speaks) cue();
      if (localCommands) {
        // The backend is already recording the sentence on the device it
        // knows works. Opening a browser session too would record the same
        // words twice, on two microphones, and submit whichever finished
        // first. Just show that it is listening.
        setListening(true);
        setState('listening');
        return;
      }
      void startListening(false);
    };

    // The backend can also ask for silence directly -- it notices the
    // interruption a moment before the wake event is handled here, and a tab
    // that is not the one speaking still needs to know.
    const onSilence = () => voice.stopSpeaking();

    window.addEventListener('orion:wakeword', onWake);
    window.addEventListener('orion:silence', onSilence);
    return () => {
      window.removeEventListener('orion:wakeword', onWake);
      window.removeEventListener('orion:silence', onSilence);
    };
  }, [voiceEnabled, sleeping, startListening, localCommands, atPc]);

  // -- the command the backend captured and transcribed ---------------------
  useEffect(() => {
    const onCommand = (event: Event) => {
      if (!voiceEnabled || sleeping || !atPc) return;
      const detail = (event as CustomEvent<{ text: string; problem: string; pc_speaks?: boolean }>).detail;

      setListening(false);
      setInterim('');

      if (!detail?.text) {
        // Woken but nothing usable followed. Say so rather than leaving the
        // interface sitting in a listening state that will never resolve.
        if (useStore.getState().state === 'listening') setState('idle');
        if (detail?.problem) useStore.getState().notify(`Wake word: ${detail.problem}.`);
        return;
      }

      // The backend runs the command itself, once, and broadcasts the
      // exchange. Submitting it here as well would run it again -- and with
      // several tabs open, once per tab. Only mark that a reply is expected,
      // and that it should be spoken because it was spoken to.
      // ...unless the PC is answering out loud itself.
      lastInputWasSpokenRef.current = !detail.pc_speaks;
      setState('thinking');
    };

    window.addEventListener('orion:wakecommand', onCommand);
    return () => window.removeEventListener('orion:wakecommand', onCommand);
  }, [voiceEnabled, sleeping, submit, setState, atPc]);

  // -- wake word, browser fallback ------------------------------------------
  //
  // Only runs when the local engine is not available. Two wake words on one
  // microphone handle the same utterance twice and fight over the device, so
  // this is deliberately exclusive rather than belt-and-braces.
  useEffect(() => {
    const setWakeStatus = useStore.getState().setWakeStatus;
    if (localWakeActive) {
      wakeRef.current = false;
      return;
    }

    if (!voiceEnabled || !voiceSettings.wake_word_enabled || sleeping) {
      wakeRef.current = false;
      setWakeStatus({
        phase: 'off', heard: '',
        detail: sleeping ? 'Asleep — the sleep screen listens instead.'
              : !voiceEnabled ? 'Voice is switched off in Settings.'
              : 'Turn on Settings → Voice → Wake word.',
      });
      return;
    }
    if (!atPc && isHandheld()) {
      wakeRef.current = false;
      setWakeStatus({ phase: 'off', heard: '', detail: 'The wake word is heard at the PC. Here, tap the microphone.' });
      return;
    }
    if (!voice.recognitionSupported) {
      setWakeStatus({
        phase: 'failed',
        detail: 'This browser has no speech recognition. Chrome or Edge is required.',
      });
      return;
    }
    if (wakeRef.current) return;

    wakeRef.current = true;
    // A generation token. React runs effects twice in development: mount,
    // clean up, mount. Both runs await the microphone check, both resolve, and
    // both then start a loop -- two loops on one recognition object, each
    // aborting the other's session on every restart, forever. The symptom is a
    // wake word that is "running" and never hears anything. The ref alone
    // cannot catch it, because cleanup clears it before the second run reads
    // it; only an identity check can.
    generationRef.current += 1;
    const generation = generationRef.current;
    const current = () => wakeRef.current && generationRef.current === generation;

    setWakeStatus({ phase: 'starting', detail: 'Checking the microphone…', heard: '' });

    const wakeWord = settings.wake_word ?? 'orion';
    let backoff = 700;
    const timers: number[] = [];
    const later = (fn: () => void, ms: number) => {
      timers.push(window.setTimeout(() => { if (current()) fn(); }, ms));
    };

    const listen = () => {
      if (!current()) return;
      // Never grab the microphone while a command session owns it — that was
      // the bug that made push-to-talk cut out whenever the wake word was on.
      if (voice.mode === 'command') {
        later(listen, 1200);
        return;
      }

      const started = voice.startListening(
        (transcript, final) => {
          // Show what was heard either way, so "it isn't working" becomes a
          // question you can actually answer by looking at the screen.
          setWakeStatus({ heard: transcript });

          // Ignore our own voice. ORION says its own name often enough that
          // without this it can trigger itself through the speakers — and
          // tolerant matching makes that more likely, not less.
          //
          // Three guards, because one is not enough: recognition buffers
          // audio, so a transcript of the reply arrives *after* speaking has
          // finished. Without the echo window and the overlap check, ORION
          // hears its own answer, treats it as a new command, and talks to
          // itself indefinitely.
          if (voice.isSpeaking) return;
          if (Date.now() - voice.lastSpokeEndedAt < ECHO_WINDOW_MS) return;
          if (echoesOwnSpeech(transcript, voice.lastSpokenText)) return;

          const match = matchWakeWord(transcript, wakeWord);
          if (!match.hit) return;

          // Fire on an interim result once the wake word is clearly there.
          // Chrome can sit on a final result for a second or two, which reads
          // as "it didn't hear me" and makes people repeat themselves. The
          // cooldown is what makes this safe: interim results arrive
          // repeatedly for the same utterance.
          const now = Date.now();
          if (now - lastTriggerRef.current < WAKE_COOLDOWN_MS) return;

          // Runaway guard. If the wake word fires repeatedly in a short
          // window, something is feeding the microphone — speakers, a second
          // tab, a stuck recogniser. Stop and say so, rather than letting
          // ORION submit commands in a loop.
          recentTriggersRef.current = recentTriggersRef.current
            .filter((at) => now - at < RUNAWAY_WINDOW_MS)
            .concat(now);
          if (recentTriggersRef.current.length > RUNAWAY_LIMIT) {
            wakeRef.current = false;
            generationRef.current += 1;
            voice.stopListening();
            setWakeStatus({
              phase: 'failed',
              detail: `The wake word fired ${RUNAWAY_LIMIT + 1} times in `
                    + `${RUNAWAY_WINDOW_MS / 1000}s, which usually means the microphone is `
                    + 'picking up the speakers. Stopped. Use headphones, lower the volume, '
                    + 'or turn the wake word off and on again.',
            });
            useStore.getState().notify('Wake word stopped — it was triggering itself.');
            return;
          }
          // A bare wake word is only acted on once finalised — mid-utterance
          // it is indistinguishable from the start of "Orion, do X".
          if (!final && match.rest.length <= 2) return;
          lastTriggerRef.current = now;

          voice.stopListening();
          setWakeStatus({ phase: 'triggered', lastTrigger: now });
          cue();

          if (match.rest.length > 2) {
            // "orion, what's my CPU" — one utterance, one command.
            // 'voice', not 'wake_word': the backend reserves that source for
            // commands it ran itself, and refuses it from a client so that a
            // stale page cannot resurrect the duplicate-submission bug. This
            // path is the browser fallback actually submitting speech.
            submit(match.rest, 'voice');
          } else {
            // Just the wake word. Open a command session and listen for what
            // comes next, rather than silently discarding it — that omission
            // was why saying "Orion" on its own appeared to do nothing.
            // Non-continuous: it submits one command, then the wake loop resumes.
            void startListening(false);
          }
        },
        () => {
          // Recognition drops out every minute or so by design; restart it.
          later(listen, backoff);
        },
        true,
        'wake',
        (message) => {
          // A permanent failure (permission, no device) must stop the loop and
          // tell the user, not spin silently forever.
          wakeRef.current = false;
          setWakeStatus({ phase: 'failed', detail: message });
          useStore.getState().notify(`Wake word off — ${message}`);
        },
      );

      if (started) {
        backoff = 700;
        setWakeStatus({ phase: 'armed', detail: '' });
      } else {
        // Back off rather than hammering the API.
        backoff = Math.min(backoff * 2, 15000);
        later(listen, backoff);
      }
    };

    // Confirm the microphone once up front so a blocked permission surfaces
    // immediately instead of after a minute of silence.
    void voice.checkMicrophone().then((microphone) => {
      if (!current()) return;
      if (!microphone.ok) {
        wakeRef.current = false;
        setWakeStatus({ phase: 'failed', detail: microphone.detail ?? 'Microphone unavailable.' });
        useStore.getState().notify(`Wake word off — ${microphone.detail}`);
        return;
      }
      listen();
    });

    return () => {
      wakeRef.current = false;
      timers.forEach(window.clearTimeout);
      if (voice.mode === 'wake') voice.stopListening();
      setWakeStatus({ phase: 'off', detail: '', heard: '' });
    };
  }, [voiceEnabled, voiceSettings.wake_word_enabled, sleeping, settings.wake_word, submit,
      startListening, localWakeActive, atPc]);

  // -- keyboard shortcuts ---------------------------------------------------
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const combo = comboOf(event);

      if (combo === (shortcuts.command_bar ?? 'ctrl+space')) {
        event.preventDefault();
        inputRef.current?.focus();
        return;
      }
      if (combo === (shortcuts.push_to_talk ?? 'ctrl+shift+space')) {
        event.preventDefault();
        toggleListening();
        return;
      }
      if (event.key === 'Escape') {
        // 3.0: Esc also stops what ORION is thinking about or doing (not just the talking).
        const { busy: thinking, state: now, works } = useStore.getState();
        if (thinking || now === 'thinking' || now === 'working' || works.some((w) => w.state === 'active')) {
          void useStore.getState().stopNow();
        }
        if (voice.isSpeaking) voice.stopSpeaking();
        if (listening) stopListening();
        inputRef.current?.blur();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [shortcuts.command_bar, shortcuts.push_to_talk, toggleListening, listening, stopListening]);

  // ======================================================================
  const displayed = interim || text;
  const fieldState = useStore((s) => s.state);
  const jobsGoing = useStore((s) => s.works.some((w) => w.state === 'active'));
  const stopNow = useStore((s) => s.stopNow);
  const working = busy || fieldState === 'thinking' || fieldState === 'working' || jobsGoing;

  return (
    <div className="command">
      <form
        className={`command__shell ${listening ? 'command__shell--listening' : ''}`}
        onSubmit={(event) => {
          event.preventDefault();
          submit(text);
        }}
      >
        <span className={`command__icon ${busy ? 'command__icon--busy' : ''}`} aria-hidden="true">
          {busy ? <Spinner /> : <Chevron />}
        </span>

        <input
          ref={inputRef}
          className="command__input"
          value={displayed}
          onChange={(event) => {
            // Editing a recalled message makes it a new one: ↑ from here
            // would otherwise replace the edit.
            recallRef.current = -1;
            setText(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
            if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
              if (recall(event.key === 'ArrowUp' ? -1 : 1, text)) event.preventDefault();
            }
          }}
          onPaste={(event) => {
            const file = Array.from(event.clipboardData?.files ?? []).find((f) => f.type.startsWith('image/'));
            if (file) { event.preventDefault(); attach(file); }
          }}
          placeholder={listening ? 'Listening…' : 'Ask ORION anything… (/help)'}
          aria-label="Ask ORION anything"
          autoComplete="off"
          spellCheck={false}
          disabled={!!interim}
        />

        {working ? (
          // 3.0: while ORION is thinking or doing something, this stops it (and the talking), wherever it started.
          <button
            type="button"
            className="command__icon command__stop"
            onClick={() => void stopNow()}
            title="Stop (Esc)"
            aria-label="Stop what ORION is doing"
          >
            <StopIcon />
          </button>
        ) : voice.isSpeaking && (
          <button
            type="button"
            className="command__icon"
            onClick={() => voice.stopSpeaking()}
            title="Stop speaking (Esc)"
            aria-label="Stop speaking"
          >
            <StopIcon />
          </button>
        )}

        <button
          type="button"
          className={`command__icon ${listening ? 'command__icon--active' : ''}`}
          onClick={toggleListening}
          title={listening ? 'Stop listening' : 'Speak to ORION'}
          aria-label={listening ? 'Stop listening' : 'Speak to ORION'}
        >
          <MicIcon />
        </button>

        <input ref={photoInputRef} type="file" accept="image/*" hidden
               onChange={(event) => { attach(event.target.files?.[0]); event.target.value = ''; }} />
        <button
          type="button"
          className="command__icon"
          onClick={() => photoInputRef.current?.click()}
          title="Send ORION a photo (type your question first, or it describes it)"
          aria-label="Send a photo"
        >
          <CameraIcon />
        </button>

        <button
          type="button"
          className={`command__icon ${talking ? 'command__icon--active' : ''}`}
          onClick={() => (talking ? stopTalking() : void talk(false))}
          title={talking ? 'End the conversation' : 'Talk mode: a hands-free conversation (works on phones)'}
          aria-label={talking ? 'End the conversation' : 'Talk mode'}
        >
          <TalkIcon />
        </button>
      </form>

      <div className="command__hint">
        <kbd>{formatCombo(shortcuts.command_bar ?? 'ctrl+space')}</kbd> focus
        {'  ·  '}
        <kbd>{formatCombo(shortcuts.push_to_talk ?? 'ctrl+shift+space')}</kbd> talk
        {'  ·  '}
        <kbd>Esc</kbd> interrupt
        {'  ·  '}
        <kbd>↑</kbd> earlier messages
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
function comboOf(event: KeyboardEvent): string {
  const parts: string[] = [];
  if (event.ctrlKey) parts.push('ctrl');
  if (event.altKey) parts.push('alt');
  if (event.shiftKey) parts.push('shift');
  if (event.metaKey) parts.push('meta');
  const key = event.key === ' ' ? 'space' : event.key.toLowerCase();
  if (!['control', 'alt', 'shift', 'meta'].includes(key)) parts.push(key);
  return parts.join('+');
}

function formatCombo(combo: string): string {
  return combo
    .split('+')
    .map((part) => (part === 'space' ? 'Space' : part.charAt(0).toUpperCase() + part.slice(1)))
    .join(' + ');
}

const Chevron = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
       strokeLinecap="round" strokeLinejoin="round">
    <polyline points="9 18 15 12 9 6" />
  </svg>
);

const MicIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
       strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z" />
    <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
    <line x1="12" y1="19" x2="12" y2="23" />
  </svg>
);

const CameraIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
       strokeLinecap="round" strokeLinejoin="round">
    <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z" />
    <circle cx="12" cy="13" r="4" />
  </svg>
);

const TalkIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
       strokeLinecap="round" strokeLinejoin="round">
    <path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 8.6 8.6 0 0 1-3.8-.9L3 21l1.9-5.2A8.4 8.4 0 1 1 21 11.5z" />
    <line x1="9" y1="10" x2="9" y2="13" /><line x1="12" y1="8.5" x2="12" y2="14.5" />
    <line x1="15" y1="10" x2="15" y2="13" />
  </svg>
);

const StopIcon = () => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor">
    <rect x="5" y="5" width="14" height="14" rx="2.5" />
  </svg>
);

const Spinner = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
       strokeLinecap="round">
    <path d="M12 3a9 9 0 1 0 9 9">
      <animateTransform attributeName="transform" type="rotate" from="0 12 12" to="360 12 12"
                        dur="0.9s" repeatCount="indefinite" />
    </path>
  </svg>
);
