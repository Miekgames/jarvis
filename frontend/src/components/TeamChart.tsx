import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';

/** 3.0 (the owner's list 64): the helper team chart. JARVIS Core at the top, its specialist agents under it,
 *  the security guardian watching every step from the side -- each with what it's doing right now and how its
 *  past jobs went. All of it is the Agents screen's own data (GET /agents), read every 3 seconds while open.
 *  A helper's step is shown as words and minutes: there's no made-up percentage. */

interface Member {
  key: string; label: string; description: string; colour: string; kind: 'coordinator' | 'worker' | 'watcher';
  performance?: { runs?: number; success_rate?: number | null };
  status?: { locked?: boolean };
}
interface Run { id: string; agent: string; objective: string; status: string; current_step?: string; started_at?: string | null }
interface Agents { roster: Member[]; active: (Run & { children?: Run[] })[] }

function minutes(since?: string | null): string {
  if (!since) return 'waiting to start';
  const m = Math.max(0, Math.round((Date.now() - new Date(`${since}${since.endsWith('Z') ? '' : 'Z'}`).getTime()) / 60000));
  return m < 1 ? 'just started' : `${m} min`;
}

export function TeamChart() {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<Agents | null>(null);
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    try {
      setData(await api.get<Agents>('/agents'));
      setProblem('');
    } catch {
      setProblem("Couldn't read the helpers just now.");
    }
  }, []);

  useEffect(() => {
    const opened = () => setOpen(true);
    window.addEventListener('jarvis:team', opened);
    return () => window.removeEventListener('jarvis:team', opened);
  }, []);

  useEffect(() => {
    if (!open) return undefined;
    void load();
    const timer = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(timer);
  }, [open, load]);

  if (!open) return null;
  const roster = data?.roster ?? [];
  const core = roster.find((m) => m.kind === 'coordinator');
  const workers = roster.filter((m) => m.kind === 'worker');
  const guardian = roster.find((m) => m.kind === 'watcher');
  const runs = [...(data?.active ?? []), ...(data?.active ?? []).flatMap((r) => r.children ?? [])];
  const doing = (key: string) => runs.filter((r) => r.agent === key && (r.status === 'running' || r.status === 'queued'));

  const card = (m: Member) => {
    const now = doing(m.key);
    const perf = m.performance ?? {};
    return (
      <div key={m.key} className={`team__member${now.length ? ' is-busy' : ''}`} style={{ borderColor: m.colour }}
           title={m.description}>
        <span className="team__dot" style={{ background: m.colour }} />
        <b>{m.label}</b>
        {now.length ? now.slice(0, 2).map((r) => (
          <span key={r.id} className="team__doing">{r.current_step || r.objective || 'starting'} · {minutes(r.started_at)}</span>
        )) : <span className="team__idle">{m.kind === 'watcher' ? (m.status?.locked ? 'Locked down' : 'Watching every step') : 'Free'}</span>}
        {perf.runs ? (
          <span className="team__perf">{perf.runs} job{perf.runs === 1 ? '' : 's'}
            {perf.success_rate != null ? ` · ${Math.round(perf.success_rate * 100)}% finished` : ''}</span>
        ) : null}
      </div>
    );
  };

  return (
    <section className="team" aria-label="Helper team">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Helper team</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      {problem && <p className="vnote-card__said" role="status">{problem}</p>}
      {!data && !problem && <p className="vnote-card__said">Reading…</p>}
      {data && (
        <div className="team__chart">
          <div className="team__top">
            {core && card(core)}
            {guardian && <div className="team__side">{card(guardian)}</div>}
          </div>
          <svg className="team__lines" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true">
            <line x1="50" y1="0" x2="50" y2="5" />
            <line x1={50 / Math.max(1, workers.length)} y1="5" x2={100 - 50 / Math.max(1, workers.length)} y2="5" />
            {workers.map((_, i) => {
              const x = (100 / workers.length) * (i + 0.5);
              return <line key={i} x1={x} y1="5" x2={x} y2="10" />;
            })}
          </svg>
          <div className="team__row" style={{ gridTemplateColumns: `repeat(${Math.max(1, workers.length)}, 1fr)` }}>
            {workers.map(card)}
          </div>
        </div>
      )}
    </section>
  );
}
