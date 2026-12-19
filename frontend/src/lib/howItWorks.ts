/**
 * The drawing of how JARVIS works (2.5): where everything goes, as shapes.
 *
 * One drawing, three uses. The screen shows it and lets you tap it (components/HowItWorks.tsx), "Save as a
 * picture" turns it into a PNG, and the guides carry it as docs/how-jarvis-works.svg. The words and the facts
 * aren't here: they come from the backend (services/how_it_works.py), which knows how this copy is set up.
 *
 * `wide` is for a computer: the steps side by side, what goes over the internet underneath them. `tall` is for a
 * phone: the steps down the page, the internet beside them.
 */

export interface Online { title: string; short: string }
export interface Step {
  id: StepId; number: number; title: string; short: string; detail: string; online: Online | null;
  /** "Show more detail". */
  more: string[];
}
export type StepId = 'you' | 'hear' | 'understand' | 'check' | 'do' | 'answer';
export interface Example {
  id: string; say: string; steps: Record<StepId, string>;
  /** Steps of this request that use the internet, that aren't needed, and that wait for a yes. */
  online: StepId[]; skips: StepId[]; waits: StepId[]; off?: boolean; stops?: boolean; note: string;
}
export interface Picture {
  title: string; lead: string; sums_up: string;
  steps: Step[];
  memory: { title: string; short: string; detail: string; on: boolean; more: string[] };
  numbers: { value: number; label: string }[];
  zones: { pc: string; online: string };
  examples: Example[];
}

/** A shape: its tag, its attributes, and what's inside it. `data-step` marks what can be tapped. */
export type Shape = [string, Record<string, string | number>, (Shape | string)[]?];

export interface Paint {
  accent: string; ink: string; soft: string; faint: string; card: string; cardOn: string; zone: string;
  net: string; netCard: string; on: string;
}
/** For a picture that stands on its own: the normal blue, written out. */
export const PRINTED: Paint = {
  accent: '#5ad2ff', ink: '#e9f5ff', soft: '#b4cadc', faint: '#5d7488', card: '#0d1b2a', cardOn: '#123049',
  zone: '#081220', net: '#b9a7ff', netCard: '#151a33', on: '#04070d',
};

export interface Drawing {
  width: number; height: number;
  shapes: Shape[];
  /** The lines a request travels, for the dot: "you-hear", "hear-online", … */
  routes: Record<string, string>;
}
export interface Follow { at: StepId | null; example: Example | null }

const FONT = "'Segoe UI', system-ui, -apple-system, Roboto, sans-serif";

/** Drawn on a 24 by 24 square, as lines. */
const ICONS: Record<string, string> = {
  you: 'M12 12a4.2 4.2 0 1 0 0-8.4 4.2 4.2 0 0 0 0 8.4ZM4 20.5c.9-4 4.100-6 8-6s7.100 2 8 6',
  hear: 'M12 14.500a3 3 0 0 0 3-3v-5a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3ZM5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v3M9 21h6',
  understand: 'M9.500 18.500h5M10.500 21.300h3M12 2.800a6.400 6.400 0 0 0-3.900 11.500c.8.7 1.300 1.300 1.400 1.900h5c.1-.6.6-1.200 1.400-1.900A6.400 6.400 0 0 0 12 2.800Z',
  check: 'M12 2.800 4.500 5.600v5.600c0 4.700 3.100 8.200 7.500 10 4.400-1.800 7.500-5.300 7.500-10V5.600ZM8.500 11.900l2.500 2.500 4.700-4.900',
  do: 'M13.200 2.500 5 13.400h6l-1.200 8.100L18.500 10.200h-6.200Z',
  answer: 'M4 5.500h16v11h-8.500L7 20.500v-4H4ZM8 9.500h8M8 12.700h5',
  memory: 'M5.500 3.500h11a2 2 0 0 1 2 2v15h-11a2 2 0 0 1-2-2ZM5.500 18.500a2 2 0 0 1 2-2h11M9 7.500h6',
  net: 'M7 18.500a4.200 4.200 0 0 1-.4-8.400 5.600 5.600 0 0 1 10.800-.9 4.700 4.700 0 0 1-.4 9.300Z',
};

