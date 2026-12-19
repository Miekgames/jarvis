import { useCallback, useEffect, useRef, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { atNow, isOld, isOver, shouldAsk } from '../../../lib/nowPlaying';
import { useStore } from '../../../state/store';
import { said } from '../../../state/widgets';
import { useTick } from '../hooks';

interface Playing { name: string; by: string; playing: boolean; device: string; at: number; length: number }
interface Spotify {
  available: boolean; connected: boolean;
  limited: { used_up: boolean; until_ms: number } | null;
  playing: Playing | null; problem: string;
}

/**
 * What's on Spotify. It asks when it comes up, when a button is pressed, after JARVIS changes the music, once when
 * the song should be over and when the page comes back into view (lib/nowPlaying.ts). Never on a timer, so it doesn't
 * use up the Spotify app's allowance. If that last ask didn't bring a new song, it says this one is over.
 */
export function MusicWidget(_props: KindProps) {
  const [state, setState] = useState<Spotify | null>(null);
  const [heard, setHeard] = useState(0);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const changes = useStore((s) => s.musicVersion);

  const load = useCallback(async () => {
    try {
      setState(await api.get<Spotify>('/spotify'));
      setHeard(Date.now());
      setProblem('');
    } catch (error) {
      setProblem(said(error));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  // Spotify takes a moment to say what the new song is.
  useEffect(() => {
    if (!changes) return;
    const timer = window.setTimeout(() => void load(), 1200);
    return () => window.clearTimeout(timer);
  }, [changes, load]);

  const song = state?.playing ?? null;
  const now = useTick(!!song?.playing);

  // The song should be over: what's on now? Asked once for each song, by itself.
  const asked = useRef(0);
  const ask = shouldAsk(song, heard, now, asked.current, !document.hidden);
  useEffect(() => {
    if (!ask) return;
    asked.current = Date.now();
    void load();
  }, [ask, load]);
  // Back in view after a while: the next song may be on by now.
  useEffect(() => {
    const back = () => {
      if (document.hidden || !isOld(Math.max(heard, asked.current), Date.now())) return;
      asked.current = Date.now();
      void load();
    };
    document.addEventListener('visibilitychange', back);
    return () => document.removeEventListener('visibilitychange', back);
  }, [heard, load]);

  const press = async (action: string) => {
    setBusy(true);
    try {
      await api.post('/spotify/control', { action });       // then "music.changed" asks what's on
    } catch (error) {
      setProblem(said(error));
    } finally {
      setBusy(false);
    }
  };
  const again = <button className="w-link" onClick={() => void load()}>Check again</button>;

  if (problem) return <div className="w-empty">{problem} {again}</div>;
  if (!state) return <p className="w-empty">Looking…</p>;
  if (!state.available || !state.connected) return <p className="w-empty">Spotify isn’t connected. Say “connect Spotify”.</p>;
  if (state.limited) {
    return (
      <p className="w-empty">
        Spotify isn’t taking requests from JARVIS right now. It can try again at{' '}
        {new Date(state.limited.until_ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.
      </p>
    );
  }
  if (!song) return <div className="w-empty">{state.problem || 'Nothing is playing on Spotify.'} {again}</div>;

  const at = atNow(song, heard, now);
  const over = isOver(song, heard, now);
  return (
    <div className="w-music">
      <div className="w-music__name">{song.name}</div>
      <div className="w-music__by">
        {over ? <>That song is over. {again}</> : <>{song.by}{!song.playing && ' · paused'}</>}
      </div>
      <div className="w-music__track"><span style={{ width: `${song.length ? Math.min(100, (at / song.length) * 100) : 0}%` }} /></div>
      <div className="w-music__buttons">
        <button disabled={busy} onClick={() => void press('previous')} aria-label="Previous song">⏮</button>
        <button disabled={busy} onClick={() => void press(song.playing ? 'pause' : 'resume')}
                aria-label={song.playing ? 'Pause' : 'Play'}>{song.playing ? '⏸' : '▶'}</button>
        <button disabled={busy} onClick={() => void press('next')} aria-label="Next song">⏭</button>
      </div>
    </div>
  );
}
