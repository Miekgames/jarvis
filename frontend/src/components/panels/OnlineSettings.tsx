import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * 3.0 JARVIS online, in Settings: who can reach JARVIS. This PC always; the owner's Tailscale devices when .env
 * says so (shown as it is, with how to change it -- never changed from here); and the public link for AI apps,
 * off unless turned on here (a two-step button) or by voice (which asks first). The link leads to the connector
 * door only. Everything shown is what JARVIS and Tailscale actually report.
 */
interface Door { open: boolean; port: number; requests: number; refused: number; last_at: string; behind_it: string[] }
interface Status {
  link: boolean; url: string; since: string; door: Door; this_pc: boolean;
  devices: { on: boolean; how: string };
  tailscale: { installed: boolean; running: boolean; name: string; detail: string };
  allowed: boolean; port: number; last_said: string;
}

const when = (iso: string) => {
  if (!iso) return '';
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? '' : at.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
};

export function OnlineSettings() {
  const onlineLink = useStore((s) => s.onlineLink);
  const [status, setStatus] = useState<Status | null>(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');

  const load = useCallback(() => {
    api.get<Status>('/online')
      .then((found) => { setStatus(found); setProblem(''); })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'The online settings didn’t load.'));
  }, []);
  useEffect(() => { load(); }, [load, onlineLink]);

  const turn = async (on: boolean) => {
    setBusy(true);
    setAsking(false);
    try {
      const done = await api.post<{ message: string; link: boolean }>('/online/link', { on });
      setSaid(done.message);
      useStore.setState({ onlineLink: done.link });
      setProblem('');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'That didn’t work.');
    } finally {
      setBusy(false);
      load();
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Online</div>
      <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.9rem' }}>
        Who can reach JARVIS. A public link leads only to the connector door, the part made for AI apps, never to
        the rest of JARVIS.
      </p>
      {!status && !problem && <div className="control__help">Asking Tailscale…</div>}
      {status && (
        <>
          <div className="control">
            <div>
              <div className="control__label">This PC</div>
              <div className="control__help">Always.</div>
            </div>
          </div>
          <div className="control">
            <div>
              <div className="control__label">Your devices</div>
              <div className="control__help">{status.devices.how}</div>
            </div>
          </div>
          <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
            <div className="control__label">Public link</div>
            {status.link ? (
              <div className="control__help">
                On since {when(status.since)}: <code>{status.url}</code>. The door has had {status.door.requests}{' '}
                {status.door.requests === 1 ? 'visit' : 'visits'}{status.door.refused ? ` (${status.door.refused} turned away)` : ''}
                {status.door.behind_it.length ? `; behind it: ${status.door.behind_it.join(', ')}.`
                  : '; nothing is behind the door yet.'}
              </div>
            ) : (
              <div className="control__help">
                Off. {status.tailscale.installed
                  ? (status.tailscale.running ? 'Tailscale is ready.' : status.tailscale.detail)
                  : 'It goes through Tailscale Funnel, and Tailscale isn’t installed on this PC.'}
                {!status.allowed && ' It needs the “Public link” permission (Permissions).'}
              </div>
            )}
            <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
              {status.link ? (
                <button className="btn btn--small btn--primary" disabled={busy} onClick={() => void turn(false)}>
                  {busy ? 'Turning off…' : 'Turn it off'}
                </button>
              ) : asking ? (
                <>
                  <span className="control__help" style={{ flexBasis: '100%' }}>
                    A public internet address will lead to the connector door. Anyone with the address can knock;
                    what&rsquo;s behind the door asks them to sign in. Put JARVIS online?
                  </span>
                  <button className="btn btn--small btn--primary" disabled={busy} onClick={() => void turn(true)}>
                    Yes, put it online
                  </button>
                  <button className="btn btn--small" onClick={() => setAsking(false)}>Cancel</button>
                </>
              ) : (
                <button className="btn btn--small" disabled={busy || !status.allowed || !status.tailscale.running}
                        onClick={() => setAsking(true)}>
                  {busy ? 'Asking Tailscale…' : 'Turn on…'}
                </button>
              )}
            </div>
          </div>
        </>
      )}
      {said && <div className="control__help" role="status" style={{ marginTop: '0.3rem' }}>{said}</div>}
      {problem && <p className="desk-settings__problem">{problem}</p>}
    </div>
  );
}
