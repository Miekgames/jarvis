/**
 * Where widgets go on the main screen (2.4).
 *
 * What's kept is where the owner put each card, on a grid of 12 columns (backend/services/widgets.py has the
 * same rules). A window has as many rows as fit, and the core keeps its place: no card ever covers it. A card
 * whose own place isn't there in this window -- too low, or under the core -- shows in the nearest free spot,
 * without changing what's kept. Cards that fit nowhere are listed, so the screen can offer them another way.
 *
 * A phone has four columns and its own places. Pure, so tests/test_widget_screen.py runs it under node.
 */

export const COLUMNS = 12;
export const SMALL_COLUMNS = 4;
export const MAX_W = 6;
export const MAX_H = 8;
export const MAX_CELLS = 32;
export const MOST_ROWS = 24;
export const ROW_PX = 64;
export const SMALL_ROW_PX = 56;
/** Narrower than this is a phone: the small grid. */
export const SMALL_UNDER = 861;                 // as wide as the conversation's own phone layout goes (global.css)
/** The core's columns: from the 5th up to and including the 8th. */
export const CORE_COLUMNS: [number, number] = [4, 8];

export interface Box { x: number; y: number; w: number; h: number }

export interface WidgetRecord extends Box {
  id: string;
  kind: string;
  title: string;
  /** Whether the owner named it (else the title is just its kind). */
  named: boolean;
  settings: Record<string, any>;
  min_w: number;
  min_h: number;
  small: Box | null;
}

export interface Rect { left: number; top: number; width: number; height: number }

export interface Grid {
  columns: number;
  rows: number;
  small: boolean;
  /** The size of one cell in pixels. */
  colPx: number;
  rowPx: number;
  /** Boxes nothing may touch, in cells (they can be part of a cell). */
  blocked: Box[];
  /** The core's ring, in cells, or null when it isn't in the way. */
  core: { x: number; y: number; rx: number; ry: number } | null;
}

export type Places = Record<string, Box>;

export function overlap(a: Box, b: Box): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));

/** Whether a card here would be clear of the core and of everything else that isn't a widget. */
export function clear(box: Box, grid: Grid): boolean {
  if (box.x < 0 || box.y < 0 || box.x + box.w > grid.columns || box.y + box.h > grid.rows) return false;
  if (grid.blocked.some((b) => overlap(box, b))) return false;
  if (!grid.core) return true;
  const { x, y, rx, ry } = grid.core;
  const dx = (clamp(x, box.x, box.x + box.w) - x) / rx;
  const dy = (clamp(y, box.y, box.y + box.h) - y) / ry;
  return dx * dx + dy * dy >= 1;
}

/** The smallest a card can be on this grid. */
export function smallest(widget: WidgetRecord, small: boolean): [number, number] {
  return small ? [widget.min_w >= 3 ? SMALL_COLUMNS : Math.min(2, widget.min_w), widget.min_h] : [widget.min_w, widget.min_h];
}

/** A size this card can be: at least its smallest, at most about a third of the screen. */
export function fits(widget: WidgetRecord, w: number, h: number, grid: Grid): [number, number] {
  const [minW, minH] = smallest(widget, grid.small);
  const wide = clamp(Math.round(w), minW, grid.small ? SMALL_COLUMNS : MAX_W);
  let high = clamp(Math.round(h), minH, Math.max(minH, Math.min(MAX_H, grid.rows)));
  while (!grid.small && wide * high > MAX_CELLS && high > minH) high -= 1;
  return [wide, high];
}

/** Where the owner wants this card on this grid. A phone starts from a width that suits it, at the top. */
export function wanted(widget: WidgetRecord, grid: Grid): { box: Box; own: boolean } {
  if (!grid.small) {
    const [w, h] = fits(widget, widget.w, widget.h, grid);
    return { box: { x: widget.x, y: widget.y, w, h }, own: true };
  }
  const place = widget.small;
  const [w, h] = fits(widget, place ? place.w : widget.w >= 4 ? 4 : 2, place ? place.h : widget.h, grid);
  return { box: { x: clamp(place ? place.x : 0, 0, SMALL_COLUMNS - w), y: place ? place.y : 0, w, h }, own: !!place };
}

/** The free place nearest to `near`, or null when there's none of that size. */
export function freeSpot(grid: Grid, taken: Box[], w: number, h: number, near: { x: number; y: number }): Box | null {
  let best: Box | null = null;
  let score = Infinity;
  for (let y = 0; y + h <= grid.rows; y += 1) {
    for (let x = 0; x + w <= grid.columns; x += 1) {
      const box = { x, y, w, h };
      // In pixels, so "nearest" is what it looks like on the screen.
      const far = ((x - near.x) * grid.colPx) ** 2 + ((y - near.y) * grid.rowPx) ** 2;
      if (far < score && clear(box, grid) && !taken.some((t) => overlap(box, t))) {
        best = box;
        score = far;
      }
    }
  }
  return best;
}

