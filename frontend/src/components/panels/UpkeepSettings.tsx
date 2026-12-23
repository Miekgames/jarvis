import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { HOLIDAY_NAMES, type Holiday } from '../../lib/holidays';

/**
 * System → Upkeep (3.0, the owner's list 76, 77, 78, 80): nightly backups, the GitHub watcher, holiday themes and
 * the weekly report. Everything shown is read back from /api/upkeep after each change. Folders, the backup place
 * and a GitHub token can be changed only at the PC itself; the token is never sent back here.
 */

interface Result { folder: string; ok: boolean; files?: number; error?: string; skipped_count?: number }
interface Upkeep {
  backups: { folders: string[]; to: string; time: string; keep: number; on: boolean; running: boolean;
    last: { at?: string; ok?: boolean; results?: Result[] } };
  github: { repos: { repo: string; stars: number | null; checked: number | null }[]; token: boolean; problem: string };
  holidays: { on: boolean; birthday: string; now: Holiday | null; say: string };
  weekly: { on: boolean };
  at_the_pc: boolean;
}

function message(exc: unknown): string {
  return exc instanceof ApiError ? exc.message : (exc as Error).message;
}

export function UpkeepSettings() {
  const [data, setData] = useState<Upkeep | null>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [folder, setFolder] = useState('');
  const [to, setTo] = useState('');
  const [repo, setRepo] = useState('');
  const [token, setToken] = useState('');
  const [birthday, setBirthday] = useState('');

  const load = useCallback(async () => {
    try {
      setData(await api.get<Upkeep>('/upkeep'));
      setError('');
    } catch (exc) {
      setError(`Couldn't load: ${message(exc)}`);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const run = async (call: () => Promise<unknown>, done?: (got: unknown) => string) => {
    setBusy(true);
    setNote('');
    try {
      const got = await call();
      if (done) setNote(done(got));
      await load();
      return true;
    } catch (exc) {
      setError(message(exc));
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!data) {
    return (
      <div className="panel__section">
        <div className="panel__section-title">Upkeep</div>
        <div className={`control__help ${error ? 'control__help--bad' : ''}`}>{error || 'Loading…'}</div>
      </div>
    );
  }
  const { backups, github, holidays, weekly } = data;
  const last = backups.last;
  const pc = data.at_the_pc;

  return (
    <div className="panel__section">
      <div className="panel__section-title">Upkeep</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {note && <div className="control__help">{note}</div>}

      <div className="control">
        <div>
          <div className="control__label">Back up folders every night</div>
          <div className="control__help">
            Each folder becomes a zip at {backups.time}, keeping the last {backups.keep}. node_modules, caches and
            .env key files are left out.
          </div>
        </div>
        <button className={`switch ${backups.on ? 'switch--on' : ''}`} aria-label="Back up folders every night"
                aria-pressed={backups.on} disabled={busy}
                onClick={() => void run(() => api.post('/upkeep/backups', { on: !backups.on }))} />
      </div>
      {backups.folders.map((f) => (
        <div className="control" key={f}>
          <div className="control__help">{f}</div>
          <button type="button" className="mini-action" disabled={busy}
                  onClick={() => void run(() => api.post('/upkeep/backups', { remove: f }))}>Stop backing up</button>
        </div>
      ))}
      {pc ? (
        <>
          <div className="control">
            <input className="text-input" value={folder} placeholder="A folder to back up, like C:\Projects\site"
                   aria-label="Folder to back up" onChange={(e) => setFolder(e.target.value)} />
            <button type="button" className="mini-action" disabled={busy || !folder.trim()}
                    onClick={() => void run(() => api.post('/upkeep/backups', { add: folder.trim() })).then((ok) => ok && setFolder(''))}>
              Add
            </button>
          </div>
          <div className="control">
            <input className="text-input" value={to} placeholder={backups.to || 'Where backups go, like D:\\Backups'}
                   aria-label="Backup folder" onChange={(e) => setTo(e.target.value)} />
            <button type="button" className="mini-action" disabled={busy || !to.trim()}
                    onClick={() => void run(() => api.post('/upkeep/backups', { to: to.trim() })).then((ok) => ok && setTo(''))}>
              Set
            </button>
          </div>
        </>
      ) : <div className="control__help">Folders and where backups go can be changed at the PC itself.</div>}
      <div className="control__help">Backups go to: {backups.to || 'nowhere yet'}</div>
      <div className="control">
        <div className="control__help">
          {backups.running ? 'Backing up now…'
            : last?.at ? `Last backup ${new Date(last.at).toLocaleString()}: ${last.ok ? 'all worked' : 'something failed'}.`
              : 'No backup has run yet.'}
        </div>
        <button type="button" className="mini-action" disabled={busy || backups.running || !backups.folders.length || !backups.to}
                onClick={() => void run(() => api.post('/upkeep/backups/now', {}), (got) => (got as { say: string }).say)}>
          Back up now
        </button>
      </div>
      {last?.results?.filter((r) => !r.ok).map((r) => (
        <div className="control__help control__help--bad" key={r.folder}>{r.folder}: {r.error}</div>
      ))}

      <div className="control">
        <div>
          <div className="control__label">GitHub watcher</div>
          <div className="control__help">
            New stars, new issues and failed builds on these repositories, checked every 15 minutes. JARVIS never
            signs in to GitHub.
          </div>
        </div>
      </div>
      {github.repos.map((r) => (
        <div className="control" key={r.repo}>
          <div className="control__help">{r.repo}{r.stars !== null ? ` · ${r.stars} stars` : ''}</div>
          <button type="button" className="mini-action" disabled={busy}
                  onClick={() => void run(() => api.post('/upkeep/github', { remove: r.repo }))}>Stop watching</button>
        </div>
      ))}
      <div className="control">
        <input className="text-input" value={repo} placeholder="owner/name" aria-label="Repository to watch"
               onChange={(e) => setRepo(e.target.value)} />
        <button type="button" className="mini-action" disabled={busy || !repo.trim()}
                onClick={() => void run(() => api.post('/upkeep/github', { add: repo.trim() })).then((ok) => ok && setRepo(''))}>
          Watch
        </button>
      </div>
      {github.problem && <div className="control__help control__help--bad">{github.problem}</div>}
      <div className="control">
        <div className="control__help">
          {github.token ? 'Your read-only token is saved (sealed on this PC).'
            : 'Private repositories need your own read-only token (make one on github.com).'}
        </div>
        {github.token && (
          <button type="button" className="mini-action" disabled={busy}
                  onClick={() => void run(() => api.del('/upkeep/github/token'))}>Remove token</button>
        )}
      </div>
      {!github.token && pc && (
        <div className="control">
          <input className="text-input" type="password" value={token} autoComplete="off" placeholder="github_pat_…"
                 aria-label="GitHub read-only token" onChange={(e) => setToken(e.target.value)} />
          <button type="button" className="mini-action" disabled={busy || !token.trim()}
                  onClick={() => void run(() => api.post('/upkeep/github/token', { token: token.trim() })).then(() => setToken(''))}>
            Save
          </button>
        </div>
      )}

      <div className="control">
        <div>
          <div className="control__label">Holiday themes</div>
          <div className="control__help">{holidays.say}</div>
        </div>
        <button className={`switch ${holidays.on ? 'switch--on' : ''}`} aria-label="Holiday themes"
                aria-pressed={holidays.on} disabled={busy}
                onClick={() => void run(() => api.post('/upkeep/holidays', { on: !holidays.on }))} />
      </div>
      <div className="control">
        <select className="text-input" aria-label="Preview a holiday theme" value="" disabled={busy}
                onChange={(e) => void run(() => api.post('/upkeep/holidays', { preview: e.target.value }))}>
          <option value="">Preview a theme for 10 minutes…</option>
          {(Object.keys(HOLIDAY_NAMES) as Holiday[]).map((h) => <option key={h} value={h}>{HOLIDAY_NAMES[h]}</option>)}
        </select>
      </div>
      <div className="control">
        <input className="text-input" value={birthday} placeholder={holidays.birthday ? `Birthday theme on ${holidays.birthday}` : 'Birthday theme on (like March 3)'}
               aria-label="Birthday theme day" onChange={(e) => setBirthday(e.target.value)} />
        <button type="button" className="mini-action" disabled={busy}
                onClick={() => void run(() => api.post('/upkeep/holidays', { birthday: birthday.trim() })).then((ok) => ok && setBirthday(''))}>
          {birthday.trim() ? 'Set' : 'Clear'}
        </button>
      </div>

      <div className="control">
        <div>
          <div className="control__label">Weekly report on Sunday evenings</div>
          <div className="control__help">What you used JARVIS for most, your top commands and anything that failed.</div>
        </div>
        <button className={`switch ${weekly.on ? 'switch--on' : ''}`} aria-label="Weekly report on Sunday evenings"
                aria-pressed={weekly.on} disabled={busy}
                onClick={() => void run(() => api.post('/upkeep/weekly', { on: !weekly.on }))} />
      </div>
    </div>
  );
}
