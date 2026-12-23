import { useEffect, useMemo, useState } from 'react';
import { useStore } from '../state/store';

/** 3.0 (the owner's list 57): the brain view. A glowing map of JARVIS, side on, whose parts light up only when
 *  that really happens: listening (the microphone is taking words), thinking (an answer is being worked out),
 *  doing (a tool is running), speaking (a reply is being said), seeing (camera mode or the virtual desk is on),
 *  remembering (memories, notes, documents or earlier talks were brought into an answer: the "brain.recalled"
 *  signal, which says only where from, never what). Opened by "brain view" ("show me your brain" is the second brain); it floats until closed. */

type Part = 'thinking' | 'doing' | 'seeing' | 'listening' | 'speaking' | 'remembering';
const PARTS: { key: Part; label: string; x: number; y: number; r: number }[] = [
  { key: 'thinking', label: 'Thinking', x: 98, y: 82, r: 36 },
  { key: 'doing', label: 'Doing', x: 162, y: 52, r: 27 },
  { key: 'seeing', label: 'Seeing', x: 240, y: 98, r: 26 },
  { key: 'listening', label: 'Listening', x: 168, y: 136, r: 27 },
  { key: 'speaking', label: 'Speaking', x: 92, y: 140, r: 21 },
  { key: 'remembering', label: 'Remembering', x: 176, y: 97, r: 19 },
];
const OUTLINE = 'M58 118 C40 78 82 28 142 28 C204 22 262 50 268 100 C272 140 244 164 204 164 C194 184 162 190 150 176 '
  + 'C120 182 80 172 70 152 C54 146 52 130 58 118 Z';
const RECALL_MS = 4000;

/** Dots and threads inside the outline, the same every time (a fixed seed). */
function neurons() {
  let seed = 7;
  const rand = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const dots: { x: number; y: number }[] = [];
  while (dots.length < 90) {
    const x = 60 + rand() * 205, y = 30 + rand() * 140;
    if (((x - 162) / 102) ** 2 + ((y - 100) / 66) ** 2 <= 1) dots.push({ x, y });
  }
  const links: [number, number][] = [];
  dots.forEach((a, i) => dots.forEach((b, j) => {
    if (j > i && Math.hypot(a.x - b.x, a.y - b.y) < 24) links.push([i, j]);
  }));
  return { dots, links };
}

function clock() { return new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' }); }

export function BrainView() {
  const [open, setOpen] = useState(false);
  const [recalled, setRecalled] = useState<{ at: number; from: string[] } | null>(null);
  const [log, setLog] = useState<string[]>([]);
  const [, tick] = useState(0);
  const state = useStore((s) => s.state);
  const camera = useStore((s) => s.cameraOn);
  const desk = useStore((s) => s.deskOn);
  const heard = useStore((s) => s.wakeStatus.phase === 'triggered');
  const net = useMemo(neurons, []);

  useEffect(() => {
    const opened = (event: Event) => setOpen((event as CustomEvent).detail?.open !== false);
    const remembered = (event: Event) => {
      const from = ((event as CustomEvent).detail?.from ?? []) as string[];
      setRecalled({ at: Date.now(), from });
      setLog((now) => [`${clock()} remembered: ${from.join(', ') || 'something'}`, ...now].slice(0, 6));
    };
    window.addEventListener('jarvis:brainview', opened);
    window.addEventListener('jarvis:brain-recalled', remembered);
    return () => {
      window.removeEventListener('jarvis:brainview', opened);
      window.removeEventListener('jarvis:brain-recalled', remembered);
    };
  }, []);

  // "Remembering" fades a few seconds after the memories were brought in.
  useEffect(() => {
    if (!recalled) return;
    const left = recalled.at + RECALL_MS - Date.now();
    if (left <= 0) return;
    const timer = window.setTimeout(() => tick((n) => n + 1), left + 20);
    return () => window.clearTimeout(timer);
  }, [recalled]);

  const lit: Record<Part, boolean> = {
    listening: state === 'listening' || heard,
    thinking: state === 'thinking',
    doing: state === 'working',
    speaking: state === 'speaking',
    seeing: camera || desk,
    remembering: !!recalled && Date.now() - recalled.at < RECALL_MS,
  };

  // The log: each part as it lights.
  const litKey = (Object.keys(lit) as Part[]).filter((k) => lit[k] && k !== 'remembering').join(',');
  useEffect(() => {
    if (!open || !litKey) return;
    setLog((now) => [`${clock()} ${litKey.replace(/,/g, ', ')}`, ...now].slice(0, 6));
  }, [litKey, open]);

  if (!open) return null;
  const glowing = PARTS.filter((p) => lit[p.key]);
  return (
    <section className="brainview" aria-label="Brain view">
      <div className="brainview__head">
        <span className="brainview__title">Brain view</span>
        <button type="button" className="brainview__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      <svg viewBox="0 0 300 215" className="brainview__svg" role="img"
           aria-label={glowing.length ? `Lit: ${glowing.map((p) => p.label).join(', ')}` : 'Resting'}>
        <defs>
          <radialGradient id="bv-glow">
            <stop offset="0%" stopColor="#bff1ff" stopOpacity="0.95" />
            <stop offset="55%" stopColor="#5ac8fa" stopOpacity="0.55" />
            <stop offset="100%" stopColor="#5ac8fa" stopOpacity="0" />
          </radialGradient>
        </defs>
        <path d={OUTLINE} className="brainview__outline" />
        <ellipse cx="216" cy="170" rx="30" ry="17" className="brainview__outline" />
        <path d="M190 172 C188 188 186 198 184 212" className="brainview__outline" />
        {net.links.map(([a, b]) => (
          <line key={`${a}-${b}`} x1={net.dots[a].x} y1={net.dots[a].y} x2={net.dots[b].x} y2={net.dots[b].y}
                className="brainview__thread" />
        ))}
        {net.dots.map((d, i) => {
          const near = glowing.some((p) => Math.hypot(p.x - d.x, p.y - d.y) < p.r);
          return <circle key={i} cx={d.x} cy={d.y} r={near ? 1.9 : 1.2} className={`brainview__dot${near ? ' is-lit' : ''}`} />;
        })}
        {PARTS.map((p) => (
          <g key={p.key} className={`brainview__part${lit[p.key] ? ' is-lit' : ''}`}>
            <circle cx={p.x} cy={p.y} r={p.r} fill="url(#bv-glow)" />
            <text x={p.x} y={p.y + 3} textAnchor="middle">{p.label}</text>
          </g>
        ))}
      </svg>
      <ul className="brainview__log" aria-label="What lit up">
        {log.length ? log.map((line, i) => <li key={`${i}-${line}`}>{line}</li>) : <li>Resting: nothing is lit right now.</li>}
      </ul>
    </section>
  );
}
