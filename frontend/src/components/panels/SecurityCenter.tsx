import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';
import {
  BlockedSitesSection, CheckupSection, DownloadChecksSection, KeptSection, PermissionReportSection, RecoverySection,
} from './SecurityExtras';

/**
 * The Security Center (2.0 Command Center): the Guardian's state, the check-up, what it
 * blocked or asked about, Lock down, every paired device with Revoke, the permission report
 * and what JARVIS keeps (SecurityExtras.tsx).
 *
 * The owner's answer (2026-12-05): see and act. Locking down and taking
 * access away work from anywhere; unlocking (and giving anything back) only
 * at the PC itself -- the server enforces that, this screen just says it.
 */
interface GuardianEvent {
  id: string;
  ts: string;
  kind: string;
  severity: string;
  tool: string;
  rule: string;
  summary: string;
}

interface Status {
  locked: boolean;
  reason: string;
  since: string;
  ai: boolean;
  week: Record<string, number>;
  events: GuardianEvent[];
}

interface Device {
  id: string;
  name: string;
  kind: string;
  last_seen: string;
  can_view: boolean;
  can_control: boolean;
}

const KIND_LABEL: Record<string, string> = {
  blocked: 'Blocked',
  asked: 'Asked first',
  lockdown: 'Lockdown',
  unlock: 'Unlocked',
  unlock_refused: 'Unlock refused',
  suspect: 'Agent stopped',
};

function when(iso?: string): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso
    : date.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

function message(exc: unknown): string {
  return exc instanceof ApiError ? exc.message : (exc as Error).message;
}

