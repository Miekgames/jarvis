import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Overnight work (2.0): what happens to project jobs when the PC shuts down.
 *
 * Without setup, a job pauses at shutdown and picks up its Claude Code session when
 * the PC is back on. With two tokens added at the PC (GitHub, and Claude Code from
 * `claude setup-token`), a running job is handed to a private GitHub repository at
 * shutdown, Claude Code carries on there, and the work comes home at the next start.
 * Everything shown is read from /api/assistant/overnight.
 */

interface Job {
  task_id: string; name: string; status: string; handed_at: number; minutes: number; files: number;
  run_url?: string; last_problem?: string; why_failed?: string; conflicts?: string[]; written?: string[];
}
interface Status {
  enabled: boolean; minutes: number; cloud_ready: boolean; why: string; github: boolean; claude_token: boolean;
  repo: string; jobs: Job[]; hears_shutdown: boolean; at_the_pc: boolean;
}

const STATUS: Record<string, string> = {
  working: 'working in the cloud', back: 'back home', failed: 'the cloud run failed',
};

export function OvernightSection() {
  const [data, setData] = useState<Status | null>(null);
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setData(await api.get<Status>('/assistant/overnight')); } catch { /* not running */ }
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 30000);
    return () => window.clearInterval(timer);
  }, [load]);

  const act = async (work: () => Promise<string>) => {
    setBusy(true);
    setNote('');
    try { setNote(await work()); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); await load(); }
  };

  if (!data) return null;
  return (
    <div className="panel__section">
      <div className="control__label">Overnight work</div>
      <div className="control__help">
        When the PC shuts down, a project job {data.cloud_ready
          ? <>goes to your private <b>{data.repo || 'jarvis-overnight'}</b> repository on GitHub and Claude Code keeps
            working on it (up to {data.minutes} minutes, on your subscription). When the PC is back on, the changed
            files come home (a snapshot first; a file you changed since is never overwritten) and the copy on GitHub
            is deleted.</>
          : <>pauses and picks up where it stopped when the PC is back on.</>}
        {' '}Files that look like secrets never leave the PC.
      </div>
      <div className="extension__row">
        <span className={`extension__dot ${data.hears_shutdown ? 'extension__dot--on' : ''}`} aria-hidden />
        <span className="extension__state">
          {data.hears_shutdown ? 'Listening for Windows shutting down' : 'Can’t hear Windows shutting down (jobs still resume at the next start)'}
        </span>
      </div>
      <div className="extension__row">
        <span className={`extension__dot ${data.cloud_ready ? 'extension__dot--on' : ''}`} aria-hidden />
        <span className="extension__state">{data.cloud_ready ? 'The cloud is ready' : data.why}</span>
      </div>

      <div className="plugin__switches">
        <label className="plugin__switch">
          <button className={`switch ${data.enabled ? 'switch--on' : ''}`} role="switch" aria-checked={data.enabled}
                  disabled={busy}
                  onClick={() => void act(async () => {
                    await api.put('/assistant/overnight', { enabled: !data.enabled });
                    return '';
                  })} />
          <span>Carry on in the cloud when the PC shuts down</span>
        </label>
        <label className="plugin__switch">
          <span>Up to</span>
          <select className="text-input" style={{ width: 'auto' }} value={data.minutes} disabled={busy}
                  onChange={(e) => {
                    const minutes = Number(e.target.value);
                    void act(async () => { await api.put('/assistant/overnight', { minutes }); return ''; });
                  }}>
            {[30, 60, 90, 120, 180, 240].map((m) => <option key={m} value={m}>{m} minutes</option>)}
          </select>
          <span>per job (private repositories get 2,000 free GitHub Actions minutes a month)</span>
        </label>
      </div>

      {!data.github && (
        <div className="control__help">
          Needs GitHub: under Integrations → GitHub, add a classic token with the <b>repo</b> and <b>workflow</b>
          scopes (repo lets JARVIS keep the private repository; workflow lets it start the run).
        </div>
      )}

      {data.claude_token ? (
        <div className="control__help">
          A Claude Code token is saved (encrypted){data.repo ? `, and is a secret of ${data.repo}` : ''}.{' '}
          <button className="mini-action mini-action--danger" disabled={busy}
                  onClick={() => void act(async () => {
                    const done = await api.del<{ removed: boolean; removed_from_github: boolean }>('/assistant/overnight/claude-token');
                    return done.removed
                      ? `Removed from this PC${done.removed_from_github ? ' and from GitHub' : ''}.`
                      : 'There was no saved token.';
                  })}>
            Remove token
          </button>
        </div>
      ) : data.at_the_pc ? (
        <>
          <div className="control__help">
            To let Claude Code work in the cloud on your subscription: in a terminal on this PC run{' '}
            <code>claude setup-token</code>, sign in when it asks, and paste the token it prints (it starts
            sk-ant-oat01-). It’s sealed here and stored, encrypted, as a secret of your private repository.
          </div>
          <input className="text-input" type="password" autoComplete="off" placeholder="Claude Code token"
                 value={token} onChange={(e) => setToken(e.target.value)} />
          <div className="mail-foot">
            <button className="btn" disabled={busy || !token.trim()}
                    onClick={() => void act(async () => {
                      const saved = await api.post<{ uploaded: boolean; why: string }>(
                        '/assistant/overnight/claude-token', { token });
                      setToken('');
                      return saved.uploaded ? 'Saved, and your private repository is ready.'
                        : `Saved here. The repository isn’t ready yet: ${saved.why}`;
                    })}>
              Save token
            </button>
          </div>
        </>
      ) : (
        <div className="control__help">The Claude Code token can only be added at the PC itself.</div>
      )}

      {data.jobs.length > 0 && (
        <ul className="personal__list">
          {data.jobs.map((j) => (
            <li key={j.task_id}>
              {j.name}: {STATUS[j.status] || j.status}
              <span className="personal__meta">
                {` · ${j.files} files · up to ${j.minutes} min`}
                {j.run_url ? <> · <a href={j.run_url} target="_blank" rel="noreferrer">the run</a></> : ''}
                {j.last_problem ? ` · ${j.last_problem}` : ''}
                {j.why_failed ? ` · ${j.why_failed}` : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
      <div className="mail-foot">
        <button className="btn" disabled={busy || !data.cloud_ready}
                title={data.cloud_ready ? '' : data.why}
                onClick={() => void act(async () => {
                  const job = await api.post<Job>('/assistant/overnight/hand-off', {});
                  return `${job.name} is carrying on in the cloud. You can switch the PC off.`;
                })}>
          Send the running project to the cloud now
        </button>
        {data.jobs.some((j) => j.status === 'working') && (
          <button className="btn" disabled={busy}
                  onClick={() => void act(async () => {
                    await api.post('/assistant/overnight/check', {});
                    return 'Looked at the cloud runs.';
                  })}>
            Check now
          </button>
        )}
      </div>
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}
