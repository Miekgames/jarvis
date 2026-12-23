import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';

import { api } from '../lib/api';
import { handTracker, type Hands } from '../lib/hands';
import { DWELL_MS, layout, rememberDesk, START, step, type DeskItem, type DeskState, type Landmark } from '../lib/desk';
import { useStore } from '../state/store';
import { chosenCamera } from './TopBar';

/**
 * 3.0 the virtual desk (idea 53): its own button on a PC's top bar, beside camera mode's.
 *
 * While it's on, this PC screen's camera watches for a hand, and nothing happens until a pinch. Then a circle of
 * the owner's choices opens round the hand; moving the hand onto one and resting there picks it, which is the same
 * as saying its words (lib/desk.ts has the rules). The tracking is MediaPipe Hands, run here in the browser from
 * JARVIS's own copy of its code and model: no picture or hand position leaves this screen, and MediaPipe's usage
 * reports to Google are switched off (vite.config.ts, and lib/hands.ts).
 *
 * The “Music” choice (its words are MUSIC_SAY) brings up a floating music player instead of saying anything: the
 * song on Spotify, and the next pinch opens its own circle -- Back, Play or Pause, Next, Done -- pressed by Spotify's
 * own controls (/spotify/control), the same as the Now playing widget's buttons.
 *
 * A sign shows the whole time the camera is on; clicking it turns the desk off. The camera is let go when the desk
 * is turned off, when the page is hidden, and when JARVIS sleeps (this isn't on screen then).
 */
const EVERY_MS = 66;          // about 15 looks a second
const RADIUS = 118;           // the ring, in pixels
const PRETEND_MS = 400;

type Status = 'starting' | 'watching' | 'problem';

export const MUSIC_SAY = 'music controls';
const MUSIC_RING: DeskItem[] = [
  { label: 'Back', say: 'desk-music:previous' },
  { label: 'Play / Pause', say: 'desk-music:toggle' },
  { label: 'Next', say: 'desk-music:next' },
  { label: 'Done', say: 'desk-music:done' },
];
interface Song { name: string; by: string; playing: boolean }
interface SpotifyNow { available: boolean; connected: boolean; playing: Song | null; problem: string }

function why(error: unknown): string {
  const name = (error as { name?: string })?.name ?? '';
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'the browser wasn’t allowed to use the camera';
  if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'no camera was found';
  if (name === 'NotReadableError' || name === 'AbortError') return 'the camera is busy in another app';
  return (error as Error)?.message || 'the camera didn’t start';
}

