import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * "When you say I'm leaving" (2.0.2), at the top of the While away panel: which parts JARVIS
 * does when the owner leaves, the leaving list it builds from, whether they're out now, and
 * "I'm back". The buttons do exactly what saying it does, through the same tools.
 */

type Part = 'secure' | 'upkeep' | 'todo' | 'watch';

interface Overview {
  options: Record<Part, boolean>;
  queue: { id: string; task: string; added: string }[];
  out: boolean;
  last: {
    left_at?: string; returned_at?: string | null; returned_by?: string | null; told?: boolean;
    todo?: { task: string; started: boolean; why?: string } | null;
  };
  names: Record<Part, string>;
  reminders?: { id: string; text: string; added: string }[];
}

const PARTS: Part[] = ['secure', 'upkeep', 'todo', 'watch'];

function clock(iso?: string | null): string {
  if (!iso) return '';
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return '';
  const today = new Date().toDateString() === when.toDateString();
  return when.toLocaleString([], today ? { hour: '2-digit', minute: '2-digit' }
    : { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

export function LeavingSection() {
  const version = useStore((s) => s.leavingVersion);
  const [view, setView] = useState<Overview | null>(null);
  const [task, setTask] = useState('');
  const [note, setNote] = useState('');
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api.get<Overview>('/leaving'));
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    }
  }, []);

  useEffect(() => { void load(); }, [load, version]);

  const act = async (doing: () => Promise<{ said?: string } | unknown>) => {
    setBusy(true);
    setProblem('');
    try {
      const done = await doing();
      const text = (done as { said?: string })?.said;
      if (text) setSaid(text);
      await load();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!view) return null;
  const { options, queue, out, last } = view;
  const reminders = view.reminders ?? [];
  const addNote = () => void act(async () => { await api.post('/leaving/reminders', { text: note }); setNote(''); });

  return (
    <div className="control control--stack leaving">
      <div className="control__label">When you say “I'm leaving”</div>

      {out ? (
        <div className="control__help" role="status">
          You're out: you left at {clock(last.left_at)}.
          {last.todo?.started ? ` I'm building “${last.todo.task}”.` : ''}
          <div className="checklist__actions">
            <button className="mini-action" disabled={busy}
                    onClick={() => void act(() => api.post('/leaving/back', {}))}>I'm back</button>
            <button className="mini-action" disabled={busy}
                    onClick={() => void act(() => api.post('/leaving/call-off', {}))}>not leaving after all</button>
          </div>
        </div>
      ) : last.left_at && last.returned_at ? (
        <div className="control__help">
          Last time: out from {clock(last.left_at)} to {clock(last.returned_at)}
          {last.returned_by === 'pc' ? ' (I noticed you back at the PC)'
            : last.returned_by === 'stayed' ? ' (you called it off)' : ''}.{' '}
          {!last.told && (
            <button className="mini-action" disabled={busy}
                    onClick={() => void act(() => api.post('/leaving/back', {}))}>What happened?</button>
          )}
        </div>
      ) : null}

      <div className="plugin__switches">
        {PARTS.map((part) => (
          <label className="plugin__switch" key={part}>
            <button className={`switch ${options[part] ? 'switch--on' : ''}`} role="switch"
                    aria-checked={options[part]} disabled={busy}
                    onClick={() => void act(() => api.put('/leaving/options', { [part]: !options[part] }))} />
            <span>{view.names[part][0].toUpperCase() + view.names[part].slice(1)}</span>
          </label>
        ))}
      </div>

      <div className="control__label control__label--small">Leaving list{options.todo ? '' : ' (off)'}</div>
      {queue.length === 0 && (
        <div className="control__help">Nothing on it. Next time you go out, I'll build what's here, next first.</div>
      )}
      {queue.map((item, index) => (
        <div className="row" key={item.id}>
          <div className="row__head">
            <span className="row__title">{index === 0 ? 'Next: ' : ''}{item.task}</span>
            <button className="mini-action" disabled={busy} aria-label={`Take ${item.task} off the list`}
                    onClick={() => void act(() => api.del(`/leaving/todo/${item.id}`))}>remove</button>
          </div>
        </div>
      ))}
      <div className="checklist__add">
        <input className="text-input" value={task} disabled={busy} maxLength={400}
               placeholder="e.g. build me a habit tracker" aria-label="Something to build next time you leave"
               onChange={(event) => setTask(event.target.value)}
               onKeyDown={(event) => {
                 if (event.key === 'Enter' && task.trim().length >= 3) {
                   void act(async () => { await api.post('/leaving/todo', { task }); setTask(''); });
                 }
               }} />
        <button className="btn btn--small" disabled={busy || task.trim().length < 3}
                onClick={() => void act(async () => { await api.post('/leaving/todo', { task }); setTask(''); })}>
          Add
        </button>
      </div>

      <div className="control__label control__label--small">Remind me when I'm back</div>
      {reminders.length === 0 && (
        <div className="control__help">Nothing yet. Say “when I'm back, remind me to call the bank”, or add it here.</div>
      )}
      {reminders.map((item) => (
        <div className="row" key={item.id}>
          <div className="row__head">
            <span className="row__title">{item.text}</span>
            <button className="mini-action" disabled={busy} aria-label={`Don't remind me: ${item.text}`}
                    onClick={() => void act(() => api.del(`/leaving/reminders/${item.id}`))}>remove</button>
          </div>
        </div>
      ))}
      <div className="checklist__add">
        <input className="text-input" value={note} disabled={busy} maxLength={400}
               placeholder="e.g. call the bank" aria-label="Something to remind you of when you're back"
               onChange={(event) => setNote(event.target.value)}
               onKeyDown={(event) => { if (event.key === 'Enter' && note.trim().length >= 2) addNote(); }} />
        <button className="btn btn--small" disabled={busy || note.trim().length < 2} onClick={addNote}>
          Add
        </button>
      </div>

      {!out && (
        <button className="btn" disabled={busy}
                title={options.secure ? 'Pauses what is playing and locks this PC' : undefined}
                onClick={() => void act(() => api.post('/leaving', {}))}>
          I'm leaving now
        </button>
      )}
      {said && <div className="control__help" role="status">{said}</div>}
      {problem && <div className="control__help control__help--warn">{problem}</div>}
    </div>
  );
}