/** Words into lines that fit. Letters are about half as wide as they are tall; capitals and m a little more. */
export function wrap(text: string, width: number, size: number): string[] {
  const fits = Math.max(6, Math.floor(width / (size * 0.53)));
  const lines: string[] = [];
  let line = '';
  for (const word of text.split(/\s+/).filter(Boolean)) {
    if (line && line.length + 1 + word.length > fits) { lines.push(line); line = word; }
    else line = line ? `${line} ${word}` : word;
  }
  if (line) lines.push(line);
  return lines;
}

function words(lines: string[], x: number, y: number, size: number, fill: string, more: Record<string, string | number> = {}): Shape[] {
  return lines.map((line, i) => ['text', {
    x, y: round(y + i * size * 1.28), 'font-size': size, fill, 'font-family': FONT, ...more,
  }, [line]]);
}

const round = (n: number) => Math.round(n * 10) / 10;

function icon(name: string, x: number, y: number, size: number, stroke: string): Shape {
  return ['path', {
    d: ICONS[name] ?? '', transform: `translate(${round(x)} ${round(y)}) scale(${round((size / 24) * 100) / 100})`,
    fill: 'none', stroke, 'stroke-width': 1.7, 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
  }];
}

interface Box { x: number; y: number; w: number; h: number }

/** Everything about a part that depends on the request being followed. */
function state(id: StepId, follow: Follow) {
  const { at, example } = follow;
  return {
    on: at === id,
    skipped: !!example?.skips.includes(id),
    // With a request picked, only the parts of the internet it uses are lit.
    net: !example || example.online.includes(id),
    waits: !!example?.waits.includes(id),
    off: !!example?.off,
    stops: !!example?.stops,
  };
}

function card(step: Step, box: Box, paint: Paint, follow: Follow, tall: boolean): Shape {
  const { on, skipped, waits, off, stops } = state(step.id, follow);
  const pad = tall ? 12 : 14;
  const side = tall ? 27 : 34;
  const title = tall ? 16 : 19;
  const body = tall ? 12.5 : 14.5;
  const textX = tall ? box.x + pad + side + 8 : box.x + pad;
  const titleY = tall ? box.y + 27 : box.y + pad + side + 26;
  const inside: Shape[] = [
    ['rect', {
      x: box.x, y: box.y, width: box.w, height: box.h, rx: 16, fill: on ? paint.cardOn : paint.card,
      stroke: paint.accent, 'stroke-width': on ? 3 : 1.4, 'stroke-opacity': on ? 1 : 0.55,
    }],
    icon(step.id, box.x + pad - 2, box.y + pad - 2, side, paint.accent),
    ['text', {
      x: box.x + box.w - pad, y: box.y + 25, 'text-anchor': 'end', 'font-size': 13, 'font-weight': 600, fill: paint.faint,
      'font-family': FONT,
    }, [String(step.number)]],
    ...words([step.title], textX, titleY, title, paint.ink, { 'font-weight': 650 }),
    ...words(wrap(step.short, box.x + box.w - textX - 8, body), textX, titleY + (tall ? 19 : 22), body, paint.soft),
  ];
  const tag = skipped ? (off ? 'switched off here' : stops ? 'stopped before this' : 'not needed this time') : waits && on ? 'waits for a yes' : '';
  if (tag) {
    inside.push(...words([tag], textX, box.y + box.h - 11, tall ? 11.5 : 12, paint.net, { 'font-weight': 600 }));
  }
  return ['g', {
    'data-step': step.id, 'data-on': on ? 1 : 0, opacity: skipped ? 0.45 : 1,
  }, inside];
}

function helper(step: Step, online: Online, box: Box, paint: Paint, follow: Follow, tall: boolean): Shape {
  const { on, net } = state(step.id, follow);
  const size = tall ? 12 : 15;
  const small = tall ? 11 : 13.5;
  const left = tall ? box.x + 9 : box.x + 44;
  const titles = wrap(online.title, box.x + box.w - left - 6, size);
  const under = wrap(online.short, box.x + box.w - left - 6, small);
  // In the middle of its box, however many lines there are.
  const tallness = titles.length * size * 1.28 + under.length * small * 1.28;
  const top = round(box.y + (box.h - tallness) / 2 + size * 0.95);
  return ['g', { 'data-step': step.id, opacity: net ? 1 : 0.28 }, [
    ['rect', {
      x: box.x, y: box.y, width: box.w, height: box.h, rx: 14, fill: paint.netCard, stroke: paint.net,
      'stroke-width': on && net ? 2.6 : 1.3, 'stroke-dasharray': '5 4', 'stroke-opacity': 0.85,
    }],
    ...(tall ? [] : [icon('net', box.x + 10, box.y + box.h / 2 - 14, 27, paint.net)]),
    ...words(titles, left, top, size, paint.ink, { 'font-weight': 600 }),
    ...words(under, left, top + titles.length * size * 1.28, small, paint.soft),
  ]];
}

