/**
 * Directions: a route on an OpenStreetMap map, and live turn-by-turn
 * navigation that follows the phone's GPS, speaks each turn, and reroutes
 * when the car leaves the route.
 *
 * Opened by "directions to X" in chat (only on the screen that asked), by
 * "open directions", or from the menu. The start is always asked for: typed,
 * or "my location" (GPS). Browsers only give GPS to https:// pages, so on a
 * plain http:// address this says so and how to fix it, and still shows a
 * typed route with every turn -- it just can't follow along.
 *
 * Nothing about a trip is saved: the route lives in this page until Stop.
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api } from '../lib/api';
import {
  announcement, arrow, haversine, locate, nextStep, offLimit, pointAlong, prepare, shortDistance,
  spokenDistance, type LatLon, type NavRoute, type Prepared, type Units,
} from '../lib/navmath';
import { useStore } from '../state/store';
import { ErrorBoundary } from './ErrorBoundary';
import type { Fix, MapConfig } from './NavMap';
import '../styles/navigation.css';

const NavMap = lazy(() => import('./NavMap'));

type Phase = 'form' | 'locating' | 'routing' | 'ready' | 'following' | 'arrived';
type Source = 'gps' | 'simulated';

interface DirectionsEvent {
  route?: NavRoute;
  to?: { query?: string };
  from?: string;
  stop?: boolean;
}

interface Progress { next: number; toNext: number; remaining: number; off: boolean }

/** GET /phone/https: can this phone have an https address for JARVIS, and what's the next step. */
interface HttpsState {
  tailscale: boolean; running: boolean; certs: boolean; url: string;
  next: 'install' | 'connect' | 'certs' | 'serve' | 'open' | '';
}

const UNITS_KEY = 'jarvis.nav.units';
// Read when used rather than once: a page can't become https, but this keeps
// the answer honest in every case (and testable).
// The JARVIS iPhone app answers location itself (ios/JARVIS/bridge.js), even on http.
const secure = () => typeof window !== 'undefined'
  && (window.isSecureContext || !!(window as any).JarvisNative);
const hasGeo = () => typeof navigator !== 'undefined' && 'geolocation' in navigator;
const gpsOk = () => secure() && hasGeo();

function firstUnits(): Units {
  try {
    const kept = localStorage.getItem(UNITS_KEY);
    if (kept === 'metric' || kept === 'imperial') return kept;
  } catch { /* private mode: fall through */ }
  return /^en-(US|GB|LR|MM)$/i.test(navigator.language || '') ? 'imperial' : 'metric';
}

function geoError(error: GeolocationPositionError): string {
  if (error.code === error.PERMISSION_DENIED) {
    return 'Location permission was refused, so I can’t use GPS. On an iPhone: Settings › Privacy & Security › '
      + 'Location Services › Safari Websites › While Using the App, then try again.';
  }
  if (error.code === error.TIMEOUT) return 'No GPS fix came in time. Try again where the sky is clearer.';
  return 'The phone couldn’t work out where it is right now.';
}

function message(error: unknown): string {
  return (error as Error)?.message || 'That didn’t work.';
}

