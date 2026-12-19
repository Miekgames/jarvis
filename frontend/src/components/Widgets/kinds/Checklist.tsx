import { useCallback, useEffect, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { useStore } from '../../../state/store';
import { said } from '../../../state/widgets';

interface Item { id: string; text: string; done: boolean }
interface List { id: string; title: string; items: Item[] }

/** One of the checklists, to tick off and add to. */
export function ChecklistWidget({ widget }: KindProps) {
  const version = useStore((s) => s.checklistsVersion);
  const connected = useStore((s) => s.connected);
  const id = String(widget.settings.checklist_id ?? '');
  const [list, setList] = useState<List | null>(null);
  const [item, setItem] = useState('');
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    if (!id) return;
    try {
      setList(await api.get<List>(`/checklists/${id}`));
      setProblem('');
    } catch (error) {
      setList(null);
      setProblem(said(error));
    }
  }, [id]);
  useEffect(() => { void load(); }, [load, version, connected]);

  const act = async (send: () => Promise<List>) => {
    try {
      setList(await send());
      setProblem('');
    } catch (error) {
      setProblem(said(error));
      void load();
    }
  };
  const add = () => {
    const text = item.trim();
    if (!text || !list) return;
    setItem('');
    void act(() => api.post<List>(`/checklists/${id}/items`, { items: [text] }));
  };

  if (!list) return <p className="w-empty">{problem || 'Looking…'}{problem && ' Pick another in this widget’s settings (Edit widgets, then ⋯).'}</p>;
  // What's left to do first; the order within each stays the list's.
  const items = [...list.items.filter((i) => !i.done), ...list.items.filter((i) => i.done)];
  return (
    <div className="w-check">
      <div className="w-check__items">
        {items.map((it) => (
          <button key={it.id} role="checkbox" aria-checked={it.done}
                  className={`w-check__item ${it.done ? 'w-check__item--done' : ''}`}
                  onClick={() => void act(() => api.patch<List>(`/checklists/${id}/items/${it.id}`, { done: !it.done }))}>
            <span className="w-check__box" aria-hidden="true">{it.done ? '✓' : ''}</span>
            <span className="w-check__text">{it.text}</span>
          </button>
        ))}
        {!items.length && <p className="w-empty">“{list.title}” is empty.</p>}
      </div>
      {problem && <div className="w-problem" role="alert">{problem}</div>}
      <input className="w-input" placeholder={`Add to ${list.title}…`} value={item} aria-label={`Add to ${list.title}`}
             onChange={(event) => setItem(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') add(); }} />
    </div>
  );
}
