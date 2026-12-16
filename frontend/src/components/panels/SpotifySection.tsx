import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Spotify on screen (2.1): what's playing and where, back / pause / next, the volume and shuffle -- the
 * same tools as saying it. While Spotify isn't taking requests from JARVIS's app it says so, and when it can
 * try again, and JARVIS doesn't ask Spotify before then. Spotify is asked when this opens or a button is
 * pressed, never on a timer, so it doesn't use up the app's allowance.
 */
interface Playing {
  name: string; by: string; album: string; kind: string; playing: boolean; device: string;
  volume: number | null; can_change_volume: boolean; shuffle: boolean; at: number; length: number;
}
interface SpotifyState {
  available: boolean;
  connected: boolean;
  limited: { used_up: boolean; until_ms: number; wait: string } | null;
  playing: Playing | null;
  problem: string;
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

export function SpotifySection() {
  const [state, setState] = useState<SpotifyState | null>(null);
  const [busy, setBusy] = useState(false);
  const [volume, setVolume] = useState<number | null>(null);
  const [note, setNote] = useState('');
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    try {
      const loaded = await api.get<SpotifyState>('/spotify');
      setState(loaded);
      setVolume(loaded.playing?.volume ?? null);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const act = async (send: () => Promise<{ said?: string }>) => {
    setBusy(true);
    setProblem('');
    setNote('');
    try {
      setNote((await send()).said ?? '');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy(false);
      void load();
    }
  };

  if (state && !state.available) return null;
  const now = state?.playing;
  const held = state?.limited;

  return (
    <div className="panel__section">
      <div className="panel__section-title">Spotify</div>
      {!state && !problem && <div className="control__help">Loading…</div>}
      {state && !state.connected && (
        <div className="control__help">Not connected. Say “connect Spotify” to sign in.</div>
      )}
      {held && (
        <div className="control__help control__help--warn" role="status">
          {held.used_up
            ? 'Your Spotify app has used up its Spotify allowance for now, so Spotify isn’t taking requests from it.'
            : 'Spotify asked JARVIS to slow down.'}{' '}
          It can try again at {new Date(held.until_ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
          {held.wait ? ` (in about ${held.wait})` : ''}. JARVIS won’t ask Spotify before then.
        </div>
      )}
      {state?.connected && !held && (
        <>
          {now ? (
            <div className="control__help">
              {now.playing ? 'Playing' : 'Paused on'} <strong>{now.name}</strong>{now.by ? ` by ${now.by}` : ''}
              {now.device ? ` on ${now.device}` : ''}{now.length ? ` · ${clock(now.at)} of ${clock(now.length)}` : ''}
            </div>
          ) : !state.problem && <div className="control__help">Nothing is playing on Spotify right now.</div>}
          {now && (
            <>
              <div className="checklist__actions">
                <button className="btn btn--small" disabled={busy} aria-label="Previous song"
                        onClick={() => void act(() => api.post('/spotify/control', { action: 'previous' }))}>⏮</button>
                <button className="btn btn--small" disabled={busy} aria-label={now.playing ? 'Pause' : 'Play'}
                        onClick={() => void act(() => api.post('/spotify/control',
                          { action: now.playing ? 'pause' : 'resume' }))}>{now.playing ? '⏸' : '▶'}</button>
                <button className="btn btn--small" disabled={busy} aria-label="Next song"
                        onClick={() => void act(() => api.post('/spotify/control', { action: 'next' }))}>⏭</button>
              </div>
              {now.can_change_volume && volume !== null && (
                <label className="control">
                  <span className="control__label">Volume {volume}%</span>
                  <input type="range" min={0} max={100} step={5} value={volume} disabled={busy}
                         aria-label="Spotify volume"
                         onChange={(event) => setVolume(Number(event.target.value))}
                         onPointerUp={() => void act(() => api.put('/spotify/volume', { level: volume }))}
                         onKeyUp={() => void act(() => api.put('/spotify/volume', { level: volume }))} />
                </label>
              )}
              {!now.can_change_volume && (
                <div className="control__help">Spotify can’t change the volume on {now.device || 'this device'}.</div>
              )}
              <label className="plugin__switch">
                <button className={`switch ${now.shuffle ? 'switch--on' : ''}`} role="switch" disabled={busy}
                        aria-checked={now.shuffle}
                        onClick={() => void act(() => api.put('/spotify/shuffle', { on: !now.shuffle }))} />
                <span>Shuffle</span>
              </label>
            </>
          )}
          {state.problem && <div className="control__help control__help--warn">{state.problem}</div>}
        </>
      )}
      <button className="mini-action" disabled={busy} onClick={() => void load()}>refresh</button>
      {note && <div className="control__help" role="status">{note}</div>}
      {problem && <div className="control__help control__help--warn">{problem}</div>}
    </div>
  );
}
