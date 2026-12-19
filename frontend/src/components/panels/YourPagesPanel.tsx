import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * Your pages: small screens JARVIS designs from a description ("a page to track my water and
 * sleep"). The design only ever uses five kinds of part -- counters, numbers, checklists, logs
 * and notes -- checked on the server before it's kept; nothing here runs code from the model.
 *
 * Everything can be said as well ("add 2 to water", "what's on my water page"), and the panel
 * follows along: whatever JARVIS changes shows here at once.
 */

interface Summary { id: string; title: string; description: string; parts: number; updated_at: string }
interface Field { name: string; type: 'number' | 'text' }
type Row = Record<string, string | number>;
export interface Part {
  id: string;
  kind: 'counter' | 'number' | 'checklist' | 'log' | 'note';
  label: string;
  unit?: string;
  step?: number;
  goal?: number | null;
  daily?: boolean;
  value?: number | null;
  items?: { text: string; done: boolean }[];
  fields?: Field[];
  rows?: Row[];
  totals?: Record<string, { total: number; average: number }>;
  text?: string;
}
export interface Page { id: string; title: string; description: string; parts: Part[]; said?: string }

const SHOWN_ROWS = 20;

function when(iso: unknown): string {
  if (typeof iso !== 'string') return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function YourPagesPanel() {
  const version = useStore((s) => s.customPagesVersion);
  const focus = useStore((s) => s.customPageFocus);
  const [pages, setPages] = useState<Summary[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [page, setPage] = useState<Page | null>(null);
  const [wanted, setWanted] = useState('');
  const [designing, setDesigning] = useState(false);
  const [problem, setProblem] = useState('');
  const [said, setSaid] = useState('');

  const fail = (error: unknown) =>
    setProblem(error instanceof ApiError ? error.message : (error as Error).message);

  // "What's on my water page?" opens that one; "list my pages", the list.
  useEffect(() => {
    if (focus) setOpenId(focus.id);
  }, [focus]);

  const loadPages = useCallback(async () => {
    try {
      setPages((await api.get<{ pages: Summary[] }>('/my-pages')).pages);
    } catch (error) {
      fail(error);
    }
  }, []);

  const loadPage = useCallback(async (id: string) => {
    try {
      setPage(await api.get<Page>(`/my-pages/${id}`));
    } catch {
      setOpenId(null);            // deleted elsewhere: back to the list
      setPage(null);
    }
  }, []);

  useEffect(() => { void loadPages(); }, [loadPages, version]);
  useEffect(() => {
    setSaid('');
    if (openId) void loadPage(openId);
    else setPage(null);
  }, [openId, loadPage]);
  useEffect(() => {
    if (openId) void loadPage(openId);
  }, [version]);   // eslint-disable-line react-hooks/exhaustive-deps

  const act = async (part: Part, op: string, value?: unknown) => {
    if (!page) return;
    setProblem('');
    try {
      const done = await api.post<Page>(`/my-pages/${page.id}/change`, { part: part.id, op, value });
      setPage(done);
      setSaid(done.said ?? '');
    } catch (error) {
      fail(error);
    }
  };

  const make = async () => {
    if (!wanted.trim() || designing) return;
    setProblem('');
    setDesigning(true);
    try {
      const made = await api.post<Page>('/my-pages', { description: wanted.trim() });
      setWanted('');
      setOpenId(made.id);
      void loadPages();
    } catch (error) {
      fail(error);
    } finally {
      setDesigning(false);
    }
  };

  const remove = async () => {
    if (!page || !window.confirm(`Delete “${page.title}” and everything entered on it?`)) return;
    try {
      await api.del(`/my-pages/${page.id}`);
      setOpenId(null);
      void loadPages();
    } catch (error) {
      fail(error);
    }
  };

  const problemLine = problem && (
    <div className="panel__section"><div className="control__help control__help--warn">{problem}</div></div>
  );

  // -- one page ----------------------------------------------------------------
  if (openId && page) {
    return (
      <>
        <div className="panel__section">
          <button className="mini-action" onClick={() => setOpenId(null)}>‹ all pages</button>
          <div className="checklist__head">
            <span className="checklist__title">{page.title}</span>
          </div>
          {page.description && <div className="control__help">{page.description}</div>}
        </div>
        {page.parts.map((part) => (
          <div className="panel__section mypage__part" key={part.id}>
            <PartView part={part} act={act} />
          </div>
        ))}
        {said && <div className="panel__section"><div className="control__help" role="status">{said}.</div></div>}
        <div className="panel__section checklist__actions">
          <button className="mini-action" onClick={() => void remove()}>delete page</button>
        </div>
        {problemLine}
      </>
    );
  }

  // -- the list -------------------------------------------------------------------
  return (
    <>
      <div className="panel__section">
        {pages === null && <div className="control__help">Loading…</div>}
        {pages?.length === 0 && (
          <div className="control__help">No pages yet. Say what you'd like to keep track of below, or say
            “make me a page to track my water and sleep”.</div>
        )}
        {pages?.map((summary) => (
          <button key={summary.id} className="checklist__pick" onClick={() => setOpenId(summary.id)}>
            <span className="checklist__title">{summary.title}</span>
            <span className="checklist__count">{summary.parts} part{summary.parts === 1 ? '' : 's'}</span>
          </button>
        ))}
      </div>
      <div className="panel__section">
        <div className="control__help">JARVIS designs it from counters, numbers, checklists, logs and notes.</div>
        <div className="checklist__add">
          <input className="text-input" placeholder="What to keep track of, e.g. water and sleep" value={wanted}
                 aria-label="What the new page is for" disabled={designing}
                 onChange={(event) => setWanted(event.target.value)}
                 onKeyDown={(event) => { if (event.key === 'Enter') void make(); }} />
          <button className="btn" disabled={!wanted.trim() || designing} onClick={() => void make()}>
            {designing ? 'Designing…' : 'Make'}
          </button>
        </div>
      </div>
      {problemLine}
    </>
  );
}

/** One part of a page, with its buttons: here and in a page's widget on the main screen. */
export function PartView({ part, act }: { part: Part; act: (part: Part, op: string, value?: unknown) => Promise<void> }) {
  const [entry, setEntry] = useState<Record<string, string>>({});
  const [text, setText] = useState(part.text ?? '');
  const [item, setItem] = useState('');
  const [number, setNumber] = useState('');

  useEffect(() => { setText(part.text ?? ''); }, [part.text]);

  if (part.kind === 'counter') {
    const step = part.step ?? 1;
    return (
      <>
        <div className="checklist__head">
          <span className="checklist__title">{part.label}</span>
          {part.daily && <span className="checklist__count">today</span>}
        </div>
        <div className="mypage__value">
          {part.value ?? 0}{part.unit ? ` ${part.unit}` : ''}
          {part.goal ? <span className="mypage__goal"> of {part.goal}</span> : null}
        </div>
        <div className="checklist__actions">
          <button className="btn" aria-label={`Add ${step} to ${part.label}`} onClick={() => void act(part, 'add')}>+{step}</button>
          <button className="mini-action" aria-label={`Take ${step} off ${part.label}`} disabled={!part.value}
                  onClick={() => void act(part, 'subtract')}>−{step}</button>
          <button className="mini-action" disabled={!part.value} onClick={() => void act(part, 'reset')}>reset</button>
        </div>
      </>
    );
  }

  if (part.kind === 'number') {
    const set = () => {
      if (!number.trim()) return;
      void act(part, 'set', number.trim());
      setNumber('');
    };
    return (
      <>
        <div className="checklist__head"><span className="checklist__title">{part.label}</span></div>
        <div className="mypage__value">
          {part.value === null || part.value === undefined ? <span className="mypage__goal">not set</span>
            : `${part.value}${part.unit ? ` ${part.unit}` : ''}`}
        </div>
        <div className="checklist__add">
          <input className="text-input" inputMode="decimal" placeholder="New value" value={number}
                 aria-label={`New value for ${part.label}`}
                 onChange={(event) => setNumber(event.target.value)}
                 onKeyDown={(event) => { if (event.key === 'Enter') set(); }} />
          <button className="btn" disabled={!number.trim()} onClick={set}>Set</button>
        </div>
      </>
    );
  }

  if (part.kind === 'checklist') {
    const items = part.items ?? [];
    const add = () => {
      if (!item.trim()) return;
      void act(part, 'add_item', item.trim());
      setItem('');
    };
    return (
      <>
        <div className="checklist__head">
          <span className="checklist__title">{part.label}</span>
          <span className="checklist__count">{items.filter((i) => i.done).length} of {items.length} done</span>
        </div>
        <div className="checklist">
          {items.map((it) => (
            <div className="checklist__row" key={it.text}>
              <button role="checkbox" aria-checked={it.done}
                      className={`checklist__item ${it.done ? 'checklist__item--done' : ''}`}
                      onClick={() => void act(part, it.done ? 'uncheck' : 'check', it.text)}>
                <span className="checklist__box" aria-hidden="true">{it.done ? '✓' : ''}</span>
                <span className="checklist__text">{it.text}</span>
              </button>
              <button className="mini-action checklist__remove" aria-label={`Remove ${it.text}`}
                      onClick={() => void act(part, 'remove_item', it.text)}>×</button>
            </div>
          ))}
          <div className="checklist__add">
            <input className="text-input" placeholder="Add an item" value={item} aria-label={`Add to ${part.label}`}
                   onChange={(event) => setItem(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter') add(); }} />
            <button className="btn" disabled={!item.trim()} onClick={add}>Add</button>
          </div>
        </div>
      </>
    );
  }

  if (part.kind === 'log') {
    const fields = part.fields ?? [];
    const rows = part.rows ?? [];
    const shown = rows.map((row, index) => ({ row, index })).slice(-SHOWN_ROWS).reverse();
    const filled = fields.some((f) => (entry[f.name] ?? '').trim());
    const add = () => {
      if (!filled) return;
      void act(part, 'add_row', entry);
      setEntry({});
    };
    return (
      <>
        <div className="checklist__head">
          <span className="checklist__title">{part.label}</span>
          <span className="checklist__count">{rows.length} entr{rows.length === 1 ? 'y' : 'ies'}</span>
        </div>
        {Object.entries(part.totals ?? {}).map(([name, t]) => (
          <div className="control__help" key={name}>{name}: total {t.total}, average {t.average}</div>
        ))}
        <div className="mypage__entry">
          {fields.map((field) => (
            <input key={field.name} className="text-input" placeholder={field.name}
                   inputMode={field.type === 'number' ? 'decimal' : 'text'}
                   aria-label={`${part.label}: ${field.name}`} value={entry[field.name] ?? ''}
                   onChange={(event) => setEntry({ ...entry, [field.name]: event.target.value })}
                   onKeyDown={(event) => { if (event.key === 'Enter') add(); }} />
          ))}
          <button className="btn" disabled={!filled} onClick={add}>Add</button>
        </div>
        {shown.length > 0 && (
          <div className="mypage__rows">
            {shown.map(({ row, index }) => (
              <div className="checklist__row mypage__row" key={`${index}-${String(row.at)}`}>
                <span className="checklist__count">{when(row.at)}</span>
                <span className="mypage__cells">
                  {fields.filter((f) => row[f.name] !== undefined)
                    .map((f) => `${f.name} ${row[f.name]}`).join(' · ')}
                </span>
                <button className="mini-action checklist__remove" aria-label="Remove this entry"
                        onClick={() => void act(part, 'remove_row', index)}>×</button>
              </div>
            ))}
            {rows.length > SHOWN_ROWS && (
              <div className="control__help">The latest {SHOWN_ROWS} of {rows.length}; JARVIS can sum up the rest.</div>
            )}
          </div>
        )}
      </>
    );
  }

  // a note
  const changed = text !== (part.text ?? '');
  return (
    <>
      <div className="checklist__head"><span className="checklist__title">{part.label}</span></div>
      <textarea className="text-input mypage__note" rows={4} value={text} aria-label={part.label}
                onChange={(event) => setText(event.target.value)} />
      <div className="checklist__actions">
        <button className="btn" disabled={!changed} onClick={() => void act(part, 'set', text)}>Save</button>
      </div>
    </>
  );
}
