/**
 * What the stage shows: idle (the core in the middle), working (the core in the corner and a card for the
 * job), or the results board.
 *
 * Everything on a card comes from the backend's own events -- the task's name, its step, its progress and
 * its live counts (blocks and sources). A count the job hasn't reported is shown as unknown, never guessed.
 *
 * Pure, with the clock passed in, so tests/test_stage_screen.py runs it under node.
 */

export type StageMode = 'idle' | 'working' | 'dashboard';
export type CorePlace = 'center' | 'corner';

export interface WorkCounts {
  blocks: number | null;
  sources: number | null;
}

export interface WorkItem {
  id: string;
  /** "RESEARCH", "TASK", ... the card's top line. */
  kind: string;
  title: string;
  step: string;
  /** 0-1, from the job itself. */
  progress: number;
  counts: WorkCounts;
  startedAt: number;
  updatedAt: number;
  state: 'active' | 'paused' | 'done' | 'failed';
  endedAt: number | null;
}

export interface StageEvent {
  type: string;
  data: any;
}

export interface BoardPanel {
  id: string;
  kind: 'text' | 'stat' | 'bars' | 'sources' | 'video';
  header: string;
  title?: string;
  body?: string;
  value?: string;
  caption?: string;
  bars?: { label: string; value: number }[];
  unit?: string;
  items?: { title: string; url: string; site: string }[];
  video_id?: string;
  url?: string;
}

export interface Board {
  id: string;
  kind: string;
  title: string;
  question: string;
  task_id: string;
  made_at: string;
  panels: BoardPanel[];
}

/** A finished card stays this long, saying DONE or FAILED, before it goes. */
export const LINGER_MS = 2600;
/** Research that has said nothing for this long is taken off (its tool ended without a word). */
export const STALE_MS = 6 * 60_000;

const RESEARCH_TYPES = ['long_research', 'deep_research', 'research'];

export function kindOf(type: string | undefined): string {
  const t = (type || '').toLowerCase();
  if (RESEARCH_TYPES.includes(t) || t.includes('research')) return 'RESEARCH';
  if (t.includes('claude_code') || t.includes('code') || t.includes('build')) return 'BUILD';
  return 'TASK';
}

