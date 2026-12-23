import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKey, PointerEvent as ReactPointer } from 'react';

import { api } from '../../lib/api';
import { AT, untilOpening } from '../../lib/opening';
import { corePlace, stageMode } from '../../lib/stage';
import {
  aim, arrange, bringUp, drop, fits, gridFor, pixels, step, talkRoom, toCells,
  type Box, type Grid, type Rect, type WidgetRecord,
} from '../../lib/widgets';
import { useStore } from '../../state/store';
import { useWidgets } from '../../state/widgets';
import { KINDS } from './kinds';
import { TimerStrip } from './TimerStrip';
import { WidgetBar, WidgetPicker, WidgetSettings } from './WidgetEdit';

/**
 * The widgets: optional cards on the main screen, round the core. A fresh JARVIS has none, and looks as it did.
 *
 * "Widgets" in the top bar (or "edit my widgets") brings out the handles: drag a card to move it, its corner to
 * resize it, the cross to take it off. Everything snaps to a grid that keeps off the core (lib/widgets.ts), and
 * is kept on the PC. While a results board is up the cards slide aside like the core does.
 */
export function WidgetArea() {
  const widgets = useWidgets((s) => s.widgets);
  const editing = useWidgets((s) => s.editing);
  const picking = useWidgets((s) => s.picking);
  const setting = useWidgets((s) => s.setting);
  const fresh = useWidgets((s) => s.fresh);
  const load = useWidgets((s) => s.load);
  const setEditing = useWidgets((s) => s.setEditing);
  const timers = useWidgets((s) => s.timers.length + s.done.length);
  const connected = useStore((s) => s.connected);
  const cameraOn = useStore((s) => s.cameraOn);
  const board = useStore((s) => s.board);
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const state = useStore((s) => s.state);
  const look = useStore((s) => s.settings.theme?.look);
  const bootOver = useStore((s) => s.bootOver);

  useEffect(() => { void load(); }, [load, connected]);

  const mode = stageMode(works.filter((w) => !chipped.includes(w.id)), board, Date.now());
  const centred = corePlace(mode, cameraOn) === 'center';
  const aside = mode === 'dashboard';
  const on = widgets.length > 0 || editing;
  // The area is taken off the screen in camera mode and comes back as a new element: everything that measures it
  // starts again then (the owner, 2026-12-23: the widgets were gone after camera mode, until a reload).
  const shown = on && !cameraOn;

  // -- what there is to work with ------------------------------------------------------------------------
  const areaRef = useRef<HTMLDivElement>(null);
  const [space, setSpace] = useState<{ area: Rect; width: number; height: number; others: Rect[] } | null>(null);
  useLayoutEffect(() => {
    const el = areaRef.current;
    if (!el || !shown) return;
    const measure = () => {
      const box = el.getBoundingClientRect();
      // Where the card will be, not where it is while it slides in (its place, without the animation).
      const card = document.querySelector<HTMLElement>('.suggestion:not(.suggestion--leaving)')
        ?? document.querySelector<HTMLElement>('.suggestion--leaving');      // its space is taken until it has slid out
      const next = {
        area: { left: box.left, top: box.top, width: box.width, height: box.height },
        width: window.innerWidth, height: window.innerHeight,
        others: card ? [{ left: card.offsetLeft - 8, top: card.offsetTop - 8, width: card.offsetWidth + 16, height: card.offsetHeight + 16 }] : [],
      };
      setSpace((was) => (JSON.stringify(was) === JSON.stringify(next) ? was : next));
    };
    measure();
    const sizes = new ResizeObserver(measure);
    sizes.observe(el);
    const watched = new Set<Element>();
    // A suggestion card is put straight into the page's root: only that is watched, not the whole page.
    const cards = new MutationObserver(() => {
      const card = document.querySelector('.suggestion');
      if (card && !watched.has(card)) { watched.add(card); sizes.observe(card); }
      measure();
    });
    const root = document.getElementById('root');
    if (root) cards.observe(root, { childList: true });
    const card = document.querySelector('.suggestion');
    if (card) { watched.add(card); sizes.observe(card); }
    window.addEventListener('resize', measure);
    window.addEventListener('jarvis:notice-gone', measure);
    return () => {
      sizes.disconnect();
      cards.disconnect();
      window.removeEventListener('resize', measure);
      window.removeEventListener('jarvis:notice-gone', measure);
    };
  }, [shown]);

  const grid = useMemo<Grid | null>(() => {
    if (!space || space.area.width < 50) return null;
    const coreSize = look === 'classic' ? 0 : Math.min(space.height * 0.52, space.width * 0.52, 520);
    // The classic look has its own rings in the middle, about as big.
    const size = coreSize || Math.min(space.height, space.width) * 0.5;
    const strip = timers > 0 && !widgets.some((w) => w.kind === 'timers') ? 46 : 0;
    return gridFor({ area: space.area, viewport: { width: space.width, height: space.height }, coreSize: size, strip, others: space.others });
  }, [space, look, timers, widgets]);

  // JARVIS finds free places itself when asked for a widget: it needs to know how tall this screen is.
  const rows = grid && !grid.small ? grid.rows : 0;
  useEffect(() => { if (connected && rows) void api.post('/widgets/screen', { rows }).catch(() => undefined); }, [connected, rows]);

  const { places, left } = useMemo(() => (grid ? arrange(widgets, grid) : { places: {}, left: [] }), [widgets, grid]);
  // The order they come in as the screen opens: one after another, the nearest to the core first.
  const order = useMemo(() => (grid ? Object.keys(places).sort((a, b) => away(places[a], grid) - away(places[b], grid)) : []), [places, grid]);

  // Which kinds can be seen, so the timers and countdowns elsewhere on the screen don't show twice.
  useEffect(() => {
    const seen = aside || cameraOn ? [] : widgets.filter((w) => places[w.id])
      .map((w) => (w.kind === 'countdowns' && w.settings.until ? 'countdown' : w.kind)).sort();
    if (seen.join() !== useWidgets.getState().onScreen.join()) useWidgets.setState({ onScreen: seen });
  }, [widgets, places, aside, cameraOn]);

  // The conversation keeps between the cards beside it.
  useEffect(() => {
    const root = document.documentElement;
    const clearRoom = () => { for (const name of ['--talk-w', '--talk-left', '--talk-right']) root.style.removeProperty(name); };
    if (!grid || !space || grid.small || aside || cameraOn || !widgets.length) { clearRoom(); return; }
    const room = talkRoom(places, grid, space.area, { width: space.width, height: space.height });
    root.style.setProperty('--talk-w', `${room.width}px`);
    root.style.setProperty('--talk-left', `${room.left}px`);
    root.style.setProperty('--talk-right', `${room.right}px`);
    return clearRoom;
  }, [grid, space, places, aside, cameraOn, widgets.length]);

  useEffect(() => {
    document.documentElement.classList.toggle('widgets-editing', editing);
    return () => document.documentElement.classList.remove('widgets-editing');
  }, [editing]);
  useEffect(() => {
    if (!editing) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || document.querySelector('.confirm-layer, .palette')) return;
      const { picking: list, setting: form } = useWidgets.getState();
      event.stopPropagation();
      if (list || form) useWidgets.setState({ picking: false, setting: null });
      else setEditing(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [editing, setEditing]);
  // A results board or the camera has the screen: nothing to edit under it.
  useEffect(() => { if (aside || cameraOn) setEditing(false); }, [aside, cameraOn, setEditing]);

  const [ghost, setGhost] = useState<Box | null>(null);
  const [listed, setListed] = useState(false);
  useEffect(() => { if (!left.length) setListed(false); }, [left.length]);
  const latest = useRef({ widgets, places, grid });
  latest.current = { widgets, places, grid };

  const settle = useCallback((id: string, target: Box | null) => {
    const { widgets: cards, places: now, grid: g } = latest.current;
    if (!g || !target) return false;
    const moved = drop(cards, now, id, target, g);
    if (!moved) {
      useStore.getState().notify('There’s no room there for it and the others.');
      return false;
    }
    void useWidgets.getState().move(moved, g.small);
    return true;
  }, []);

  const quiet = state === 'listening' || state === 'speaking';
  const name = ['widgets', editing && 'widgets--editing', aside && 'widgets--aside', quiet && !editing && 'widgets--quiet',
                !centred && !aside && 'widgets--working', grid?.small && 'widgets--small'].filter(Boolean).join(' ');

  return (
    <>
      <TimerStrip />
      {shown && (
        <section className={name} ref={areaRef} aria-label="Your widgets"
                 style={grid ? { ['--col' as string]: `${grid.colPx}px`, ['--row' as string]: `${grid.rowPx}px` } : undefined}>
          {grid && editing && <Lines grid={grid} />}
          {grid && space && bootOver && widgets.filter((w) => places[w.id]).map((widget) => (
            <Card key={widget.id} widget={widget} box={places[widget.id]} grid={grid} editing={editing} fresh={fresh === widget.id}
                  core={centre(space, centred)} turn={order.indexOf(widget.id)} onGhost={setGhost} settle={settle} />
          ))}
          {grid && ghost && <div className="widget-ghost" style={pixels(ghost, grid)} aria-hidden="true" />}
          {editing && !widgets.length && (
            <p className="widgets__none">No widgets yet. Press <b>+ Add</b> below, or say “add a clock widget”.</p>
          )}
        </section>
      )}
      {grid && space && left.length > 0 && !aside && !cameraOn && (
        <button className={`pill widgets-more ${grid.small ? 'widgets-more--small' : ''}`} onClick={() => setListed(true)}
                style={grid.small && !space.others.length ? { top: space.area.top + grid.rows * grid.rowPx - (timers && !widgets.some((w) => w.kind === 'timers') ? 12 : 0) } : undefined}>
          {left.length === widgets.length ? `Your widgets (${left.length})` : `${left.length} more widget${left.length === 1 ? '' : 's'}`}
        </button>
      )}
      {grid && listed && left.length > 0 && !cameraOn && (
        <Rest widgets={widgets.filter((w) => left.includes(w.id))} grid={grid} editing={editing} onClose={() => setListed(false)} />
      )}
      {editing && !aside && !cameraOn && <WidgetBar />}
      {editing && picking && <WidgetPicker />}
      {editing && setting && <WidgetSettings key={setting} id={setting} />}
    </>
  );
}

/** How far a card is from the middle of the grid, in pixels. */
function away(box: Box, grid: Grid): number {
  return Math.hypot((box.x + box.w / 2 - grid.columns / 2) * grid.colPx, (box.y + box.h / 2 - grid.rows / 2) * grid.rowPx);
}

/** The middle of the core, from the widgets' corner of the screen. */
function centre(space: { area: Rect; width: number; height: number }, centred: boolean): string {
  const x = centred ? space.width / 2 : space.width - 110;
  const y = centred ? space.height * 0.47 : space.height - 100;
  return `${Math.round(x - space.area.left)} ${Math.round(y - space.area.top)}`;
}

/** The grid while editing, with the core's part of it left out. */
function Lines({ grid }: { grid: Grid }) {
  return <div className="widgets__lines" aria-hidden="true" style={{ height: grid.rows * grid.rowPx }} />;
}

const Body = memo(function Body({ widget }: { widget: WidgetRecord }) {
  const Kind = KINDS[widget.kind];
  return Kind ? <Kind widget={widget} /> : <p className="w-empty">This JARVIS doesn’t have that kind of widget.</p>;
});

interface Drag { how: 'move' | 'size'; x: number; y: number; from: Rect; target: Box | null; pointer: number }

const Card = memo(function Card({ widget, box, grid, editing, fresh, core, turn, onGhost, settle }: {
  widget: WidgetRecord; box: Box; grid: Grid; editing: boolean; fresh: boolean; core: string; turn: number;
  onGhost: (box: Box | null) => void; settle: (id: string, target: Box | null) => boolean;
}) {
  const card = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);
  const remove = useWidgets((s) => s.remove);
  const at = pixels(box, grid);
  // It flies out of the core to its place: the nearest first while the screen opens, at once when it's added later.
  const [entrance] = useState(() => {
    const [x, y] = core.split(' ').map(Number);
    const dx = Math.round(x - at.left - at.width / 2);
    const dy = Math.round(y - at.top - at.height / 2);
    const wait = untilOpening(AT.widget(turn));
    return { '--from-x': `${dx}px`, '--from-y': `${dy}px`, '--wait': `${Math.round(wait)}ms` };
  });

  // While editing, the card moves as a whole: nothing inside it takes the focus or a tap.
  useEffect(() => { if (body.current) body.current.inert = editing; }, [editing]);

  const begin = (how: Drag['how']) => (event: ReactPointer<HTMLElement>) => {
    if (event.button !== 0 || drag.current) return;
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    card.current?.focus({ preventScroll: true });
    drag.current = { how, x: event.clientX, y: event.clientY, from: at, target: null, pointer: event.pointerId };
    card.current?.classList.add('widget--held');
  };
  const during = (event: ReactPointer<HTMLElement>) => {
    const d = drag.current;
    const el = card.current;
    if (!d || !el || event.pointerId !== d.pointer) return;
    const dx = event.clientX - d.x;
    const dy = event.clientY - d.y;
    const rect = d.how === 'move' ? { ...d.from, left: d.from.left + dx, top: d.from.top + dy }
      : { ...d.from, width: Math.max(60, d.from.width + dx), height: Math.max(40, d.from.height + dy) };
    if (d.how === 'move') el.style.transform = `translate(${dx}px, ${dy}px)`;
    else { el.style.width = `${rect.width}px`; el.style.height = `${rect.height}px`; }
    const wish = toCells(rect, grid);
    let target: Box | null;
    if (d.how === 'move') target = aim(widget, { ...wish, w: box.w, h: box.h }, grid);
    else {
      // The corner moves and the card stays: the biggest it can be there without reaching the core or the edge.
      let [w, h] = fits(widget, wish.w, wish.h, grid);
      w = Math.min(w, grid.columns - box.x);
      h = Math.min(h, grid.rows - box.y);
      target = largest(widget, box, w, h, grid);
    }
    if (JSON.stringify(target) !== JSON.stringify(d.target)) { d.target = target; onGhost(target); }
  };
  const finish = (event: ReactPointer<HTMLElement>) => {
    const d = drag.current;
    const el = card.current;
    if (!d || event.pointerId !== d.pointer) return;
    drag.current = null;
    onGhost(null);
    if (el) {
      el.classList.remove('widget--held');
      el.style.transform = '';
      el.style.width = `${at.width}px`;
      el.style.height = `${at.height}px`;
    }
    const t = d.target;
    if (event.type !== 'pointercancel' && t && (t.x !== box.x || t.y !== box.y || t.w !== box.w || t.h !== box.h)) settle(widget.id, t);
  };

  const onKey = (event: ReactKey<HTMLElement>) => {
    if (!editing || event.target !== event.currentTarget) return;
    const way: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      void remove(widget.id);
      return;
    }
    const by = way[event.key];
    if (!by) return;
    event.preventDefault();
    let to: Box | null;
    if (event.shiftKey) {
      const [w, h] = fits(widget, box.w + by[0], box.h + by[1], grid);
      to = largest(widget, box, Math.min(w, grid.columns - box.x), Math.min(h, grid.rows - box.y), grid);
    } else to = step(widget, box, by[0], by[1], grid);
    if (to && (to.x !== box.x || to.y !== box.y || to.w !== box.w || to.h !== box.h)) settle(widget.id, to);
  };

  const side = box.x + box.w / 2 < grid.columns / 2 ? 'left' : 'right';
  return (
    <article ref={card} className={`widget widget--${widget.kind} widget--${side} ${fresh ? 'widget--fresh' : ''}`}
             style={{ ...entrance, left: at.left, top: at.top, width: at.width, height: at.height }}
             aria-label={widget.title} tabIndex={editing ? 0 : undefined} onKeyDown={onKey}
             aria-description={editing ? 'Arrow keys move it, shift and arrow keys resize it, Delete takes it off.' : undefined}>
      <header className="widget__head">{widget.title}</header>
      <div className="widget__body" ref={body}><Body widget={widget} /></div>
      {editing && (
        <>
          <div className="widget__grab" onPointerDown={begin('move')} onPointerMove={during} onPointerUp={finish}
               onPointerCancel={finish} title="Drag to move"><span aria-hidden="true">⠿</span></div>
          <button className="widget__tool widget__tool--set" aria-label={`${widget.title}: settings`} title="Name and settings"
                  onClick={() => useWidgets.setState({ setting: widget.id })}>⋯</button>
          <button className="widget__tool widget__tool--x" aria-label={`Take ${widget.title} off the screen`} title="Take it off"
                  onClick={() => void remove(widget.id)}>×</button>
          <div className="widget__corner" onPointerDown={begin('size')} onPointerMove={during} onPointerUp={finish}
               onPointerCancel={finish} title="Drag to resize" aria-hidden="true" />
        </>
      )}
    </article>
  );
});