function zone(box: Box, label: string, paint: Paint, net: boolean, tall: boolean): Shape[] {
  return [
    ['rect', {
      x: box.x, y: box.y, width: box.w, height: box.h, rx: tall ? 20 : 26, fill: net ? 'none' : paint.zone,
      stroke: net ? paint.net : paint.accent, 'stroke-opacity': net ? 0.4 : 0.35, 'stroke-width': 1.3,
      ...(net ? { 'stroke-dasharray': '3 6' } : {}),
    }],
    // Side by side, the lines to the internet come in over the top of its box, so its name stands in front of it.
    ...(net && !tall ? [icon('net', 72, box.y + box.h / 2 - 42, 40, paint.net),
                        ...words([label], 92, box.y + box.h / 2 + 18, 18, paint.net, { 'font-weight': 600, 'text-anchor': 'middle' })]
      // Down the page, the way in runs through the PC's corner: its name stands beside that line.
      : words([label], box.x + (!tall ? 22 : net ? 11 : 54), box.y + (tall ? 21 : 30), tall ? 12 : 16,
              net ? paint.net : paint.accent, { 'font-weight': 600 })),
  ];
}

function line(d: string, paint: Paint, kind: 'way' | 'net' | 'quiet', faded = false): Shape {
  return ['path', {
    d, fill: 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
    stroke: kind === 'way' ? paint.accent : kind === 'net' ? paint.net : paint.faint,
    'stroke-width': kind === 'way' ? 2.2 : 1.8, 'stroke-opacity': faded ? 0.25 : kind === 'way' ? 0.8 : 0.9,
    ...(kind === 'net' ? { 'stroke-dasharray': '5 5' } : kind === 'quiet' ? { 'stroke-dasharray': '2 5' } : {}),
  }];
}

/** An arrow head at a point, pointing the way it's told. */
function head(x: number, y: number, way: 'right' | 'left' | 'down' | 'up', colour: string, faded = false): Shape {
  const a = 6;
  const points = {
    right: `${x - a},${y - a} ${x},${y} ${x - a},${y + a}`, left: `${x + a},${y - a} ${x},${y} ${x + a},${y + a}`,
    down: `${x - a},${y - a} ${x},${y} ${x + a},${y - a}`, up: `${x - a},${y + a} ${x},${y} ${x + a},${y + a}`,
  }[way];
  return ['polyline', {
    points, fill: 'none', stroke: colour, 'stroke-width': 2.2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
    'stroke-opacity': faded ? 0.25 : 0.95,
  }];
}

function person(step: Step, x: number, y: number, r: number, paint: Paint, follow: Follow): Shape {
  const { on } = state('you', follow);
  return ['g', { 'data-step': 'you', 'data-on': on ? 1 : 0 }, [
    ['circle', {
      cx: x, cy: y, r, fill: on ? paint.cardOn : paint.card, stroke: paint.accent, 'stroke-width': on ? 3 : 1.6,
      'stroke-opacity': on ? 1 : 0.7,
    }],
    icon('you', x - r * 0.58, y - r * 0.62, r * 1.16, paint.accent),
    ...(r > 40 ? [
      ...words([step.title], x, y + r + 26, 19, paint.ink, { 'font-weight': 650, 'text-anchor': 'middle' }),
      ...words(wrap(step.short, 160, 14.5), x, y + r + 49, 14.5, paint.soft, { 'text-anchor': 'middle' }),
    ] : [
      ...words([step.title], x + r + 14, y - 4, 16, paint.ink, { 'font-weight': 650 }),
      ...words(wrap(step.short, 200, 12.5), x + r + 14, y + 14, 12.5, paint.soft),
    ]),
  ]];
}

