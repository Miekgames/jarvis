import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';

/** 3.0 (the owner's list 67): self-upgrade. While Claude Code builds an add-on, a floating window shows the eight real
 *  steps (each moves when Claude Code or JARVIS actually gets there), a Stop button, the files written so far, and
 *  Claude Code's version, model, the time and the cost it reports. When JARVIS has tested and checked it: "Built and
 *  tested. Not installed yet." -- what it does, where it goes, what it can read, write and reach, and the words to say.
 *  Install is the owner's yes (or saying "yep"); Not now keeps it for later. Nothing here is pretend: with no build,
 *  the window isn't there. */

interface Step { name: string; status: 'waiting' | 'doing' | 'done' | 'failed' | 'stopped'; note: string }
interface Grid {
  goes: string; can_read: string; can_write: string; internet: string; my_code: string; you_can_say: string[];
  programs?: string;
}
interface Card {
  title: string; description: string; version: string; fingerprint: string; tests: string;
  preview: { name: string; description: string }[]; grid: Grid;
}
interface Job {
  id: string; ask: string; name: string; status: 'building' | 'existing' | 'failed' | 'stopped' | 'ready' | 'kept' | 'installed';
  step: number; steps: Step[]; written: string[]; message: string; seconds: number; card: Card | null;
  claude: { version: string; model: string; cost_usd: number | null };
}

function clock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m ? `${m} min ${s.toString().padStart(2, '0')} s` : `${s} s`;
}

const MARK: Record<Step['status'], string> = { waiting: '○', doing: '◐', done: '●', failed: '✕', stopped: '■' };

export function AddonBuilder() {
  const [job, setJob] = useState<Job | null>(null);
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    try {
      const view = await api.get<{ job: Job | null }>('/addons/build');
      setJob(view.job);
    } catch {
      /* the server will say again on the next change */
    }
  }, []);

  useEffect(() => {
    void load();
    const changed = (event: Event) => {
      const view = (event as CustomEvent<{ job: Job | null }>).detail;
      if (view && 'job' in view) setJob(view.job);
      setHidden(false);
    };
    window.addEventListener('jarvis:addon', changed);
    return () => window.removeEventListener('jarvis:addon', changed);
  }, [load]);

  // The time keeps counting on the screen while it builds.
  useEffect(() => {
    if (job?.status !== 'building') return undefined;
    const timer = window.setInterval(() => setJob((j) => (j && j.status === 'building' ? { ...j, seconds: j.seconds + 1 } : j)), 1000);
    return () => window.clearInterval(timer);
  }, [job?.status]);

  const act = async (what: 'stop' | 'install' | 'not-now') => {
    setBusy(what);
    setProblem('');
    try {
      const view = await api.post<{ job: Job | null }>(`/addons/build/${what}`,
        what === 'install' ? { fingerprint: job?.card?.fingerprint ?? '' } : undefined);
      setJob(view.job);
    } catch (error) {
      setProblem((error as Error).message || 'That didn’t work.');
    } finally {
      setBusy('');
    }
  };

  if (!job || hidden) return null;
  const card = job.card;
  const waiting = job.status === 'ready' || job.status === 'kept';
  const cost = job.claude.cost_usd;

  return (
    <section className="addon" aria-label="Add-on builder">
      <div className="vnote-card__head">
        <span className="vnote-card__title">{waiting || job.status === 'installed' ? card?.title ?? job.name : 'Building an add-on'}</span>
        {job.status !== 'building' && (
          <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setHidden(true)}>×</button>
        )}
      </div>
      <p className="addon__ask">“{job.ask}”</p>

      {!waiting && (
        <ol className="addon__steps">
          {job.steps.map((step, index) => (
            <li key={step.name} className={`addon__step addon__step--${step.status}`}>
              <span className="addon__mark" aria-hidden="true">{MARK[step.status]}</span>
              <span className="addon__name">{index + 1}. {step.name}</span>
              {step.note && <span className="addon__note">{step.note}</span>}
            </li>
          ))}
        </ol>
      )}

      {waiting && card && (
        <div className="addon__card">
          <p className="addon__headline">Built and tested. Not installed yet.</p>
          {card.description && <p className="addon__said">{card.description}</p>}
          <p className="addon__tests">✓ {card.tests}</p>
          {card.preview.length > 0 && (
            <div className="addon__preview">
              <span className="addon__label">Live preview — it started and offered:</span>
              <ul>{card.preview.map((tool) => <li key={tool.name}><b>{tool.name}</b> {tool.description}</li>)}</ul>
            </div>
          )}
          <dl className="addon__grid">
            <dt>Goes</dt><dd>{card.grid.goes}</dd>
            <dt>Can read</dt><dd>{card.grid.can_read}</dd>
            <dt>Can write</dt><dd>{card.grid.can_write}</dd>
            <dt>Internet</dt><dd>{card.grid.internet}</dd>
            {card.grid.programs && (<><dt>Programs</dt><dd>{card.grid.programs}</dd></>)}
            <dt>My code</dt><dd>{card.grid.my_code}</dd>
            <dt>You can say</dt><dd>{card.grid.you_can_say.map((w) => `“${w}”`).join(', ')}</dd>
          </dl>
          <div className="addon__actions">
            <button type="button" className="mini-action mini-action--on" disabled={!!busy} onClick={() => void act('install')}>
              {busy === 'install' ? 'Installing…' : 'Install'}
            </button>
            {job.status === 'ready' && (
              <button type="button" className="mini-action" disabled={!!busy} onClick={() => void act('not-now')}>Not now</button>
            )}
            <span className="addon__hint">{job.status === 'kept' ? 'Kept for later.' : 'Or say “yep”.'}</span>
          </div>
        </div>
      )}

      {job.message && !waiting && <p className="addon__said" role="status">{job.message}</p>}
      {problem && <p className="addon__said addon__said--bad" role="status">{problem}</p>}

      {job.written.length > 0 && !waiting && (
        <div className="addon__written">
          <span className="addon__label">Written so far</span>
          <ul>{job.written.slice(-8).map((file) => <li key={file}>{file}</li>)}</ul>
        </div>
      )}

      {job.status === 'building' && (
        <button type="button" className="mini-action addon__stop" disabled={busy === 'stop'} onClick={() => void act('stop')}>
          {busy === 'stop' ? 'Stopping…' : 'Stop'}
        </button>
      )}

      <footer className="addon__foot">
        {job.claude.version ? `Claude Code ${job.claude.version}` : 'Claude Code'}
        {job.claude.model && ` · ${job.claude.model}`}
        {` · ${clock(job.seconds)}`}
        {cost !== null && cost !== undefined && ` · $${cost.toFixed(2)}`}
      </footer>
    </section>
  );
}
