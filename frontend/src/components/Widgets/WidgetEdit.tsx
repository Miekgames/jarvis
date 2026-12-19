import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { api } from '../../lib/api';
import { useStore } from '../../state/store';
import { said, useWidgets } from '../../state/widgets';

/** What's under the cards while editing: add, take all off, done, and the way back for what was just taken off. */
export function WidgetBar() {
  const gone = useWidgets((s) => s.gone);
  const count = useWidgets((s) => s.widgets.length);
  const { setEditing, setPicking, bringBack, reset } = useWidgets.getState();
  return (
    <div className="widget-bar" role="toolbar" aria-label="Edit widgets">
      {gone.length > 0 && (
        <span className="widget-bar__said" role="status">
          Took {gone.length === 1 ? gone[0].title : `${gone.length} widgets`} off.{' '}
          <button className="w-link" onClick={() => void bringBack(gone.map((g) => g.id))}>Undo</button>
        </span>
      )}
      <button className="pill pill--on" onClick={() => setPicking(true)}>+ Add</button>
      <button className="pill" disabled={!count} onClick={() => void reset()} title="They’re kept: “bring my widgets back”">Take all off</button>
      <button className="pill" onClick={() => setEditing(false)}>Done</button>
    </div>
  );
}

/** A box in the middle of the screen that closes on the cross and on a tap outside it (Escape is WidgetArea's). */
function Sheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.focus({ preventScroll: true }); }, []);
  return (
    <div className="widget-sheet" role="dialog" aria-modal="true" aria-label={title} onClick={onClose}>
      <div className="widget-sheet__box" ref={box} tabIndex={-1} onClick={(event) => event.stopPropagation()}>
        <header className="widget-sheet__head">
          <h2>{title}</h2>
          <button className="widget-sheet__close" onClick={onClose} aria-label="Close">×</button>
        </header>
        {children}
      </div>
    </div>
  );
}

interface Named { id: string; title: string }
const TIMES: [string, string][] = [['morning', 'In the morning'], ['day', 'During the day'], ['evening', 'In the evening'], ['night', 'At night']];

