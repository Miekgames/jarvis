import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';

import { api } from '../lib/api';
import type { Landmark } from '../lib/desk';
import { GESTURE_START, gestureStep, gesturesWanted, pickHand, rememberGestures, type GestureState } from '../lib/gestures';
import type { Hands } from '../lib/hands';
import { lightUp } from '../lib/light';
import { CAMERA_SOURCE_KEY, chosenCamera } from './TopBar';
import { useStore } from '../state/store';

/**
 * 2.2 camera mode. The live camera fills the screen and the particles move to a
 * corner (html.camera-mode, global.css). Every few seconds one small still
 * (640 px JPEG) goes to ORION, which looks at it in memory and drops it -- no
 * video is sent and nothing is saved. It never asks about what it sees; what
 * it looks up when asked shows on the right.
 *
 * Highlights: "highlight it" / "highlight the keyboard", what it looks up, and
 * a tap on the feed get an outline on the picture. Boxes are in
 * percent of the picture; they follow the thing as new stills come in and fade
 * after a few seconds. Several can show at once, each its own colour. A dashed outline is a rough one, from where the model said the
 * thing is rather than a box it gave.
 *
 * Gestures (3.0, idea 5), on a PC: point at something and hold still, and it's
 * the same as tapping there; a thumbs up is "look it up"; an open hand clears
 * the outlines and the side panel (lib/gestures.ts). The hand is found by the
 * same tracker as the virtual desk, here in the browser (lib/hands.ts): no
 * hand position leaves the screen. The button by the sign switches them off.
 *
 * The camera is held only while the mode is on: turning it off, sleep, or
 * leaving the page stops every track.
 */
type Box = [number, number, number, number];

interface Mark {
  key: string;
  label: string;
  box: Box;
  rough: boolean;
  colour: string;
  until: number;
}

interface Seen {
  name: string;
  key?: string;
  box?: Box;
  rough?: boolean;
}

const COLOURS = ['#ff605a', '#ffb23f', '#7dff8a', '#ff6bd6'];
const GESTURE_EVERY_MS = 50;     // up to twenty looks a second: the tracker follows a hand better between close looks
const PRETEND_MS = 400;
const FADE_MS = 700;

/** Where the picture really is inside the full-screen video: object-fit: contain shows all of it, so it may have
 *  black bars beside or above it. Outlines, taps and gestures are all placed by this. */
function pictureRect(video: HTMLVideoElement) {
  const box = video.getBoundingClientRect();
  const vw = video.videoWidth || box.width;
  const vh = video.videoHeight || box.height;
  const scale = Math.min(box.width / vw, box.height / vh);
  const w = vw * scale;
  const h = vh * scale;
  return { x: box.left + (box.width - w) / 2, y: box.top + (box.height - h) / 2, w, h };
}