/** Every card's place on this screen, and the ids of those there's no room for. */
export function arrange(widgets: WidgetRecord[], grid: Grid): { places: Places; left: string[] } {
  const places: Places = {};
  const later: { widget: WidgetRecord; box: Box }[] = [];
  // Those whose own place is free here have it; the rest then take what's left.
  for (const widget of widgets) {
    const { box, own } = wanted(widget, grid);
    if (own && clear(box, grid) && !Object.values(places).some((p) => overlap(box, p))) places[widget.id] = box;
    else later.push({ widget, box });
  }
  const left: string[] = [];
  for (const { widget, box } of later) {
    const taken = Object.values(places);
    const [minW, minH] = smallest(widget, grid.small);
    const spot = freeSpot(grid, taken, box.w, box.h, box) ?? freeSpot(grid, taken, minW, minH, box);
    if (spot) places[widget.id] = spot;
    else left.push(widget.id);
  }
  return { places, left };
}

/** A place clear of the core for a card being dragged or resized to `box` (it may be over other cards). */
export function aim(widget: WidgetRecord, box: Box, grid: Grid): Box | null {
  const [w, h] = fits(widget, box.w, box.h, grid);
  const at = { x: clamp(Math.round(box.x), 0, grid.columns - w), y: clamp(Math.round(box.y), 0, Math.max(0, grid.rows - h)), w, h };
  if (clear(at, grid)) return at;
  return freeSpot(grid, [], w, h, at);
}

/**
 * One card put at `target`: the places to keep, its own first, then those that had to make room. Null when the
 * others can't be fitted round it (the card goes back where it was).
 */
export function drop(widgets: WidgetRecord[], places: Places, id: string, target: Box, grid: Grid): ({ id: string } & Box)[] | null {
  if (!clear(target, grid)) return null;
  const moved: ({ id: string } & Box)[] = [{ id, ...target }];
  const now: Places = { ...places, [id]: target };
  for (const other of widgets) {
    const at = places[other.id];
    if (other.id === id || !at) continue;
    if (overlap(at, target)) {
      const taken = Object.entries(now).filter(([key]) => key !== other.id).map(([, box]) => box);
      const [minW, minH] = smallest(other, grid.small);
      const spot = freeSpot(grid, taken, at.w, at.h, at) ?? freeSpot(grid, taken, minW, minH, at);
      if (!spot) return null;
      now[other.id] = spot;
      moved.push({ id: other.id, ...spot });
      continue;
    }
    // Its own place is the one just taken, and it's only showing elsewhere because of this window's size: it
    // stays where it shows, or the two would swap the next time the page opens.
    const { box, own } = wanted(other, grid);
    if (own && overlap(box, target)) moved.push({ id: other.id, ...at });
  }
  return moved;
}

/** One step with the arrow keys: the next clear place that way (past the core if it's in between), or where it was. */
export function step(widget: WidgetRecord, box: Box, dx: number, dy: number, grid: Grid): Box {
  for (let i = 1; i <= Math.max(grid.columns, grid.rows); i += 1) {
    const to = { ...box, x: box.x + dx * i, y: box.y + dy * i };
    if (to.x < 0 || to.y < 0 || to.x + to.w > grid.columns || to.y + to.h > grid.rows) return box;
    if (clear(to, grid)) return to;
  }
  return box;
}

/** A phone's "show it on the main screen": first, with the ones that were there moved down. */
export function bringUp(widgets: WidgetRecord[], id: string, grid: Grid): ({ id: string } & Box)[] | null {
  const widget = widgets.find((w) => w.id === id);
  if (!widget) return null;
  const [w, h] = smallest(widget, grid.small);
  const target = { x: 0, y: 0, w, h };
  if (!clear(target, grid)) return null;
  const moved: ({ id: string } & Box)[] = [{ id, ...target }];
  for (const other of widgets) {
    const { box, own } = wanted(other, grid);
    if (other.id !== id && own && overlap(box, target)) moved.push({ id: other.id, ...box, y: box.y + h });
  }
  return moved;
}

export interface Screen {
  /** The part of the window widgets can use. */
  area: Rect;
  viewport: { width: number; height: number };
  /** The core's size in pixels (it sits at 50% across, 47% down), or 0 when it isn't there. */
  coreSize: number;
  /** Room for the running timers just above the core, in pixels. */
  strip: number;
  /** Other things on the screen to keep off (a suggestion card). */
  others?: Rect[];
}

/** How much of the core's square its rings fill. */
const RING = 0.86;