function minutes(seconds: number): string {
  const m = Math.max(1, Math.round(seconds / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

export function Navigation() {
  const [open, setOpen] = useState(false);
  const [config, setConfig] = useState<MapConfig | null>(null);
  const [configError, setConfigError] = useState('');
  const [phase, setPhase] = useState<Phase>('form');
  const [error, setError] = useState('');
  const [fromGps, setFromGps] = useState(false);
  const [fromText, setFromText] = useState('');
  const [toText, setToText] = useState('');
  const [places, setPlaces] = useState<{ name: string; address: string }[]>([]);
  const [route, setRoute] = useState<NavRoute | null>(null);
  const [position, setPosition] = useState<Fix | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [rerouting, setRerouting] = useState(false);
  const [source, setSource] = useState<Source>('gps');
  const [said, setSaid] = useState('');
  const [focus, setFocus] = useState<LatLon | null>(null);
  const [tileTrouble, setTileTrouble] = useState(false);
  const [units, setUnits] = useState<Units>(firstUnits);
  const [awake, setAwake] = useState<'held' | 'unavailable' | ''>('');
  const voiceOn = useStore((s) => s.settings.voice?.enabled !== false);
  const sendToJarvis = useStore((s) => s.send);
  const [https, setHttps] = useState<HttpsState | null>(null);

  const prepared = useMemo<Prepared | null>(() => (route ? prepare(route) : null), [route]);
  const preparedRef = useRef<Prepared | null>(null);
  preparedRef.current = prepared;
  const unitsRef = useRef(units);
  unitsRef.current = units;

  const engine = useRef({
    watch: null as number | null, sim: null as number | null, simAt: 0,
    done: new Set<string>(), segment: -1, offSince: 0, offCount: 0, lastReroute: 0, rerouting: false,
    last: null as (Fix & { t: number }) | null, speed: 0, following: false,
  });
  const wakeLock = useRef<{ release: () => Promise<void>; released?: boolean } | null>(null);

  // -- which screen asked ---------------------------------------------------
  // A route from chat goes to every screen; only the one that asked opens it.
  const lastAsked = useRef(0);
  useEffect(() => useStore.subscribe((state, before) => {
    if (before.busy && !state.busy) lastAsked.current = Date.now();
  }), []);
  const askedHere = () => useStore.getState().busy || Date.now() - lastAsked.current < 10000;

  // -- speech: the app's own voice, through the command bar's one gate -------
  const say = useCallback((text: string) => {
    setSaid(text);
    window.dispatchEvent(new CustomEvent('jarvis:speak', { detail: text }));
  }, []);

  // -- the map's configuration, once opened ---------------------------------
  useEffect(() => {
    if (!open || config) return;
    api.get<MapConfig & { search: boolean; routing: boolean }>('/directions/config')
      .then((c) => setConfig(c))
      .catch((e) => setConfigError(message(e)));
  }, [open, config]);

  // -- saved places ("save home as …"): quick buttons; the server looks up the saved address ----
  useEffect(() => {
    if (!open) return;
    api.get<{ places: { name: string; address: string }[] }>('/directions/places')
      .then((data) => setPlaces(data.places || []))
      .catch(() => setPlaces([]));
  }, [open]);

  // -- following -------------------------------------------------------------
  const releaseWake = useCallback(() => {
    const lock = wakeLock.current;
    wakeLock.current = null;
    if (lock) void lock.release().catch(() => undefined);
  }, []);

  const endFollowing = useCallback(() => {
    const e = engine.current;
    if (e.watch !== null && hasGeo()) navigator.geolocation.clearWatch(e.watch);
    if (e.sim !== null) window.clearInterval(e.sim);
    e.watch = null;
    e.sim = null;
    e.following = false;
    releaseWake();
    setAwake('');
  }, [releaseWake]);

  const takeRoute = useCallback((next: NavRoute, keepFollowing: boolean) => {
    const e = engine.current;
    e.done = new Set();
    e.segment = -1;
    e.offCount = 0;
    e.offSince = 0;
    e.simAt = 0;
    preparedRef.current = prepare(next);
    setRoute(next);
    setProgress(null);
    setFocus(null);
    setError('');
    if (!keepFollowing) setPhase('ready');
  }, []);

  const arrive = useCallback(() => {
    const p = preparedRef.current;
    const e = engine.current;
    if (!p) return;
    const last = p.route.steps.length - 1;
    if (!e.done.has(`${last}:now`)) {
      e.done.add(`${last}:now`);
      say(`You have arrived at ${p.route.end.name}.`);
    }
    endFollowing();
    setPhase('arrived');
  }, [endFollowing, say]);

  const reroute = useCallback(async (fix: Fix) => {
    const p = preparedRef.current;
    const e = engine.current;
    if (!p) return;
    e.rerouting = true;
    e.lastReroute = Date.now();
    setRerouting(true);
    say('Rerouting.');
    try {
      const end = p.route.end;
      const fresh = await api.post<NavRoute>('/directions/route', {
        start: { lat: fix.lat, lon: fix.lon },
        end: { lat: end.lat, lon: end.lon, label: end.name },
      });
      if (!engine.current.following) return;               // stopped meanwhile
      takeRoute(fresh, true);
      say(`New route: ${spokenDistance(fresh.distance, unitsRef.current)}, ${fresh.duration_text}. `
          + `${fresh.steps[0]?.instruction ?? ''}.`);
    } catch (err) {
      setError(`Couldn’t reroute: ${message(err)} I’ll try again in a moment.`);
    } finally {
      e.rerouting = false;
      setRerouting(false);
    }
  }, [say, takeRoute]);

  const onFix = useCallback((fix: Fix) => {
    const p = preparedRef.current;
    const e = engine.current;
    if (!p || !e.following) return;
    setPosition(fix);
    const now = Date.now();
    if (typeof fix.speed === 'number' && fix.speed >= 0) {
      e.speed = fix.speed;
    } else if (e.last) {
      const seconds = (now - e.last.t) / 1000;
      if (seconds > 0.5) {
        const v = haversine([e.last.lat, e.last.lon], [fix.lat, fix.lon]) / seconds;
        e.speed = e.speed ? e.speed * 0.6 + v * 0.4 : v;
      }
    }
    e.last = { ...fix, t: now };

    const at = locate(p, [fix.lat, fix.lon], e.segment);
    if (at.off > offLimit(fix.accuracy)) {
      e.offCount += 1;
      if (!e.offSince) e.offSince = now;
      setProgress((old) => ({ next: old?.next ?? 1, toNext: old?.toNext ?? 0, remaining: old?.remaining ?? p.total,
                             off: true }));
      // Two fixes and three seconds off it, and not more than every 15 s
      // (the routing server asks for no more than one request a second).
      if (e.offCount >= 2 && now - e.offSince >= 3000 && now - e.lastReroute >= 15000 && !e.rerouting) {
        void reroute(fix);
      }
      return;
    }
    e.offCount = 0;
    e.offSince = 0;
    e.segment = at.segment;
    const remaining = Math.max(0, p.total - at.along);
    const next = nextStep(p, at.along);
    const toNext = Math.max(0, (p.stepAt[next] ?? p.total) - at.along);
    setProgress({ next, toNext, remaining, off: false });

    const toEnd = haversine([fix.lat, fix.lon], [p.route.end.lat, p.route.end.lon]);
    if (remaining < 25 || toEnd < 25) {
      arrive();
      return;
    }
    const due = announcement(p, next, toNext, e.speed, e.done, unitsRef.current);
    if (due) say(due.text);
  }, [arrive, reroute, say]);

  const begin = useCallback(async (how: Source) => {
    const p = preparedRef.current;
    if (!p) return;
    const e = engine.current;
    endFollowing();
    e.done = new Set();
    e.segment = -1;
    e.offCount = 0;
    e.offSince = 0;
    e.last = null;
    e.speed = 0;
    e.following = true;
    setSource(how);
    setPhase('following');
    setError('');
    setFocus(null);

    // iPhones only let a page talk after a tap; this tap is the one.
    try {
      const prime = new SpeechSynthesisUtterance(' ');
      prime.volume = 0;
      window.speechSynthesis?.speak(prime);
    } catch { /* no browser speech: the server voice still plays */ }
    const first = p.route.steps[0]?.instruction;
    say(`Starting navigation to ${p.route.end.name}: ${spokenDistance(p.route.distance, unitsRef.current)}, `
        + `${p.route.duration_text}.${first ? ` ${first}.` : ''}`);

    // The screen stays on while navigating, where the browser allows it.
    try {
      const lock = await (navigator as unknown as {
        wakeLock?: { request: (kind: 'screen') => Promise<{ release: () => Promise<void> }> };
      }).wakeLock?.request('screen');
      if (lock && engine.current.following) {
        wakeLock.current = lock;
        setAwake('held');
      } else {
        if (lock) void lock.release();
        setAwake(engine.current.following ? 'unavailable' : '');
      }
    } catch {
      setAwake('unavailable');
    }

    if (how === 'gps' && gpsOk()) {
      e.watch = navigator.geolocation.watchPosition(
        (pos) => onFix({ lat: pos.coords.latitude, lon: pos.coords.longitude,
                         accuracy: pos.coords.accuracy, speed: pos.coords.speed }),
        (err) => {
          if (err.code === err.PERMISSION_DENIED) {
            endFollowing();
            setPhase('ready');
          }
          setError(err.code === err.PERMISSION_DENIED ? geoError(err)
            : 'GPS signal lost: still trying. The last turn shown is where you were.');
        },
        { enableHighAccuracy: true, maximumAge: 2000, timeout: 30000 },
      );
    }
  }, [endFollowing, onFix, say]);

  // -- finding a route --------------------------------------------------------
  const routeBetween = useCallback(async (start: unknown, end: unknown) => {
    setPhase('routing');
    setError('');
    try {
      takeRoute(await api.post<NavRoute>('/directions/route', { start, end }), false);
    } catch (err) {
      setPhase('form');
      setError(message(err));
    }
  }, [takeRoute]);

  const routeFromHere = useCallback((end: unknown) => {
    if (!gpsOk()) {
      setPhase('form');
      setFromGps(false);
      setError('');
      return;                         // the form says why, and asks for a typed start
    }
    setPhase('locating');
    setError('');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setPosition({ lat: pos.coords.latitude, lon: pos.coords.longitude, accuracy: pos.coords.accuracy });
        void routeBetween({ lat: pos.coords.latitude, lon: pos.coords.longitude }, end);
      },
      (err) => {
        setPhase('form');
        setError(geoError(err));
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 15000 },
    );
  }, [routeBetween]);

  const submit = useCallback(() => {
    const to = toText.trim();
    const from = fromText.trim();
    if (!to) { setError('Type where to.'); return; }
    if (fromGps) { routeFromHere({ query: to }); return; }
    if (!from) {
      setError(gpsOk() ? 'Type where from, or tap “Use my location”.' : 'Type where from.');
      return;
    }
    void routeBetween({ query: from }, { query: to });
  }, [fromGps, fromText, toText, routeBetween, routeFromHere]);

  const close = useCallback(() => {
    endFollowing();
    setOpen(false);
    setPhase('form');
    setRoute(null);
    setProgress(null);
    setPosition(null);
    setError('');
    setSaid('');
    setFocus(null);
    setTileTrouble(false);
  }, [endFollowing]);

  // -- what chat and the menu send --------------------------------------------
  const handle = useRef<(data: DirectionsEvent) => void>(() => undefined);
  handle.current = (data: DirectionsEvent) => {
    if (data.stop) {
      if (open) close();
      return;
    }
    if (!askedHere()) return;
    setOpen(true);
    setError('');
    if (data.route) {
      endFollowing();
      setFromGps(data.route.start.name === 'Your location');
      setFromText(data.route.start.name === 'Your location' ? '' : data.route.start.name);
      setToText(data.route.end.name);
      takeRoute(data.route, false);
    } else if (data.from === 'gps' && data.to?.query) {
      endFollowing();
      setRoute(null);
      setToText(data.to.query);
      setFromText('');
      setFromGps(gpsOk());
      routeFromHere({ query: data.to.query });
    } else if (phase !== 'following') {
      setPhase(route ? 'ready' : 'form');
    }
  };
  useEffect(() => {
    const listener = (event: Event) => handle.current((event as CustomEvent<DirectionsEvent>).detail ?? {});
    window.addEventListener('jarvis:directions', listener);
    return () => window.removeEventListener('jarvis:directions', listener);
  }, []);

  useEffect(() => () => endFollowing(), [endFollowing]);

  // Opened as …/#directions (the link from the http page to the https address): straight in.
  useEffect(() => {
    if (window.location.hash !== '#directions') return;
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    setOpen(true);
    setPhase('form');
  }, []);

  // Over plain http, what would give this phone GPS: asked when opened, again on coming back to the
  // page (say, from turning certificates on in the Tailscale console), and every 20 s while open --
  // so "Set it up" turns into the link once JARVIS has set the address up.
  useEffect(() => {
    if (!open || secure()) return;
    let live = true;
    const check = (fresh: boolean) => {
      api.get<HttpsState>(`/phone/https${fresh ? '?fresh=true' : ''}`)
        .then((state) => { if (live) setHttps(state); })
        .catch(() => undefined);
    };
    check(false);
    const onVisible = () => { if (document.visibilityState === 'visible') check(true); };
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(() => check(false), 20000);
    return () => { live = false; document.removeEventListener('visibilitychange', onVisible); window.clearInterval(timer); };
  }, [open]);

  // A browser lets go of the screen lock when the app is left; take it back on return.
  useEffect(() => {
    if (phase !== 'following') return;
    const onVisible = () => {
      if (document.visibilityState !== 'visible' || !engine.current.following) return;
      if (wakeLock.current && !wakeLock.current.released) return;
      (navigator as unknown as {
        wakeLock?: { request: (kind: 'screen') => Promise<{ release: () => Promise<void> }> };
      }).wakeLock?.request('screen')
        .then((lock) => {
          if (engine.current.following) wakeLock.current = lock;
          else void lock.release();
        })
        .catch(() => undefined);
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [phase]);

  // Escape closes it, unless it is following a drive: that takes Stop.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !engine.current.following) close();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, close]);

  // -- a simulated drive, for testing without a car -----------------------------
  // Not shown anywhere: driven from the browser console. While it runs, the
  // screen says SIMULATED, so it is never mistaken for real GPS.
  useEffect(() => {
    if (!open) return;
    const hook = {
      fix: (lat: number, lon: number, accuracy = 5) => {
        if (!engine.current.following) void begin('simulated');
        onFix({ lat, lon, accuracy });
      },
      // `faster` runs the clock faster: the car still reports `kmh`.
      drive: (kmh = 50, everyMs = 1000, faster = 1) => {
        const e = engine.current;
        if (!e.following || source !== 'simulated') void begin('simulated');
        if (e.sim !== null) window.clearInterval(e.sim);
        e.sim = window.setInterval(() => {
          const p = preparedRef.current;
          if (!p || !engine.current.following) return;
          e.simAt += (kmh / 3.6) * (everyMs / 1000) * faster;
          const [lat, lon] = pointAlong(p, e.simAt);
          onFix({ lat, lon, accuracy: 5, speed: kmh / 3.6 });
        }, everyMs);
      },
      pause: () => {
        const e = engine.current;
        if (e.sim !== null) window.clearInterval(e.sim);
        e.sim = null;
      },
    };
    (window as unknown as { __jarvisNav?: typeof hook }).__jarvisNav = hook;
    return () => { delete (window as unknown as { __jarvisNav?: typeof hook }).__jarvisNav; };
  }, [open, begin, onFix, source]);

  if (!open) return null;

  // -- what is shown -------------------------------------------------------------
  const steps = route?.steps ?? [];
  const following = phase === 'following';
  const nextIndex = progress?.next ?? 1;
  const nextTurn = steps[Math.min(nextIndex, steps.length - 1)];
  const remainingTime = route && prepared && progress
    ? route.duration * (prepared.total ? progress.remaining / prepared.total : 0) : route?.duration ?? 0;
  const eta = new Date(Date.now() + remainingTime * 1000)
    .toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  const SECURE = secure();
  // The same page at the https address, opening straight into Directions there.
  const httpsHere = https?.url
    ? https.url.replace(/\/+$/, '') + (window.location.pathname || '/') + '#directions' : '';
  const HAS_GEO = hasGeo();
  const GPS_OK = SECURE && HAS_GEO;
  const gpsNote = !SECURE
    ? (
      <div className="nav__note nav__note--warn" role="note">
        <strong>GPS isn’t available on this connection.</strong> This page is open over plain http://, and phones
        only share their location with https:// pages.{' '}
        {https?.next === 'open' && httpsHere ? (
          <>JARVIS already has an https address: <a href={httpsHere}>open Directions there</a> (and add that page
            to your home screen instead of this one). GPS works on it.</>
        ) : https?.next === 'serve' ? (
          <>Your tailnet’s HTTPS certificates are on, so JARVIS can give this phone an https address.{' '}
            <button className="mini-action" onClick={() => void sendToJarvis('set up https for my phone')}>
              Set it up
            </button>{' '}(JARVIS asks you first), then open the address it gives you.</>
        ) : https?.next === 'connect' ? (
          <>Tailscale isn’t connected on the PC right now; once it is, JARVIS can give this phone an https
            address.</>
        ) : https?.next === 'install' ? (
          <>Tailscale isn’t installed on the PC, so there’s no https address to give this phone.</>
        ) : (
          <>To fix it: in the Tailscale admin console, open <em>DNS</em> and turn on <em>HTTPS Certificates</em>.
            Then come back here: JARVIS will offer to set up the https address.</>
        )}{' '}
        {https?.next === 'open' ? 'Here' : 'Until then'}, type a start and a destination: you’ll get the route and
        every turn, but it can’t follow you live.
      </div>
    )
    : !HAS_GEO
      ? <div className="nav__note nav__note--warn" role="note">This browser doesn’t offer GPS, so it can show a typed route but can’t follow you.</div>
      : null;

  return (
    <div className="nav" role="dialog" aria-modal="true" aria-label="Directions">
      <header className="nav__head">
        <h2 className="nav__title">Directions</h2>
        {source === 'simulated' && following && <span className="nav__sim">SIMULATED POSITION</span>}
        {following
          ? <button className="btn btn--danger nav__stop" onClick={close}>Stop</button>
          : <button className="btn nav__close" onClick={close} aria-label="Close directions">Close</button>}
      </header>

      {following && nextTurn && (
        <div className={`nav__banner ${progress?.off ? 'nav__banner--off' : ''}`} aria-live="polite">
          {progress?.off
            ? <div className="nav__banner-text">{rerouting ? 'Off the route: rerouting…' : 'Off the route'}</div>
            : (
              <>
                <span className="nav__arrow" aria-hidden="true">{arrow(nextTurn)}</span>
                <div className="nav__banner-main">
                  <div className="nav__banner-dist">{progress ? shortDistance(progress.toNext, units) : '…'}</div>
                  <div className="nav__banner-text">{nextTurn.instruction}</div>
                </div>
              </>
            )}
        </div>
      )}

      <div className="nav__map-wrap">
        {config
          ? (
            <ErrorBoundary where="The map">
              <Suspense fallback={<div className="nav__map nav__map--loading">Loading the map…</div>}>
                <NavMap config={config} route={route} position={position} follow={following} focus={focus}
                        onTileError={() => setTileTrouble(true)} />
              </Suspense>
            </ErrorBoundary>
          )
          : <div className="nav__map nav__map--loading">{configError ? `The map can’t load: ${configError}` : 'Loading the map…'}</div>}
      </div>

      <section className="nav__sheet">
        {error && <div className="nav__note nav__note--error" role="alert">{error}</div>}
        {tileTrouble && (
          <div className="nav__note">Some map tiles didn’t load (no internet, or OpenStreetMap is busy). The route and spoken turns still work.</div>
        )}

        {(phase === 'form' || phase === 'locating' || phase === 'routing') && (
          <form className="nav__form" onSubmit={(event) => { event.preventDefault(); submit(); }}>
            {gpsNote}
            <label className="nav__field">
              <span>From</span>
              {fromGps
                ? (
                  <span className="nav__here">
                    My location (GPS)
                    <button type="button" className="nav__link" onClick={() => setFromGps(false)}>type a place instead</button>
                  </span>
                )
                : <input value={fromText} onChange={(e) => setFromText(e.target.value)} placeholder="A place or an address"
                         autoComplete="off" enterKeyHint="next" />}
            </label>
            {!fromGps && GPS_OK && (
              <button type="button" className="btn nav__use-gps" onClick={() => { setFromGps(true); setError(''); }}>
                Use my location
              </button>
            )}
            <label className="nav__field">
              <span>To</span>
              <input value={toText} onChange={(e) => setToText(e.target.value)} placeholder="Where to"
                     autoComplete="off" enterKeyHint="go" />
            </label>
            {places.length > 0 && (
              <div className="nav__places" role="group" aria-label="Saved places">
                {places.slice(0, 8).map((place) => (
                  <button type="button" key={place.name} className="btn btn--small nav__place" title={place.address}
                          onClick={() => { setToText(place.name); setError(''); }}>
                    {place.name[0].toUpperCase() + place.name.slice(1)}
                  </button>
                ))}
              </div>
            )}
            <button type="submit" className="btn btn--primary nav__go" disabled={phase !== 'form'}>
              {phase === 'locating' ? 'Waiting for a GPS fix…' : phase === 'routing' ? 'Finding the route…' : 'Find route'}
            </button>
            <p className="nav__privacy">
              Driving only. The places you type, a rough area, and the route’s start and end go to OpenStreetMap’s
              servers, with nothing that names you. Nothing about the trip is saved.
              {places.length > 0
                ? ' A saved place sends the address you saved for it.'
                : ' Say “save home as …” once, then “directions home”.'}
            </p>
          </form>
        )}

        {route && phase !== 'form' && phase !== 'locating' && phase !== 'routing' && (
          <>
            <div className="nav__summary">
              <div>
                <div className="nav__summary-main">
                  {following && progress
                    ? `${shortDistance(progress.remaining, units)} · ${minutes(remainingTime)} · arrive ${eta}`
                    : `${shortDistance(route.distance, units)} · ${minutes(route.duration)}`}
                </div>
                <div className="nav__summary-sub">
                  {route.start.name} → {route.end.name}
                </div>
              </div>
              <button className="btn btn--small nav__units" onClick={() => {
                const next = units === 'metric' ? 'imperial' : 'metric';
                setUnits(next);
                try { localStorage.setItem(UNITS_KEY, next); } catch { /* not kept: fine */ }
              }} aria-label="Switch units">{units === 'metric' ? 'km' : 'mi'}</button>
            </div>

            {phase === 'ready' && (
              <div className="nav__actions">
                {GPS_OK
                  ? <button className="btn btn--primary nav__start" onClick={() => void begin('gps')}>Start</button>
                  : gpsNote}
                <button className="btn" onClick={() => { setPhase('form'); setError(''); }}>Change</button>
              </div>
            )}
            {phase === 'arrived' && (
              <div className="nav__note nav__note--ok">You have arrived at {route.end.name}.</div>
            )}

            {following && (
              <div className="nav__status">
                {said && <div className="nav__said">{voiceOn ? '🔊' : '🔇'} “{said}”</div>}
                {!voiceOn && <div className="nav__note">Turns aren’t spoken: JARVIS’s voice is off in Settings.</div>}
                {awake === 'unavailable' && (
                  <div className="nav__note">This browser can’t keep the screen on: set Auto-Lock to Never while driving, or navigation pauses when the phone locks.</div>
                )}
                {position && source === 'gps' && (
                  <div className="nav__gps">GPS accuracy ±{Math.round(position.accuracy)} m</div>
                )}
              </div>
            )}

            <ol className="nav__steps" aria-label="Every turn">
              {steps.map((step, index) => (
                <li key={`${index}-${step.instruction}`}
                    className={`nav__step ${following && index === nextIndex ? 'nav__step--next' : ''} ${following && index < nextIndex ? 'nav__step--done' : ''}`}>
                  <button className="nav__step-btn" onClick={() => { setFocus(step.location); if (!following) say(step.instruction); }}>
                    <span className="nav__step-arrow" aria-hidden="true">{arrow(step)}</span>
                    <span className="nav__step-text">{step.instruction}</span>
                    <span className="nav__step-dist">
                      {index > 0 ? shortDistance(steps[index - 1].distance, units) : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </>
        )}
      </section>
    </div>
  );
}
