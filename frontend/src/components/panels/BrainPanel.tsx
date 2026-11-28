import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The second brain: put anything in, find it again, keep track of what's on
 * your plate, and read today's brief. All of it can also be said, from
 * anywhere JARVIS listens: "note: …", "I need to …", "what did I say about …?",
 * "what's on my plate?", "good morning".
 */

interface Loop { id: string; text: string; due_at: string; created_at: string }
interface Note { id: string; title: string; kind: string; tags: string; created_at: string }
interface Found { kind: string; text: string; when: string }
interface Rhythm { on: boolean; at: string }

export function BrainPanel() {
  const [loops, setLoops] = useState<Loop[]>([]);
  const [recent, setRecent] = useState<Note[]>([]);
  const [rhythm, setRhythm] = useState<Record<string, Rhythm>>({});
  const [capture, setCapture] = useState('');
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<{ answer: string; items: Found[] } | null>(null);
  const [brief, setBrief] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try {
      const home = await api.get<{ loops: Loop[]; recent: Note[]; rhythm: Record<string, Rhythm> }>('/brain');
      setLoops(home.loops ?? []);
      setRecent(home.recent ?? []);
      setRhythm(home.rhythm ?? {});
    } catch (error) {
      setNote((error as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
    void api.get<{ text: string }>('/brain/brief?which=morning').then((b) => setBrief(b.text)).catch(() => undefined);
    const timer = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  const run = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try { await work(); if (done) setNote(done); await load(); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); }
  };

  const keep = () => run(async () => {
    await api.post('/brain/capture', { text: capture });
    setCapture('');
  }, 'Kept.');

  const ask = () => run(async () => {
    setAnswer(await api.post<{ answer: string; items: Found[] }>('/brain/ask', { question }));
  });

  return (
    <>
      <div className="panel__section">
        <div className="control__label">Put it in your brain</div>
        <div className="control__help">
          Anything: a thought, an idea (start with “idea:”), something you need to do (“I need to …”), or a
          whole brain dump. A time in a to-do becomes a reminder.
        </div>
        <textarea className="text-input" rows={3} value={capture} placeholder="note: … / idea: … / I need to …"
                  onChange={(e) => setCapture(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && capture.trim()) void keep(); }} />
        <div className="mail-foot">
          <button className="btn" disabled={busy || !capture.trim()} onClick={() => void keep()}>Keep it</button>
          <span className="control__help">Ctrl+Enter</span>
        </div>
      </div>

      <div className="panel__section">
        <div className="control__label">On your plate ({loops.length})</div>
        {loops.length === 0 && <div className="control__help">Nothing. Say “I need to …” to add something.</div>}
        {loops.map((loop) => (
          <div className="mail-row" key={loop.id}>
            <span>{loop.text}{loop.due_at ? ` · ${new Date(loop.due_at).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}` : ''}</span>
            <span>
              <button className="mini-action" disabled={busy}
                      onClick={() => void run(() => api.post(`/brain/loops/${loop.id}`, { drop: false }), 'Done.')}>done</button>
              <button className="mini-action" disabled={busy}
                      onClick={() => void run(() => api.post(`/brain/loops/${loop.id}`, { drop: true }))}>drop</button>
            </span>
          </div>
        ))}
      </div>

      <GoalsSection />

      <div className="panel__section">
        <div className="control__label">Ask your brain</div>
        <div className="mail-foot">
          <input className="text-input" value={question} placeholder="what did I say about …?"
                 onChange={(e) => setQuestion(e.target.value)}
                 onKeyDown={(e) => { if (e.key === 'Enter' && question.trim()) void ask(); }} />
          <button className="btn" disabled={busy || !question.trim()} onClick={() => void ask()}>Ask</button>
        </div>
        {answer && (
          <div className="control__help">
            {answer.answer || (answer.items.length ? '' : 'Nothing on that yet.')}
            {answer.items.slice(0, 6).map((item, i) => (
              <div key={i} style={{ opacity: 0.75 }}>[{i + 1}] {item.when.slice(0, 10)} · {item.kind}: {item.text.slice(0, 140)}</div>
            ))}
          </div>
        )}
      </div>

      {brief && (
        <div className="panel__section">
          <div className="control__label">Today</div>
          <div className="control__help" style={{ whiteSpace: 'pre-wrap' }}>{brief.replace(/\*\*/g, '')}</div>
        </div>
      )}

      <div className="panel__section">
        <div className="control__label">Lately</div>
        {recent.length === 0 && <div className="control__help">Nothing noted yet.</div>}
        {recent.slice(0, 10).map((n) => (
          <div className="mail-row" key={n.id}>
            <span>{n.kind === 'idea' ? '💡 ' : n.kind === 'journal' ? '📓 ' : '🧠 '}{n.title}</span>
            <span className="control__help">{new Date(n.created_at).toLocaleDateString([], { month: 'short', day: 'numeric' })}</span>
          </div>
        ))}
      </div>

      <div className="panel__section">
        <div className="control__label">Every day, by itself</div>
        <div className="plugin__switches">
          {(['morning', 'evening', 'weekly'] as const).map((which) => (
            <label className="plugin__switch" key={which}>
              <button className={`switch ${rhythm[which]?.on ? 'switch--on' : ''}`} role="switch"
                      aria-checked={!!rhythm[which]?.on} disabled={busy}
                      onClick={() => void run(() => api.post('/brain/rhythm', { which, on: !rhythm[which]?.on }))} />
              <span>
                {{ morning: 'Morning brief', evening: 'Evening wrap-up (kept as your journal)', weekly: 'Weekly review' }[which]}
                {rhythm[which]?.at ? ` · ${rhythm[which].at}` : ''}
              </span>
            </label>
          ))}
        </div>
      </div>

      {note && <div className="panel__section"><div className="control__help">{note}</div></div>}
    </>
  );
}

