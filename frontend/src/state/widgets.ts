import { create } from 'zustand';

import { api, ApiError } from '../lib/api';
import type { Box, DoneTimer, TimerRecord, WidgetRecord } from '../lib/widgets';
import { useStore } from './store';

/**
 * The widgets on the main screen and the timers that are running (2.4). The PC keeps both; this is what this
 * screen last heard, reloaded on every "widgets.changed" and "timers.changed".
 */
export interface WidgetKind {
  kind: string; label: string; about: string; many: boolean; w: number; h: number; min_w: number; min_h: number;
}
export interface WidgetSet { name: string; widgets: number; moods: string[] }
export interface RemovedWidget { id: string; title: string; kind: string }

interface View { widgets: WidgetRecord[]; removed: RemovedWidget[]; kinds: WidgetKind[]; presets: WidgetSet[] }

interface WidgetStore extends View {
  loaded: boolean;
  /** "Edit widgets": the handles are out. */
  editing: boolean;
  /** The "+" list is open. */
  picking: boolean;
  /** The widget whose little settings form is open. */
  setting: string | null;
  /** The one just added, so it can be pointed out. */
  fresh: string | null;
  /** What was just taken off, for "Undo". */
  gone: RemovedWidget[];
  /** The kinds that can be seen on this screen right now (a phone may have no room for some). */
  onScreen: string[];
  timers: TimerRecord[];
  /** The ones that have just finished. */
  done: DoneTimer[];
  /** When the timers were heard from the PC, by this device's clock. */
  timersAt: number;

  load: () => Promise<void>;
  loadTimers: () => Promise<void>;
  setEditing: (on: boolean) => void;
  setPicking: (on: boolean) => void;
  add: (body: { kind?: string; what?: string; settings?: Record<string, unknown>; title?: string }) => Promise<WidgetRecord>;
  move: (places: ({ id: string } & Box)[], small: boolean) => Promise<void>;
  change: (id: string, body: { title?: string; settings?: Record<string, unknown> }) => Promise<void>;
  remove: (id: string) => Promise<void>;
  bringBack: (ids: string[]) => Promise<void>;
  reset: () => Promise<void>;
  saveSet: (name: string) => Promise<void>;
  useSet: (name: string) => Promise<void>;
  whenSet: (name: string, moods: string[]) => Promise<void>;
  deleteSet: (name: string) => Promise<void>;
  timer: (id: string, action: 'pause' | 'resume' | 'cancel' | 'again' | 'done') => Promise<void>;
}

export function said(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return (error as Error)?.message || 'It didn’t answer.';
}

/** A card that just came glows for a moment, so you can see where it went. */
const glow = (id: string) => {
  useWidgets.setState({ fresh: id });
  window.setTimeout(() => { if (useWidgets.getState().fresh === id) useWidgets.setState({ fresh: null }); }, 2400);
};

const tell = (error: unknown) => useStore.getState().notify(said(error));

export const useWidgets = create<WidgetStore>((set, get) => ({
  widgets: [], removed: [], kinds: [], presets: [],
  loaded: false, editing: false, picking: false, setting: null, fresh: null, gone: [], onScreen: [],
  timers: [], done: [], timersAt: 0,

  async load() {
    try {
      const view = await api.get<View>('/widgets');
      // While an update goes in, this page can be newer than the JARVIS it asks: that one answers with a web page.
      if (!Array.isArray(view?.widgets)) return;
      set({ ...view, loaded: true });
    } catch { /* shown as they were until the next load */ }
  },

  async loadTimers() {
    try {
      const { timers, done } = await api.get<{ timers: TimerRecord[]; done?: DoneTimer[] }>('/timers');
      if (Array.isArray(timers)) set({ timers, done: done ?? [], timersAt: Date.now() });
    } catch { /* as they were */ }
  },

  setEditing(on) {
    const screen = useStore.getState();
    if (on && screen.cameraOn) {
      screen.notify('Camera mode has the screen. Say “stop camera mode” first.');
      return;
    }
    // Asked for while results or a job's card are up: they make room, as with "clear the view".
    if (on && (screen.board || screen.works.length)) void screen.clearView();
    if (on !== get().editing) set({ editing: on, setting: null, ...(on ? {} : { picking: false, gone: [] }) });
  },
  setPicking: (on) => set({ picking: on }),

  async add(body) {
    const { widget } = await api.post<{ widget: WidgetRecord; made: boolean }>('/widgets', body);
    glow(widget.id);
    set({ gone: [] });
    await get().load();
    return widget;
  },

  async move(places, small) {
    const before = get().widgets;
    // On the screen at once; the PC's answer is what's kept.
    set({ widgets: before.map((w) => {
      const to = places.find((p) => p.id === w.id);
      if (!to) return w;
      const box = { x: to.x, y: to.y, w: to.w, h: to.h };
      return small ? { ...w, small: box } : { ...w, ...box };
    }) });
    try {
      const view = await api.post<View>('/widgets/layout', { places, small });
      set(view);
    } catch (error) {
      set({ widgets: before });
      tell(error);
    }
  },

  async change(id, body) {
    await api.patch(`/widgets/${id}`, body);
    await get().load();
  },

  async remove(id) {
    const widget = get().widgets.find((w) => w.id === id);
    try {
      await api.del(`/widgets/${id}`);
      if (widget) set({ gone: [{ id, title: widget.title, kind: widget.kind }], setting: null });
      await get().load();
    } catch (error) {
      tell(error);
    }
  },

  async bringBack(ids) {
    for (const id of ids) {
      try {
        await api.post(`/widgets/${id}/back`);
      } catch (error) {
        tell(error);
      }
    }
    set({ gone: [] });
    if (ids.length === 1) glow(ids[0]);
    await get().load();
  },

  async reset() {
    const gone = get().widgets.map(({ id, title, kind }) => ({ id, title, kind }));
    try {
      await api.post('/widgets/reset');
      set({ gone, setting: null });
      await get().load();
    } catch (error) {
      tell(error);
    }
  },

  async saveSet(name) { set(await api.post<View>('/widgets/presets', { name })); },
  async useSet(name) { await api.post('/widgets/presets/use', { name }); set({ gone: [] }); await get().load(); },
  async whenSet(name, moods) { set(await api.post<View>('/widgets/presets/when', { name, moods })); },
  async deleteSet(name) { set(await api.post<View>('/widgets/presets/delete', { name })); },

  async timer(id, action) {
    try {
      const { timers, done } = await api.post<{ timers: TimerRecord[]; done?: DoneTimer[] }>(`/timers/${id}/${action}`);
      set({ timers, done: done ?? [], timersAt: Date.now() });
    } catch (error) {
      tell(error);
      void get().loadTimers();
    }
  },
}));

/** The events the PC sends about these, from the store's own stream (state/store.ts). */
window.addEventListener('jarvis:widgets', (event) => {
  const { type, data } = (event as CustomEvent<{ type: string; data: any }>).detail;
  const store = useWidgets.getState();
  if (type === 'widgets.edit') store.setEditing(!!data?.on);
  else if (type === 'timers.changed') void store.loadTimers();
  else {
    // Added by voice or from another device: it glows here too.
    if (data?.added && data.id) glow(data.id);
    void store.load();
  }
});
