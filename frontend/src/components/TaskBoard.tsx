import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';

/** 3.0 (the owner's list 63): the task board. Every checklist, goal with a number and planned JARVIS job, in
 *  To do / Going / Done, each with a bar and its own count ("52 of 130 done"). The counts are the real ones from
 *  the PC; it reads them again every 20 seconds while it's open. "show my task board" opens it. */

interface Row { kind: 'checklist' | 'goal' | 'job'; id: string; title: string; percent: number; words: string; column: string }
interface Board { columns: Record<string, Row[]>; count: number; left_out: string[] }
const KIND = { checklist: 'Checklist', goal: 'Goal', job: 'JARVIS job' } as const;

export function TaskBoard() {
  const [open, setOpen] = useState(false);
  const [board, setBoard] = useState<Board | null>(null);
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    try {
      setBoard(await api.get<Board>('/taskboard'));
      setProblem('');
    } catch {
      setProblem("Couldn't read the board just now.");
    }
  }, []);

  useEffect(() => {
    const opened = () => setOpen(true);
    window.addEventListener('jarvis:taskboard', opened);
    return () => window.removeEventListener('jarvis:taskboard', opened);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    void load();
    const timer = window.setInterval(() => void load(), 20_000);
    return () => window.clearInterval(timer);
  }, [open, load]);

  if (!open) return null;
  return (
    <section className="vnote-card taskboard" aria-label="Task board">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Task board</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      {problem && <p className="vnote-card__said" role="status">{problem}</p>}
      {!board && !problem && <p className="vnote-card__said">Reading…</p>}
      {board && board.count === 0 && (
        <p className="vnote-card__said">
          Nothing to count yet. It fills with checklists, goals with a number (“my goal is to read 20 books”) and the
          jobs JARVIS plans.
        </p>
      )}
      {board && board.count > 0 && (
        <div className="taskboard__columns">
          {(['To do', 'Going', 'Done'] as const).map((name) => (
            <div key={name} className="taskboard__column">
              <span className="taskboard__heading">{name} · {board.columns[name]?.length ?? 0}</span>
              {(board.columns[name] ?? []).map((row) => (
                <div key={`${row.kind}-${row.id}`} className="taskboard__row">
                  <div className="taskboard__line">
                    <span className="taskboard__title">{row.title}</span>
                    <span className="taskboard__kind">{KIND[row.kind]}</span>
                  </div>
                  <div className="progress" aria-hidden="true">
                    <div className="progress__bar" style={{ width: `${Math.max(row.percent ? 2 : 0, row.percent)}%` }} />
                  </div>
                  <span className="taskboard__words">{row.words} · {row.percent}%</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
      {board && board.left_out.length > 0 && (
        <p className="taskboard__note">Couldn't read: {board.left_out.join(', ')}.</p>
      )}
    </section>
  );
}
