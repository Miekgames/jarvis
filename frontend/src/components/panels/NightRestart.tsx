import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The nightly restart (services/night_restart.py): on or off, and when.
 *
 * Everything shown is read back from /api/night-restart after each change, including
 * whether Windows will sign the owner back in afterwards (so JARVIS starts by itself).
 */
interface Status {
  on: boolean; at: string; say: string; next: string; waiting: string;
  signs_in: boolean | null; back_at: string; line: string;
}

export function NightRestart() {
  const [status, setStatus] = useState<Status | null>(null);
  const [at, setAt] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  const show = (got: Status) => {
    setStatus(got);
    setAt(got.at);
    setError('');
  };

  const load = useCallback(async () => {
    try {
      show(await api.get<Status>('/night-restart'));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : `Couldn't load: ${(exc as Error).message}`);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const change = useCallback(async (body: { on?: boolean; at?: string }) => {
    setSaving(true);
    try {
      show(await api.put<Status>('/night-restart', body));
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : `Couldn't change it: ${(exc as Error).message}`);
    } finally {
      setSaving(false);
    }
  }, []);

  // A time picker reports each part as it's set; the time is saved once it has settled.
  useEffect(() => {
    if (!status || !/^\d{2}:\d{2}$/.test(at) || at === status.at) return;
    const timer = window.setTimeout(() => void change({ at }), 900);
    return () => window.clearTimeout(timer);
  }, [at, status, change]);

  return (
    <div className="panel__section">
      <div className="panel__section-title">Night restart</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {!status && !error && <div className="control__help">Loading…</div>}
      {status && (
        <>
          <div className="control">
            <div>
              <div className="control__label">Restart the PC every night</div>
              <div className="control__help">
                Once nobody&apos;s used it for 10 minutes and JARVIS has no job running, with 2 minutes&apos;
                warning. If JARVIS was in sleep mode, it goes back to sleep afterwards.
              </div>
            </div>
            <button className={`switch ${status.on ? 'switch--on' : ''}`} aria-label="Restart the PC every night"
                    aria-pressed={status.on} disabled={saving} onClick={() => void change({ on: !status.on })} />
          </div>
          <div className="control">
            <div className="control__label">Time</div>
            <input className="text-input" type="time" value={at} aria-label="Restart time" disabled={saving}
                   onChange={(event) => setAt(event.target.value)} />
          </div>
          <div className="control__help">{status.line}</div>
          {status.back_at && (
            <div className="control__help">
              Last came back from a nightly restart {new Date(status.back_at).toLocaleString()}.
            </div>
          )}
        </>
      )}
    </div>
  );
}
