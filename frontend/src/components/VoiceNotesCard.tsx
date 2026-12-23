import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { canRecord, listenOnce, releaseMicrophone, secureOrWhy } from '../lib/talk';
import { useStore } from '../state/store';

/** 3.0 (the owner's list 28): voice notes. Record (the microphone opens only when it is pressed), Stop, and the
 *  recording goes to the PC, where JARVIS's own Whisper writes it down; it is kept as a note with the recording
 *  beside it. Each one can be played, read here, or deleted (it asks first). Opened by "take a voice note" or
 *  "show my voice notes". */

interface VoiceNote { id: string; title: string; text: string; created_at: string; audio: boolean }

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const today = new Date().toDateString() === d.toDateString();
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  return today ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

function clock(ms: number): string {
  const s = Math.floor(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function VoiceNotesCard() {
  const [open, setOpen] = useState(false);
  const [notes, setNotes] = useState<VoiceNote[]>([]);
  const [recording, setRecording] = useState(false);
  const [saving, setSaving] = useState(false);
  const [started, setStarted] = useState(0);
  const [now, setNow] = useState(0);
  const [level, setLevel] = useState(0);
  const [said, setSaid] = useState('');
  const [playing, setPlaying] = useState('');
  const finish = useRef(false);
  const cancel = useRef(false);

  const load = useCallback(async () => {
    try {
      setNotes((await api.get<{ notes: VoiceNote[] }>('/voice-notes')).notes);
    } catch {
      /* starting, or not signed in: the next change will try again */
    }
  }, []);

  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent).detail ?? {};
      setOpen(detail.open !== false);
      setSaid(detail.record ? 'Press Record when you’re ready.' : '');
      void load();
    };
    const changed = () => { void load(); };
    window.addEventListener('jarvis:voicenotes', opened);
    window.addEventListener('jarvis:voicenotes-changed', changed);
    return () => {
      window.removeEventListener('jarvis:voicenotes', opened);
      window.removeEventListener('jarvis:voicenotes-changed', changed);
    };
  }, [load]);

  useEffect(() => {
    if (!recording) return;
    const tick = window.setInterval(() => setNow(Date.now()), 250);
    return () => window.clearInterval(tick);
  }, [recording]);

  const record = async () => {
    const why = secureOrWhy();
    if (why) { setSaid(why); return; }
    finish.current = false;
    cancel.current = false;
    setRecording(true);
    setStarted(Date.now());
    setNow(Date.now());
    setSaid('Recording — press Stop when you’re done.');
    let audio: Blob | null = null;
    try {
      audio = await listenOnce({
        waitMs: 20000, silenceMs: 600000, maxMs: 600000,
        finished: () => finish.current, stopped: () => cancel.current, onLevel: setLevel,
      });
    } catch {
      setSaid('The microphone couldn’t be opened here.');
    } finally {
      setRecording(false);
      setLevel(0);
      // The microphone goes off again -- unless a conversation by voice is using it.
      if (useStore.getState().state !== 'listening') releaseMicrophone();
    }
    if (cancel.current) { setSaid('Not kept.'); return; }
    if (!audio) { setSaid((s) => (s.startsWith('The microphone') ? s : 'I didn’t hear anything, so nothing was kept.')); return; }
    setSaving(true);
    setSaid('Writing it down on the PC…');
    try {
      const extension = audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm';
      const response = await api.raw('/voice-notes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': `voice.${extension}` },
        body: audio,
      });
      if (!response.ok) throw new Error((await response.text()).slice(0, 200) || 'It couldn’t be kept.');
      const kept = await response.json();
      setSaid(kept.problem ? `Kept the recording, but it wasn’t written down: ${kept.problem}` : `Kept: “${kept.title}”`);
      await load();
    } catch (error) {
      setSaid(error instanceof Error ? error.message : 'It couldn’t be kept.');
    } finally {
      setSaving(false);
    }
  };

  const remove = async (note: VoiceNote) => {
    if (!window.confirm(`Delete the voice note “${note.title}” and its recording? This can’t be undone.`)) return;
    try {
      await api.del(`/voice-notes/${encodeURIComponent(note.id)}`);
      setSaid('Deleted.');
      await load();
    } catch {
      setSaid('That couldn’t be deleted just now.');
    }
  };

  if (!open) return null;
  const why = secureOrWhy();
  return (
    <section className="vnote-card" aria-label="Voice notes">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Voice notes</span>
        <button type="button" className="vnote-card__close" aria-label="Close"
          onClick={() => { if (recording) cancel.current = true; setOpen(false); }}>×</button>
      </div>
      <div className="vnote-card__recorder">
        {!recording ? (
          <button type="button" className="vnote-card__record" disabled={saving || !canRecord() || !!why}
            onClick={() => void record()}>● Record</button>
        ) : (
          <>
            <button type="button" className="vnote-card__record is-on" onClick={() => { finish.current = true; }}>
              ■ Stop
            </button>
            <span className="vnote-card__time">{clock(now - started)}</span>
            <span className="vnote-card__level" style={{ transform: `scaleX(${Math.min(1, 0.08 + level)})` }} aria-hidden />
            <button type="button" className="mini-action" onClick={() => { cancel.current = true; }}>Cancel</button>
          </>
        )}
      </div>
      {(said || why) && <p className="vnote-card__said">{said || why}</p>}
      <ul className="vnote-card__list">
        {notes.length === 0 && <li className="vnote-card__empty">No voice notes yet.</li>}
        {notes.map((note) => (
          <li key={note.id} className="vnote-card__note">
            <div className="vnote-card__row">
              <span className="vnote-card__name">{note.title}</span>
              <span className="vnote-card__when">{when(note.created_at)}</span>
            </div>
            <p className="vnote-card__text">{note.text}</p>
            <div className="vnote-card__buttons">
              {note.audio && (playing === note.id ? (
                <audio className="vnote-card__audio" controls autoPlay preload="none"
                  src={`/api/voice-notes/${encodeURIComponent(note.id)}/audio`} onEnded={() => setPlaying('')} />
              ) : (
                <button type="button" className="mini-action" onClick={() => setPlaying(note.id)}>▶ Play</button>
              ))}
              <button type="button" className="mini-action" onClick={() => void remove(note)}>Delete</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
