import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';

import { api } from '../lib/api';
import { handTracker, type Hands } from '../lib/hands';
import { lightUp } from '../lib/light';
import { cursorOf, DWELL_MS, layout, MOUSE_START, mouseStep, PRESS_MS, rememberDesk, START, step, type DeskItem,
  type DeskState, type Landmark, type MousePhase, type MouseState } from '../lib/desk';
import { forThisScreen } from '../lib/screen';
import { useStore } from '../state/store';
import { chosenCamera } from './TopBar';

/**
 * 3.0 the virtual desk (idea 53): its own button on a PC's top bar, beside camera mode's.
 *
 * While it's on, this PC screen's camera watches for a hand, and nothing happens until it closes. Then a circle of
 * the owner's choices opens round the hand; moving the hand onto one and resting there picks it, which is the same
 * as saying its words (lib/desk.ts has the rules). The tracking is MediaPipe Hands, run here in the browser from
 * JARVIS's own copy of its code and model: no picture or hand position leaves this screen, and MediaPipe's usage
 * reports to Google are switched off (vite.config.ts, and lib/hands.ts).
 *
 * The “Music” choice (its words are MUSIC_SAY) brings up a floating music player instead of saying anything: the
 * song on Spotify, and closing the hand again opens its own circle -- Back, Play or Pause, Next, Done -- pressed by Spotify's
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

/** 3.0 the hand as a cursor (the owner, 2026-12-23: "i move my hand to the camera button and i close my hand ... it
 *  clicks the button. thats just an example though, it can be more"): anything on this screen that clicks. Only this
 *  page: the hand can't reach other apps or windows. */
const CLICKABLE = 'button:not(:disabled), a[href], [role="button"], [role="menuitem"], [role="tab"], [role="switch"], '
  + '[role="checkbox"], [role="option"], input:not([type="hidden"]):not(:disabled), select:not(:disabled), textarea, summary';
const TYPED = 'textarea, select, input:not([type="button"]):not([type="submit"]):not([type="checkbox"]):not([type="radio"])'
  + ':not([type="range"]):not([type="color"]):not([type="file"]):not([type="reset"])';
const names = new WeakMap<Element, string>();
let named = 0;

/** What clicks under a point on the screen, and a name for it that stays the same while it's there. */
function clickableAt(at: { x: number; y: number }): { key: string; el: HTMLElement } | null {
  const el = document.elementFromPoint(at.x, at.y)?.closest<HTMLElement>(CLICKABLE) ?? null;
  if (!el || el.closest('.desk-ring')) return null;                 // the ring is picked by resting, not clicked
  let key = names.get(el);
  if (!key) {
    key = `t${++named}`;
    names.set(el, key);
  }
  return { key, el };
}

