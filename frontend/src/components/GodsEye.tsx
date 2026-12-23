import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 56): God's eye view. A globe drawn here from OpenStreetMap's own map tiles (no 3D library:
 *  each dot of the ball is worked back to the place on the map under it), which turns with a drag and zooms with the
 *  wheel. On it: flights (adsb.lol, round the middle of the view), satellites (CelesTrak's orbits, worked out on the
 *  PC) and ships (only with the owner's own aisstream.io key). Military ones are left out on the PC before anything
 *  gets here (services/gods_eye.py). Click one for its details. Opened by "god's eye view". */

interface Thing {
  id: string; kind: 'flight' | 'satellite' | 'ship'; name: string; lat: number; lon: number;
  [field: string]: unknown;
}
interface Status { has_ship_key: boolean; attribution: string; tiles: string }
interface View { lat: number; lon: number; zoom: number }
type Layer = 'flights' | 'satellites' | 'ships';

const D = Math.PI / 180;
const TILE_ZOOM = 3;                 // 64 tiles, fetched once per visit
const TILES = 1 << TILE_ZOOM;
const MOSAIC = 256 * TILES;
const MAX_MERC = 85.0511 * D;
const COLORS: Record<Thing['kind'], string> = { flight: '#ffc861', satellite: '#c8f6ff', ship: '#3be0b0' };

function clampLat(lat: number) { return Math.max(-85, Math.min(85, lat)); }
function wrapLon(lon: number) { return ((((lon + 180) % 360) + 360) % 360) - 180; }

/** Where a place is on the ball, and whether it's on the side facing us. */
function project(lat: number, lon: number, view: View, cx: number, cy: number, r: number) {
  const p = lat * D, l = (lon - view.lon) * D, p0 = view.lat * D;
  const front = Math.sin(p0) * Math.sin(p) + Math.cos(p0) * Math.cos(p) * Math.cos(l);
  const x = r * Math.cos(p) * Math.sin(l);
  const y = r * (Math.cos(p0) * Math.sin(p) - Math.sin(p0) * Math.cos(p) * Math.cos(l));
  return { x: cx + x, y: cy - y, front: front > 0 };
}

/** The ball itself: each dot worked back to latitude and longitude, then read from the map tiles. */
function paintBall(size: number, view: View, land: ImageData | null): ImageData {
  const out = new ImageData(size, size);
  const px = out.data;
  const half = size / 2;
  const p0 = view.lat * D, l0 = view.lon * D;
  const s0 = Math.sin(p0), c0 = Math.cos(p0);
  const map = land?.data;
  for (let j = 0; j < size; j++) {
    const dy = 1 - (j + 0.5) / half;
    for (let i = 0; i < size; i++) {
      const dx = (i + 0.5) / half - 1;
      const rho2 = dx * dx + dy * dy;
      if (rho2 > 1) continue;
      const cosc = Math.sqrt(1 - rho2);
      const lat = Math.asin(Math.max(-1, Math.min(1, cosc * s0 + dy * c0)));
      const lon = l0 + Math.atan2(dx, cosc * c0 - dy * s0);
      const light = 0.42 + 0.58 * cosc;
      let r = 18, g = 52, b = 92;
      if (map) {
        if (Math.abs(lat) > MAX_MERC) { r = 205; g = 225; b = 238; }
        else {
          // Blended from the four map pixels round the spot, so coasts are smooth up close.
          const fx = ((((lon / D + 180) / 360) % 1) + 1) % 1 * MOSAIC - 0.5;
          const fy = Math.min(MOSAIC - 1.001, Math.max(0, (1 - Math.log(Math.tan(Math.PI / 4 + lat / 2)) / Math.PI) / 2 * MOSAIC - 0.5));
          const x0 = Math.floor(fx), y0 = Math.floor(fy), ax = fx - x0, ay = fy - y0;
          const xa = ((x0 % MOSAIC) + MOSAIC) % MOSAIC, xb = (xa + 1) % MOSAIC;
          const ra = y0 * MOSAIC, rb = Math.min(MOSAIC - 1, y0 + 1) * MOSAIC;
          const p00 = (ra + xa) * 4, p10 = (ra + xb) * 4, p01 = (rb + xa) * 4, p11 = (rb + xb) * 4;
          const w00 = (1 - ax) * (1 - ay), w10 = ax * (1 - ay), w01 = (1 - ax) * ay, w11 = ax * ay;
          r = map[p00] * w00 + map[p10] * w10 + map[p01] * w01 + map[p11] * w11;
          g = map[p00 + 1] * w00 + map[p10 + 1] * w10 + map[p01 + 1] * w01 + map[p11 + 1] * w11;
          b = map[p00 + 2] * w00 + map[p10 + 2] * w10 + map[p01 + 2] * w01 + map[p11 + 2] * w11;
        }
      }
      // A hologram, not a photo: the tiles' pale sea goes deep navy and their land a glowing cyan, keeping the
      // borders, rivers and coasts the tiles draw.
      const k = (j * size + i) * 4;
      if (!map || (b - r > 25 && b > 140)) {
        px[k] = 8 + 14 * light; px[k + 1] = 26 + 38 * light; px[k + 2] = 52 + 70 * light;
      } else {
        const lum = (r + g + b) / 765;
        px[k] = (22 + 50 * lum) * light; px[k + 1] = (92 + 110 * lum) * light; px[k + 2] = (128 + 110 * lum) * light;
      }
      px[k + 3] = 255;
    }
  }
  return out;
}

function fields(thing: Thing): [string, string][] {
  const n = (v: unknown, unit: string, digits = 0) =>
    typeof v === 'number' ? `${v.toLocaleString(undefined, { maximumFractionDigits: digits })}${unit === '°' ? '' : ' '}${unit}` : '—';
  if (thing.kind === 'flight') {
    return [
      ['Type', String(thing.type || '—')], ['Registration', String(thing.registration || '—')],
      ['Height', thing.on_ground ? 'on the ground' : n(thing.altitude_ft, 'ft')],
      ['Speed', n(thing.speed_kt, 'knots')], ['Heading', n(thing.heading, '°')],
      ...(thing.emergency && thing.emergency !== 'none' ? [['Emergency', String(thing.emergency)] as [string, string]] : []),
      ['From', 'adsb.lol (ODbL)'],
    ];
  }
  if (thing.kind === 'satellite') {
    return [
      ['Catalogue no.', thing.id], ['Launched', String(thing.launch || '—')], ['Height', n(thing.alt_km, 'km')],
      ['Speed', n(thing.speed_kms, 'km/s', 2)], ['Once round', n(thing.period_min, 'minutes', 1)],
      ['Orbit from', `${String(thing.orbit_from || '—').replace('T', ' ')} UTC`],
      ['Where', 'worked out from CelesTrak’s published orbit: about right'],
    ];
  }
  return [['MMSI', thing.id], ['Speed', n(thing.speed_kt, 'knots', 1)], ['Heading', n(thing.heading, '°')],
          ['From', 'aisstream.io']];
}

export function GodsEye() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [layers, setLayers] = useState<Record<Layer, boolean>>({ flights: true, satellites: true, ships: true });
  const [things, setThings] = useState<Record<Layer, Thing[]>>({ flights: [], satellites: [], ships: [] });
  const [notes, setNotes] = useState<Record<Layer, string>>({ flights: '', satellites: '', ships: '' });
  const [picked, setPicked] = useState<Thing | null>(null);
  const [track, setTrack] = useState<number[][]>([]);
  const [settled, setSettled] = useState<View>({ lat: 30, lon: 0, zoom: 1 });
  const [key, setKey] = useState('');
  const [mapNote, setMapNote] = useState('');

  const canvas = useRef<HTMLCanvasElement | null>(null);
  const view = useRef<View>({ lat: 30, lon: 0, zoom: 1 });
  const land = useRef<ImageData | null>(null);
  const drag = useRef<{ x: number; y: number; moved: number } | null>(null);
  const spots = useRef<{ thing: Thing; x: number; y: number }[]>([]);
  const frame = useRef(0);
  const settleTimer = useRef(0);
  const drawRef = useRef<(quick?: boolean) => void>(() => undefined);

  // -- opening ------------------------------------------------------------------------------------------------
  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent).detail ?? {};
      const show = String(detail.show || 'everything');
      setLayers({ flights: show === 'everything' || show === 'flights', satellites: show === 'everything' || show === 'satellites',
                  ships: show === 'everything' || show === 'ships' });
      if (typeof detail.lat === 'number' && typeof detail.lon === 'number') {
        view.current = { lat: clampLat(detail.lat), lon: wrapLon(detail.lon), zoom: 1.6 };
        setSettled({ ...view.current });
      }
      setPicked(null);
      setOpen(true);
    };
    const closed = () => { setPicked(null); setOpen(false); };       // "close the globe"
    window.addEventListener('jarvis:globe', opened);
    window.addEventListener('jarvis:globe-close', closed);
    return () => {
      window.removeEventListener('jarvis:globe', opened);
      window.removeEventListener('jarvis:globe-close', closed);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [open]);

  // -- the map tiles, once ---------------------------------------------------------------------------------------
  const tilesAsked = useRef(false);
  useEffect(() => {
    if (!open || tilesAsked.current) return;
    tilesAsked.current = true;                  // once: the tiles are kept for every later opening
    let gone = false;
    (async () => {
      try {
        const now = await api.get<Status>('/globe');
        setStatus(now);
        if (!now.tiles) { setMapNote('The map tiles are switched off, so the globe is plain.'); return; }
        const mosaic = document.createElement('canvas');
        mosaic.width = MOSAIC; mosaic.height = MOSAIC;
        const paint = mosaic.getContext('2d');
        if (!paint) return;
        let failed = 0;
        await Promise.all(Array.from({ length: TILES * TILES }, (_, n) => new Promise<void>((done) => {
          const x = n % TILES, y = Math.floor(n / TILES);
          const img = new Image();
          img.crossOrigin = 'anonymous';
          img.onload = () => { paint.drawImage(img, x * 256, y * 256); done(); };
          img.onerror = () => { failed += 1; done(); };
          img.src = now.tiles.replace('{z}', String(TILE_ZOOM)).replace('{x}', String(x)).replace('{y}', String(y))
            .replace('{s}', 'a');
        })));
        if (failed === TILES * TILES) { setMapNote('The map tiles didn’t load, so the globe is plain.'); return; }
        try {
          land.current = paint.getImageData(0, 0, MOSAIC, MOSAIC);
        } catch {
          setMapNote('The map tiles can’t be read here, so the globe is plain.');
        }
        if (!gone) drawRef.current();
      } catch (error) {
        tilesAsked.current = false;               // try again next time it opens
        setMapNote((error as Error)?.message || 'The globe couldn’t start.');
      }
    })();
    return () => { gone = true; };
  }, [open]);

  // -- drawing ---------------------------------------------------------------------------------------------------
  const draw = useCallback((quick = false) => {
    const el = canvas.current;
    if (!el) return;
    const w = el.clientWidth, h = el.clientHeight;
    if (el.width !== w || el.height !== h) { el.width = w; el.height = h; }
    const ctx = el.getContext('2d');
    if (!ctx) return;
    const v = view.current;
    const r = Math.min(w, h) * 0.4 * v.zoom;
    const cx = w / 2, cy = h / 2;
    ctx.clearRect(0, 0, w, h);
    const glow = ctx.createRadialGradient(cx, cy, r * 0.9, cx, cy, r * 1.18);
    glow.addColorStop(0, 'rgba(90, 200, 250, 0.35)');
    glow.addColorStop(1, 'rgba(90, 200, 250, 0)');
    ctx.fillStyle = glow;
    ctx.beginPath(); ctx.arc(cx, cy, r * 1.18, 0, Math.PI * 2); ctx.fill();
    // The ball, at a lower detail while it's being turned so it keeps up with the hand.
    const size = Math.max(64, Math.min(quick ? 420 : 1100, Math.round(r * 2 * (quick ? 0.45 : 1))));
    const ball = document.createElement('canvas');
    ball.width = size; ball.height = size;
    ball.getContext('2d')?.putImageData(paintBall(size, v, land.current), 0, 0);
    ctx.save();
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.clip();
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(ball, cx - r, cy - r, r * 2, r * 2);
    ctx.restore();
    // Lines of latitude and longitude, every 30 degrees.
    ctx.strokeStyle = 'rgba(140, 220, 255, 0.18)';
    ctx.lineWidth = 1;
    const line = (pts: [number, number][]) => {
      ctx.beginPath();
      let pen = false;
      for (const [la, lo] of pts) {
        const p = project(la, lo, v, cx, cy, r);
        if (!p.front) { pen = false; continue; }
        if (pen) ctx.lineTo(p.x, p.y); else ctx.moveTo(p.x, p.y);
        pen = true;
      }
      ctx.stroke();
    };
    for (let la = -60; la <= 60; la += 30) line(Array.from({ length: 73 }, (_, k) => [la, -180 + k * 5] as [number, number]));
    for (let lo = -180; lo < 180; lo += 30) line(Array.from({ length: 35 }, (_, k) => [-85 + k * 5, lo] as [number, number]));
    // A satellite's path, when one is picked.
    if (track.length > 1) {
      ctx.strokeStyle = 'rgba(200, 246, 255, 0.7)';
      ctx.setLineDash([5, 4]);
      line(track.map(([la, lo]) => [la, lo] as [number, number]));
      ctx.setLineDash([]);
    }
    // The flights, satellites and ships.
    const shown: { thing: Thing; x: number; y: number }[] = [];
    (['ships', 'flights', 'satellites'] as Layer[]).forEach((layer) => {
      if (!layers[layer]) return;
      for (const thing of things[layer]) {
        const p = project(thing.lat, thing.lon, v, cx, cy, r);
        if (!p.front) continue;
        shown.push({ thing, x: p.x, y: p.y });
        ctx.fillStyle = COLORS[thing.kind];
        if (thing.kind === 'flight' && typeof thing.heading === 'number') {
          const ahead = project(thing.lat + Math.cos(thing.heading * D) * 0.6,
                                thing.lon + Math.sin(thing.heading * D) * 0.6 / Math.max(0.2, Math.cos(thing.lat * D)), v, cx, cy, r);
          const a = Math.atan2(ahead.y - p.y, ahead.x - p.x);
          ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(a);
          ctx.beginPath(); ctx.moveTo(5, 0); ctx.lineTo(-4, 3); ctx.lineTo(-2, 0); ctx.lineTo(-4, -3); ctx.closePath(); ctx.fill();
          ctx.restore();
        } else if (thing.kind === 'ship') {
          ctx.beginPath(); ctx.moveTo(p.x, p.y - 3.5); ctx.lineTo(p.x + 3.5, p.y); ctx.lineTo(p.x, p.y + 3.5);
          ctx.lineTo(p.x - 3.5, p.y); ctx.closePath(); ctx.fill();
        } else {
          const big = /^ISS|TIANGONG|CSS/i.test(thing.name);
          ctx.shadowColor = 'rgba(200, 246, 255, 0.9)'; ctx.shadowBlur = big ? 10 : 5;
          ctx.beginPath(); ctx.arc(p.x, p.y, big ? 3.6 : 2, 0, Math.PI * 2); ctx.fill();
          ctx.shadowBlur = 0;
          if (big) { ctx.font = '11px system-ui, sans-serif'; ctx.fillText(thing.name.replace(/\s*\(.*\)/, ''), p.x + 6, p.y - 6); }
        }
        if (picked && picked.id === thing.id && picked.kind === thing.kind) {
          ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 1.5;
          ctx.beginPath(); ctx.arc(p.x, p.y, 9, 0, Math.PI * 2); ctx.stroke();
        }
      }
    });
    spots.current = shown;
  }, [layers, things, picked, track]);
  drawRef.current = draw;

  const redraw = useCallback((quick = false) => {
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => drawRef.current(quick));
  }, []);

  useEffect(() => { if (open) redraw(); }, [open, draw, redraw]);
  useEffect(() => {
    if (!open) return;
    const resized = () => redraw();
    window.addEventListener('resize', resized);
    return () => window.removeEventListener('resize', resized);
  }, [open, redraw]);

  // -- turning and zooming ---------------------------------------------------------------------------------------
  const settle = () => {
    window.clearTimeout(settleTimer.current);
    settleTimer.current = window.setTimeout(() => { setSettled({ ...view.current }); redraw(); }, 900);
  };
  const down = (event: React.PointerEvent) => {
    (event.target as Element).setPointerCapture?.(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, moved: 0 };
  };
  const move = (event: React.PointerEvent) => {
    const d = drag.current;
    const el = canvas.current;
    if (!d || !el) return;
    const r = Math.min(el.clientWidth, el.clientHeight) * 0.4 * view.current.zoom;
    const dx = event.clientX - d.x, dy = event.clientY - d.y;
    d.x = event.clientX; d.y = event.clientY; d.moved += Math.abs(dx) + Math.abs(dy);
    view.current = { ...view.current, lon: wrapLon(view.current.lon - (dx / r) / D),
                     lat: clampLat(view.current.lat + (dy / r) / D) };
    redraw(true);
    settle();
  };
  const up = (event: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d || d.moved > 6) return;
    const el = canvas.current;
    if (!el) return;
    const box = el.getBoundingClientRect();
    const x = event.clientX - box.left, y = event.clientY - box.top;
    let best: Thing | null = null, far = 14;
    for (const spot of spots.current) {
      const gap = Math.hypot(spot.x - x, spot.y - y);
      if (gap < far) { far = gap; best = spot.thing; }
    }
    setPicked(best);
  };
  const wheel = (event: React.WheelEvent) => {
    view.current = { ...view.current, zoom: Math.max(0.7, Math.min(3.5, view.current.zoom * Math.exp(-event.deltaY * 0.0012))) };
    redraw(true);
    settle();
  };

  // -- the data: asked when something changes and now and then, only while the globe is open ----------------------
  const ask = useCallback(async (layer: Layer) => {
    const v = view.current;
    try {
      if (layer === 'flights') {
        const got = await api.get<{ flights: Thing[]; left_out: number }>(
          `/globe/flights?lat=${v.lat.toFixed(1)}&lon=${v.lon.toFixed(1)}&radius=250`);
        setThings((now) => ({ ...now, flights: got.flights }));
        setNotes((now) => ({ ...now, flights: `${got.flights.length} within 250 nautical miles of the middle` +
          (got.left_out ? ` (${got.left_out} military left out)` : '') }));
      } else if (layer === 'satellites') {
        const got = await api.get<{ satellites: Thing[] }>('/globe/satellites');
        setThings((now) => ({ ...now, satellites: got.satellites }));
        setNotes((now) => ({ ...now, satellites: `${got.satellites.length}: space stations and the brightest` }));
      } else {
        const got = await api.get<{ ships: Thing[]; off?: string }>(
          `/globe/ships?lat=${v.lat.toFixed(1)}&lon=${v.lon.toFixed(1)}`);
        setThings((now) => ({ ...now, ships: got.ships }));
        setNotes((now) => ({ ...now, ships: got.off || `${got.ships.length} near the middle` }));
      }
    } catch (error) {
      setNotes((now) => ({ ...now, [layer]: (error as Error)?.message || 'That didn’t come.' }));
    }
  }, []);

  useEffect(() => {
    if (!open || !layers.flights) return;
    void ask('flights');
    const timer = window.setInterval(() => { if (!document.hidden) void ask('flights'); }, 20000);
    return () => window.clearInterval(timer);
  }, [open, layers.flights, settled, ask]);
  useEffect(() => {
    if (!open || !layers.satellites) return;
    void ask('satellites');
    const timer = window.setInterval(() => { if (!document.hidden) void ask('satellites'); }, 15000);
    return () => window.clearInterval(timer);
  }, [open, layers.satellites, ask]);
  useEffect(() => {
    if (!open || !layers.ships) return;
    void ask('ships');
    const timer = window.setInterval(() => { if (!document.hidden) void ask('ships'); }, 60000);
    return () => window.clearInterval(timer);
  }, [open, layers.ships, settled, ask, status?.has_ship_key]);

  // A picked satellite's path; a picked thing follows its fresh data.
  useEffect(() => {
    setTrack([]);
    if (!picked || picked.kind !== 'satellite') return;
    api.get<{ path: number[][] }>(`/globe/satellites/${encodeURIComponent(picked.id)}/path`)
      .then((got) => setTrack(got.path)).catch(() => undefined);
  }, [picked?.id, picked?.kind]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!picked) return;
    const layer: Layer = picked.kind === 'flight' ? 'flights' : picked.kind === 'satellite' ? 'satellites' : 'ships';
    const fresh = things[layer].find((t) => t.id === picked.id);
    if (fresh && fresh !== picked) setPicked(fresh);
  }, [things]); // eslint-disable-line react-hooks/exhaustive-deps

  const saveKey = async () => {
    try {
      const got = await api.post<{ has_ship_key: boolean }>('/globe/ship-key', { key });
      setKey('');
      setStatus((now) => (now ? { ...now, has_ship_key: got.has_ship_key } : now));
    } catch (error) {
      setNotes((now) => ({ ...now, ships: (error as Error)?.message || 'The key wasn’t saved.' }));
    }
  };

  if (!open) return null;
  const toggle = (layer: Layer) => setLayers((now) => ({ ...now, [layer]: !now[layer] }));
  return (
    <section className="globe" aria-label="God's eye view">
      <canvas ref={canvas} className="globe__canvas" onPointerDown={down} onPointerMove={move} onPointerUp={up}
              onPointerCancel={() => { drag.current = null; }} onWheel={wheel}
              aria-label="The globe: drag to turn it, scroll to zoom, click a dot for its details" />
      <header className="globe__top">
        <span className="globe__title">God’s eye view</span>
        <div className="globe__layers">
          {(['flights', 'satellites', 'ships'] as Layer[]).map((layer) => (
            <button key={layer} type="button" aria-pressed={layers[layer]}
                    className={`globe__layer globe__layer--${layer}${layers[layer] ? ' is-on' : ''}`} onClick={() => toggle(layer)}>
              {layer[0].toUpperCase() + layer.slice(1)} {layers[layer] && things[layer].length ? `(${things[layer].length})` : ''}
            </button>
          ))}
        </div>
        <button type="button" className="globe__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </header>
      <ul className="globe__notes">
        {(['flights', 'satellites', 'ships'] as Layer[]).filter((l) => layers[l] && notes[l]).map((l) => (
          <li key={l}><b>{l[0].toUpperCase() + l.slice(1)}:</b> {notes[l]}</li>
        ))}
        {mapNote && <li>{mapNote}</li>}
      </ul>
      {layers.ships && status && !status.has_ship_key && (
        <div className="globe__key">
          <span>Ships need your own free aisstream.io key:</span>
          <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)}
                 placeholder="aisstream.io key" aria-label="aisstream.io key" />
          <button type="button" disabled={!key.trim()} onClick={() => void saveKey()}>Save</button>
        </div>
      )}
      {picked && (
        <aside className={`globe__card globe__card--${picked.kind}`} aria-label={`${picked.name} details`}>
          <div className="globe__card-head">
            <span className="globe__card-name">{picked.name}</span>
            <button type="button" className="globe__close" aria-label="Close details" onClick={() => setPicked(null)}>×</button>
          </div>
          <span className="globe__card-kind">{picked.kind} · {Math.abs(picked.lat).toFixed(2)}°{picked.lat >= 0 ? 'N' : 'S'},{' '}
            {Math.abs(picked.lon).toFixed(2)}°{picked.lon >= 0 ? 'E' : 'W'}</span>
          <dl>
            {fields(picked).map(([name, value]) => (<div key={name}><dt>{name}</dt><dd>{value}</dd></div>))}
          </dl>
        </aside>
      )}
      <footer className="globe__credit">{status?.attribution ?? ''} · drag to turn, scroll to zoom, click a dot</footer>
    </section>
  );
}