export function gridFor({ area, viewport, coreSize, strip, others = [] }: Screen): Grid {
  const small = viewport.width < SMALL_UNDER;
  const columns = small ? SMALL_COLUMNS : COLUMNS;
  const rowPx = small ? SMALL_ROW_PX : ROW_PX;
  const colPx = Math.max(1, area.width) / columns;
  const centre = { x: viewport.width / 2, y: viewport.height * 0.47 };
  const top = centre.y - (coreSize / 2) * RING - strip;
  const cells = (r: Rect): Box => ({ x: (r.left - area.left) / colPx, y: (r.top - area.top) / rowPx,
                                     w: r.width / colPx, h: r.height / rowPx });
  const blocked = others.filter((r) => r.width > 0 && r.height > 0).map(cells);
  if (small) {
    // Above the core only: under it is the conversation, and beside it there's no room.
    const rows = clamp(Math.floor((Math.min(top, area.top + area.height) - area.top) / rowPx), 0, MOST_ROWS);
    return { columns, rows, small, colPx, rowPx, blocked, core: null };
  }
  const rows = clamp(Math.floor(area.height / rowPx), 0, MOST_ROWS);
  // The core's columns are the core's from the timers above it down: the conversation is under it.
  const from = (top - area.top) / rowPx;
  blocked.push({ x: CORE_COLUMNS[0], y: from, w: CORE_COLUMNS[1] - CORE_COLUMNS[0], h: MOST_ROWS * 2 });
  const core = coreSize > 0 ? { x: (centre.x - area.left) / colPx, y: (centre.y - area.top) / rowPx,
                                rx: (coreSize / 2) * RING / colPx, ry: (coreSize / 2) * RING / rowPx } : null;
  return { columns, rows, small, colPx, rowPx, blocked, core };
}

/** A card's place in pixels inside the area, with a little space round it. */
export function pixels(box: Box, grid: Grid, gap = 10): Rect {
  return { left: box.x * grid.colPx + gap / 2, top: box.y * grid.rowPx + gap / 2,
           width: box.w * grid.colPx - gap, height: box.h * grid.rowPx - gap };
}

/** A place in pixels as a place on the grid (the nearest cell). */
export function toCells(rect: Rect, grid: Grid, gap = 10): Box {
  return { x: (rect.left - gap / 2) / grid.colPx, y: (rect.top - gap / 2) / grid.rowPx,
           w: (rect.width + gap) / grid.colPx, h: (rect.height + gap) / grid.rowPx };
}

/**
 * How wide the conversation can be without running under the cards beside it, and where the cards on its left
 * end and those on its right begin (all in window pixels).
 */
export function talkRoom(places: Places, grid: Grid, area: Rect, viewport: { width: number; height: number }):
  { width: number; left: number; right: number } {
  let left = 0;
  let right = viewport.width;
  // The conversation is up to 46% of the window high and starts 8.5rem from the bottom.
  const top = viewport.height * 0.54 - 128;
  for (const box of Object.values(places)) {
    const at = pixels(box, grid);
    if (area.top + at.top + at.height < top) continue;
    const from = area.left + at.left;
    const to = from + at.width;
    if ((from + to) / 2 < viewport.width / 2) left = Math.max(left, to);
    else right = Math.min(right, from);
  }
  const half = Math.min(viewport.width / 2 - left, right - viewport.width / 2);
  return { width: Math.max(340, Math.round(half * 2 - 24)), left: Math.round(left), right: Math.round(right) };
}

/** "4:32", "1:02:03": what's left on a timer, or how long a stopwatch has run. */
export function timerText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const two = (n: number) => String(n).padStart(2, '0');
  const hours = Math.floor(s / 3600);
  const minutes = Math.floor((s % 3600) / 60);
  return hours ? `${hours}:${two(minutes)}:${two(s % 60)}` : `${minutes}:${two(s % 60)}`;
}

export interface TimerRecord {
  id: string;
  label: string;
  kind: 'timer' | 'stopwatch';
  paused: boolean;
  /** Left (a timer) or run so far (a stopwatch), when the PC said so. */
  seconds: number;
  duration: number;
}

/** One whose time was up less than a minute ago: it stays, flashing, to set again or put away. */
export interface DoneTimer { id: string; label: string; duration: number; /** Seconds it still stays. */ stays: number }

/** A timer's seconds now, `since` milliseconds after the PC gave them (this device's clock may be off). */
export function secondsNow(timer: TimerRecord, since: number): number {
  if (timer.paused) return timer.seconds;
  const gone = Math.max(0, since) / 1000;
  return timer.kind === 'stopwatch' ? timer.seconds + gone : Math.max(0, timer.seconds - gone);
}

/** Days from today to a day (YYYY-MM-DD) by the calendar: 0 today, negative once it has been. */
export function daysUntil(day: string, now: Date): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day || '');
  if (!m) return null;
  return Math.round((Date.UTC(+m[1], +m[2] - 1, +m[3]) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
}

/** "in 25 min", "in 3 h", "tomorrow 3:00 PM", "Tue 3:00 PM": when an event is. */
export function whenText(start: string, allDay: boolean, now: Date): string {
  const at = new Date(start);
  if (Number.isNaN(at.getTime())) return '';
  const days = Math.round((Date.UTC(at.getFullYear(), at.getMonth(), at.getDate())
                           - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000);
  const name = days <= 0 ? 'today' : days === 1 ? 'tomorrow'
    : at.toLocaleDateString('en-US', days < 7 ? { weekday: 'long' } : { month: 'short', day: 'numeric' });
  if (allDay) return name;
  const minutes = Math.round((at.getTime() - now.getTime()) / 60000);
  const clock = at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  if (minutes <= 0) return 'now';
  if (minutes < 60) return `in ${minutes} min`;
  return `${name} ${clock}`;
}
