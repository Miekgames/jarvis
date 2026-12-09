import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Reliability (2.0 stage 11), in the System panel: the daily backups on the
 * other drive, the daily database check, drive space, and the problems JARVIS
 * has told you about (on screen and by Discord DM) that are still going on.
 *
 * "Back up now" waits for the real backup: the copy is written and checked
 * before the request answers, so the tick only appears for a checked copy.
 */
interface Backup {
  id: string;
  ts: string;
  path: string;
  size: number;
  verified: boolean;
  note: string;
  exists: boolean;
}

interface Problem {
  key: string;
  title: string;
  body: string;
  since: string;
  dm: boolean;
}

interface Status {
  folder: string;
  drive: string;
  data_drive: string;
  other_drive: boolean;
  keep: number;
  every_hours: number;
  last: Backup | null;
  next_due: string | null;
  backups: Backup[];
  integrity: { checked_at?: string; result?: string };
  problems: Problem[];
  disks: { drive: string; free_gb: number; total_gb: number }[];
}

function when(iso?: string | null): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short',
                                          hour: '2-digit', minute: '2-digit' });
}

function size(bytes: number): string {
  return bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;
}

function fileName(path: string): string {
  return path.split(/[\\/]/).pop() || path;
}

export function Reliability() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState('');
  const [showAll, setShowAll] = useState(false);

  const load = useCallback(async () => {
    try {
      setStatus(await api.get<Status>('/reliability'));
      setError('');
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : `Couldn't load: ${(exc as Error).message}`);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const backUp = async () => {
    setBusy(true);
    setDone('');
    setError('');
    try {
      const result = await api.post<{ path: string; size: number; status: Status }>('/reliability/backup');
      setStatus(result.status);
      setDone(`Backed up and checked: ${fileName(result.path)} (${size(result.size)}).`);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : `The backup failed: ${(exc as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const integrity = status?.integrity ?? {};
  const listed = status ? (showAll ? status.backups : status.backups.slice(0, 4)) : [];

  return (
    <div className="panel__section">
      <div className="panel__section-title">Reliability</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {!status && !error && <div className="control__help">Loading…</div>}
      {status && (
        <>
          {status.problems.length > 0 ? (
            status.problems.map((problem) => (
              <div className="control control--stack" key={problem.key}>
                <div className="control__label">⚠️ {problem.title}</div>
                <div className="control__help control__help--bad">{problem.body}</div>
                <div className="control__help">
                  Since {when(problem.since)}.{' '}
                  {problem.dm ? 'Also sent to you on Discord.' : "Not sent on Discord: it isn't connected."}
                </div>
              </div>
            ))
          ) : (
            <div className="control__help">No problems right now.</div>
          )}

          <div className="control">
            <div>
              <div className="control__label">Last backup</div>
              <div className="control__help">
                {status.last
                  ? `${when(status.last.ts)}, checked. Next one ${when(status.next_due)}.`
                  : 'None yet: the first is made a minute or two after JARVIS starts.'}
              </div>
            </div>
            <button className="btn" disabled={busy} onClick={() => void backUp()}>
              {busy ? 'Backing up…' : 'Back up now'}
            </button>
          </div>
          {done && <div className="control__help">{done}</div>}
          <div className="control__help reliability__folder">
            Every day, the last {status.keep} kept, in {status.folder}
            {status.other_drive
              ? ` (drive ${status.drive}, not ${status.data_drive} where JARVIS's data is).`
              : ` (the same drive as JARVIS's data, ${status.data_drive}).`}
          </div>

          {listed.map((backup) => (
            <div className="control" key={backup.id}>
              <div>
                <div className="control__label">{when(backup.ts)}</div>
                <div className="control__help reliability__folder">
                  {fileName(backup.path)} · {size(backup.size)}{backup.note ? ` · ${backup.note}` : ''}
                </div>
              </div>
              <span className={`status-chip status-chip--${backup.verified && backup.exists ? 'completed' : 'failed'}`}>
                {!backup.exists ? 'missing' : backup.verified ? '✓ checked' : 'failed check'}
              </span>
            </div>
          ))}
          {status.backups.length > 4 && (
            <button className="btn btn--small" onClick={() => setShowAll(!showAll)}>
              {showAll ? 'Show fewer' : `Show all ${status.backups.length}`}
            </button>
          )}

          <div className="control">
            <div>
              <div className="control__label">Database check</div>
              <div className="control__help">
                {integrity.result
                  ? `${when(integrity.checked_at)}: ${integrity.result === 'ok' ? 'sound' : integrity.result}`
                  : 'Runs once a day; the first a minute or two after JARVIS starts.'}
              </div>
            </div>
            {integrity.result && (
              <span className={`status-chip status-chip--${integrity.result === 'ok' ? 'completed' : 'failed'}`}>
                {integrity.result === 'ok' ? 'sound' : 'damaged'}
              </span>
            )}
          </div>

          {status.disks.map((disk) => (
            <div className="control" key={disk.drive}>
              <div className="control__label">Drive {disk.drive}</div>
              <span className="row__meta">{disk.free_gb} GB free of {disk.total_gb} GB</span>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
