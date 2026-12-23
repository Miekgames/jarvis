import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { useStore } from '../state/store';

/** 3.0 (the owner's list 38): command history. What the owner asked JARVIS (on the PC and the phone; not AI apps,
 *  automations or people texting), newest first, searchable. "Ask again" sends it again; ★ keeps it at hand;
 *  "Forget" deletes it from the history. Opened by "show my command history". */

interface Command {
  id: number; ts: string; text: string; source: string; favorite: number; pinned: number; result_summary: string;
}

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const today = new Date();
  const yesterday = new Date(today.getTime() - 86_400_000);
  if (d.toDateString() === today.toDateString()) return time;
  if (d.toDateString() === yesterday.toDateString()) return `Yesterday ${time}`;
  return `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

const SPOKEN = new Set(['voice', 'wake_word', 'wake', 'speech']);

export function HistoryCard() {
  const send = useStore((s) => s.send);
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [starred, setStarred] = useState(false);
  const [rows, setRows] = useState<Command[]>([]);
  const [said, setSaid] = useState('');

  const load = useCallback(async (words: string, onlyStarred: boolean) => {
    try {
      const query = new URLSearchParams({ limit: '100', mine: 'true' });
      if (words.trim()) query.set('search', words.trim());
      if (onlyStarred) query.set('favourites_only', 'true');
      setRows((await api.get<{ commands: Command[] }>(`/ai/commands?${query.toString()}`)).commands);
    } catch {
      setSaid('The history couldn’t be read just now.');
    }
  }, []);

  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent<{ search?: string }>).detail ?? {};
      const words = detail.search ?? '';
      setOpen(true);
      setSaid('');
      setSearch(words);
      setStarred(false);
      void load(words, false);
    };
    window.addEventListener('jarvis:history', opened);
    return () => window.removeEventListener('jarvis:history', opened);
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const wait = window.setTimeout(() => void load(search, starred), 250);
    return () => window.clearTimeout(wait);
  }, [open, search, starred, load]);

  const star = async (row: Command) => {
    try {
      await api.patch(`/ai/commands/${row.id}`, { favorite: !row.favorite });
      setRows((all) => all.map((r) => (r.id === row.id ? { ...r, favorite: r.favorite ? 0 : 1 } : r)));
    } catch {
      setSaid('That couldn’t be changed just now.');
    }
  };

  const forget = async (row: Command) => {
    if (!window.confirm(`Forget “${row.text.slice(0, 80)}” from the history? The conversation itself is kept.`)) return;
    try {
      await api.del(`/ai/commands/${row.id}`);
      setRows((all) => all.filter((r) => r.id !== row.id));
    } catch {
      setSaid('That couldn’t be forgotten just now.');
    }
  };

  if (!open) return null;
  return (
    <section className="history-card" aria-label="Command history">
      <div className="history-card__head">
        <span className="history-card__title">Command history</span>
        <button type="button" className="history-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      <div className="history-card__tools">
        <input className="text-input history-card__search" value={search} placeholder="Search what you asked"
          aria-label="Search what you asked" onChange={(e) => setSearch(e.target.value)} />
        <button type="button" className={`mini-action${starred ? ' is-on' : ''}`} aria-pressed={starred}
          onClick={() => setStarred((s) => !s)}>★ Starred</button>
      </div>
      {said && <p className="history-card__said">{said}</p>}
      <ul className="history-card__list">
        {rows.length === 0 && (
          <li className="history-card__empty">{search || starred ? 'Nothing like that.' : 'Nothing asked yet.'}</li>
        )}
        {rows.map((row) => (
          <li key={row.id} className="history-card__item">
            <div className="history-card__row">
              <span className="history-card__how" aria-label={SPOKEN.has(row.source) ? 'Said' : 'Typed'}>
                {SPOKEN.has(row.source) ? '🎙' : '⌨'}
              </span>
              <span className="history-card__text">{row.text}</span>
              <span className="history-card__when">{when(row.ts)}</span>
            </div>
            {row.result_summary && <p className="history-card__result">{row.result_summary}</p>}
            <div className="history-card__buttons">
              <button type="button" className="mini-action" onClick={() => { void send(row.text); setOpen(false); }}>
                Ask again
              </button>
              <button type="button" className={`mini-action${row.favorite ? ' is-on' : ''}`} aria-pressed={!!row.favorite}
                aria-label={row.favorite ? 'Unstar' : 'Star'} onClick={() => void star(row)}>★</button>
              <button type="button" className="mini-action" onClick={() => void forget(row)}>Forget</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