export function WidgetPicker() {
  const { kinds, widgets, removed, presets } = useWidgets();
  const { setPicking, add, bringBack, saveSet, useSet: show, whenSet, deleteSet } = useWidgets.getState();
  const [pages, setPages] = useState<Named[]>([]);
  const [lists, setLists] = useState<Named[]>([]);
  const [words, setWords] = useState('');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');

  useEffect(() => {
    api.get<{ pages: Named[] }>('/my-pages').then((r) => setPages(r.pages)).catch(() => undefined);
    api.get<{ checklists: Named[] }>('/checklists').then((r) => setLists(r.checklists)).catch(() => undefined);
  }, []);

  const close = () => setPicking(false);
  const run = async (what: string, act: () => Promise<unknown>, shut = true) => {
    if (busy) return;
    setBusy(what);
    setProblem('');
    try {
      await act();
      if (shut) close();
    } catch (error) {
      setProblem(said(error));
    } finally {
      setBusy('');
    }
  };
  const up = (key: string, id: string) => widgets.some((w) => w.settings[key] === id);
  const make = () => {
    const what = words.trim();
    if (what) void run('make', () => add({ what }));
  };

  return (
    <Sheet title="Add a widget" onClose={close}>
      {problem && <p className="w-problem" role="alert">{problem}</p>}
      <div className="widget-kinds">
        {kinds.filter((k) => k.kind !== 'page').map((kind) => {
          const there = !kind.many && widgets.some((w) => w.kind === kind.kind);
          return (
            <button key={kind.kind} className="widget-kind" disabled={there || !!busy} onClick={() => void run(kind.kind, () => add({ kind: kind.kind }))}>
              <b>{kind.label}</b>
              <span>{there ? 'on your screen' : kind.about}</span>
            </button>
          );
        })}
      </div>

      <h3>Or say what it should do</h3>
      <div className="widget-make">
        <input className="text-input" value={words} disabled={!!busy} placeholder="counts my pushups today" aria-label="What the widget should do"
               onChange={(event) => setWords(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') make(); }} />
        <button className="btn" disabled={!words.trim() || !!busy} onClick={make}>{busy === 'make' ? 'Making it…' : 'Make'}</button>
      </div>
      <p className="control__help">“Days until Christmas” and “the weather in Paris” work too. Anything else is made from counters, numbers,
        checklists, logs and notes.</p>

      {(pages.length > 0 || lists.length > 0) && (
        <>
          <h3>Your pages and checklists</h3>
          <div className="widget-chips">
            {pages.map((page) => (
              <button key={page.id} className="pill" disabled={!!busy || up('page_id', page.id)}
                      onClick={() => void run(page.id, () => add({ kind: 'page', title: page.title, settings: { page_id: page.id } }))}>{page.title}</button>
            ))}
            {lists.map((list) => (
              <button key={list.id} className="pill" disabled={!!busy || up('checklist_id', list.id)}
                      onClick={() => void run(list.id, () => add({ kind: 'checklist', title: list.title, settings: { checklist_id: list.id } }))}>✓ {list.title}</button>
            ))}
          </div>
        </>
      )}

      {removed.length > 0 && (
        <>
          <h3>Taken off, with everything still in them</h3>
          <div className="widget-chips">
            {removed.map((widget) => (
              <button key={widget.id} className="pill" disabled={!!busy} onClick={() => { close(); void bringBack([widget.id]); }}>↩ {widget.title}</button>
            ))}
          </div>
        </>
      )}

      <h3>Sets</h3>
      <p className="control__help">Keep the widgets on your screen as a set, like School day, Gaming or Night, and switch between them. A set can come
        up by itself at a time of day.</p>
      {presets.map((preset) => (
        <div className="widget-set" key={preset.name}>
          <b>{preset.name}</b> <span className="widget-set__count">{preset.widgets} widget{preset.widgets === 1 ? '' : 's'}</span>
          <button className="btn btn--small" disabled={!!busy} onClick={() => void run(preset.name, () => show(preset.name))}>Use</button>
          <select className="pill pill--select" value={preset.moods[0] ?? ''} disabled={!!busy} aria-label={`When ${preset.name} comes up by itself`}
                  onChange={(event) => { const when = event.target.value; void run('when', () => whenSet(preset.name, when ? [when] : []), false); }}>
            <option value="">Only when I ask</option>
            {TIMES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <button className="w-link" disabled={!!busy} aria-label={`Delete the ${preset.name} set`}
                  onClick={() => void run('delete', () => deleteSet(preset.name), false)}>Delete</button>
        </div>
      ))}
      <div className="widget-make">
        <input className="text-input" value={name} disabled={!!busy || !widgets.length} aria-label="A name for this set"
               placeholder={widgets.length ? 'School day' : 'Add some widgets first'} onChange={(event) => setName(event.target.value)} />
        <button className="btn" disabled={!name.trim() || !!busy || !widgets.length}
                onClick={() => void run('save', async () => { await saveSet(name.trim()); setName(''); }, false)}>Save these as a set</button>
      </div>
    </Sheet>
  );
}

/** One widget's name, and the one thing its kind needs to know. */
export function WidgetSettings({ id }: { id: string }) {
  const widget = useWidgets((s) => s.widgets.find((w) => w.id === id));
  const change = useWidgets((s) => s.change);
  const [title, setTitle] = useState(widget?.named ? widget.title : '');
  const key = ({ weather: 'place', countdowns: 'until', checklist: 'checklist_id', counter: 'page_id', page: 'page_id' } as Record<string, string>)[widget?.kind ?? ''];
  const [value, setValue] = useState(String((key && widget?.settings[key]) ?? ''));
  const [choices, setChoices] = useState<Named[]>([]);
  const [problem, setProblem] = useState('');
  const close = () => useWidgets.setState({ setting: null });

  useEffect(() => {
    if (key === 'checklist_id') api.get<{ checklists: Named[] }>('/checklists').then((r) => setChoices(r.checklists)).catch(() => undefined);
    if (key === 'page_id') api.get<{ pages: Named[] }>('/my-pages').then((r) => setChoices(r.pages)).catch(() => undefined);
  }, [key]);

  if (!widget) return null;
  const save = async () => {
    try {
      await change(id, { title: title.trim(), ...(key ? { settings: { [key]: value.trim() || null } } : {}) });
      close();
      useStore.getState().notify(null);
    } catch (error) {
      setProblem(said(error));
    }
  };
  return (
    <Sheet title={widget.title} onClose={close}>
      <form className="widget-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <label>Name<input className="text-input" value={title} maxLength={60} placeholder={widget.title} onChange={(event) => setTitle(event.target.value)} /></label>
        {key === 'place' && (
          <label>Place<input className="text-input" value={value} maxLength={60} placeholder="Where you are, from Settings" onChange={(event) => setValue(event.target.value)} /></label>
        )}
        {key === 'until' && (
          <label>Count down to<input className="text-input" type="date" value={value} onChange={(event) => setValue(event.target.value)} />
            <span className="control__help">Leave it empty to show all your countdowns.</span></label>
        )}
        {(key === 'checklist_id' || key === 'page_id') && (
          <label>{key === 'page_id' ? 'Page' : 'Checklist'}
            <select className="select" value={value} onChange={(event) => setValue(event.target.value)}>
              {!choices.some((c) => c.id === value) && <option value={value}>Choose one</option>}
              {choices.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
            </select></label>
        )}
        {problem && <p className="w-problem" role="alert">{problem}</p>}
        <div className="widget-form__buttons"><button className="btn" type="submit">Save</button>
          <button className="mini-action" type="button" onClick={close}>Cancel</button></div>
      </form>
    </Sheet>
  );
}