export function VirtualDesk() {
  const on = useStore((s) => s.deskOn);
  const menu = useStore((s) => s.deskMenu);
  const send = useStore((s) => s.send);
  const [hidden, setHidden] = useState(() => document.hidden);
  const [source, setSource] = useState(chosenCamera());
  const [status, setStatus] = useState<Status>('starting');
  const [problem, setProblem] = useState('');
  const [view, setView] = useState<DeskState>(START);
  const [flash, setFlash] = useState('');
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const stateRef = useRef<DeskState>(START);
  const menuRef = useRef<DeskItem[]>([]);
  const pretend = useRef<{ hand: Landmark[] | null; until: number } | null>(null);
  const [music, setMusic] = useState(false);
  const [song, setSong] = useState<Song | null>(null);
  const [musicSaid, setMusicSaid] = useState('');
  const songRef = useRef<Song | null>(null);
  songRef.current = song;
  const items = music ? MUSIC_RING : (menu ?? []);
  menuRef.current = items;

  // What's on Spotify: asked when the player comes up and after each press, never on a timer.
  const loadSong = useCallback(async () => {
    try {
      const now = await api.get<SpotifyNow>('/spotify');
      if (!now.available || !now.connected) { setSong(null); setMusicSaid('Spotify isn’t connected. Say “connect Spotify”.'); return; }
      setSong(now.playing);
      setMusicSaid(now.playing ? '' : (now.problem || 'Nothing is playing on Spotify.'));
    } catch (error) {
      setMusicSaid((error as Error)?.message || 'Spotify didn’t answer.');
    }
  }, []);

  const pressMusic = useCallback(async (say: string) => {
    const what = say.slice('desk-music:'.length);
    if (what === 'done') { setMusic(false); return; }
    const action = what === 'toggle' ? (songRef.current?.playing ? 'pause' : 'resume') : what;
    try {
      await api.post('/spotify/control', { action });
      window.setTimeout(() => void loadSong(), 1200);      // Spotify takes a moment to say what's on
    } catch (error) {
      setMusicSaid((error as Error)?.message || 'Spotify didn’t do that.');
    }
  }, [loadSong]);

  useEffect(() => { if (!on) setMusic(false); }, [on]);  // the player goes when the desk does

  useEffect(() => {
    if (on && menu === null) {
      api.get<{ menu: DeskItem[] }>('/desk').then((d) => useStore.setState({ deskMenu: d.menu })).catch(() => undefined);
    }
  }, [on, menu]);

  useEffect(() => {
    const seen = () => setHidden(document.hidden);
    const picked = (event: Event) => setSource(String((event as CustomEvent).detail ?? ''));
    // Checking the menu without a camera (the tests): a pretend hand, for a moment, in place of what's seen.
    const pretendHand = (event: Event) => {
      pretend.current = { hand: (event as CustomEvent).detail?.hand ?? null, until: performance.now() + PRETEND_MS };
    };
    document.addEventListener('visibilitychange', seen);
    window.addEventListener('jarvis:camera-source', picked);
    window.addEventListener('jarvis:desk-hand', pretendHand);
    return () => {
      document.removeEventListener('visibilitychange', seen);
      window.removeEventListener('jarvis:camera-source', picked);
      window.removeEventListener('jarvis:desk-hand', pretendHand);
    };
  }, []);

  const shut = useCallback(() => {
    stateRef.current = { ...START, seen: stateRef.current.seen };
    setView(stateRef.current);
  }, []);

  const choose = useCallback((item: DeskItem) => {
    setFlash(item.label);
    window.setTimeout(() => setFlash((now) => (now === item.label ? '' : now)), 1400);
    if (item.say.toLowerCase() === MUSIC_SAY) { setMusic(true); void loadSong(); return; }
    if (item.say.startsWith('desk-music:')) { void pressMusic(item.say); return; }
    void send(item.say, 'desk');
  }, [send, loadSong, pressMusic]);
  const chooseRef = useRef(choose);
  chooseRef.current = choose;

  const turnOff = useCallback(() => {
    rememberDesk(false);
    useStore.setState({ deskOn: false });
    api.post('/desk/off', {}).catch(() => undefined);
  }, []);

  // The camera and the tracker: only while the desk is on and this page is on screen.
  useEffect(() => {
    const video = videoRef.current;
    if (!on || hidden || !video) return;
    let stopped = false;
    let stream: MediaStream | null = null;
    let hands: Hands | null = null;
    let frame = 0;
    let last = 0;
    setStatus('starting');
    setProblem('');

    const look = () => {
      if (stopped) return;
      frame = requestAnimationFrame(look);
      const now = performance.now();
      if (now - last < EVERY_MS) return;
      last = now;
      let hand: Landmark[] | null = null;
      const fake = pretend.current;
      if (fake && now < fake.until) hand = fake.hand;
      else if (hands && video.readyState >= 2) {
        try {
          hand = hands.detectForVideo(video, now).landmarks?.[0] ?? null;
        } catch {
          hand = null;
        }
      } else return;
      const before = stateRef.current;
      const next = step(before, { hand, now, w: window.innerWidth, h: window.innerHeight,
                                  n: menuRef.current.length, radius: RADIUS });
      stateRef.current = next;
      if (next.picked >= 0 && menuRef.current[next.picked]) chooseRef.current(menuRef.current[next.picked]);
      if (next.phase !== 'idle' || before.phase !== 'idle') setView(next);
    };

    (async () => {
      try {
        const wanted: MediaTrackConstraints = { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } };
        if (source) wanted.deviceId = { exact: source };
        stream = await navigator.mediaDevices.getUserMedia({ video: wanted, audio: false });
        if (stopped) return;
        video.srcObject = stream;
        await video.play();
        hands = await handTracker();
        if (stopped) return;
        setStatus('watching');
        frame = requestAnimationFrame(look);
      } catch (error) {
        if (stopped) return;
        stream?.getTracks().forEach((track) => track.stop());
        stream = null;
        setStatus('problem');
        setProblem(why(error));
      }
    })();

    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      stream?.getTracks().forEach((track) => track.stop());
      try {
        hands?.close();
      } catch {
        /* already gone */
      }
      video.srcObject = null;
      stateRef.current = START;
      setView(START);
    };
  }, [on, hidden, source]);

  // Escape closes the menu (the desk stays on).
  useEffect(() => {
    if (view.phase !== 'open') return;
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') shut(); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [view.phase, shut]);

  if (!on) return null;
  const spots = layout(items.length, RADIUS);
  const ring = (view.phase === 'open' || view.phase === 'cooling') && view.center;
  const words = status === 'starting' ? 'starting the camera…'
    : status === 'problem' ? problem
    : 'pinch for your menu';

  return (
    <>
      <video ref={videoRef} className="desk-video" muted playsInline aria-hidden="true" />
      <button type="button" className={`desk-sign desk-sign--${status}`} onClick={turnOff}
              title="The camera is on for the virtual desk, and only looked at on this PC. Click to turn it off.">
        <span className="desk-sign__dot" aria-hidden="true" />
        <span>Desk: {words}</span>
        <span className="desk-sign__off">Stop</span>
      </button>
      {ring && view.center && (
        <div className="desk-ring" style={{ left: view.center.x, top: view.center.y }} role="menu" aria-label="Desk menu">
          <div className="desk-ring__middle" aria-hidden="true" />
          {items.map((item, i) => (
            <button key={item.label} type="button" role="menuitem"
                    title={item.say.startsWith('desk-music:') ? `Music: ${item.label}` : `Says “${item.say}”`}
                    className={`desk-ring__item${i === view.hover ? ' desk-ring__item--on' : ''}${
                      view.phase === 'cooling' && i === view.hover ? ' desk-ring__item--picked' : ''}`}
                    style={{ '--x': `${spots[i].x}px`, '--y': `${spots[i].y}px`, '--dwell': `${DWELL_MS}ms`,
                             '--i': i } as CSSProperties}
                    onClick={() => { choose(item); shut(); }}>
              {item.label}
            </button>
          ))}
        </div>
      )}
      {(view.phase === 'pinching' || view.phase === 'open') && view.cursor && (
        <div className={`desk-cursor${view.pinched ? ' desk-cursor--pinched' : ''}`}
             style={{ left: view.cursor.x, top: view.cursor.y }} aria-hidden="true" />
      )}
      {music && (
        <div className={`desk-music${song?.playing ? ' desk-music--on' : ''}`} role="status" aria-label="Music player">
          <span className="desk-music__glow" aria-hidden="true" />
          {song ? (
            <>
              <span className="desk-music__name">{song.name}</span>
              <span className="desk-music__by">{song.by}{!song.playing && ' · paused'}</span>
            </>
          ) : <span className="desk-music__by">{musicSaid || 'Asking Spotify…'}</span>}
          {song && musicSaid && <span className="desk-music__by">{musicSaid}</span>}
          <span className="desk-music__hint">pinch for the controls</span>
        </div>
      )}
      {flash && <div className="desk-flash" role="status">{flash}</div>}
    </>
  );
}