/** The biggest this card can be from where it is, up to w by h, clear of the core. */
function largest(widget: WidgetRecord, box: Box, w: number, h: number, grid: Grid): Box | null {
  let best: Box | null = null;
  for (let wide = w; wide >= 1; wide -= 1) {
    for (let high = h; high >= 1; high -= 1) {
      const [fw, fh] = fits(widget, wide, high, grid);
      if (fw !== wide || fh !== high) continue;
      const to = { x: box.x, y: box.y, w: wide, h: high };
      const there = aim(widget, to, grid);
      if (there && there.x === to.x && there.y === to.y && (!best || wide * high > best.w * best.h)) best = to;
    }
  }
  return best;
}

/** The ones there's no room for on this screen, in a list of their own. */
function Rest({ widgets, grid, editing, onClose }: { widgets: WidgetRecord[]; grid: Grid; editing: boolean; onClose: () => void }) {
  const remove = useWidgets((s) => s.remove);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || document.querySelector('.confirm-layer, .palette')) return;
      event.stopPropagation();
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);
  const up = (id: string) => {
    const moved = bringUp(useWidgets.getState().widgets, id, grid);
    if (!moved) { useStore.getState().notify('There’s no room on the main screen on this device.'); return; }
    void useWidgets.getState().move(moved, true);
    onClose();
  };
  return (
    <div className="widget-sheet" role="dialog" aria-modal="true" aria-label="More widgets" onClick={onClose}>
      <div className="widget-sheet__box" onClick={(event) => event.stopPropagation()}>
        <header className="widget-sheet__head">
          <h2>More widgets</h2>
          <button className="widget-sheet__close" onClick={onClose} aria-label="Close">×</button>
        </header>
        {widgets.map((widget) => (
          <article className={`widget widget--listed widget--${widget.kind}`} key={widget.id} aria-label={widget.title}
                   style={{ minHeight: Math.min(6, Math.max(2, widget.h)) * 56 }}>
            <header className="widget__head">
              {widget.title}
              <span className="widget__listed-tools">
                {grid.small && <button className="w-link" onClick={() => up(widget.id)}>Show on the main screen</button>}
                {editing && <button className="w-link" onClick={() => void remove(widget.id)}>Take it off</button>}
              </span>
            </header>
            <div className="widget__body"><Body widget={widget} /></div>
          </article>
        ))}
      </div>
    </div>
  );
}
