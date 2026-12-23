import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Habit streaks (3.0, the owner's list 49): each habit, its days in a row, and today's tick. The same habits as
 * “mark reading done” and “what are my streaks?” (/api/habits); a reminder is set by saying it.
 */

interface Habit {
  id: string;
  name: string;
  cadence: string;
  done_today: boolean;
  streak_days: number;
  best_streak: number;
  remind_at?: string;
}

const run = (h: Habit) => {
  const days = h.streak_days ? `${h.streak_days} day${h.streak_days === 1 ? '' : 's'} in a row` : 'no streak yet';
  return h.best_streak > h.streak_days ? `${days} (best ${h.best_streak})` : days;
};

const clock = (at: string) => {
  const [hour, minute] = at.split(':').map(Number);
  return `${hour % 12 || 12}${minute ? `:${String(minute).padStart(2, '0')}` : ''} ${hour < 12 ? 'AM' : 'PM'}`;
};

export function HabitsSection() {
  const [habits, setHabits] = useState<Habit[] | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setHabits((await api.get<{ habits: Habit[] }>('/habits')).habits); } catch { /* not running */ }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 15000);   // a habit ticked by voice shows here too
    return () => window.clearInterval(timer);
  }, [load]);

  const act = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try { await work(); setNote(done); await load(); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); }
  };

  if (!habits) return null;
  return (
    <div className="panel__section">
      <div className="control__label">Habits</div>
      <div className="control__help">
        Days in a row for each habit. Tick it here, or say “mark reading done” or “I meditated today”. “Remind me
        about my reading habit at 8pm” reminds you only on a day it isn’t done.
      </div>
      {habits.length === 0 && <div className="control__help">No habits yet.</div>}
      {habits.length > 0 && (
        <ul className="personal__list">
          {habits.map((h) => (
            <li key={h.id}>
              <strong>{h.name}</strong>{h.cadence === 'weekly' ? ' (weekly)' : ''}: {run(h)}
              {h.done_today ? ' · done today ✓' : ''}
              {h.remind_at && <span className="personal__meta"> · reminder at {clock(h.remind_at)}</span>}
              {' · '}
              <button type="button" className="mini-action" disabled={busy}
                onClick={() => void act(() => api.post(`/habits/${encodeURIComponent(h.id)}/check-in`,
                  { value: h.done_today ? 0 : 1 }))}>
                {h.done_today ? 'Not done after all' : 'Done today'}
              </button>
              {' · '}
              <button type="button" className="mini-action" disabled={busy}
                onClick={() => {
                  if (!window.confirm(`Stop tracking “${h.name}”? Its days are kept.`)) return;
                  void act(() => api.del(`/habits/${encodeURIComponent(h.id)}`), `Stopped tracking “${h.name}”.`);
                }}>Stop tracking</button>
            </li>
          ))}
        </ul>
      )}
      <form className="habit-add" onSubmit={(event) => {
        event.preventDefault();
        const wanted = name.trim();
        if (!wanted) return;
        void act(async () => { await api.post('/habits', { name: wanted, cadence: 'daily' }); setName(''); },
          `Tracking “${wanted}” every day.`);
      }}>
        <input className="text-input" value={name} maxLength={80} placeholder="A new habit, like “read 20 minutes”"
               onChange={(event) => setName(event.target.value)} aria-label="A new habit" />
        <button type="submit" className="btn" disabled={busy || !name.trim()}>Add</button>
      </form>
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}