export function CameraMode() {
  const cameraOn = useStore((s) => s.cameraOn);
  const info = useStore((s) => s.cameraInfo);
  const notify = useStore((s) => s.notify);
  const send = useStore((s) => s.send);

  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const sendingRef = useRef(false);
  const colourRef = useRef(0);
  const [inView, setInView] = useState<string[]>([]);
  const [problem, setProblem] = useState('');
  const [playing, setPlaying] = useState<string | null>(null);
  const [everyMs, setEveryMs] = useState(5000);
  const [marks, setMarks] = useState<Record<string, Mark>>({});
  const [, setTick] = useState(0);
  const [railBottom, setRailBottom] = useState(0);
  const [gestures, setGestures] = useState(gesturesWanted);
  const [gesture, setGesture] = useState<GestureState>(GESTURE_START);
  const [gestureProblem, setGestureProblem] = useState('');
  const pretendRef = useRef<{ hand: Landmark[] | null; until: number } | null>(null);

  // What ORION sees sits just under the top-left status rail, however many lines it shows.
  useEffect(() => {
    if (!cameraOn) return;
    const rail = document.querySelector('.rail--top-left');
    if (!rail) return;
    const place = () => setRailBottom(Math.ceil(rail.getBoundingClientRect().bottom) + 10);
    place();
    const watch = new ResizeObserver(place);
    watch.observe(rail);
    window.addEventListener('resize', place);
    return () => { watch.disconnect(); window.removeEventListener('resize', place); };
  }, [cameraOn]);

  // How often to look. (Whether the mode is still on after a reload is App.tsx's Camera: this file isn't
  // loaded until the mode is on.)
  useEffect(() => {
    api.get<{ on: boolean; look_every_s?: number }>('/camera/status')
      .then((status) => { if (status.look_every_s) setEveryMs(status.look_every_s * 1000); })
      .catch(() => undefined);
  }, []);

  const stop = useCallback(async (why = '') => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    useStore.setState({ cameraOn: false, cameraInfo: null });
    try { await api.post('/camera/stop', {}); } catch { /* already off */ }
    if (why) notify(why);
  }, [notify]);

  // Outlines: new ones from ORION (the store passes them on), each with its own colour.
  const addMarks = useCallback((items: { key: string; label: string; box: Box; rough?: boolean }[], ttlS = 8) => {
    setMarks((now) => {
      const next = { ...now };
      items.forEach((item) => {
        const colour = now[item.key]?.colour ?? COLOURS[colourRef.current++ % COLOURS.length];
        next[item.key] = { key: item.key, label: item.label, box: item.box, rough: !!item.rough, colour,
                           until: Date.now() + ttlS * 1000 };
      });
      return next;
    });
  }, []);

  useEffect(() => {
    const onHighlight = (event: Event) => {
      const data = (event as CustomEvent).detail ?? {};
      if (Array.isArray(data.items)) addMarks(data.items, data.ttl_s ?? 8);
    };
    window.addEventListener('orion:camera-highlight', onHighlight);
    return () => window.removeEventListener('orion:camera-highlight', onHighlight);
  }, [addMarks]);

  // Fade and drop outlines whose time is up; keep them placed when the window changes size.
  useEffect(() => {
    if (!cameraOn) return;
    const timer = window.setInterval(() => {
      const now = Date.now();
      setMarks((current) => {
        const kept = Object.fromEntries(Object.entries(current).filter(([, mark]) => mark.until + FADE_MS > now));
        return Object.keys(kept).length === Object.keys(current).length ? current : kept;
      });
      setTick((t) => t + 1);
    }, 250);
    const onResize = () => setTick((t) => t + 1);
    window.addEventListener('resize', onResize);
    return () => { window.clearInterval(timer); window.removeEventListener('resize', onResize); };
  }, [cameraOn]);

  // Which camera: the top bar's CAMERA SOURCE (this device's own choice), else the back one on a phone.
  const [source, setSource] = useState(chosenCamera());
  useEffect(() => {
    const changed = () => setSource(chosenCamera());
    const stored = (event: StorageEvent) => { if (event.key === CAMERA_SOURCE_KEY) changed(); };
    window.addEventListener('orion:camera-source', changed);
    window.addEventListener('storage', stored);
    return () => { window.removeEventListener('orion:camera-source', changed); window.removeEventListener('storage', stored); };
  }, []);

  // The camera: asked for when the mode comes on, released when it goes off (and swapped when the source changes).
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('camera-mode', cameraOn);
    // The particle field sizes itself from its box: tell it the box changed.
    window.requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));
    if (!cameraOn) {
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
      setInView([]);
      setProblem('');
      setPlaying(null);
      setMarks({});
      return;
    }
    let cancelled = false;
    if (!navigator.mediaDevices?.getUserMedia) {
      void stop('This page can’t use a camera here: browsers only allow it on the PC itself (localhost) or over https.');
      return;
    }
    const video: MediaTrackConstraints = source
      ? { deviceId: { exact: source }, width: { ideal: 1920 } }
      : { facingMode: 'environment', width: { ideal: 1920 } };
    navigator.mediaDevices.getUserMedia({ video, audio: false })
      .then((stream) => {
        if (cancelled) { stream.getTracks().forEach((track) => track.stop()); return; }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          void videoRef.current.play().catch(() => undefined);
        }
      })
      .catch((error: Error) => {
        if (source && !cancelled && ['OverconstrainedError', 'NotFoundError'].includes(error?.name)) {
          // The chosen camera isn't here (unplugged, or another device's): go back to the default one.
          try { window.localStorage.removeItem(CAMERA_SOURCE_KEY); } catch { /* private mode */ }
          setSource('');
          return;
        }
        const denied = error?.name === 'NotAllowedError';
        void stop(denied ? 'Camera mode needs the camera: the browser said no. Allow it in the address bar to try again.'
                         : `Camera mode couldn’t open a camera (${error?.message || 'none found'}).`);
      });
    return () => {
      cancelled = true;
      root.classList.remove('camera-mode');
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    };
  }, [cameraOn, stop, source]);

  // One small still every few seconds -- skipped while the last is still being looked at or the tab is hidden.
  useEffect(() => {
    if (!cameraOn) return;
    const canvas = document.createElement('canvas');
    const timer = window.setInterval(async () => {
      const video = videoRef.current;
      if (!video || sendingRef.current || document.hidden || !video.videoWidth) return;
      const width = 640;
      canvas.width = width;
      canvas.height = Math.round((video.videoHeight / video.videoWidth) * width);
      canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height);
      const image = canvas.toDataURL('image/jpeg', 0.7);
      sendingRef.current = true;
      try {
        const seen = await api.post<{ ok: boolean; on: boolean; in_view?: Seen[]; message?: string }>(
          '/camera/frame', { image });
        if (seen.on === false) { await stop(); return; }
        if (seen.in_view) {
          setInView(seen.in_view.map((t) => t.name));
          // Outlines follow their thing to where it is in the new still.
          setMarks((current) => {
            let moved = false;
            const next = { ...current };
            seen.in_view!.forEach((thing) => {
              const mark = thing.key ? next[thing.key] : undefined;
              if (mark && thing.box) { next[thing.key!] = { ...mark, box: thing.box, rough: !!thing.rough }; moved = true; }
            });
            return moved ? next : current;
          });
        }
        setProblem(seen.ok ? '' : seen.message ?? '');
      } catch (error) {
        setProblem(error instanceof Error ? error.message : 'Couldn’t reach ORION.');
      } finally {
        sendingRef.current = false;
      }
    }, everyMs);
    return () => window.clearInterval(timer);
  }, [cameraOn, everyMs, stop]);

  // A tap on the feed (or a held point): the part of the picture round it goes to ORION, which outlines it and
  // says what it is.
  const pointingRef = useRef(false);     // 3.0: one point at a time -- a held point fired three in a row
  const lookAt = useCallback(async (px: number, py: number) => {
    const video = videoRef.current;
    if (!video || !video.videoWidth || px < 0 || px > 1 || py < 0 || py > 1 || pointingRef.current) return;
    pointingRef.current = true;
    const side = Math.min(video.videoWidth, video.videoHeight) * 0.36;
    const sx = Math.max(0, Math.min(video.videoWidth - side, px * video.videoWidth - side / 2));
    const sy = Math.max(0, Math.min(video.videoHeight - side, py * video.videoHeight - side / 2));
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 320;
    canvas.getContext('2d')?.drawImage(video, sx, sy, side, side, 0, 0, 320, 320);
    const box: Box = [sx / video.videoWidth * 100, sy / video.videoHeight * 100,
                      (sx + side) / video.videoWidth * 100, (sy + side) / video.videoHeight * 100];
    addMarks([{ key: 'tap', label: 'Looking…', box, rough: true }], 20);
    try {
      const said = await api.post<{ ok: boolean; message?: string }>(
        '/camera/point', { image: canvas.toDataURL('image/jpeg', 0.8), box });
      if (!said.ok && said.message) setProblem(said.message);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : 'Couldn’t reach ORION.');
    } finally {
      pointingRef.current = false;
      setMarks((current) => { const next = { ...current }; delete next.tap; return next; });
    }
  }, [addMarks]);

  // 3.0: a question about what's in view ("what card is this?") gets a sharper still, taken now -- the ones sent
  // for looking around are small and up to a few seconds old.
  useEffect(() => {
    if (!cameraOn) return;
    const snap = () => {
      const video = videoRef.current;
      if (!video || !video.videoWidth) return;
      const canvas = document.createElement('canvas');
      canvas.width = Math.min(1920, video.videoWidth);   // 3.0: every pixel there is, to read a card
      canvas.height = Math.round((video.videoHeight / video.videoWidth) * canvas.width);
      canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height);
      void api.post('/camera/frame', { image: canvas.toDataURL('image/jpeg', 0.9), snap: true }).catch(() => undefined);
    };
    window.addEventListener('orion:camera-snap', snap);
    return () => window.removeEventListener('orion:camera-snap', snap);
  }, [cameraOn]);

  // 3.0 "tell me when the fidget spinner stops": movement is watched here, on the video itself, ten times a
  // second -- the stills ORION gets are five seconds apart, far too slow to see a spinner stop. Two things are
  // measured round the thing: how much of the picture changed since the last look, and how sharp it is. A fast
  // spinner is a steady blur, so it barely changes from one look to the next (that was taken for "stopped" in the
  // owner's test); a stopped one is still AND sharp again. Either way ORION checks a fresh picture before it says
  // so, and if the spinner is still going, the screen is told to keep watching.
  useEffect(() => {
    if (!cameraOn) return;
    type Job = { id: string; kind: 'stops' | 'moves'; box: Box | null; longestMs: number; spin: boolean };
    let job: Job | null = null;
    let timer = 0;
    let last: Uint8Array | null = null;
    let peak = 0, quietSince = 0, movingSince = 0, sawMotion = false, startedAt = 0;
    let sharp = 0, blurriest = Infinity, asking = false, askedAt = 0;
    const W = 128, H = 96;
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    const dropMark = () => setMarks((current) => { const next = { ...current }; delete next.watch; return next; });
    const end = () => {
      window.clearInterval(timer);
      timer = 0;
      job = null;
      last = null;
      asking = false;
      dropMark();
    };
    const finish = (what: string, sure = false) => {
      if (!job) return;
      const id = job.id;
      if (job.kind === 'stops' && (what === 'stopped' || what === 'still')) {
        // Asked first: ORION looks at a fresh picture. Watching pauses meanwhile and carries on if it's moving.
        asking = true;
        askedAt = performance.now();
        api.post<{ ok?: boolean; keep_watching?: boolean }>('/camera/watch/seen', { id, what, sure })
          .then((answer) => {
            if (!job || job.id !== id) return;
            if (answer?.keep_watching) {
              asking = false;
              sawMotion = true;           // it is going: now wait for it to stop
              quietSince = 0;
              askedAt = performance.now();
            } else {
              end();
            }
          })
          .catch(() => { if (job && job.id === id) end(); });
        return;
      }
      end();
      void api.post('/camera/watch/seen', { id, what }).catch(() => undefined);
    };
    const step = () => {
      const video = videoRef.current;
      if (!job || asking || !ctx || !video || !video.videoWidth) return;
      const [l, t, r, b] = job.box ?? [15, 10, 85, 90];
      const vw = video.videoWidth, vh = video.videoHeight;
      ctx.drawImage(video, (l / 100) * vw, (t / 100) * vh, ((r - l) / 100) * vw, ((b - t) / 100) * vh, 0, 0, W, H);
      const data = ctx.getImageData(0, 0, W, H).data;
      const grey = new Uint8Array(W * H);
      for (let i = 0; i < grey.length; i += 1) grey[i] = (data[i * 4] * 3 + data[i * 4 + 1] * 6 + data[i * 4 + 2]) / 10;
      // Sharpness: how much neighbouring pixels differ. A blur has soft edges; the arms of a stopped spinner don't.
      let edges = 0;
      for (let y = 0; y < H - 1; y += 1) {
        for (let x = 0; x < W - 1; x += 1) {
          const i = y * W + x;
          edges += Math.abs(grey[i] - grey[i + 1]) + Math.abs(grey[i] - grey[i + W]);
        }
      }
      const now = performance.now();
      sharp = sharp ? sharp * 0.8 + (edges / (W * H)) * 0.2 : edges / (W * H);
      if (now - startedAt > 600) blurriest = Math.min(blurriest, sharp);
      const sharpAgain = blurriest < Infinity && sharp > blurriest * 1.3 + 0.4;
      if (last) {
        let changed = 0;
        for (let i = 0; i < grey.length; i += 1) if (Math.abs(grey[i] - last[i]) > 18) changed += 1;
        const level = changed / grey.length;          // the share of the picture round it that changed
        peak = Math.max(peak * 0.995, level);
        const moving = level > Math.max(0.012, peak * 0.3);
        if (job.kind === 'stops') {
          if (moving) {
            sawMotion = sawMotion || level > 0.03;
            quietSince = 0;
          } else if (!quietSince) {
            quietSince = now;
          }
          const quietFor = quietSince ? now - quietSince : 0;
          if (!job.spin) {
            // A ball, a door, a pendulum: it doesn't blur in place, so a quiet picture means it stopped.
            if (sawMotion && quietFor > 1200) { finish('stopped'); return; }
            if (!sawMotion && now - startedAt > 8000) { finish('still'); return; }
          } else {
            // Something that spins in place can be a steady blur that looks quiet: ORION looks at a close-up
            // (can its arms be seen?) whenever it's been quiet a moment, at most every five seconds.
            if (sawMotion && quietFor > 2000 && now - askedAt > 5000) { finish('stopped', sharpAgain); return; }
            if (!sawMotion && now - startedAt > 6000 && now - askedAt > 5000) { finish('still'); return; }
          }
        } else {
          movingSince = level > 0.03 ? movingSince || now : 0;
          if (movingSince && now - movingSince > 400) { finish('moved'); return; }
        }
      }
      if (now - startedAt > job.longestMs) { finish('timeout'); return; }
      last = grey;
    };
    const begin = (event: Event) => {
      const detail = ((event as CustomEvent).detail ?? {}) as { id?: string; kind?: string; box?: Box | null; thing?: string; longest_s?: number; spin?: boolean };
      if (!detail.id) return;
      window.clearInterval(timer);
      job = { id: detail.id, kind: detail.kind === 'moves' ? 'moves' : 'stops', box: detail.box ?? null,
              longestMs: (detail.longest_s ?? 600) * 1000, spin: !!detail.spin };
      last = null;
      peak = 0;
      quietSince = 0;
      movingSince = 0;
      sawMotion = false;
      sharp = 0;
      blurriest = Infinity;
      asking = false;
      askedAt = 0;
      startedAt = performance.now();
      addMarks([{ key: 'watch', label: `Watching ${detail.thing || 'it'}…`, box: detail.box ?? [15, 10, 85, 90],
                  rough: !detail.box }], (detail.longest_s ?? 600));
      timer = window.setInterval(step, 100);
    };
    const cancel = (event: Event) => {
      const id = ((event as CustomEvent).detail ?? {}).id;
      if (!job || (id && id !== job.id)) return;
      end();
    };
    window.addEventListener('orion:camera-watch', begin);
    window.addEventListener('orion:camera-watch-end', cancel);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('orion:camera-watch', begin);
      window.removeEventListener('orion:camera-watch-end', cancel);
    };
  }, [cameraOn, addMarks]);

  const pointAt = useCallback((event: ReactMouseEvent<HTMLVideoElement>) => {
    const video = videoRef.current;
    if (!video) return;
    const rect = pictureRect(video);
    void lookAt((event.clientX - rect.x) / rect.w, (event.clientY - rect.y) / rect.h);
  }, [lookAt]);

  // Gestures: the hand tracker looks at the same feed while gestures are on, and only then.
  const actRef = useRef<(state: GestureState) => void>(() => undefined);
  actRef.current = (state: GestureState) => {
    if (state.firedNow === 'point' && state.at) void lookAt(state.at.x, state.at.y);
    else if (state.firedNow === 'thumbs') void send('look up what I’m pointing at', 'camera');
    else if (state.firedNow === 'open') {
      setMarks({});
      useStore.setState({ cameraInfo: null });
    }
  };
  useEffect(() => {
    const pretendHand = (event: Event) => {
      pretendRef.current = { hand: (event as CustomEvent).detail?.hand ?? null, until: performance.now() + PRETEND_MS };
    };
    window.addEventListener('orion:camera-hand', pretendHand);
    return () => window.removeEventListener('orion:camera-hand', pretendHand);
  }, []);
  useEffect(() => {
    if (!cameraOn || !gestures) {
      setGesture(GESTURE_START);
      return;
    }
    let stopped = false;
    let hands: Hands | null = null;
    let frame = 0;
    let last = 0;
    let every = GESTURE_EVERY_MS;
    let state = GESTURE_START;
    const light = lightUp();                            // a brightened copy for the tracker when the room is dim
    setGestureProblem('');
    const look = () => {
      if (stopped) return;
      frame = requestAnimationFrame(look);
      const now = performance.now();
      if (now - last < every || document.hidden) return;
      last = now;
      const video = videoRef.current;
      let hand: Landmark[] | null = null;
      let world: Landmark[] | null = null;
      const fake = pretendRef.current;
      if (fake && now < fake.until) hand = fake.hand;
      else if (hands && video && video.readyState >= 2) {
        try {
          const started = performance.now();
          const found = hands.detectForVideo(light(video, now), now);
          every = Math.max(GESTURE_EVERY_MS, (performance.now() - started) * 3);   // a slow PC looks less often
          const which = pickHand(found.landmarks, found.worldLandmarks, state.pose);
          hand = which >= 0 ? found.landmarks?.[which] ?? null : null;
          world = which >= 0 ? found.worldLandmarks?.[which] ?? null : null;
        } catch {
          hand = null;
        }
      } else return;                                    // the tracker is still loading
      const before = state;
      state = gestureStep(state, hand, now, world);
      if (state.firedNow !== 'none') actRef.current(state);
      if (state.pose !== before.pose || state.pose !== 'none' || before.held > 0 || state.seen !== before.seen) {
        setGesture(state);
      }
    };
    frame = requestAnimationFrame(look);
    import('../lib/hands')
      .then(({ handTracker }) => handTracker(2))       // two, so the hand making the gesture is the one followed
      .then((found) => {
        if (stopped) { found.close(); return; }
        hands = found;
      })
      .catch((error: Error) => { if (!stopped) setGestureProblem(error?.message || 'the hand tracker didn’t load'); });
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      try { hands?.close(); } catch { /* already gone */ }
    };
  }, [cameraOn, gestures]);

  const toggleGestures = () => {
    rememberGestures(!gestures);
    setGestures(!gestures);
  };

  // Leaving the page never leaves the camera on.
  useEffect(() => () => { streamRef.current?.getTracks().forEach((track) => track.stop()); }, []);

  if (!cameraOn) return null;
  const video = videoRef.current;
  const rect = video ? pictureRect(video) : null;
  const now = Date.now();
  return (
    <div className="camera-view" style={railBottom ? { ['--rail-bottom' as string]: `${railBottom}px` } : undefined}>
      <video ref={videoRef} className="camera-view__feed" playsInline muted autoPlay
             onClick={(event) => void pointAt(event)} title="Tap something to point it out" />
      {rect && (
        <div className="camera-view__marks" aria-live="polite">
          {Object.values(marks).map((mark) => (
            <div key={mark.key}
                 className={`camera-view__mark${mark.rough ? ' camera-view__mark--rough' : ''}`
                   + `${mark.until < now ? ' camera-view__mark--fading' : ''}`}
                 style={{
                   left: rect.x + (mark.box[0] / 100) * rect.w,
                   top: rect.y + (mark.box[1] / 100) * rect.h,
                   width: ((mark.box[2] - mark.box[0]) / 100) * rect.w,
                   height: ((mark.box[3] - mark.box[1]) / 100) * rect.h,
                   ['--mark' as string]: mark.colour,
                 }}>
              <span className="camera-view__mark-label">{mark.label}</span>
            </div>
          ))}
        </div>
      )}
      {gestures && rect && gesture.pose === 'point' && gesture.at && (
        <div className="camera-view__aim" aria-hidden="true"
             style={{ left: rect.x + gesture.at.x * rect.w, top: rect.y + gesture.at.y * rect.h,
                      ['--held' as string]: `${Math.round(gesture.held * 360)}deg` }} />
      )}
      <div className="camera-view__badge" role="status">
        <span className="camera-view__dot" /> Camera on
        {gestures && <span className="camera-view__hint">
          {gesture.pose === 'thumbs' ? '👍 Hold to look it up…' : gesture.pose === 'open' ? '✋ Hold to clear…'
            : gesture.pose === 'point' ? '☝ Hold still to point it out…'
            : gesture.seen ? 'I see your hand · point and hold · 👍 look it up · ✋ clear'
            : 'Point and hold · 👍 look it up · ✋ clear'}
        </span>}
        {!window.matchMedia?.('(pointer: coarse)').matches && (
          <button className="camera-view__gestures" onClick={toggleGestures}
                  title={gestures ? 'Stop watching for hand gestures (tapping still works)' : 'Watch for hand gestures'}>
            {gestures ? 'Gestures on' : 'Gestures off'}
          </button>
        )}
      </div>
      <button className="btn camera-view__close" onClick={() => void stop()} title="Stop camera mode (the camera is released)">
        ✕ Stop camera mode
      </button>
      <div className="camera-view__seen">
        {problem ? <span className="camera-view__problem">{problem}</span>
          : inView.length ? <>I can see: {inView.join(', ')}</> : <>Looking…</>}
        {gestures && gestureProblem && <div className="camera-view__problem">Gestures couldn’t start: {gestureProblem}</div>}
      </div>
      {info && (
        <aside className="camera-view__info" aria-label={`About ${info.thing}`}>
          <div className="camera-view__info-head">
            <strong>{info.thing}</strong>
            <button className="btn btn--small" onClick={() => useStore.setState({ cameraInfo: null })}>Close</button>
          </div>
          {info.pages.map((page) => (
            <a key={page.url} className="camera-view__page" href={page.url} target="_blank" rel="noreferrer noopener">
              <span>{page.title}</span>
              <small>{page.snippet}</small>
            </a>
          ))}
          {info.videos.length > 0 && <div className="camera-view__subhead">Videos</div>}
          <div className="camera-view__videos">
            {info.videos.map((item) => playing === item.id ? (
              <iframe key={item.id} className="camera-view__player" title={item.title}
                      src={`https://www.youtube-nocookie.com/embed/${item.id}?autoplay=1`}
                      allow="autoplay; encrypted-media; picture-in-picture" allowFullScreen />
            ) : (
              <button key={item.id} className="camera-view__video" onClick={() => setPlaying(item.id)} title={item.title}>
                <img src={item.thumb} alt="" loading="lazy" />
                <span>{item.title}</span>
              </button>
            ))}
          </div>
          {info.pages.length === 0 && info.videos.length === 0 && <p>Nothing found about it.</p>}
        </aside>
      )}
    </div>
  );
}