export function SecurityCenter() {
  const setPanel = useStore((s) => s.setPanel);
  const [status, setStatus] = useState<Status | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [here, setHere] = useState<{ at_pc: boolean; name: string } | null>(null);
  const [remote, setRemote] = useState<{ enabled: boolean; state: string } | null>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState('');
  const [confirmLock, setConfirmLock] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState('');

  const load = useCallback(async () => {
    try {
      setStatus(await api.get<Status>('/security/status'));
      setError('');
    } catch (exc) {
      setError(`Couldn't read the Guardian: ${message(exc)}`);
    }
    try {
      const listing = await api.get<{ devices: Device[]; here: { at_pc: boolean; name: string } }>('/devices');
      setDevices(listing.devices);
      setHere(listing.here);
    } catch { /* the devices list just stays as it was */ }
    try {
      setRemote(await api.get<{ enabled: boolean; state: string }>('/remote/status'));
    } catch { /* shown as unknown */ }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const act = async (what: string, run: () => Promise<unknown>, done: string) => {
    setBusy(what);
    setNote('');
    setError('');
    try {
      await run();
      setNote(done);
      await load();
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
      setConfirmLock(false);
      setConfirmRevoke('');
    }
  };

  const week = status?.week ?? {};
  const weekLine = Object.entries(week).filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${(KIND_LABEL[kind] ?? kind).toLowerCase()}`).join(' · ');

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">Guardian</div>
        {error && <div className="control__help control__help--bad">{error}</div>}
        {note && <div className="control__help">{note}</div>}
        {!status && !error && <div className="control__help">Reading…</div>}
        {status && (
          <>
            <div className="control">
              <div>
                <div className="control__label">{status.locked ? 'Locked down' : 'All clear'}</div>
                <div className="control__help">
                  {status.locked
                    ? `${status.reason || 'Locked'}${status.since ? ` · since ${when(status.since)}` : ''}. `
                      + 'Nothing risky runs until it is unlocked at the PC.'
                    : `Watching every action. ${status.ai ? 'AI review on (it can only make things stricter).'
                      : 'AI review off: the fixed rules still apply.'}`}
                </div>
              </div>
              <span className={`status-chip status-chip--${status.locked ? 'failed' : 'completed'}`}>
                {status.locked ? 'locked' : 'clear'}
              </span>
            </div>
            <div className="control__help">This week: {weekLine || 'nothing blocked or asked about'}.</div>

            {!status.locked && !confirmLock && (
              <button className="btn btn--danger" disabled={!!busy} onClick={() => setConfirmLock(true)}>
                Lock down
              </button>
            )}
            {!status.locked && confirmLock && (
              <div className="control control--stack">
                <div className="control__help">
                  Lock down stops running tasks, agents, work while you're away, calls and remote
                  control, and blocks every risky action until you unlock it at the PC. Lock down now?
                </div>
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button className="btn btn--danger" disabled={!!busy}
                          onClick={() => void act('lock', () => api.post('/security/lockdown',
                            { reason: 'locked down from the Security Center' }), 'Locked down.')}>
                    {busy === 'lock' ? 'Locking…' : 'Yes, lock down'}
                  </button>
                  <button className="btn" onClick={() => setConfirmLock(false)}>Cancel</button>
                </div>
              </div>
            )}
            {status.locked && (
              here?.at_pc ? (
                <button className="btn" disabled={!!busy}
                        onClick={() => void act('unlock', () => api.post('/security/unlock'), 'Unlocked.')}>
                  {busy === 'unlock' ? 'Unlocking…' : 'Unlock'}
                </button>
              ) : (
                <div className="control__help">Unlocking only works at the PC itself.</div>
              )
            )}
          </>
        )}
      </div>

      <RecoverySection />

      <CheckupSection onOpenKept={() => document.getElementById('jarvis-kept')
        ?.scrollIntoView({ behavior: 'smooth', block: 'start' })} />

      <div className="panel__section">
        <div className="panel__section-title">Recent</div>
        {status && status.events.length === 0 && (
          <div className="control__help">Nothing blocked, asked about or locked yet.</div>
        )}
        {(status?.events ?? []).slice(0, 12).map((event) => (
          <div className="control control--stack" key={event.id}>
            <div className="control__label">
              {KIND_LABEL[event.kind] ?? event.kind}{event.tool ? ` · ${event.tool}` : ''}
            </div>
            <div className={`control__help ${event.severity === 'critical' ? 'control__help--bad' : ''}`}>
              {event.summary || event.rule}
            </div>
            <div className="control__help">{when(event.ts)}</div>
          </div>
        ))}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Devices with access</div>
        <div className="control__help">
          You're on {here?.name ?? 'this device'}. Revoking works from anywhere; giving access back
          only at the PC.
        </div>
        {devices.length === 0 && <div className="control__help">No paired devices: only this PC.</div>}
        {devices.map((device) => (
          <div className="control" key={device.id}>
            <div>
              <div className="control__label">{device.name}</div>
              <div className="control__help">
                {device.can_control ? 'Can watch and control' : device.can_view ? 'Can watch' : 'Chat only'}
                {device.last_seen ? ` · last seen ${when(device.last_seen)}` : ''}
              </div>
            </div>
            {confirmRevoke === device.id ? (
              <div style={{ display: 'flex', gap: '0.4rem' }}>
                <button className="btn btn--danger btn--small" disabled={!!busy}
                        onClick={() => void act(`revoke:${device.id}`, () => api.del(`/devices/${device.id}`),
                          `${device.name} can't reach JARVIS any more.`)}>
                  {busy === `revoke:${device.id}` ? 'Revoking…' : 'Revoke'}
                </button>
                <button className="btn btn--small" onClick={() => setConfirmRevoke('')}>Keep</button>
              </div>
            ) : (
              <button className="btn btn--small" onClick={() => setConfirmRevoke(device.id)}>Revoke…</button>
            )}
          </div>
        ))}
        <button className="btn btn--small" onClick={() => setPanel('devices')}>
          What each device may do (Devices)
        </button>
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Remote control</div>
        <div className="control">
          <div className="control__help">
            {remote == null ? "Couldn't read it."
              : !remote.enabled ? 'Off. It can only be turned on at the PC.'
                : remote.state === 'idle' ? 'On, nothing running. Ctrl+Alt+End stops a job at any time.'
                  : `On and ${remote.state}. Ctrl+Alt+End stops it.`}
          </div>
          <button className="btn btn--small" onClick={() => setPanel('remote')}>Open</button>
        </div>
      </div>

      <DownloadChecksSection />
      <BlockedSitesSection />
      <PermissionReportSection />
      <KeptSection />
    </>
  );
}