function memoryPill(picture: Picture, box: Box, paint: Paint, tall: boolean): Shape {
  const { memory } = picture;
  const size = tall ? 13 : 15;
  const left = box.x + (tall ? 37 : 43);
  return ['g', { 'data-step': 'memory', opacity: memory.on ? 1 : 0.5 }, [
    ['rect', {
      x: box.x, y: box.y, width: box.w, height: box.h, rx: box.h / 2, fill: paint.card, stroke: paint.accent,
      'stroke-width': 1.2, 'stroke-opacity': 0.5,
    }],
    icon('memory', box.x + (tall ? 10 : 13), box.y + box.h / 2 - 11, 22, paint.accent),
    ...words([memory.title], left, box.y + box.h / 2 - 3, size, paint.ink, { 'font-weight': 600 }),
    ...words([memory.short], left, box.y + box.h / 2 + 13, tall ? 11 : 13.5, paint.soft),
  ]];
}

/** The whole drawing. */
export function draw(picture: Picture, tall: boolean, paint: Paint, follow: Follow = { at: null, example: null }): Drawing {
  return tall ? drawTall(picture, paint, follow) : drawWide(picture, paint, follow);
}

function drawWide(picture: Picture, paint: Paint, follow: Follow): Drawing {
  const [you, ...rest] = picture.steps;
  const width = 1250;
  const height = 544;
  const pc: Box = { x: 196, y: 56, w: 1040, h: 306 };
  const net: Box = { x: 196, y: 410, w: 1040, h: 126 };
  const w = 180;
  const top = 186;
  const h = 154;
  const mid = top + h / 2;
  const at = (i: number): Box => ({ x: 216 + i * 205, y: top, w, h });
  const person_ = { x: 92, y: mid, r: 50 };

  const routes: Record<string, string> = { 'you-hear': `M${person_.x + person_.r + 3} ${mid}H${at(0).x - 3}` };
  const lines: Shape[] = [line(routes['you-hear'], paint, 'way'), head(at(0).x - 4, mid, 'right', paint.accent)];
  const cards: Shape[] = [];
  rest.forEach((step, i) => {
    const box = at(i);
    const x = box.x + w / 2;
    const next = rest[i + 1];
    if (next) {
      routes[`${step.id}-${next.id}`] = `M${box.x + w + 3} ${mid}H${at(i + 1).x - 3}`;
      lines.push(line(routes[`${step.id}-${next.id}`], paint, 'way'), head(at(i + 1).x - 4, mid, 'right', paint.accent));
    }
    if (step.online) {
      const faded = !state(step.id, follow).net;
      const there: Box = { x: box.x, y: net.y + 16, w, h: 94 };
      routes[`${step.id}-online`] = `M${x} ${top + h + 4}V${there.y - 4}`;
      lines.push(line(routes[`${step.id}-online`], paint, 'net', faded), head(x, there.y - 4, 'down', paint.net, faded),
                 head(x, top + h + 5, 'up', paint.net, faded));
      cards.push(helper(step, step.online, there, paint, follow, false));
    }
    cards.push(card(step, box, paint, follow, false));
  });

  // The answer goes back to the one who asked: up, over everything, and down again.
  const last = at(rest.length - 1);
  const back = last.x + w / 2;
  routes['answer-you'] = `M${back} ${top - 4}V44Q${back} 26 ${back - 18} 26H${person_.x + 18}Q${person_.x} 26 ${person_.x} 44V${mid - person_.r - 5}`;
  lines.push(line(routes['answer-you'], paint, 'way'), head(person_.x, mid - person_.r - 5, 'down', paint.accent));

  const think = at(1);
  const pill: Box = { x: think.x, y: 104, w, h: 46 };
  lines.push(line(`M${think.x + w / 2} ${pill.y + pill.h + 3}V${top - 4}`, paint, 'quiet'));

  return {
    width, height, routes,
    shapes: [
      ...zone(pc, picture.zones.pc, paint, false, false), ...zone(net, picture.zones.online, paint, true, false),
      ...lines, person(you, person_.x, person_.y, person_.r, paint, follow), memoryPill(picture, pill, paint, false), ...cards,
    ],
  };
}

