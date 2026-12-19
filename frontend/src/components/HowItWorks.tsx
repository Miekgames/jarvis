/**
 * How JARVIS works, for showing to people who have never used it (2.5).
 *
 * A drawing over the whole screen: six steps from asking to being answered, what stays on this PC and what uses
 * the internet. Tap a part to read about it, or pick a request and follow it all the way through. Nothing is sent
 * or done by that: the words say so, and nothing here calls anything but GET /how-it-works.
 *
 * The words are the backend's (services/how_it_works.py), worked out from how this copy is set up right now. The
 * drawing is lib/howItWorks.ts. Opened by "show me how you work", the menu and the palette; Esc closes it.
 */
import { createElement, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';

import { api } from '../lib/api';
import { onFrame } from '../lib/frames';
import {
  aloud, draw, inOrder, page, poster, readingTime, wayTo, type Example, type Paint, type Picture, type Shape, type StepId,
} from '../lib/howItWorks';
import { voice } from '../lib/voice';
import { useStore } from '../state/store';
import '../styles/howitworks.css';

type Part = StepId | 'memory';

/** The screen's own colours, so it follows the theme. */
const SCREEN: Paint = {
  accent: 'var(--accent)', ink: 'var(--ink)', soft: 'var(--how-soft)', faint: 'var(--how-faint)', card: 'var(--how-card)',
  cardOn: 'var(--how-card-on)', zone: 'var(--how-zone)', net: 'var(--how-net)', netCard: 'var(--how-net-card)', on: 'var(--void)',
};
/** Narrower than this and the steps go down the page instead of across. */
const TALL_UNDER = 760;
/** How long the dot takes over one line, and how long it rests at the internet. */
const LINE_MS = 800;

const camel = (name: string) => name.replace(/-([a-z])/g, (_, letter: string) => letter.toUpperCase());

/** The shapes as React elements. Colours go in `style`, where var() works everywhere. */
function Shapes({ shapes, tap, label }: { shapes: Shape[]; tap: (part: Part) => void; label: (part: Part) => string }) {
  const one = (shape: Shape | string, key: number): ReactNode => {
    if (typeof shape === 'string') return shape;
    const [tag, attributes, inside] = shape;
    const props: Record<string, unknown> = { key };
    const style: Record<string, string | number> = {};
    for (const [name, value] of Object.entries(attributes)) {
      if (name === 'fill' || name === 'stroke') style[name] = value;
      else if (name === 'opacity') style.opacity = value;
      else if (name.startsWith('data-')) props[name] = value;
      else props[camel(name)] = value;
    }
    if (Object.keys(style).length) props.style = style as CSSProperties;
    const part = attributes['data-step'] as Part | undefined;
    if (part) {
      props.className = 'how__part';
      props.role = 'button';
      props.tabIndex = 0;
      props['aria-label'] = label(part);
      props.onClick = () => tap(part);
      props.onKeyDown = (event: React.KeyboardEvent) => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.stopPropagation(); tap(part); }
      };
    }
    return createElement(tag, props, inside?.map(one));
  };
  return <>{shapes.map(one)}</>;
}