/** What a clicked thing is called, for the moment it's shown. */
function nameOf(el: HTMLElement): string {
  const said = (el.getAttribute('aria-label') || el.textContent || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim();
  return said.length > 40 ? `${said.slice(0, 39)}…` : said || 'that';
}

/** Clicked the way a mouse would: a box to type in gets the typing cursor instead. */
function press(el: HTMLElement) {
  el.focus({ preventScroll: true });
  if (!el.matches(TYPED)) el.click();
}

/** A tick every few ms that keeps going while another app covers the page (a worker's timer isn't held back the way
 *  the page's own frames are); a plain timer if a worker can't be made. */
function everyFew(ms: number, run: () => void): { stop: () => void } {
  try {
    const url = URL.createObjectURL(new Blob([`setInterval(() => postMessage(0), ${ms});`], { type: 'text/javascript' }));
    const worker = new Worker(url);
    worker.onmessage = run;
    return { stop: () => { worker.terminate(); URL.revokeObjectURL(url); } };
  } catch {
    const id = window.setInterval(run, ms);
    return { stop: () => window.clearInterval(id) };
  }
}

export function VirtualDesk() {
  const on = useStore((s) => s.deskOn);
  const menu = useStore((s) => s.deskMenu);
  const send = useStore((s) => s.send);
  // 3.0: the hand as the PC's real mouse, in every app (lib/desk.ts mouseStep; services/desk.py moves it).
  const everywhere = useStore((s) => s.deskEverywhere);
  const everywhereRef = useRef(everywhere);
  everywhereRef.current = everywhere;
  const [mousePhase, setMousePhase] = useState<MousePhase>('waiting');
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
  const cursorRef = useRef<HTMLDivElement | null>(null);     // moved by the camera loop, not by re-drawing
  const glowRef = useRef<HTMLDivElement | null>(null);       // round what the cursor is on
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
    if (on) {
      api.get<{ everywhere?: boolean; everywhere_screen?: string }>('/desk')
        .then((d) => useStore.setState({ deskEverywhere: !!d.everywhere && forThisScreen(d.everywhere_screen) }))
        .catch(() => undefined);
    }
  }, [on]);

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

  // The camera and the tracker: only while the desk is on and this page is on screen -- or, with the hand as the
  // mouse, while another app is in front of it too (that's when it's wanted).
  const paused = hidden && !everywhere;
  useEffect(() => {
    const video = videoRef.current;
    if (!on || paused || !video) return;
    let stopped = false;
    let stream: MediaStream | null = null;
    let hands: Hands | null = null;
    let frame = 0;
    let last = 0;
    const light = lightUp();                    // a brightened copy for the tracker when the room is dim
    setStatus('starting');
    setProblem('');

    // Each look. On screen the page's frames call it. With the hand as the mouse a ticker the browser doesn't hold
    // back calls it too, so it carries on while another app or tab covers this page: frames stop then, sometimes
    // while the page still says it's visible. tick() keeps to one look every EVERY_MS whoever calls it.
    const look = () => {
      if (stopped) return;
      frame = requestAnimationFrame(look);
      tick();
    };
    const ticker = everyFew(EVERY_MS, () => { if (!stopped && everywhereRef.current) tick(); });
    let mouse: MouseState = MOUSE_START;
    let sent: { x: number; y: number } | null = null;
    let busy = false;
    const tick = () => {
      const now = performance.now();
      if (now - last < EVERY_MS) return;
      last = now;
      let hand: Landmark[] | null = null;
      let world: Landmark[] | null = null;
      const fake = pretend.current;
      if (fake && now < fake.until) hand = fake.hand;
      else if (hands && video.readyState >= 2) {
        try {
          const found = hands.detectForVideo(light(video, now), now);
          hand = found.landmarks?.[0] ?? null;
          world = found.worldLandmarks?.[0] ?? null;
        } catch {
          hand = null;
        }
      } else return;
      if (everywhereRef.current) {
        const result = mouseStep(mouse, hand, now, world);
        mouse = result.state;
        const to = result.click ?? result.move;
        const far = !!to && (!sent || Math.abs(to.x - sent.x) > 0.0015 || Math.abs(to.y - sent.y) > 0.0015);
        if (to && (result.click || result.engage || (far && !busy))) {
          sent = to;
          busy = true;
          api.post<{ ok?: boolean; paused?: boolean }>('/desk/pointer',
                                                       { x: to.x, y: to.y, click: !!result.click, engage: result.engage })
            .then((answer) => { if (answer?.paused) mouse = { ...MOUSE_START, seen: mouse.seen }; })  // the real mouse moved
            .catch(() => undefined)
            .finally(() => { busy = false; });
        }
        setMousePhase(mouse.phase);
        if (cursorRef.current) cursorRef.current.style.display = 'none';      // the real pointer is the cursor
        if (glowRef.current) glowRef.current.style.display = 'none';
        return;
      }
      const before = stateRef.current;
      const w = window.innerWidth;
      const h = window.innerHeight;
      const at = cursorOf(hand, w, h);
      const under = at && before.phase !== 'open' ? clickableAt(at) : null;
      const next = step(before, { hand, world, now, w, h, n: menuRef.current.length, radius: RADIUS,
                                  target: under?.key ?? null });
      stateRef.current = next;
      if (next.click && under?.key === next.click) {
        const said = `Clicked ${nameOf(under.el)}`;
        setFlash(said);
        window.setTimeout(() => setFlash((shown) => (shown === said ? '' : shown)), 1400);
        press(under.el);
      }
      // The cursor, and the glow round what it's on: moved here rather than re-drawn fifteen times a second.
      const dot = cursorRef.current;
      const showing = !!next.cursor && now - next.seen < 500;     // a missed look or two doesn't make it blink
      if (dot) {
        dot.style.display = showing ? 'block' : 'none';
        if (showing && next.cursor) {
          dot.style.left = `${next.cursor.x}px`;
          dot.style.top = `${next.cursor.y}px`;
        }
        dot.classList.toggle('desk-cursor--gripped', next.gripped);
        dot.classList.toggle('desk-cursor--over', showing && !!under);
        dot.style.setProperty('--press', next.phase === 'pressing' ? String(Math.min(1, (now - next.since) / PRESS_MS)) : '0');
      }
      const glow = glowRef.current;
      if (glow) {
        const box = showing && under ? under.el.getBoundingClientRect() : null;
        glow.style.display = box ? 'block' : 'none';
        if (box) {
          glow.style.left = `${box.left - 4}px`;
          glow.style.top = `${box.top - 4}px`;
          glow.style.width = `${box.width + 8}px`;
          glow.style.height = `${box.height + 8}px`;
        }
      }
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
      ticker.stop();
      stream?.getTracks().forEach((track) => track.stop());
      try {
        hands?.close();
      } catch {
        /* already gone */
      }
      video.srcObject = null;
      if (cursorRef.current) cursorRef.current.style.display = 'none';
      if (glowRef.current) glowRef.current.style.display = 'none';
      stateRef.current = START;
      setView(START);
    };
  }, [on, paused, source]);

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
    : everywhere ? (mousePhase === 'following' || mousePhase === 'pressing'
      ? 'your hand is the mouse: close it to click' : 'hold up an open hand to use it as the mouse')
    : 'close your hand for your menu, or over a button to click it';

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
      {/* The hand's cursor and the glow round what it's on, whenever a hand is seen (the camera loop moves them). */}
      <div ref={glowRef} className="desk-glow" aria-hidden="true" style={{ display: 'none' }} />
      <div ref={cursorRef} className="desk-cursor" aria-hidden="true" style={{ display: 'none' }} />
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
          <span className="desk-music__hint">close your hand for the controls</span>
        </div>
      )}
      {flash && <div className="desk-flash" role="status">{flash}</div>}
    </>
  );
}