function drawTall(picture: Picture, paint: Paint, follow: Follow): Drawing {
  const [you, ...rest] = picture.steps;
  const width = 360;
  const w = 190;
  const h = 92;
  const x = 40;
  const person_ = { x: 70, y: 40, r: 28 };
  // Where each card starts; the memory sits under "It understands", the line passing beside it.
  const tops: number[] = [];
  let y = 136;
  for (const step of rest) {
    tops.push(y);
    y += h + (step.id === 'understand' ? 84 : 28);
  }
  const bottom = tops[tops.length - 1] + h;
  const pc: Box = { x: 30, y: 102, w: 210, h: bottom - 102 + 14 };
  const net: Box = { x: 250, y: 102, w: 106, h: pc.h };
  const down = person_.x;                                  // the way down, left of the middle

  const routes: Record<string, string> = { 'you-hear': `M${down} ${person_.y + person_.r + 3}V${tops[0] - 3}` };
  const lines: Shape[] = [line(routes['you-hear'], paint, 'way'), head(down, tops[0] - 4, 'down', paint.accent)];
  const cards: Shape[] = [];
  rest.forEach((step, i) => {
    const box: Box = { x, y: tops[i], w, h };
    const next = rest[i + 1];
    if (next) {
      routes[`${step.id}-${next.id}`] = `M${down} ${box.y + h + 3}V${tops[i + 1] - 3}`;
      lines.push(line(routes[`${step.id}-${next.id}`], paint, 'way'), head(down, tops[i + 1] - 4, 'down', paint.accent));
    }
    if (step.online) {
      const faded = !state(step.id, follow).net;
      const there: Box = { x: 257, y: box.y + 4, w: 92, h: h - 8 };
      const level = box.y + h / 2;
      routes[`${step.id}-online`] = `M${x + w + 2} ${level}H${there.x - 2}`;
      lines.push(line(routes[`${step.id}-online`], paint, 'net', faded), head(there.x - 2, level, 'right', paint.net, faded));
      cards.push(helper(step, step.online, there, paint, follow, true));
    }
    cards.push(card(step, box, paint, follow, true));
  });

  const end = tops[tops.length - 1] + h / 2;
  routes['answer-you'] = `M${x - 3} ${end}H28Q14 ${end} 14 ${end - 14}V${person_.y + 14}Q14 ${person_.y} 28 ${person_.y}H${person_.x - person_.r - 4}`;
  lines.push(line(routes['answer-you'], paint, 'way'), head(person_.x - person_.r - 4, person_.y, 'right', paint.accent));

  const thinkEnd = tops[1] + h;
  const pill: Box = { x: 84, y: thinkEnd + 18, w: 146, h: 46 };
  lines.push(line(`M${pill.x + pill.w / 2} ${thinkEnd + 3}V${pill.y - 3}`, paint, 'quiet'));

  return {
    width, height: pc.y + pc.h + 6, routes,
    shapes: [
      ...zone(pc, picture.zones.pc, paint, false, true), ...zone(net, picture.zones.online, paint, true, true),
      ...lines, person(you, person_.x, person_.y, person_.r, paint, follow), memoryPill(picture, pill, paint, true), ...cards,
    ],
  };
}

/** The lines the dot travels to reach a step of a request, in order: there, and to the internet and back if it goes. */
export function wayTo(example: Example | null, id: StepId, order: StepId[]): { route: string; back?: boolean }[] {
  const way: { route: string; back?: boolean }[] = [];
  const i = order.indexOf(id);
  if (i > 0) way.push({ route: `${order[i - 1]}-${id}` });
  if (example?.online.includes(id)) way.push({ route: `${id}-online` }, { route: `${id}-online`, back: true });
  return way;
}

/** How long a step's words stay up before the next one: long enough to read out loud. */
export function readingTime(text: string): number {
  return Math.max(3600, 1400 + text.split(/\s+/).filter(Boolean).length * 310);
}

// ---------------------------------------------------------------------------
// a picture that stands on its own
// ---------------------------------------------------------------------------
/** The steps in words, for somebody who can't see the drawing. */
export const inOrder = (picture: Picture) => picture.steps
  .map((s) => `${s.number}. ${s.title}: ${s.short}${/[.?!]$/.test(s.short) ? '' : '.'}`).join(' ');

