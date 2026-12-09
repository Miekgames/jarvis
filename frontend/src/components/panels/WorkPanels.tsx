import { useCallback, useEffect, useState } from 'react';

import { api, eventStream } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * Panels for the machinery that previously had an API but no surface: goals,
 * agents, research and self-editing.
 *
 * Same flowing style as the rest — rows separated by hairlines, no cards, no
 * grid. Everything here reflects real backend state; nothing is mocked.
 */

// ===========================================================================
export function GoalsPanel() {
  const [goals, setGoals] = useState<any[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, any>>({});
  const [objective, setObjective] = useState('');
  const [deadline, setDeadline] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const result = await api.get<{ goals: any[] }>('/planner/goals');
      setGoals(result.goals);
    } catch { /* transient */ }
  }, []);

  useEffect(() => {
    void load();
    return eventStream.subscribe((event) => {
      if (event.type.startsWith('goal.')) void load();
    });
  }, [load]);

  const inspect = async (id: string) => {
    if (open === id) { setOpen(null); return; }
    setOpen(id);
    try {
      const state = await api.get(`/planner/goals/${id}`);
      setDetail((current) => ({ ...current, [id]: state }));
    } catch { /* transient */ }
  };

  const create = async () => {
    if (!objective.trim()) return;
    setBusy(true);
    try {
      await api.post('/planner/goals', {
        objective,
        deadline: deadline ? new Date(deadline).toISOString() : null,
        start_now: false,
      });
      setObjective(''); setDeadline('');
      await load();
    } catch (error) {
      useStore.getState().notify((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">Set a goal</div>
        <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.8rem' }}>
          An objective, not a command. JARVIS estimates the size, asks anything genuinely
          blocking, then breaks it into milestones with dates.
        </p>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%',
                                               marginBottom: '0.5rem' }}
               placeholder="e.g. Get the landing page ready to ship"
               value={objective} onChange={(e) => setObjective(e.target.value)} />
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <input className="text-input" type="datetime-local" style={{ flex: 1, maxWidth: 'none' }}
                 value={deadline} onChange={(e) => setDeadline(e.target.value)} />
          <button className="btn btn--primary" disabled={busy} onClick={() => void create()}>
            {busy ? 'Planning…' : 'Plan it'}
          </button>
        </div>
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Goals</div>
        {goals.length === 0 && <p className="empty">No goals yet.</p>}
        {goals.map((goal) => {
          const state = detail[goal.id];
          return (
            <div className="row" key={goal.id}>
              <div className="row__head">
                <button className="row__title" style={{ textAlign: 'left' }}
                        onClick={() => void inspect(goal.id)}>
                  {truncate(goal.objective, 70)}
                </button>
                <span className={`status-chip status-chip--${chipFor(goal.status)}`}>
                  {goal.status.replace('_', ' ')}
                </span>
              </div>
              {goal.complexity?.size && (
                <div className="row__sub">
                  {goal.complexity.size}, ~{goal.complexity.estimated_hours}h
                  {goal.deadline && ` · due ${formatWhen(goal.deadline)}`}
                </div>
              )}
              {goal.status === 'needs_input' && goal.questions?.length > 0 && (
                <div className="row__sub" style={{ color: 'var(--warn)' }}>
                  Waiting on: {goal.questions.join(' · ')}
                </div>
              )}

              {open === goal.id && state && (
                <>
                  <div className="progress" style={{ marginTop: '0.6rem' }}>
                    <div className="progress__bar" style={{ width: `${state.percent}%` }} />
                  </div>
                  <div className="row__sub" style={{ marginTop: '0.4rem' }}>
                    {state.completed_milestones}/{state.total_milestones} milestones
                  </div>
                  {state.milestones?.map((m: any) => (
                    <div key={m.id} style={{ margin: '0.55rem 0 0 0.7rem',
                                             borderLeft: '1px solid var(--surface-line)',
                                             paddingLeft: '0.7rem' }}>
                      <div className="row__head">
                        <span style={{ fontSize: '0.82rem',
                                       color: m.status === 'complete' ? 'var(--ok)'
                                            : m.overdue ? 'var(--danger)' : 'var(--ink-soft)' }}>
                          {m.n}. {m.title}
                        </span>
                        <span className="row__meta">{m.status}</span>
                      </div>
                      {m.due_at && (
                        <div className="row__meta">
                          due {formatWhen(m.due_at)}{m.overdue && ' — overdue'}
                        </div>
                      )}
                      {m.tasks?.map((t: any) => (
                        <div className="row__meta" key={t.id} style={{ marginTop: '0.2rem' }}>
                          · {t.name} ({t.status}{t.progress ? ` ${t.progress}%` : ''})
                        </div>
                      ))}
                    </div>
                  ))}
                  {state.report && (
                    <div className="confirm__detail" style={{ marginTop: '0.7rem' }}>
                      {state.report}
                    </div>
                  )}
                </>
              )}

              <div className="row__actions">
                {['planned', 'awaiting_approval'].includes(goal.status) && (
                  <button className="mini-action" onClick={async () => {
                    await api.post(`/planner/goals/${goal.id}/start`); await load();
                  }}>Start</button>
                )}
                {goal.status === 'running' && (
                  <button className="mini-action" onClick={async () => {
                    const r = await api.post<any>(`/planner/goals/${goal.id}/adapt`);
                    useStore.getState().notify(r.advice ?? r.message ?? 'Adapted.');
                  }}>Adapt</button>
                )}
                {goal.status === 'completed' && (
                  <button className="mini-action" onClick={async () => {
                    const r = await api.post<any>(`/planner/goals/${goal.id}/report`);
                    useStore.getState().notify(r.report?.slice(0, 300) ?? 'No report.');
                  }}>Report</button>
                )}
                <button className="mini-action" onClick={() => void inspect(goal.id)}>
                  {open === goal.id ? 'Collapse' : 'Milestones'}
                </button>
                <button className="mini-action mini-action--danger" onClick={async () => {
                  await api.post(`/planner/goals/${goal.id}/cancel`); await load();
                }}>Cancel</button>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

// ===========================================================================
export function AgentsPanel() {
  const [data, setData] = useState<any>(null);
  const [objective, setObjective] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setData(await api.get('/agents')); } catch { /* transient */ }
  }, []);

  useEffect(() => {
    void load();
    return eventStream.subscribe((event) => {
      if (event.type.startsWith('agent.') || event.type.startsWith('security.')) void load();
    });
  }, [load]);

  // Every change goes through the server, which decides; the panel only shows what it said.
  const act = async (work: () => Promise<unknown>) => {
    setError('');
    try { await work(); } catch (e: any) { setError(e?.message ?? 'That did not work.'); }
    await load();
  };

  const startTeam = async () => {
    if (!objective.trim()) return;
    setBusy(true);
    await act(async () => {
      await api.post('/agents/team', { objective: objective.trim() });
      setObjective('');
    });
    setBusy(false);
  };

  if (!data) return <p className="empty">Loading…</p>;
  const active: any[] = data.active ?? [];
  const roster: any[] = data.roster ?? [];
  const messages: any[] = data.messages ?? [];
  const atPc: boolean = !!data.at_the_pc;
  const labels: Record<string, string> = roster.find((a) => a.permission_labels)?.permission_labels ?? {};
  const nameOf = (perm: string) => labels[perm] ?? perm;

  const grantPicker = (run: any) => {
    if (!atPc || !['queued', 'running'].includes(run.status) || run.kind === 'team') return null;
    const agent = roster.find((a) => a.key === run.agent);
    const has = new Set<string>([...(agent?.allowed ?? []), ...(run.extra_permissions ?? [])]);
    const options = Object.keys(labels).filter((p) => !has.has(p)).sort();
    return (
      <select className="select" style={{ maxWidth: '13rem' }} value=""
              onChange={(e) => {
                const permission = e.target.value;
                if (permission) void act(() => api.post(`/agents/${run.id}/grant`, { permission, allowed: true }));
              }}>
        <option value="">Allow for this job only…</option>
        {options.map((p) => <option key={p} value={p}>{nameOf(p)}</option>)}
      </select>
    );
  };

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">Give them a job together</div>
        <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.8rem' }}>
          JARVIS Core splits it into parts, hands each to the right agent, runs the parts
          that don't wait on each other side by side, checks the results and reports back
          in chat. Your own messages always go first; anything risky still asks you.
        </p>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%', marginBottom: '0.5rem' }}
               placeholder="e.g. Find what's slowing my PC down and look up how to fix it"
               value={objective} onChange={(e) => setObjective(e.target.value)}
               onKeyDown={(e) => { if (e.key === 'Enter') void startTeam(); }} />
        <button className="btn btn--primary" disabled={busy || !objective.trim()} onClick={() => void startTeam()}>
          {busy ? 'Starting…' : 'Start'}
        </button>
        {error && <div className="control__help control__help--bad">{error}</div>}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">
          Working now — {active.length}
          {active.length > 0 && (
            <button className="mini-action mini-action--danger" style={{ float: 'right' }}
                    onClick={() => void act(() => api.post('/agents/stop-all'))}>
              Stop all
            </button>
          )}
        </div>
        {active.length === 0 && <p className="empty">No agents are working.</p>}
        {active.map((run: any) => (
          <div className="row" key={run.id}>
            <div className="row__head">
              <span className="row__title">
                <Dot colour={run.colour} />
                {run.kind === 'team' ? 'Team job' : run.label}
              </span>
              <span className="status-chip status-chip--running">{run.status}</span>
            </div>
            <div className="row__sub">{truncate(run.objective, 110)}</div>
            <div className="progress">
              <div className="progress__bar" style={{ width: `${Math.max(2, run.progress * 100)}%`,
                                                      background: run.colour }} />
            </div>
            <div className="row__actions">
              <span className="row__meta">{run.current_step || 'starting'}</span>
              <button className="mini-action mini-action--danger"
                      onClick={() => void act(() => api.post(`/agents/${run.id}/stop`))}>
                Stop
              </button>
            </div>
            {(run.extra_permissions ?? []).length > 0 && (
              <div className="row__meta">
                Also allowed for this job: {run.extra_permissions.map(nameOf).join(', ')}
              </div>
            )}
            {grantPicker(run) && <div className="row__actions">{grantPicker(run)}</div>}
            {(run.children ?? []).map((step: any) => (
              <div key={step.id} style={{ marginLeft: '1rem', paddingLeft: '0.6rem',
                                         borderLeft: `2px solid ${step.colour}`, marginTop: '0.5rem' }}>
                <div className="row__head">
                  <span className="row__title" style={{ fontSize: '0.82rem' }}>{step.label}</span>
                  <span className={`status-chip status-chip--${chipFor(step.status)}`}>
                    {step.status.replace('_', ' ')}
                  </span>
                </div>
                <div className="row__sub">{truncate(step.objective, 100)}</div>
                <div className="row__actions">
                  <span className="row__meta">
                    {step.error || step.current_step || ''}
                    {(step.extra_permissions ?? []).length > 0 &&
                      ` · also allowed: ${step.extra_permissions.map(nameOf).join(', ')}`}
                  </span>
                  {['queued', 'running'].includes(step.status) && (
                    <button className="mini-action mini-action--danger"
                            onClick={() => void act(() => api.post(`/agents/${step.id}/stop`))}>
                      Stop
                    </button>
                  )}
                </div>
                {grantPicker(step) && <div className="row__actions">{grantPicker(step)}</div>}
              </div>
            ))}
          </div>
        ))}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Your agents</div>
        <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.8rem' }}>
          {atPc
            ? 'Untick to take a permission away, tick to give one. Giving only works here at the PC.'
            : 'You can take permissions away from here. Giving an agent more only works at the PC itself.'}
        </p>
        {roster.map((agent: any) => {
          if (agent.key === 'guardian') return <GuardianRow key="guardian" agent={agent} />;
          const perf = agent.performance ?? {};
          const allowed = new Set<string>(agent.allowed ?? []);
          const changed = (agent.added ?? []).length + (agent.taken_away ?? []).length > 0;
          const shown = Array.from(new Set<string>([...(agent.allowed ?? []), ...(agent.taken_away ?? [])])).sort();
          const others = Object.keys(labels).filter((p) => !allowed.has(p) && !shown.includes(p)).sort();
          const isOpen = open === agent.key;
          return (
            <div className="row" key={agent.key}>
              <div className="row__head">
                <button className="row__title" style={{ textAlign: 'left' }}
                        onClick={() => setOpen(isOpen ? null : agent.key)}>
                  <Dot colour={agent.colour} />
                  {agent.label}
                </button>
                <span className="row__meta">
                  {agent.tool_count} tools · up to {agent.time_limit}
                  {changed && ' · changed'}
                </span>
              </div>
              <div className="row__sub">{agent.description}</div>
              <div className="row__meta" style={{ marginTop: '0.3rem' }}>
                {perf.runs
                  ? <>
                      {perf.runs} job{perf.runs === 1 ? '' : 's'}
                      {perf.success_rate != null && ` · ${Math.round(perf.success_rate * 100)}% done well`}
                      {perf.average_seconds != null && ` · about ${duration(perf.average_seconds)} each`}
                      {perf.retried > 0 && ` · ${perf.retried} needed a second try`}
                    </>
                  : 'No jobs yet'}
              </div>
              {perf.last_problem?.error && (
                <div className="row__meta" style={{ color: 'var(--danger)' }}>
                  Last problem{perf.last_problem.finished_at ? ` (${relative(perf.last_problem.finished_at)})` : ''}:
                  {' '}{truncate(perf.last_problem.error, 120)}
                </div>
              )}
              <div className="row__actions">
                <button className="mini-action" onClick={() => setOpen(isOpen ? null : agent.key)}>
                  {isOpen ? 'Hide permissions' : `Permissions (${allowed.size})`}
                </button>
                {changed && (
                  <button className="mini-action"
                          disabled={!atPc && (agent.taken_away ?? []).length > 0}
                          title={!atPc && (agent.taken_away ?? []).length > 0
                            ? 'Putting back what you took away only works at the PC' : ''}
                          onClick={() => void act(() => api.post(`/agents/roster/${agent.key}/reset`))}>
                    Back to safe defaults
                  </button>
                )}
              </div>
              {isOpen && (
                <div style={{ marginTop: '0.5rem' }}>
                  {shown.length === 0 && <p className="empty">Nothing beyond reading.</p>}
                  {shown.map((perm) => {
                    const on = allowed.has(perm);
                    const mark = (agent.added ?? []).includes(perm) ? ' (added)'
                      : (agent.taken_away ?? []).includes(perm) ? ' (taken away)' : '';
                    return (
                      <label key={perm} className="away__shell" style={{ opacity: !on && !atPc ? 0.6 : 1 }}>
                        <input type="checkbox" checked={on} disabled={!on && !atPc}
                               onChange={(e) => void act(() => api.post(
                                 `/agents/roster/${agent.key}/permissions`, { permission: perm, allowed: e.target.checked }))} />
                        <span>{nameOf(perm)}<span className="row__meta">{mark}</span></span>
                      </label>
                    );
                  })}
                  {atPc && others.length > 0 && (
                    <select className="select" style={{ marginTop: '0.4rem' }} value=""
                            onChange={(e) => {
                              const permission = e.target.value;
                              if (permission) void act(() => api.post(
                                `/agents/roster/${agent.key}/permissions`, { permission, allowed: true }));
                            }}>
                      <option value="">Give it something else…</option>
                      {others.map((p) => <option key={p} value={p}>{nameOf(p)}</option>)}
                    </select>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {messages.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Between agents</div>
          {messages.slice(0, 15).map((m: any) => (
            <div className="row" key={m.id}>
              <div className="row__head">
                <span className="row__title" style={{ fontSize: '0.82rem' }}>
                  {m.from_label || 'JARVIS'} → {m.to_label || 'JARVIS'}
                </span>
                <span className="row__meta">{relative(m.ts)}</span>
              </div>
              <div className="row__sub">{truncate(m.body, 220)}</div>
            </div>
          ))}
        </div>
      )}

      {data.recent?.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Recent</div>
          {data.recent.slice(0, 12).map((run: any) => (
            <div className="row" key={run.id}>
              <div className="row__head">
                <span className="row__title" style={{ fontSize: '0.85rem' }}>
                  <Dot colour={run.colour} />
                  {run.kind === 'team' ? 'Team job' : run.label}
                </span>
                <span className={`status-chip status-chip--${chipFor(run.status)}`}>
                  {run.status.replace('_', ' ')}
                </span>
              </div>
              <div className="row__sub">{truncate(run.objective, 90)}</div>
              {run.error && <div className="row__sub" style={{ color: 'var(--danger)' }}>{run.error}</div>}
              <div className="row__meta">{relative(run.finished_at || run.created_at)}</div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

function Dot({ colour }: { colour: string }) {
  return <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 4,
                        background: colour, marginRight: 8 }} />;
}

function GuardianRow({ agent }: { agent: any }) {
  const status = agent.status;
  const week: Record<string, number> = status?.this_week ?? {};
  const counts = Object.entries(week).filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${kind.replace(/_/g, ' ')}`);
  return (
    <div className="row">
      <div className="row__head">
        <span className="row__title"><Dot colour={agent.colour} />{agent.label}</span>
        <span className={`status-chip status-chip--${status?.locked ? 'failed' : status ? 'running' : 'queued'}`}>
          {status ? (status.locked ? 'locked down' : 'watching') : 'unknown'}
        </span>
      </div>
      <div className="row__sub">{agent.description}</div>
      {status && (
        <div className="row__meta" style={{ marginTop: '0.3rem' }}>
          {status.ai ? 'Fixed rules plus the AI check' : 'Fixed rules only'}
          {' · this week: '}{counts.length ? counts.join(', ') : 'nothing to report'}
        </div>
      )}
    </div>
  );
}

// ===========================================================================
export function ResearchPanel() {
  const [projects, setProjects] = useState<any[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, any>>({});
  const [question, setQuestion] = useState('');
  const [depth, setDepth] = useState('standard');
  const [claim, setClaim] = useState('');
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState<{ said: string; verdict: string } | null>(null);
  const [filter, setFilter] = useState('');
  const [found, setFound] = useState<any[] | null>(null);

  const checkClaim = async () => {
    if (!claim.trim() || checking) return;
    setChecking(true);
    setChecked(null);
    try {
      setChecked(await api.post<{ said: string; verdict: string }>('/research/check-claim', { claim }));
      await load();
    } catch (error) {
      setChecked({ said: (error as Error).message, verdict: 'error' });
    }
    setChecking(false);
  };

  const searchSaved = async (text: string) => {
    setFilter(text);
    if (text.trim().length < 3) { setFound(null); return; }
    try {
      const result = await api.post<{ found: any[] }>('/research/search', { query: text });
      setFound(result.found);
    } catch { setFound(null); }
  };

  const saveAsFile = async (id: string) => {
    try {
      const done = await api.post<{ path: string }>(`/research/${id}/export`, {});
      useStore.getState().notify(`Saved as ${done.path}`);
    } catch (error) {
      useStore.getState().notify((error as Error).message);
    }
  };

  const load = useCallback(async () => {
    try {
      const result = await api.get<{ projects: any[] }>('/research');
      setProjects(result.projects);
    } catch { /* transient */ }
  }, []);

  useEffect(() => {
    void load();
    return eventStream.subscribe((event) => {
      if (event.type.startsWith('research.')) void load();
    });
  }, [load]);

  const inspect = async (id: string) => {
    if (open === id) { setOpen(null); return; }
    setOpen(id);
    try {
      const full = await api.get(`/research/${id}`);
      setDetail((current) => ({ ...current, [id]: full }));
    } catch { /* transient */ }
  };

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">New research</div>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%',
                                               marginBottom: '0.5rem' }}
               placeholder="What do you want to know?"
               value={question} onChange={(e) => setQuestion(e.target.value)} />
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <select className="select" value={depth} onChange={(e) => setDepth(e.target.value)}>
            <option value="quick">Quick — 4 sources</option>
            <option value="standard">Standard — 9 sources</option>
            <option value="deep">Deep — 18 sources</option>
          </select>
          <button className="btn btn--primary" onClick={async () => {
            if (!question.trim()) return;
            await api.post('/research', { question, depth, background: true });
            setQuestion('');
            useStore.getState().notify('Research started in the background.');
            await load();
          }}>Research</button>
        </div>
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Check a claim</div>
        <p className="panel__note">
          I search, read the pages, and judge each source on its own (supports it, contradicts it, or doesn’t say)
          with the sentence that decides it. A quote that isn’t really on the page doesn’t count.
        </p>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%', marginBottom: '0.5rem' }}
               placeholder="e.g. Bananas are berries"
               value={claim} onChange={(e) => setClaim(e.target.value)}
               onKeyDown={(e) => { if (e.key === 'Enter') void checkClaim(); }} />
        <button className="btn btn--primary" disabled={checking || !claim.trim()} onClick={() => void checkClaim()}>
          {checking ? 'Reading sources…' : 'Check it'}
        </button>
        {checked && (
          <div className="confirm__detail" style={{ marginTop: '0.6rem', whiteSpace: 'pre-wrap' }}>{checked.said}</div>
        )}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Projects</div>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%', marginBottom: '0.5rem' }}
               placeholder="Search what your research found…"
               value={filter} onChange={(e) => void searchSaved(e.target.value)} />
        {found !== null && found.length === 0 && <p className="empty">Nothing saved mentions that.</p>}
        {found !== null && found.map((f) => (
          <div className="row__sub" key={f.id} style={{ marginBottom: '0.4rem' }}>
            <button className="mini-action" onClick={() => void inspect(f.id)}>{truncate(f.question, 60)}</button>
            {' '}{f.matched}
          </div>
        ))}
        {projects.length === 0 && <p className="empty">No research projects yet.</p>}
        {projects.map((project) => {
          const full = detail[project.id];
          return (
            <div className="row" key={project.id}>
              <div className="row__head">
                <button className="row__title" style={{ textAlign: 'left' }}
                        onClick={() => void inspect(project.id)}>
                  {truncate(project.question, 70)}
                </button>
                <span className={`status-chip status-chip--${
                  project.status === 'complete' ? 'completed' : 'running'}`}>
                  {project.status}
                </span>
              </div>
              <div className="row__sub">
                {project.source_count ?? 0} sources · {project.depth} · {relative(project.updated_at)}
              </div>

              {open === project.id && full && (
                <>
                  {full.summary && (
                    <div style={{ margin: '0.7rem 0', fontSize: '0.86rem', lineHeight: 1.6 }}>
                      {full.summary}
                    </div>
                  )}
                  {full.conflicts?.length > 0 && (
                    <div className="row__sub" style={{ color: 'var(--warn)' }}>
                      {full.conflicts.length} source disagreement(s):
                      {full.conflicts.slice(0, 2).map((c: any, i: number) => (
                        <div key={i} style={{ marginTop: '0.25rem' }}>· {truncate(c.claim, 110)}</div>
                      ))}
                    </div>
                  )}
                  {full.citations?.length > 0 && (
                    <div className="confirm__detail" style={{ marginTop: '0.6rem' }}>
                      {full.citations.map((c: any) =>
                        `${c.text}${c.outdated ? '  [possibly outdated]' : ''}`).join('\n')}
                    </div>
                  )}
                  {full.report && (
                    <details style={{ marginTop: '0.6rem' }}>
                      <summary className="mini-action">Full report</summary>
                      <div style={{ fontSize: '0.82rem', lineHeight: 1.65, marginTop: '0.5rem',
                                    whiteSpace: 'pre-wrap' }}>{full.report}</div>
                    </details>
                  )}
                </>
              )}

              <div className="row__actions">
                <button className="mini-action" onClick={() => void inspect(project.id)}>
                  {open === project.id ? 'Collapse' : 'Open'}
                </button>
                {project.status === 'complete' && (
                  <button className="mini-action" title="A Markdown file in Documents\JARVIS Research"
                          onClick={() => void saveAsFile(project.id)}>Save as file</button>
                )}
                <button className="mini-action" onClick={async () => {
                  useStore.getState().notify('Continuing research…');
                  await api.post(`/research/${project.id}/continue`);
                  await load();
                }}>Continue</button>
                <button className="mini-action mini-action--danger" onClick={async () => {
                  await api.del(`/research/${project.id}`); await load();
                }}>Delete</button>
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}

// ===========================================================================
export function SelfEditPanel() {
  const [status, setStatus] = useState<any>(null);
  const [path, setPath] = useState('');
  const [request, setRequest] = useState('');
  const [proposal, setProposal] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setStatus(await api.get('/selfedit')); } catch { /* transient */ }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // A change proposed, applied or undone by saying so shows here as it happens.
  useEffect(() => eventStream.subscribe((event) => {
    if (event.type.startsWith('selfedit.')
        || (event.type === 'settings.changed' && event.data?.key === 'selfedit')) {
      if (event.type !== 'selfedit.proposed') setProposal(null);
      void load();
    }
  }), [load]);

  if (!status) return <p className="empty">Loading…</p>;
  const shown = proposal ?? status.latest;

  if (!status.permission_granted) {
    return (
      <div className="panel__section">
        <p className="empty" style={{ textAlign: 'left', lineHeight: 1.7 }}>
          The <strong>Edit its own code</strong> permission is off — JARVIS cannot modify its
          own source.
          <br /><br />
          Turn it on in Settings → Permissions if you want this. Every change is written by a
          separate code model, diffed, syntax-checked, confirmed and backed up before it lands.
        </p>
      </div>
    );
  }

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">Code model</div>
        <div className="control">
          <div className="control__label">
            {status.model.model ?? 'none'}
            <div className="control__help">
              {status.model.why}
              {status.model.chat_model ? ` · chat model: ${status.model.chat_model}` : ''}
            </div>
          </div>
          {(status.model.installed ?? []).length > 0 && (
            <select className="text-input" style={{ maxWidth: '11rem' }}
                    value={status.model.source === 'auto' ? '' : status.model.model}
                    onChange={async (e) => {
                      try { await api.put('/selfedit/model', { model: e.target.value }); }
                      catch (error) { useStore.getState().notify((error as Error).message); }
                      await load();
                    }}>
              <option value="">Automatic</option>
              {status.model.installed.map((name: string) => (
                <option key={name} value={name}>{name}</option>
              ))}
            </select>
          )}
        </div>
        <p className="row__sub" style={{ marginTop: '0.3rem' }}>
          Or just say it: “use mistral for self-editing”, “edit yourself so …”, “apply it”,
          “undo that edit”.
        </p>
        <div className="control">
          <div className="control__label">Protected files</div>
          <span className="row__meta">{status.protected_files.length}</span>
        </div>
        <div className="control">
          <div className="control__label">Backups</div>
          <span className="row__meta">{status.backups}</span>
        </div>
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Propose a change</div>
        <input className="text-input" style={{ maxWidth: '100%', width: '100%',
                                               marginBottom: '0.5rem' }}
               placeholder="backend/ai/orchestrator.py"
               value={path} onChange={(e) => setPath(e.target.value)} />
        <textarea className="text-input" rows={3}
                  style={{ maxWidth: '100%', width: '100%', marginBottom: '0.6rem' }}
                  placeholder="What should change? Be specific about behaviour."
                  value={request} onChange={(e) => setRequest(e.target.value)} />
        <button className="btn btn--primary" disabled={busy || !path || !request}
                onClick={async () => {
                  setBusy(true); setProposal(null);
                  try {
                    setProposal(await api.post('/selfedit/propose', { path, request }));
                  } catch (error) {
                    useStore.getState().notify((error as Error).message);
                  } finally { setBusy(false); }
                }}>
          {busy ? 'Writing…' : 'Propose'}
        </button>
      </div>

      {shown?.ok && (
        <div className="panel__section">
          <div className="panel__section-title">
            Proposed — +{shown.lines_added}/−{shown.lines_removed}
          </div>
          <div className="row__sub">
            {shown.path} · syntax{' '}
            <span style={{ color: shown.validation.valid ? 'var(--ok)' : 'var(--danger)' }}>
              {shown.validation.valid ? 'valid' : `invalid — ${shown.validation.error}`}
            </span>
            {shown.protected && (
              <span style={{ color: 'var(--danger)' }}> · PROTECTED FILE</span>
            )}
          </div>
          <pre className="confirm__detail" style={{ marginTop: '0.6rem', maxHeight: '340px' }}>
            {shown.diff}
          </pre>
          <div className="row__actions">
            <button className="mini-action" disabled={!shown.validation.valid}
                    onClick={async () => {
                      try {
                        const r = await api.post<any>('/selfedit/apply', {
                          proposal_id: shown.proposal_id,
                          allow_protected: shown.protected,
                        });
                        useStore.getState().notify(r.message);
                        setProposal(null); await load();
                      } catch (error) {
                        useStore.getState().notify((error as Error).message);
                      }
                    }}>
              Apply
            </button>
            <button className="mini-action mini-action--danger"
                    onClick={async () => {
                      try { await api.post('/selfedit/discard', { proposal_id: shown.proposal_id }); }
                      catch { /* already gone */ }
                      setProposal(null); await load();
                    }}>Discard</button>
          </div>
        </div>
      )}

      <div className="panel__section">
        <div className="panel__section-title">Backups</div>
        <BackupList onRestore={load} />
      </div>
    </>
  );
}

function BackupList({ onRestore }: { onRestore: () => void }) {
  const [backups, setBackups] = useState<any[]>([]);

  useEffect(() => {
    void (async () => {
      try {
        const r = await api.get<{ backups: any[] }>('/selfedit/backups');
        setBackups(r.backups);
      } catch { /* transient */ }
    })();
  }, []);

  if (!backups.length) return <p className="empty">No source backups yet.</p>;
  return (
    <>
      {backups.slice(0, 15).map((backup) => (
        <div className="row" key={backup.backup}>
          <div className="row__head">
            <span className="row__title" style={{ fontSize: '0.83rem' }}>{backup.path}</span>
            <span className="row__meta">{relative(backup.taken_at)}</span>
          </div>
          <div className="row__actions">
            <button className="mini-action" onClick={async () => {
              const r = await api.post<any>(
                `/selfedit/rollback?backup=${encodeURIComponent(backup.backup)}`);
              useStore.getState().notify(
                `Restored ${r.path}.${r.restart_required ? ' Restart the backend.' : ''}`);
              onRestore();
            }}>Restore</button>
          </div>
        </div>
      ))}
    </>
  );
}

// ===========================================================================
// shared helpers
// ===========================================================================
export function truncate(text: string | undefined, limit: number): string {
  if (!text) return '';
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
}

export function relative(iso?: string | null): string {
  if (!iso) return '';
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return '';
  const seconds = Math.round((Date.now() - then) / 1000);
  if (seconds < 0) return `in ${duration(-seconds)}`;
  if (seconds < 45) return 'just now';
  return `${duration(seconds)} ago`;
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`;
  return `${Math.round(seconds / 86400)}d`;
}

export function formatWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })
    + ' ' + date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function chipFor(status: string): string {
  return {
    running: 'running', completed: 'completed', complete: 'completed',
    failed: 'failed', timed_out: 'failed', blocked: 'failed',
    cancelled: 'cancelled', paused: 'paused', needs_input: 'paused',
    awaiting_approval: 'paused', planned: 'queued', planning: 'queued',
  }[status] ?? 'queued';
}