/** "Researching: state of VR" -> "state of VR". */
export function titleOf(name: string | undefined): string {
  let title = (name || '').trim();
  title = title.replace(/^(?:researching|research|task)\s*:\s*/i, '');
  title = title.replace(/^[“"']|[”"']$/g, '').trim();
  return title || 'Working';
}

function blank(id: string, now: number): WorkItem {
  return { id, kind: 'TASK', title: 'Working', step: '', progress: 0, counts: { blocks: null, sources: null },
           startedAt: now, updatedAt: now, state: 'active', endedAt: null };
}

function counted(value: unknown, before: number | null): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : before;
}

function upsert(works: WorkItem[], id: string, now: number, change: (item: WorkItem) => WorkItem): WorkItem[] {
  const at = works.findIndex((w) => w.id === id);
  const item = change(at >= 0 ? works[at] : blank(id, now));
  if (at >= 0) return works.map((w, i) => (i === at ? item : w));
  return [...works, item];
}

function fromTask(item: WorkItem, data: any, now: number): WorkItem {
  const started = Date.parse(data.started_at || data.created_at || '');
  return {
    ...item,
    kind: data.type ? kindOf(data.type) : item.kind,
    title: data.name ? titleOf(data.name) : item.title,
    step: data.current_step || item.step || 'Starting',
    progress: typeof data.progress === 'number' ? data.progress : item.progress,
    startedAt: Number.isFinite(started) ? Math.min(started, now) : item.startedAt,
    updatedAt: now,
  };
}

/** One backend event applied to the list of jobs on screen. */
export function reduceWork(works: WorkItem[], event: StageEvent, now: number): WorkItem[] {
  const data = event.data || {};
  const id: string = data.id || '';
  if (!id) return works;
  const known = works.some((w) => w.id === id);
  switch (event.type) {
    case 'task.started':
    case 'task.resumed':
      return upsert(works, id, now, (w) => ({ ...fromTask(w, data, now), state: 'active', endedAt: null }));
    case 'task.created':
      // Queued work gets a card when it starts, not before.
      return data.status === 'running' ? reduceWork(works, { type: 'task.started', data }, now) : works;
    case 'task.progress':
      if (!known) return works;            // its name comes with the start (or from the task list)
      return upsert(works, id, now, (w) => ({
        ...w,
        step: data.current_step || w.step,
        progress: typeof data.progress === 'number' ? data.progress : w.progress,
        counts: { blocks: counted(data.counts?.blocks, w.counts.blocks),
                  sources: counted(data.counts?.sources, w.counts.sources) },
        updatedAt: now,
      }));
    case 'task.paused':
      return known ? upsert(works, id, now, (w) => ({ ...w, state: 'paused', updatedAt: now })) : works;
    case 'task.completed':
      return known ? upsert(works, id, now, (w) => ({ ...w, state: 'done', progress: 1, step: 'Done',
                                                      endedAt: now, updatedAt: now })) : works;
    case 'task.failed':
    case 'task.cancelled':
      return known ? upsert(works, id, now, (w) => ({
        ...w, state: 'failed', endedAt: now, updatedAt: now,
        step: event.type === 'task.cancelled' ? 'Stopped' : (data.error ? `Failed: ${data.error}` : 'Failed'),
      })) : works;
    case 'research.progress':
      return upsert(works, id, now, (w) => ({
        ...w,
        kind: 'RESEARCH',
        title: data.question ? titleOf(data.question) : w.title,
        step: data.step || w.step,
        progress: typeof data.progress === 'number' ? data.progress : w.progress,
        counts: { blocks: counted(data.counts?.blocks, w.counts.blocks),
                  sources: counted(data.counts?.sources, w.counts.sources) },
        state: 'active',
        updatedAt: now,
      }));
    case 'research.completed':
      return known ? upsert(works, id, now, (w) => ({
        ...w, state: 'done', progress: 1, step: 'Done', endedAt: now, updatedAt: now,
        counts: { ...w.counts, sources: counted(data.sources, w.counts.sources) },
      })) : works;
    case 'research.failed':
      return known ? upsert(works, id, now, (w) => ({
        ...w, state: 'failed', endedAt: now, updatedAt: now, step: data.error ? `Failed: ${data.error}` : 'Failed',
      })) : works;
    // 3.0 routines ("set up for homework"): one card, its step as each starts, its share of steps done.
    case 'chain.started':
      return upsert(works, id, now, (w) => ({
        ...w, kind: 'ROUTINE', title: data.name || w.title, step: data.step || 'Starting', progress: 0,
        state: 'active', endedAt: null, updatedAt: now,
      }));
    case 'chain.progress':
      if (!known) return works;
      return upsert(works, id, now, (w) => ({
        ...w, step: data.step || w.step, progress: typeof data.progress === 'number' ? data.progress : w.progress,
        updatedAt: now,
      }));
    case 'chain.finished': {
      if (!known) return works;
      const worked = data.status === 'fired' || data.status === 'partial';
      const step = data.status === 'fired' ? 'Done' : data.status === 'partial' ? "Done, but not every step worked"
        : data.status === 'stopped' ? 'Stopped' : data.status === 'not_approved' ? 'Stopped: not approved' : 'Failed';
      return upsert(works, id, now, (w) => ({
        ...w, state: worked ? 'done' : 'failed', progress: data.status === 'fired' ? 1 : w.progress, step,
        endedAt: now, updatedAt: now,
      }));
    }
    default:
      return works;
  }
}

/** Jobs already running when the page opens (from the task list). */
export function seedFromTasks(works: WorkItem[], tasks: any[], now: number): WorkItem[] {
  let out = works;
  for (const task of tasks || []) {
    if (!task?.id || (task.status !== 'running' && task.status !== 'paused')) continue;
    if (out.some((w) => w.id === task.id)) continue;
    out = reduceWork(out, { type: 'task.started', data: task }, now);
    if (task.status === 'paused') out = reduceWork(out, { type: 'task.paused', data: task }, now);
  }
  return out;
}

/** Finished cards after their moment, and research that went quiet, come off. */
export function prune(works: WorkItem[], now: number): WorkItem[] {
  return works.filter((w) => {
    if (w.endedAt !== null) return now - w.endedAt < LINGER_MS;
    if (w.kind === 'RESEARCH' && w.id.startsWith('res_')) return now - w.updatedAt < STALE_MS;
    return true;
  });
}

export function stageMode(works: WorkItem[], board: Board | null, now: number): StageMode {
  if (board && board.panels.length) return 'dashboard';
  return prune(works, now).length ? 'working' : 'idle';
}

export function corePlace(mode: StageMode, cameraOn: boolean): CorePlace {
  return cameraOn || mode !== 'idle' ? 'corner' : 'center';
}

/** The job on the big card: the newest one still going, else the one that just ended. */
export function primary(works: WorkItem[]): WorkItem | null {
  const going = works.filter((w) => w.endedAt === null);
  const pool = going.length ? going : works;
  return pool.reduce<WorkItem | null>((best, w) => (!best || w.startedAt >= best.startedAt ? w : best), null);
}

/** Elapsed time as the card shows it: "00:04", "12:30", "1:02:03". */
export function clockText(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(sec)}` : `${two(m)}:${two(sec)}`;
}

/** "ADDED JUST NOW", "ADDED 3 MIN AGO", "ADDED 2 H AGO". */
export function addedText(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 60) return 'ADDED JUST NOW';
  if (s < 3600) return `ADDED ${Math.floor(s / 60)} MIN AGO`;
  return `ADDED ${Math.floor(s / 3600)} H AGO`;
}

/** A short hex tag for a job, from its id (the same id always gives the same tag). */
export function hexId(id: string): string {
  let h = 2166136261;
  for (let i = 0; i < id.length; i += 1) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return `0x${(h & 0xffff).toString(16).toUpperCase().padStart(4, '0')}`;
}

/** A panel's text in pages of about `size` characters, split between sentences where it can. */
export function pageText(text: string, size = 420): string[] {
  const clean = (text || '').trim();
  if (!clean) return [''];
  if (clean.length <= size) return [clean];
  const sentences = clean.match(/[^.!?]+[.!?]+["”)\]]*\s*|[^.!?]+$/g) || [clean];
  const pages: string[] = [];
  let page = '';
  for (const sentence of sentences) {
    if (page && (page + sentence).length > size) {
      pages.push(page.trim());
      page = '';
    }
    if (sentence.length > size) {
      for (let i = 0; i < sentence.length; i += size) pages.push(sentence.slice(i, i + size).trim());
      continue;
    }
    page += sentence;
  }
  if (page.trim()) pages.push(page.trim());
  return pages;
}

/** The loose, just-arrived placement of a panel (TIDY puts them all square): small, steady offsets. */
export function scatter(index: number, seed: string): { dx: number; dy: number; rot: number } {
  let h = 0;
  const key = `${seed}:${index}`;
  for (let i = 0; i < key.length; i += 1) h = (Math.imul(h, 31) + key.charCodeAt(i)) >>> 0;
  const unit = (shift: number) => (((h >>> shift) & 0xff) / 255) * 2 - 1;
  return { dx: Math.round(unit(0) * 18), dy: Math.round(unit(8) * 14), rot: Math.round(unit(16) * 18) / 10 };
}

/** Bar lengths as fractions of the longest one. */
export function barScale(bars: { label: string; value: number }[]): number[] {
  const top = Math.max(0, ...bars.map((b) => b.value));
  return bars.map((b) => (top > 0 ? b.value / top : 0));
}
