import { useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';

/**
 * 3.0 (the owner's list 74): the wake-up alarm ringing. Good morning, the weather and the day (JARVIS also says
 * them from the PC's speakers), the song if Spotify is playing it, else a soft chime from this page -- and
 * Snooze (9 minutes) and I'm up. Saying "snooze" or "I'm up" does the same.
 */

interface Ring { time: string; lines: string[]; song: { playing: boolean; song?: string; why?: string }; chime: boolean;
  snooze_min: number; spoken: boolean }

function chime(audio: AudioContext) {
  const start = audio.currentTime;
  [523.25, 659.25, 783.99].forEach((freq, i) => {          // C, E, G: soft, rising
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.type = 'sine';
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0, start + i * 0.35);
    gain.gain.linearRampToValueAtTime(0.18, start + i * 0.35 + 0.05);
    gain.gain.exponentialRampToValueAtTime(0.001, start + i * 0.35 + 1.4);
    osc.connect(gain).connect(audio.destination);
    osc.start(start + i * 0.35);
    osc.stop(start + i * 0.35 + 1.5);
  });
}

export function WakeCard() {
  const [ring, setRing] = useState<Ring | null>(null);
  const [note, setNote] = useState('');
  const [muted, setMuted] = useState(false);
  const audio = useRef<AudioContext | null>(null);

  useEffect(() => {
    const rang = (event: Event) => {
      const next = (event as CustomEvent<Ring>).detail;
      if (next && Array.isArray(next.lines)) { setRing(next); setNote(''); }
    };
    const stopped = (event: Event) => {
      const detail = (event as CustomEvent<{ snoozed_until?: string }>).detail;
      setRing(null);
      if (detail?.snoozed_until) setNote(`Snoozed till ${detail.snoozed_until}.`);
    };
    window.addEventListener('jarvis:wake', rang);
    window.addEventListener('jarvis:wake-stop', stopped);
    return () => {
      window.removeEventListener('jarvis:wake', rang);
      window.removeEventListener('jarvis:wake-stop', stopped);
    };
  }, []);

  useEffect(() => {                                   // the PC's speaker is off: this page says good morning
    if (!ring || ring.spoken || !('speechSynthesis' in window)) return undefined;
    const words = new SpeechSynthesisUtterance(ring.lines.join(' '));
    window.speechSynthesis.speak(words);
    return () => window.speechSynthesis.cancel();
  }, [ring]);

  useEffect(() => {
    if (!ring?.chime) return undefined;
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) { setMuted(true); return undefined; }
    audio.current = audio.current ?? new Ctx();
    const ctx = audio.current;
    let timer = 0;
    void ctx.resume().catch(() => undefined).finally(() => {
      if (ctx.state !== 'running') { setMuted(true); return; }
      setMuted(false);
      chime(ctx);
      timer = window.setInterval(() => chime(ctx), 4000);
    });
    return () => window.clearInterval(timer);
  }, [ring]);

  useEffect(() => {
    if (!note) return undefined;
    const timer = window.setTimeout(() => setNote(''), 15_000);
    return () => window.clearTimeout(timer);
  }, [note]);

  const act = async (what: 'snooze' | 'stop') => {
    try {
      await api.post(`/alarm/${what}`, {});
      if (what === 'stop') setRing(null);
    } catch (error) {
      setNote((error as Error).message || 'That didn’t work.');
    }
  };

  if (!ring) {
    return note ? <div className="wake wake--note" role="status">{note}</div> : null;
  }
  return (
    <section className="wake" role="alertdialog" aria-label="Wake-up alarm">
      <div className="wake__time">{ring.time}</div>
      {ring.lines.map((line) => <p key={line} className="wake__line">{line}</p>)}
      <p className="wake__song">
        {ring.song.playing ? `Playing ${ring.song.song} on Spotify.` : ring.song.why}
        {ring.chime && muted ? ' This page wasn’t allowed to play sound, so there’s no chime.' : ''}
      </p>
      {note && <p className="wake__song">{note}</p>}
      <div className="wake__actions">
        <button type="button" className="mini-action" onClick={() => void act('snooze')}>Snooze {ring.snooze_min} min</button>
        <button type="button" className="mini-action mini-action--on" onClick={() => void act('stop')}>I’m up</button>
      </div>
    </section>
  );
}