export function HowItWorks() {
  const open = useStore((s) => s.howItWorks);
  const calm = useStore((s) => !!s.settings.theme?.reduced_motion);
  const [picture, setPicture] = useState<Picture | null>(null);
  const [problem, setProblem] = useState('');
  const [example, setExample] = useState<Example | null>(null);
  const [at, setAt] = useState<Part | null>(null);
  const [playing, setPlaying] = useState(false);
  const [tall, setTall] = useState(() => window.innerWidth < TALL_UNDER);
  const [saved, setSaved] = useState('');
  const [more, setMore] = useState(false);              // "Show more detail"; everybody starts with the simple version
  const [reading, setReading] = useState(false);
  const reader = useRef(0);
  const presses = useRef(0);
  const spoken = useStore((s) => s.settings.voice);
  const view = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const dot = useRef<SVGCircleElement>(null);
  const cameFrom = useRef<HTMLElement | null>(null);

  const hush = useCallback(() => {
    if (!reader.current) return;
    reader.current = 0;
    setReading(false);
    voice.stopSpeaking();
  }, []);
  const close = useCallback(() => { hush(); useStore.setState({ howItWorks: false }); }, [hush]);
  const load = useCallback(() => {
    setProblem('');
    api.get<Picture>('/how-it-works').then(setPicture)
      .catch((error) => setProblem((error as Error)?.message || 'JARVIS isn’t answering.'));
  }, []);

  // Fresh every time it's opened: what it says depends on how JARVIS is set up now.
  useEffect(() => {
    if (!open) return;
    setExample(null); setAt(null); setPlaying(false); setSaved(''); setMore(false);
    load();
    cameFrom.current = document.activeElement as HTMLElement | null;
    view.current?.focus({ preventScroll: true });
    return () => { hush(); cameFrom.current?.focus?.({ preventScroll: true }); };
  }, [open, load, hush]);

  useEffect(() => {
    if (!open || !view.current) return;
    const watch = new ResizeObserver(([entry]) => setTall(entry.contentRect.width < TALL_UNDER));
    watch.observe(view.current);
    return () => watch.disconnect();
  }, [open]);

  const order = useMemo(() => (picture?.steps ?? []).map((step) => step.id), [picture]);
  const step = picture?.steps.find((s) => s.id === at) ?? null;
  const drawing = useMemo(
    () => (picture ? draw(picture, tall, SCREEN, { at: at === 'memory' ? null : at, example }) : null),
    [picture, tall, at, example],
  );

  const follow = useCallback((next: Example) => { hush(); setExample(next); setAt(order[0] ?? null); setPlaying(true); }, [order, hush]);
  const go = useCallback((by: number) => {
    hush();
    setPlaying(false);
    setAt((now) => {
      const i = now && now !== 'memory' ? order.indexOf(now) : -1;
      return order[Math.min(order.length - 1, Math.max(0, i + by))] ?? now;
    });
  }, [order, hush]);
  const tap = useCallback((part: Part) => {
    hush();
    setPlaying(false);
    if (part === 'memory') setExample(null);              // it isn't a step of a request
    setAt(part);
  }, [hush]);

  /** Out loud, with the drawing following along: from the step that's up, or all of it. */
  const readOut = async () => {
    if (reading) { hush(); return; }
    if (!picture) return;
    const mine = Date.now();
    reader.current = mine;
    presses.current += 1;
    setReading(true); setPlaying(false); setSaved('');
    for (const part of aloud(picture, example, at)) {
      setAt(part.at);
      const began = Date.now();
      // (The space: the voice won't say the same line twice in a row, which is what "again" asks for here.)
      await voice.speak(`${part.text}${' '.repeat(presses.current % 3)}`, {
        engine: spoken?.tts_engine === 'browser' ? 'browser' : 'edge', voice: spoken?.voice, rate: spoken?.rate ?? 1,
      });
      if (reader.current !== mine) return;                            // stopped, or something else was picked
      if (voice.lastSpeakInterrupted) break;
      if (Date.now() - began < 500) { setSaved('This browser can’t read it out loud right now.'); break; }
    }
    reader.current = 0;
    setReading(false);
  };

  const words = example && step ? example.steps[step.id]
    : step ? step.detail : at === 'memory' ? picture?.memory.detail ?? '' : picture?.lead ?? '';

  // Following a request: each step stays long enough to be read out loud, then the next one.
  useEffect(() => {
    if (!open || !playing || !example || !step) return;
    const timer = window.setTimeout(() => {
      const next = order[order.indexOf(step.id) + 1];
      if (next) setAt(next); else setPlaying(false);
    }, readingTime(words));
    return () => window.clearTimeout(timer);
  }, [open, playing, example, step, words, order]);

  // The dot: along the line to this step, to the internet and back if this request goes there, and home at the end.
  useEffect(() => {
    const mark = dot.current;
    if (!mark) return;
    mark.style.opacity = '0';
    if (!open || calm || !example || !step || !svg.current) return;
    const way = wayTo(example, step.id, order);
    if (step.id === 'answer') way.push({ route: 'answer-you' });
    const lines = way.map(({ route, back }) => ({
      path: svg.current!.querySelector<SVGPathElement>(`[data-route="${route}"]`), back,
    })).filter((l): l is { path: SVGPathElement; back: boolean | undefined } => !!l.path);
    if (!lines.length) return;
    const lengths = lines.map(({ path }) => path.getTotalLength());
    // The way home is the long one, and gets longer to do it in.
    const takes = lengths.map((length) => Math.max(LINE_MS, Math.min(2200, length * 1.7)));
    let began = 0;
    const stop = onFrame((now) => {
      began = began || now;
      let gone = now - began;
      let i = 0;
      while (i < lines.length - 1 && gone > takes[i]) { gone -= takes[i]; i += 1; }
      const t = Math.min(1, gone / takes[i]);
      const eased = t < 0.5 ? 2 * t * t : 1 - ((2 - 2 * t) ** 2) / 2;
      const point = lines[i].path.getPointAtLength(lengths[i] * (lines[i].back ? 1 - eased : eased));
      mark.setAttribute('cx', String(point.x));
      mark.setAttribute('cy', String(point.y));
      mark.style.opacity = '1';
      if (i === lines.length - 1 && t >= 1) stop();
    });
    return stop;
  }, [open, calm, example, step, order, tall]);

  // On a phone the drawing is longer than the screen: keep the step being talked about in sight.
  useEffect(() => {
    if (!open || !tall || !at) return;
    svg.current?.querySelector(`[data-step="${at}"]`)?.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' });
  }, [open, tall, at, calm]);

  // Its keys are its own while it's open: Space would otherwise start the microphone underneath it.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (document.querySelector('.confirm-layer') || event.ctrlKey || event.metaKey || event.altKey) return;
      const button = (event.target as HTMLElement | null)?.closest?.('button, [role="button"]');
      if (event.key === 'Escape') close();
      else if (event.key === 'ArrowRight') go(1);
      else if (event.key === 'ArrowLeft') go(-1);
      else if (event.key === ' ' && !button && reader.current) hush();
      else if (event.key === ' ' && !button && example) setPlaying((on) => !on);
      else if (event.key === 'Tab') { keepInside(event, view.current); return; }
      else if (event.key === ' ' || event.key === 'Enter') {
        if (button) return;
      } else return;
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, close, go, example, hush]);

  const save = useCallback(async () => {
    if (!picture) return;
    setSaved('Making the picture…');
    try {
      setSaved(await saveAsPicture(picture));
    } catch (error) {
      setSaved(`The picture couldn’t be made: ${(error as Error)?.message || 'this browser refused'}.`);
    }
  }, [picture]);

  const savePage = () => {
    if (!picture) return;
    keep(new Blob([page(picture)], { type: 'text/html;charset=utf-8' }), PAGE);
    setSaved(`Your browser is saving ${PAGE}. Anybody can open it, without JARVIS.`);
  };

  if (!open) return null;

  const label = (part: Part) => {
    const one = part === 'memory' ? picture?.memory : picture?.steps.find((s) => s.id === part);
    return one ? `${one.title}. ${one.short}` : '';
  };
  const last = step?.id === order[order.length - 1];
  const uses = step && (example ? example.online.includes(step.id) : step.online);
  const title = at === 'memory' ? picture?.memory.title : step?.title;

  return (
    <div className="how" role="dialog" aria-modal="true" aria-label="How JARVIS works" ref={view} tabIndex={-1}>
      <header className="how__head">
        <h2 className="how__title">{picture?.title ?? 'How JARVIS works'}</h2>
        {saved && <span className="how__saved" role="status">{saved}</span>}
        {picture && <button className="btn how__save" onClick={() => void save()}>{tall ? 'Save picture' : 'Save as a picture'}</button>}
        {picture && <button className="btn how__save" onClick={savePage}>{tall ? 'Save page' : 'Save as a page'}</button>}
        <button className="btn how__close" onClick={close}>Close</button>
      </header>

      {!picture && (
        <div className="how__wait">
          {problem
            ? <><p>The diagram can’t be drawn right now: {problem}</p><button className="btn" onClick={load}>Try again</button></>
            : <p>Drawing it…</p>}
        </div>
      )}

      {picture && drawing && (
        <>
          <div className="how__drawing">
            <svg ref={svg} viewBox={`0 0 ${drawing.width} ${drawing.height}`} className={tall ? 'how__svg how__svg--tall' : 'how__svg'}
                 role="group" aria-label={inOrder(picture)}>
              <Shapes shapes={drawing.shapes} tap={tap} label={label} />
              {Object.entries(drawing.routes).map(([name, d]) => (
                <path key={name} d={d} data-route={name} fill="none" stroke="none" pointerEvents="none" />
              ))}
              <circle ref={dot} r={tall ? 6 : 8} className="how__dot" style={{ opacity: 0 }} />
            </svg>
          </div>

          <section className="how__words" aria-live="polite">
            <div className="how__said">
              {step && <span className="how__number">{step.number}</span>}
              <div>
                {title && (
                  <h3 className="how__step">
                    {title}
                    {step && step.id !== 'you' && (
                      <span className={`how__where ${uses ? 'how__where--net' : ''}`}>
                        {!uses ? picture.zones.pc : example || step.id !== 'do' ? 'Uses the internet' : 'Sometimes uses the internet'}
                      </span>
                    )}
                  </h3>
                )}
                <p className="how__text">{words}</p>
                {!at && <p className="how__text how__text--small">{picture.sums_up}</p>}
                {example?.note && <p className="how__text how__text--small">{example.note}</p>}
                {more && !at && picture.numbers.length > 0 && (
                  <p className="how__numbers">
                    {picture.numbers.map((n) => <span key={n.label}><strong>{n.value}</strong> {n.label}</span>)}
                  </p>
                )}
                {more && !example && at && (
                  <ul className="how__more">
                    {(at === 'memory' ? picture.memory.more : step?.more ?? []).map((line) => <li key={line}>{line}</li>)}
                  </ul>
                )}
              </div>
            </div>
            <div className="how__controls">
              <button className="btn" aria-pressed={reading} onClick={() => void readOut()}>{reading ? 'Stop reading' : 'Read it out'}</button>
              {!example && (
                <button className="btn" aria-pressed={more} onClick={() => setMore(!more)}>{more ? 'Simple version' : 'Show more detail'}</button>
              )}
              {at && at !== 'memory' && (
                <>
                  <button className="btn" onClick={() => go(-1)} disabled={step?.id === order[0]}>Back</button>
                  {example && (
                    <button className="btn btn--primary" onClick={() => { hush(); if (last && !playing) follow(example); else setPlaying(!playing); }}>
                      {playing ? 'Pause' : last ? 'Play again' : 'Play'}
                    </button>
                  )}
                  <button className="btn" onClick={() => go(1)} disabled={last}>Next</button>
                </>
              )}
              {at && (
                <button className="btn how__all" onClick={() => { hush(); setPlaying(false); setExample(null); setAt(null); }}>
                  Whole picture
                </button>
              )}
            </div>
          </section>

          <section className="how__examples" aria-label="Follow a request">
            <span className="how__ask">Follow a request <em>(only shown, nothing is really sent or done)</em></span>
            <div className="how__chips">
              {picture.examples.map((one) => (
                <button key={one.id} className={`how__chip ${example?.id === one.id ? 'how__chip--on' : ''}`}
                        aria-pressed={example?.id === one.id} onClick={() => follow(one)}>
                  “{one.say}”
                </button>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  );
}

/** Tab goes round inside the view, not into the screen behind it. */
function keepInside(event: KeyboardEvent, root: HTMLElement | null) {
  const all = [...(root?.querySelectorAll<HTMLElement>('button:not(:disabled), [tabindex="0"]') ?? [])];
  if (!all.length) return;
  const here = document.activeElement as HTMLElement | null;
  const i = here ? all.indexOf(here) : -1;
  const next = event.shiftKey ? (i <= 0 ? all.length - 1 : i - 1) : (i === all.length - 1 ? 0 : i + 1);
  event.preventDefault();
  event.stopImmediatePropagation();
  all[next].focus();
}

const FILE = 'how-jarvis-works.png';
const PAGE = 'how-jarvis-works.html';

/** Hands a file to the browser to save. */
function keep(blob: Blob, name: string) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}

/** The drawing as a PNG: shared from a phone that can, otherwise saved by the browser. Returns what to say. */
async function saveAsPicture(picture: Picture): Promise<string> {
  const url = URL.createObjectURL(new Blob([poster(picture)], { type: 'image/svg+xml;charset=utf-8' }));
  let png: Blob;
  try {
    const image = new Image();
    await new Promise<void>((done, failed) => {
      image.onload = () => done();
      image.onerror = () => failed(new Error('the drawing didn’t load'));
      image.src = url;
    });
    const canvas = document.createElement('canvas');
    canvas.width = image.naturalWidth * 2;
    canvas.height = image.naturalHeight * 2;
    canvas.getContext('2d')?.drawImage(image, 0, 0, canvas.width, canvas.height);
    png = await new Promise<Blob>((done, failed) => {
      canvas.toBlob((blob) => (blob ? done(blob) : failed(new Error('this browser refused'))), 'image/png');
    });
  } finally {
    URL.revokeObjectURL(url);
  }
  const file = new File([png], FILE, { type: 'image/png' });
  if (window.matchMedia('(pointer: coarse)').matches && navigator.canShare?.({ files: [file] })) {
    try {
      await navigator.share({ files: [file], title: picture.title });
      return 'Shared.';
    } catch (error) {
      if ((error as Error)?.name === 'AbortError') return '';      // closed the share sheet: their choice
    }
  }
  keep(png, FILE);
  return `Your browser is saving ${FILE}.`;
}