const escape = (text: string) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/** What "Read it out" says, and which part of the drawing it's about: the request being followed, or all of it. */
export function aloud(picture: Picture, example: Example | null, from: StepId | 'memory' | null): { at: StepId | 'memory' | null; text: string }[] {
  const parts: { at: StepId | 'memory' | null; text: string }[] = example
    ? picture.steps.map((s) => ({ at: s.id, text: example.steps[s.id] }))
    : [{ at: null, text: picture.lead }, ...picture.steps.map((s) => ({ at: s.id, text: `${s.title}. ${s.detail}` })),
       { at: 'memory', text: `${picture.memory.title}. ${picture.memory.detail}` }, { at: null, text: picture.sums_up }];
  const start = parts.findIndex((part) => part.at === from);
  return parts.slice(Math.max(0, start));
}

/** The simple version as a web page of its own: one file, nothing from the internet, no script. For handing to somebody. */
export function page(picture: Picture): string {
  const drawing = (tall: boolean) => {
    const { width, height, shapes } = draw(picture, tall, PRINTED);
    return `<svg class="${tall ? 'tall' : 'wide'}" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" role="img" `
      + `aria-label="${escape(inOrder(picture))}">${shapes.map(asText).join('')}</svg>`;
  };
  const steps = picture.steps.map((s) => `<li><h2>${escape(s.title)}</h2><p>${escape(s.detail)}</p></li>`).join('\n');
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escape(picture.title)}</title>
<style>
  body { margin: 0; padding: 2rem 1.2rem 3rem; background: ${PRINTED.on}; color: ${PRINTED.ink}; font: 1.05rem/1.55 'Segoe UI', system-ui, -apple-system, Roboto, sans-serif; }
  main { max-width: 1100px; margin: 0 auto; }
  h1 { margin: 0 0 .3rem; font-size: 2rem; } h2 { margin: 0; font-size: 1.15rem; color: ${PRINTED.accent}; }
  p { margin: .2rem 0 0; max-width: 75ch; color: ${PRINTED.soft}; }
  svg { display: block; width: 100%; height: auto; margin: 1.6rem 0; } .tall { display: none; max-width: 480px; margin-inline: auto; }
  ol { padding-left: 1.4rem; } li { margin: 0 0 1.1rem; } li::marker { color: ${PRINTED.accent}; font-weight: 650; }
  @media (max-width: 720px) { .wide { display: none; } .tall { display: block; } }
  @media print { body { background: #fff; color: #111; } p { color: #333; } h2, li::marker { color: #0a6f96; } svg { background: ${PRINTED.on}; border-radius: 12px; } }
</style>
</head>
<body>
<main>
<h1>${escape(picture.title)}</h1>
<p>${escape(picture.lead)}</p>
${drawing(false)}
${drawing(true)}
<ol>
${steps}
</ol>
<h2>${escape(picture.memory.title)}</h2>
<p>${escape(picture.memory.detail)}</p>
<p>${escape(picture.sums_up)}</p>
</main>
</body>
</html>
`;
}

export function asText(shape: Shape | string): string {
  if (typeof shape === 'string') return escape(shape);
  const [tag, attributes, inside] = shape;
  const said = Object.entries(attributes).filter(([name]) => !name.startsWith('data-'))
    .map(([name, value]) => ` ${name}="${escape(String(value))}"`).join('');
  return inside?.length ? `<${tag}${said}>${inside.map(asText).join('')}</${tag}>` : `<${tag}${said}/>`;
}

/** The drawing as an SVG file: the title and what it is on top, the one-line summary underneath. */
export function poster(picture: Picture, paint: Paint = PRINTED): string {
  const { width, height, shapes } = draw(picture, false, paint);
  const edge = 40;
  const top = 128;
  const full = { w: width + edge * 2, h: height + top + 74 };
  const body: Shape[] = [
    ['rect', { width: full.w, height: full.h, fill: paint.on }],
    ...words([picture.title], edge + 10, 62, 36, paint.ink, { 'font-weight': 700 }),
    ...words([picture.lead], edge + 10, 96, 18, paint.soft),
    ['g', { transform: `translate(${edge} ${top})` }, shapes],
    ...words([picture.sums_up], edge + 10, full.h - 30, 17, paint.soft),
  ];
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${full.w} ${full.h}" width="${full.w}" height="${full.h}" role="img" `
    + `aria-label="${escape(`${picture.title}. ${inOrder(picture)}`)}">`
    + `${body.map(asText).join('')}</svg>\n`;
}