// ---------------------------------------------------------------------------
interface Milestone { id: string; title: string; due: string; done: number }
interface Goal {
  id: string; title: string; horizon: string; unit: string; target_value: number | null; current_value: number;
  deadline: string; percent: number; time_percent: number | null; state: string; pace: string; milestones: Milestone[];
}

const STATE_ICON: Record<string, string> = { ahead: '🚀', 'on track': '🟢', behind: '🟠', overdue: '🔴', done: '✅' };

/** Medium- and long-term goals: progress against the time gone, check-ins, milestones. */
function GoalsSection() {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [draft, setDraft] = useState('');
  const [updates, setUpdates] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setGoals((await api.get<{ active: Goal[] }>('/brain/goals')).active ?? []); } catch { /* not available */ }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const run = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try { await work(); if (done) setNote(done); await load(); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); }
  };

  const amount = (goal: Goal, value: number) => (['$', '£', '€'].includes(goal.unit)
    ? `${goal.unit}${value.toLocaleString()}` : `${value.toLocaleString()} ${goal.unit}`);

  return (
    <div className="panel__section">
      <div className="control__label">Goals</div>
      {goals.length === 0 && (
        <div className="control__help">
          None yet. “My goal is to save $5,000 by December” (tracked as a number) or “long-term goal: learn
          Spanish by next summer” (tracked by milestones).
        </div>
      )}
      {goals.map((goal) => (
        <div className="goal" key={goal.id}>
          <div className="goal__head">
            <span>{STATE_ICON[goal.state] ?? '🎯'} {goal.title}</span>
            <span className="control__help">{goal.horizon}-term{goal.deadline ? ` · ${goal.deadline}` : ''}</span>
          </div>
          <div className="goal__bar" title={goal.time_percent !== null ? `${goal.time_percent}% of the time gone` : ''}>
            <div className="goal__fill" style={{ width: `${goal.percent}%` }} />
            {goal.time_percent !== null && <div className="goal__now" style={{ left: `${goal.time_percent}%` }} />}
          </div>
          <div className="control__help">
            {goal.percent}%
            {goal.target_value !== null ? ` · ${amount(goal, goal.current_value)} of ${amount(goal, goal.target_value)}` : ''}
            {goal.state !== 'no deadline' ? ` · ${goal.state}` : ''}
            {goal.pace && goal.state !== 'done' ? ` · needs ${goal.pace}` : ''}
          </div>
          {goal.milestones.map((m) => (
            <label className="goal__step" key={m.id}>
              <input type="checkbox" checked={!!m.done} disabled={busy}
                     onChange={() => void run(() => api.post(`/brain/goals/${goal.id}/milestones/${m.id}`, { done: !m.done }))} />
              <span>{m.title}{m.due ? ` · ${m.due}` : ''}</span>
            </label>
          ))}
          <div className="mail-foot">
            <input className="text-input" value={updates[goal.id] ?? ''} disabled={busy}
                   placeholder={goal.target_value !== null ? 'e.g. saved 300, or “I’m at 1,200”' : 'what did you do?'}
                   onChange={(e) => setUpdates({ ...updates, [goal.id]: e.target.value })}
                   onKeyDown={(e) => {
                     if (e.key === 'Enter' && (updates[goal.id] ?? '').trim()) {
                       void run(async () => {
                         await api.post(`/brain/goals/${goal.id}/checkin`, { update: updates[goal.id] });
                         setUpdates({ ...updates, [goal.id]: '' });
                       }, 'Logged.');
                     }
                   }} />
            <button className="mini-action" disabled={busy}
                    onClick={() => void run(() => api.post(`/brain/goals/${goal.id}/status`, { status: 'paused' }))}>pause</button>
          </div>
        </div>
      ))}
      <div className="mail-foot">
        <input className="text-input" value={draft} placeholder="my goal is to … by …" disabled={busy}
               onChange={(e) => setDraft(e.target.value)}
               onKeyDown={(e) => {
                 if (e.key === 'Enter' && draft.trim()) {
                   void run(async () => { await api.post('/brain/goals', { goal: draft }); setDraft(''); }, 'Goal set.');
                 }
               }} />
      </div>
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}
