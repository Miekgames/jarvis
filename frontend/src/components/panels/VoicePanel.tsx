import { useCallback, useEffect, useState } from 'react';

import { api } from '../../lib/api';
import { useStore } from '../../state/store';
import { play, saveSoundSettings, soundSettings } from '../../lib/sounds';

/**
 * What the microphone has heard.
 *
 * An always-on microphone should be able to show its work. Everything here
 * was already being recorded -- a detection writes its confidence, a
 * transcription writes the text -- but it sat scattered through a general
 * activity feed among schedule ticks and health checks, which is no use to
 * someone asking the only two questions that matter: is it listening to me,
 * and what does it think I said?
 *
 * No audio is stored anywhere, and this does not change that. It is a record
 * of decisions, not a recording.
 */

interface VoiceEvent {
  kind: 'detection' | 'command';
  ts: string;
  score: number | null;
  device: string;
  model: string;
  heard: string | null;
}

export function VoicePanel() {
  const [events, setEvents] = useState<VoiceEvent[] | null>(null);
  const [error, setError] = useState('');
  const hotword = useStore((s) => s.hotword);
  const wake = useStore((s) => s.wakeStatus);
  const send = useStore((s) => s.send);

  const load = useCallback(async () => {
    try {
      const result = await api.get<{ events: VoiceEvent[] }>('/voice/log?limit=50');
      setEvents(result.events);
      setError('');
    } catch (exc) {
      setError((exc as Error).message);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // Refresh when something is actually heard, rather than polling: the
  // detection already arrives over the websocket.
  useEffect(() => {
    const onHeard = () => { window.setTimeout(() => void load(), 2500); };
    window.addEventListener('orion:wakeword', onHeard);
    return () => window.removeEventListener('orion:wakeword', onHeard);
  }, [load]);

  const listening = hotword?.running && hotword.phase !== 'failed';

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">Right now</div>
        <div className="control control--stack">
          <div className="control__label">
            <span className={`wake-dot wake-dot--${
              wake.phase === 'armed' || wake.phase === 'triggered' ? 'ok'
                : wake.phase === 'failed' ? 'bad'
                : wake.phase === 'silent' ? 'warn' : 'idle'}`} />
            {listening ? 'Listening' : 'Not listening'}
          </div>
          <div className="control__help">
            {hotword?.detail || wake.detail || 'The wake word is switched off.'}
          </div>
          {listening && (
            <div className="control__help control__help--mono">
              {hotword?.device?.name}
              {hotword?.detections != null && ` · ${hotword.detections} this session`}
              {hotword?.local_commands ? ' · transcribing here' : ' · browser microphone'}
            </div>
          )}
        </div>
      </div>

      <ListeningControls />
      <SpeakingUp />

      <div className="panel__section">
        <div className="panel__section-title">Heard</div>
        <p className="panel__note">
          Every time the wake word fired, and what was transcribed next. No audio is
          kept — this is a record of decisions, not a recording.
        </p>

        {error && <div className="control__help control__help--bad">{error}</div>}
        {events === null && !error && <div className="control__help">Loading…</div>}
        {events?.length === 0 && (
          <div className="control__help">
            Nothing yet. Say “hey {useStore.getState().settings?.wake_word ?? 'orion'}”
            and it will appear here.
          </div>
        )}

        <div className="heard">
          {events?.map((event, i) => (
            <div className="heard__row" key={`${event.ts}-${i}`}>
              <span className="heard__time">{clock(event.ts)}</span>
              <span className={`heard__score ${confidenceTone(event.score)}`}>
                {event.score == null ? 'BUTTON' : `${Math.round(event.score * 100)}%`}
              </span>
              {event.heard
                ? (
                  <button
                    className="heard__text heard__text--again"
                    title="Run this again"
                    onClick={() => void send(event.heard as string, 'text')}
                  >
                    {event.heard}
                  </button>
                )
                : <span className="heard__text heard__text--empty">nothing followed</span>}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------
function clock(ts: string): string {
  const date = new Date(ts);
  return Number.isNaN(date.getTime())
    ? '--:--'
    : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

/** Low-confidence detections are the interesting ones: they are where a
 *  false trigger or a near-miss shows up. */
function confidenceTone(score: number | null): string {
  if (score == null) return 'heard__score--none';
  if (score < 0.75) return 'heard__score--low';
  return '';
}

// ---------------------------------------------------------------------------
/**
 * Listening controls (2.0): pause the wake word (the microphone is let go), let it
 * wait by itself during calls and games, speak over ORION in talk mode, and the
 * owner's own words it has been taught. Every switch is a real setting; the pause
 * is the real detector stopping.
 */
/**
 * Speaking up by itself (services/announcer.py): an important email arriving, a meeting 15 minutes away, and
 * proactive mode (3.0): work finishing, an OK it's waiting for, homework due tomorrow, low disk space, security.
 * Each switch is the real "announce" setting the backend reads before saying anything.
 */
const ANNOUNCE_DEFAULTS = { on: true, mail: true, calendar: true, work: true, waiting: true, due: true, pc: true,
                            security: true, weather: true, dj: true, details: true, quiet_from: '22:30', quiet_to: '07:30' };
type AnnounceField = 'on' | 'mail' | 'calendar' | 'work' | 'waiting' | 'due' | 'pc' | 'security' | 'weather' | 'dj' | 'details';

function SpeakingUp() {
  const stored = useStore((s) => s.settings.announce ?? {}) as Record<string, any>;
  const updateSetting = useStore((s) => s.updateSetting);
  const announce = { ...ANNOUNCE_DEFAULTS, ...stored };
  const flip = (field: string) => void updateSetting('announce', { ...announce, [field]: !announce[field as keyof typeof announce] });
  const row = (field: AnnounceField, label: string, disabled = false) => (
    <label className="plugin__switch">
      <button className={`switch ${announce[field] ? 'switch--on' : ''}`} role="switch" disabled={disabled}
              aria-checked={!!announce[field]} onClick={() => flip(field)} />
      <span>{label}</span>
    </label>
  );
  return (
    <div className="panel__section">
      <div className="panel__section-title">Proactive mode: speaking up by itself</div>
      <div className="control control--stack">
        <div className="control__help">
          {announce.on
            ? "I say these out loud as they happen: from the PC's speakers when you're at it, otherwise this app "
              + "on your phone if it's open. Never in a call, a game, something full screen or a focus session, "
              + `and not between ${announce.quiet_from} and ${announce.quiet_to}. `
              + "They still show as notifications either way."
            : 'Off: these only show as notifications, and an OK I\'m waiting for stays on its card.'}
        </div>
        <div className="plugin__switches">
          {row('on', 'Speak up without being asked')}
          {row('mail', 'When an important email comes in', !announce.on)}
          {row('calendar', 'When a meeting is 15 minutes away', !announce.on)}
          {row('details', 'Say who an email is from and what it\'s about', !announce.on || !announce.mail)}
          {row('work', 'When research, a project or a task you asked for is done', !announce.on)}
          {row('waiting', 'When I\'m waiting for your OK', !announce.on)}
          {row('due', 'When homework is due tomorrow (from your school mail)', !announce.on)}
          {row('pc', 'When the PC is running out of space', !announce.on)}
          {row('security', 'When I stop something dangerous', !announce.on)}
          {row('weather', 'When a weather warning comes in for your city', !announce.on)}
          {row('dj', 'As the DJ, every few songs', !announce.on)}
        </div>
      </div>
    </div>
  );
}

function ListeningControls() {
  const hotword = useStore((s) => s.hotword);
  const voice = useStore((s) => s.settings.voice ?? {}) as Record<string, any>;
  const updateSetting = useStore((s) => s.updateSetting);
  const refresh = useStore((s) => s.refreshHotword);
  const [words, setWords] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  useEffect(() => {
    void api.get<{ words: string[] }>('/voice/vocabulary').then((r) => setWords(r.words)).catch(() => setWords([]));
  }, []);

  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setNote('');
    try { await work(); setNote(done); } catch (error) { setNote((error as Error).message); }
    finally { setBusy(false); void refresh(); }
  };
  const flip = (field: string) => void updateSetting('voice', { ...voice, [field]: voice[field] === false });
  const on = (field: string) => voice[field] !== false;

  return (
    <div className="panel__section">
      <div className="panel__section-title">Listening controls</div>
      <div className="control control--stack">
        <div className="control__help">
          {hotword?.held
            ? `Paused${hotword.held_until && hotword.held_until !== 'until you say'
                ? ` until ${new Date(hotword.held_until).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
                : ' until you say'}. The microphone is off.`
            : hotword?.auto_paused
              ? `Waiting by itself: you're ${hotword.auto_paused}. It listens again when that ends.`
              : hotword?.running ? 'Listening for the wake word.' : 'The wake word is off.'}
        </div>
        <div className="mail-foot">
          {hotword?.held ? (
            <button className="btn" disabled={busy}
                    onClick={() => void act(() => api.post('/voice/hotword/release', {}), 'Listening again.')}>
              Start listening again
            </button>
          ) : (
            <>
              {[30, 60].map((m) => (
                <button key={m} className="btn" disabled={busy || !hotword?.running}
                        onClick={() => void act(() => api.post('/voice/hotword/hold', { minutes: m }),
                                                `Paused for ${m === 60 ? 'an hour' : `${m} minutes`}.`)}>
                  Pause {m === 60 ? '1 hour' : `${m} min`}
                </button>
              ))}
              <button className="btn" disabled={busy || !hotword?.running}
                      onClick={() => void act(() => api.post('/voice/hotword/hold', {}), 'Paused until you say.')}>
                Pause until I say
              </button>
            </>
          )}
        </div>
        <div className="plugin__switches">
          <label className="plugin__switch">
            <button className={`switch ${on('wake_quiet') ? 'switch--on' : ''}`} role="switch"
                    aria-checked={on('wake_quiet')} onClick={() => flip('wake_quiet')} />
            <span>Hear my name when you say it quietly or from across the room</span>
          </label>
          <label className="plugin__switch">
            <button className={`switch ${on('auto_pause_calls') ? 'switch--on' : ''}`} role="switch"
                    aria-checked={on('auto_pause_calls')} onClick={() => flip('auto_pause_calls')} />
            <span>Wait during calls (Discord, Zoom, Teams…)</span>
          </label>
          <label className="plugin__switch">
            <button className={`switch ${on('auto_pause_games') ? 'switch--on' : ''}`} role="switch"
                    aria-checked={on('auto_pause_games')} onClick={() => flip('auto_pause_games')} />
            <span>Wait while a game is running</span>
          </label>
          <label className="plugin__switch">
            <button className={`switch ${on('interruptible') ? 'switch--on' : ''}`} role="switch"
                    aria-checked={on('interruptible')} onClick={() => flip('interruptible')} />
            <span>In talk mode, speaking over me stops my reply</span>
          </label>
          <label className="plugin__switch">
            <button className={`switch ${on('follow_up') ? 'switch--on' : ''}`} role="switch"
                    aria-checked={on('follow_up')} onClick={() => flip('follow_up')} />
            <span>When I ask you a question, listen for the answer</span>
          </label>
        </div>
        <SoundControls />
        <div className="control__help">
          Words I listen out for (your projects, checklists and countdowns, so speech recognition spells them right):{' '}
          {words === null ? '…' : words.length ? words.join(', ') : 'none yet.'}
        </div>
        {note && <div className="control__help">{note}</div>}
      </div>
    </div>
  );
}


/** 3.0: sound effects and the ambient bed, for this screen (a phone and the PC can differ). */
function SoundControls() {
  const [sounds, setSounds] = useState(soundSettings);
  const change = (next: Partial<typeof sounds>) => setSounds(saveSoundSettings(next));
  return (
    <div className="plugin__switches">
      <label className="plugin__switch">
        <button className={`switch ${sounds.effects ? 'switch--on' : ''}`} role="switch" aria-checked={sounds.effects}
                onClick={() => { change({ effects: !sounds.effects }); if (!sounds.effects) window.setTimeout(() => play('swoosh'), 50); }} />
        <span>Sound effects on this screen (a soft swoosh for notices, a pop for replies, a chime when a task is done)</span>
      </label>
      <label className="plugin__switch">
        <button className={`switch ${sounds.ambient ? 'switch--on' : ''}`} role="switch" aria-checked={sounds.ambient}
                onClick={() => change({ ambient: !sounds.ambient })} />
        <span>Ambient sound on this screen (a quiet low hum; it steps aside when I listen or talk)</span>
      </label>
      <label className="control__help">
        Sound volume{' '}
        <input type="range" min={0} max={1} step={0.05} value={sounds.volume} aria-label="Sound volume"
               onChange={(event) => change({ volume: Number(event.target.value) })}
               onPointerUp={() => play('pop')} />
      </label>
    </div>
  );
}
