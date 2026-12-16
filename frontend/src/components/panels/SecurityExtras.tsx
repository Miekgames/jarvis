import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { takeRecoveryCode } from '../../lib/recovery';
import { useStore, type Panel } from '../../state/store';

/**
 * The Security Center's follow-up sections (2.0 security):
 *  - Check-up: one pass over everything that keeps JARVIS safe, each answered from what is
 *    really there, with the fixes that exist as buttons (each asks first);
 *  - Who may do what: the permission report, with a copy saved to Documents on request;
 *  - What JARVIS keeps: how long each kind of record is kept, and tidying (off until turned on;
 *    turning it on, or shortening a limit while it is on, shows what goes and asks first);
 *  - New downloads: what the download watch checked, and its switch (off only at the PC).
 *  - Recovery code (2.1): made, and used after a Windows reset, at the PC only; shown once, never kept.
 */
interface Check {
  id: string;
  title: string;
  status: 'ok' | 'info' | 'warn' | 'bad' | 'unknown';
  detail: string;
  fix: string;
  action?: { kind: string; label: string; panel?: string; section?: string; names?: string[]; copies?: string[]; count?: number };
}

interface CheckupResult {
  ran_at: string;
  summary: string;
  counts: Record<string, number>;
  checks: Check[];
}

interface Kind {
  key: string;
  label: string;
  about: string;
  days: number;
  said: string;
  default: number;
  floor: number;
  owner_data: boolean;
  rows: number;
  oldest: string;
  past_limit: number;
}

interface KeptView {
  on: boolean;
  last_run: string;
  last_removed: Record<string, number>;
  kinds: Kind[];
  fixed: { label: string; said: string }[];
  would_remove: number;
}

const ORDER: Record<string, number> = { bad: 0, warn: 1, unknown: 2, info: 3, ok: 4 };
const CHIP: Record<string, string> = { ok: 'completed', info: 'queued', warn: 'paused', bad: 'failed', unknown: 'cancelled' };
const CHIP_WORD: Record<string, string> = { ok: 'fine', info: 'note', warn: 'look', bad: 'fix', unknown: '?' };
const LENGTHS = [7, 14, 30, 60, 90, 180, 365, 730, 0];

function lengthSaid(days: number): string {
  if (!days) return 'for ever';
  if (days % 365 === 0) return days === 365 ? '1 year' : `${days / 365} years`;
  if (days % 30 === 0 && days >= 60) return `${days / 30} months`;
  if (days % 7 === 0 && days >= 14) return `${days / 7} weeks`;
  return days === 1 ? '1 day' : `${days} days`;
}

function when(iso?: string): string {
  if (!iso) return 'never';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso
    : date.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function message(exc: unknown): string {
  if (exc instanceof ApiError) return typeof exc.message === 'string' ? exc.message : 'That was refused.';
  return (exc as Error).message;
}

// ---------------------------------------------------------------------------
export function CheckupSection({ onOpenKept }: { onOpenKept: () => void }) {
  const setPanel = useStore((s) => s.setPanel);
  const [result, setResult] = useState<CheckupResult | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [asking, setAsking] = useState('');

  useEffect(() => {
    api.get<{ last: CheckupResult | null }>('/security/checkup')
      .then((r) => setResult(r.last))
      .catch((exc) => setError(`Couldn't read the last check-up: ${message(exc)}`))
      .finally(() => setLoaded(true));
  }, []);

  const run = async () => {
    setBusy('run');
    setError('');
    setNote('');
    try {
      setResult(await api.post<CheckupResult>('/security/checkup'));
    } catch (exc) {
      setError(`The check-up couldn't run: ${message(exc)}`);
    } finally {
      setBusy('');
    }
  };

  const fix = async (check: Check) => {
    const action = check.action;
    if (!action) return;
    setBusy(check.id);
    setError('');
    setNote('');
    try {
      if (action.kind === 'seal_env') {
        const done = await api.post<{ sealed: string[]; said: string; checkup: CheckupResult }>(
          '/security/checkup/seal-env', { names: action.names ?? [], copies: action.copies ?? [] });
        setResult(done.checkup);
        const sealed = done.sealed.length
          ? `Sealed ${done.sealed.join(', ')}. .env no longer holds ${done.sealed.length === 1 ? 'it' : 'them'} in plain text.`
          : '';
        setNote([sealed, done.said].filter(Boolean).join(' '));
      } else if (action.kind === 'clear_chat_secrets') {
        const done = await api.post<{ changed: number; checkup: CheckupResult }>('/security/checkup/clear-chat-secrets');
        setResult(done.checkup);
        setNote(`Removed the keys from ${done.changed} message${done.changed === 1 ? '' : 's'}.`);
      }
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
      setAsking('');
    }
  };

  const act = (check: Check) => {
    const action = check.action;
    if (!action) return;
    if (action.kind === 'open' && action.section === 'recovery') {
      document.getElementById('jarvis-recovery')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else if (action.kind === 'open' && action.panel) setPanel(action.panel as Panel);
    else if (action.kind === 'open' && action.section === 'retention') onOpenKept();
    else setAsking(check.id);
  };

  const question = (check: Check): string => {
    const action = check.action;
    if (action?.kind === 'seal_env') {
      const names = action.names ?? [];
      const copies = action.copies ?? [];
      return [
        names.length ? `Move ${names.join(', ')} out of .env into sealed storage? The lines in .env are `
          + 'left empty with a note; typing a value there again always wins.' : '',
        copies.length ? `Clean the old copies of .env (${copies.join(', ')})? A key that's the same as the one in `
          + 'use is taken out; a different one is sealed in a file beside the copy, so nothing is lost.' : '',
      ].filter(Boolean).join(' ');
    }
    if (action?.kind === 'clear_chat_secrets') {
      return `Remove the keys and tokens from ${action.count ?? 0} past message${action.count === 1 ? '' : 's'}? `
        + 'Each is replaced with “[a key was removed here]”. This can\'t be undone (backups keep the old copy '
        + 'for 14 days).';
    }
    return '';
  };

  const checks = [...(result?.checks ?? [])].sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9));

  return (
    <div className="panel__section">
      <div className="panel__section-title">Check-up</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {note && <div className="control__help">{note}</div>}
      {!loaded && <div className="control__help">Reading…</div>}
      {loaded && !result && (
        <div className="control__help">
          Not run yet. It looks at encryption, sealed keys, keys left in chats, who can get in, devices,
          remote control, the browser extension, Discord, the Guardian, permissions, the web filter,
          backups, the audit log, old records and Windows' antivirus. It runs by itself once a week.
        </div>
      )}
      {result && (
        <div className="control__help">
          {result.summary}. Checked {when(result.ran_at)}.
        </div>
      )}
      <button className="btn btn--small" disabled={!!busy} onClick={() => void run()}>
        {busy === 'run' ? 'Checking…' : result ? 'Check again' : 'Run the check-up'}
      </button>
      {checks.map((check) => (
        <div className="control control--stack" key={check.id}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.5rem' }}>
            <div className="control__label">{check.title}</div>
            <span className={`status-chip status-chip--${CHIP[check.status] ?? 'queued'}`}>
              {CHIP_WORD[check.status] ?? check.status}
            </span>
          </div>
          <div className={`control__help ${check.status === 'bad' ? 'control__help--bad' : ''}`}>{check.detail}</div>
          {check.fix && check.status !== 'ok' && <div className="control__help">{check.fix}</div>}
          {check.action && asking !== check.id && (
            <div>
              <button className="btn btn--small" disabled={!!busy} onClick={() => act(check)}>
                {check.action.kind === 'open' ? check.action.label : `${check.action.label}…`}
              </button>
            </div>
          )}
          {asking === check.id && (
            <div className="control control--stack">
              <div className="control__help">{question(check)}</div>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <button className="btn btn--danger btn--small" disabled={!!busy} onClick={() => void fix(check)}>
                  {busy === check.id ? 'Working…' : `Yes, ${check.action?.label.toLowerCase()}`}
                </button>
                <button className="btn btn--small" onClick={() => setAsking('')}>Cancel</button>
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
export function PermissionReportSection() {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');

  const show = async () => {
    setBusy('show');
    setError('');
    try {
      setText((await api.get<{ text: string }>('/security/permission-report')).text);
    } catch (exc) {
      setError(`Couldn't make the report: ${message(exc)}`);
    } finally {
      setBusy('');
    }
  };

  const save = async () => {
    setBusy('save');
    setError('');
    try {
      setSaved((await api.post<{ path: string }>('/security/permission-report/save')).path);
    } catch (exc) {
      setError(`Couldn't save it: ${message(exc)}`);
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Who may do what</div>
      <div className="control__help">
        The permission report: what JARVIS may do at all, what each device and agent may do, what's
        connected, what risky actions and approvals happened in the last 30 days, and every change.
      </div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
        <button className="btn btn--small" disabled={!!busy} onClick={() => (text ? setText('') : void show())}>
          {busy === 'show' ? 'Making it…' : text ? 'Hide the report' : 'Show the report'}
        </button>
        <button className="btn btn--small" disabled={!!busy} onClick={() => void save()}>
          {busy === 'save' ? 'Saving…' : 'Save a copy'}
        </button>
      </div>
      {saved && <div className="control__help">Saved on the PC: {saved}</div>}
      {text && <ReportText text={text} />}
    </div>
  );
}

function ReportText({ text }: { text: string }) {
  const lines = text.split('\n');
  return (
    <div className="control control--stack" style={{ gap: '0.15rem' }}>
      {lines.map((line, i) => {
        if (line.startsWith('# ')) return null;
        if (line.startsWith('## ')) {
          return <div className="control__label" style={{ marginTop: '0.6rem' }} key={i}>{line.slice(3)}</div>;
        }
        if (!line.trim()) return null;
        const bold = line.replace(/^- /, '• ').split('**');
        return (
          <div className="control__help" key={i} style={{ paddingLeft: line.startsWith('  ') ? '1rem' : 0 }}>
            {bold.map((part, j) => (j % 2 ? <strong key={j}>{part}</strong> : <span key={j}>{part}</span>))}
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------
export function KeptSection() {
  const [view, setView] = useState<KeptView | null>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState('');
  const [asking, setAsking] = useState<{ key: string; days: number; removes: number } | null>(null);
  const [askingOn, setAskingOn] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api.get<KeptView>('/privacy/retention'));
      setError('');
    } catch (exc) {
      setError(`Couldn't read what JARVIS keeps: ${message(exc)}`);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const removedSaid = (removed: Record<string, number>): string => {
    const labels = Object.fromEntries((view?.kinds ?? []).map((k) => [k.key, k.label.toLowerCase()]));
    const parts = Object.entries(removed).filter(([, n]) => n > 0).map(([key, n]) => `${n} × ${labels[key] ?? key}`);
    return parts.length ? `Removed ${parts.join(', ')}.` : 'Nothing was past its limit.';
  };

  const setLimit = async (kind: Kind, days: number, confirm = false) => {
    setError('');
    setNote('');
    if (view?.on && !confirm) {
      try {
        const preview = await api.get<{ would_remove: number }>(
          `/privacy/retention/preview?key=${encodeURIComponent(kind.key)}&days=${days}`);
        if (preview.would_remove > 0) {
          setAsking({ key: kind.key, days, removes: preview.would_remove });
          return;
        }
      } catch (exc) {
        setError(message(exc));
        return;
      }
    }
    setBusy(kind.key);
    try {
      const done = await api.put<{ view: KeptView; removed: Record<string, number> }>('/privacy/retention',
        { key: kind.key, days, confirm });
      setView(done.view);
      setNote(`${kind.label}: kept ${lengthSaid(days)}.` + (confirm ? ` ${removedSaid(done.removed)}` : ''));
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
      setAsking(null);
    }
  };

  const switchTidying = async (on: boolean, confirm = false) => {
    setError('');
    setNote('');
    if (on && !confirm && (view?.would_remove ?? 0) > 0) {
      setAskingOn(true);
      return;
    }
    setBusy('switch');
    try {
      const done = await api.post<{ view: KeptView; removed: Record<string, number> }>('/privacy/retention/switch',
        { on, confirm });
      setView(done.view);
      setNote(on ? `Tidying is on. ${removedSaid(done.removed)}` : 'Tidying is off: everything is kept.');
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
      setAskingOn(false);
    }
  };

  const waiting = (view?.kinds ?? []).filter((k) => k.past_limit > 0);

  return (
    <div className="panel__section" id="jarvis-kept">
      <div className="panel__section-title">What JARVIS keeps</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {note && <div className="control__help">{note}</div>}
      {!view && !error && <div className="control__help">Reading…</div>}
      {view && (
        <>
          <div className="control">
            <div>
              <div className="control__label">Tidy old records</div>
              <div className="control__help">
                {view.on
                  ? `On: each day, after the backup, records past their limits are removed (last ${when(view.last_run)}).`
                  : 'Off: JARVIS keeps all its records for ever.'
                    + (view.would_remove ? ` ${view.would_remove} are past the limits below.` : '')}
              </div>
            </div>
            {!askingOn && (
              <button className="btn btn--small" disabled={!!busy}
                      onClick={() => void switchTidying(!view.on)}>
                {busy === 'switch' ? 'Working…' : view.on ? 'Turn off' : 'Turn on…'}
              </button>
            )}
          </div>
          {askingOn && (
            <div className="control control--stack">
              <div className="control__help">
                Turning it on removes now: {waiting.map((k) => `${k.past_limit} × ${k.label.toLowerCase()}`).join(', ')}.
                They stay in JARVIS's backups for 14 days. Your chats are kept for ever unless you set a limit.
              </div>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <button className="btn btn--danger btn--small" disabled={!!busy}
                        onClick={() => void switchTidying(true, true)}>
                  {busy === 'switch' ? 'Removing…' : 'Yes, turn it on'}
                </button>
                <button className="btn btn--small" onClick={() => setAskingOn(false)}>Cancel</button>
              </div>
            </div>
          )}
          {view.kinds.map((kind) => (
            <div className="control control--stack" key={kind.key}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.5rem', alignItems: 'center' }}>
                <div className="control__label">{kind.label}</div>
                <select className="select" value={kind.days} disabled={!!busy || !!asking}
                        aria-label={`How long to keep the ${kind.label.toLowerCase()}`}
                        onChange={(e) => void setLimit(kind, Number(e.target.value))}>
                  {LENGTHS.filter((d) => d === 0 || d >= kind.floor || d === kind.days).map((d) => (
                    <option key={d} value={d}>{lengthSaid(d)}{d === kind.default ? ' (suggested)' : ''}</option>
                  ))}
                  {!LENGTHS.includes(kind.days) && <option value={kind.days}>{lengthSaid(kind.days)}</option>}
                </select>
              </div>
              <div className="control__help">
                {kind.about} {kind.rows} now{kind.oldest ? `, the oldest from ${when(kind.oldest)}` : ''}
                {kind.past_limit ? `; ${kind.past_limit} past the limit` : ''}.
              </div>
              {asking?.key === kind.key && (
                <div className="control control--stack">
                  <div className="control__help">
                    Keep the {kind.label.toLowerCase()} for {lengthSaid(asking.days)}? That removes {asking.removes}{' '}
                    older ones now. They stay in JARVIS's backups for 14 days.
                  </div>
                  <div style={{ display: 'flex', gap: '0.5rem' }}>
                    <button className="btn btn--danger btn--small" disabled={!!busy}
                            onClick={() => void setLimit(kind, asking.days, true)}>
                      {busy === kind.key ? 'Removing…' : 'Yes, remove them'}
                    </button>
                    <button className="btn btn--small" onClick={() => setAsking(null)}>Cancel</button>
                  </div>
                </div>
              )}
            </div>
          ))}
          <div className="control__help">
            Kept for a fixed time: {view.fixed.map((f) => `${f.label.charAt(0).toLowerCase()}${f.label.slice(1)}, ${f.said}`).join('; ')}.
          </div>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
interface DownloadChecks {
  on: boolean;
  folder: string;
  watching: boolean;
  recent: { name: string; verdict: 'danger' | 'caution' | 'fine'; kind: string; checked_at: string }[];
}

const VERDICT_CHIP: Record<string, string> = { danger: 'failed', caution: 'paused', fine: 'completed' };
const VERDICT_WORD: Record<string, string> = { danger: "don't open", caution: 'careful', fine: 'fine' };

interface BlockedSites {
  sites: string[];
}

export function BlockedSitesSection() {
  const [sites, setSites] = useState<string[] | null>(null);
  const [typed, setTyped] = useState('');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState('');

  const load = useCallback(async () => {
    try {
      setSites((await api.get<BlockedSites>('/security/sites')).sites);
      setError('');
    } catch (exc) {
      setError(`Couldn't read the blocked sites: ${message(exc)}`);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const block = async () => {
    if (!typed.trim()) return;
    setBusy(true);
    setError('');
    setNote('');
    try {
      const done = await api.post<BlockedSites & { site: string }>('/security/sites', { site: typed.trim() });
      setSites(done.sites);
      setTyped('');
      setNote(`Blocked ${done.site} (and its subdomains).`);
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy(false);
    }
  };

  const unblock = async (site: string) => {
    setBusy(true);
    setError('');
    setNote('');
    try {
      const done = await api.post<BlockedSites & { site: string; still_filtered: string }>('/security/sites/unblock', { site });
      setSites(done.sites);
      setNote(`Unblocked ${done.site}.` + (done.still_filtered ? ` The content filter still blocks it (${done.still_filtered}).` : ''));
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy(false);
      setAsking('');
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Blocked sites</div>
      <div className="control__help">
        Sites JARVIS never contacts: it won't read them, list them in results, open them in its browser, or hand
        them to any tool or automation (the Security Guardian refuses). Subdomains count too.
      </div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {note && <div className="control__help">{note}</div>}
      {!sites && !error && <div className="control__help">Reading…</div>}
      {sites && (
        <>
          <div className="control">
            <input className="remote__input" value={typed} maxLength={260} placeholder="example.com"
                   aria-label="Site to block" onChange={(e) => setTyped(e.target.value)}
                   onKeyDown={(e) => { if (e.key === 'Enter') void block(); }} />
            <button className="btn btn--small" disabled={busy || !typed.trim()} onClick={() => void block()}>
              {busy ? 'Working…' : 'Block'}
            </button>
          </div>
          {sites.length === 0 && <div className="control__help">No sites blocked.</div>}
          {sites.map((site) => (
            <div className="control control--stack" key={site}>
              <div className="control">
                <div className="control__label">{site}</div>
                {asking !== site && (
                  <button className="btn btn--small" disabled={busy} onClick={() => setAsking(site)}>Unblock…</button>
                )}
              </div>
              {asking === site && (
                <>
                  <div className="control__help">Allow JARVIS to contact {site} again?</div>
                  <div style={{ display: 'flex', gap: '0.5rem' }}>
                    <button className="btn btn--danger btn--small" disabled={busy} onClick={() => void unblock(site)}>
                      {busy ? 'Working…' : 'Yes, unblock it'}
                    </button>
                    <button className="btn btn--small" onClick={() => setAsking('')}>Cancel</button>
                  </div>
                </>
              )}
            </div>
          ))}
        </>
      )}
    </div>
  );
}

export function DownloadChecksSection() {
  const [view, setView] = useState<DownloadChecks | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api.get<DownloadChecks>('/security/downloads'));
      setError('');
    } catch (exc) {
      setError(`Couldn't read the download checks: ${message(exc)}`);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const switchTo = async (on: boolean) => {
    setBusy(true);
    setError('');
    try {
      setView(await api.post<DownloadChecks>('/security/downloads/switch', { on }));
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy(false);
      setAsking(false);
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">New downloads</div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {!view && !error && <div className="control__help">Reading…</div>}
      {view && (
        <>
          <div className="control">
            <div>
              <div className="control__label">Check new downloads</div>
              <div className="control__help">
                {view.on
                  ? 'On: a new file in Downloads that could run something (a program, script, shortcut, disk image, '
                    + 'zip or Office file) is scanned by Windows Defender and checked for a fake name, a fake source '
                    + "site, a missing signature and macros. Nothing is opened, moved or deleted; you're told if one needs care."
                  : 'Off: new downloads are not checked by JARVIS. Windows Defender still runs as usual.'}
              </div>
            </div>
            {!asking && (
              <button className="btn btn--small" disabled={busy}
                      onClick={() => (view.on ? setAsking(true) : void switchTo(true))}>
                {busy ? 'Working…' : view.on ? 'Turn off…' : 'Turn on'}
              </button>
            )}
          </div>
          {asking && (
            <div className="control control--stack">
              <div className="control__help">
                Stop checking new downloads? Windows Defender still protects the PC, but JARVIS won't warn about
                programs dressed as documents or files from fake sites. (Only at the PC.)
              </div>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <button className="btn btn--danger btn--small" disabled={busy} onClick={() => void switchTo(false)}>
                  {busy ? 'Working…' : 'Yes, turn it off'}
                </button>
                <button className="btn btn--small" onClick={() => setAsking(false)}>Cancel</button>
              </div>
            </div>
          )}
          {view.recent.length === 0 ? (
            <div className="control__help">
              {(view.on ? `Nothing new has been checked since JARVIS started (watching ${view.folder}). ` : '')
                + 'Say “is my last download safe?” or “check setup.exe” to check one now.'}
            </div>
          ) : (
            view.recent.map((r) => (
              <div className="control" key={`${r.name}-${r.checked_at}`}>
                <div>
                  <div className="control__label">{r.name}</div>
                  <div className="control__help">{r.kind}, checked {when(r.checked_at)}</div>
                </div>
                <span className={`status-chip status-chip--${VERDICT_CHIP[r.verdict] ?? 'queued'}`}>
                  {VERDICT_WORD[r.verdict] ?? r.verdict}
                </span>
              </div>
            ))
          )}
        </>
      )}
    </div>
  );
}


interface RecoveryStatus {
  encrypted: boolean;
  has_code: boolean;
  made: string;
  saved: boolean;
  locked: boolean;
  recoverable: boolean;
  at_pc: boolean;
}

/** The recovery code: the way back to the encrypted conversations, memories and notes after a Windows reset. */
export function RecoverySection() {
  const [status, setStatus] = useState<RecoveryStatus | null>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState('');
  const [shown, setShown] = useState('');
  const [typed, setTyped] = useState('');
  const [replacing, setReplacing] = useState(false);

  const load = useCallback(() => {
    api.get<RecoveryStatus>('/security/recovery')
      .then(setStatus)
      .catch((exc) => setError(`Couldn't read the recovery code's state: ${message(exc)}`));
  }, []);

  useEffect(() => {
    load();
    const pasted = takeRecoveryCode();
    if (pasted) {
      setTyped(pasted);
      setNote("You pasted a recovery code into the chat box. It wasn't sent as a message -- it's here instead.");
    }
  }, [load]);

  const make = async () => {
    setBusy('make');
    setError('');
    setNote('');
    try {
      const made = await api.post<RecoveryStatus & { code: string }>('/security/recovery/make');
      setShown(made.code);
      setStatus(made);
      setReplacing(false);
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
    }
  };

  const saved = async () => {
    setBusy('saved');
    try {
      setStatus(await api.post<RecoveryStatus>('/security/recovery/saved'));
      setShown('');
      setNote('Good. JARVIS doesn\'t keep the code, so it\'s only where you saved it.');
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
    }
  };

  const use = async () => {
    setBusy('use');
    setError('');
    setNote('');
    try {
      const done = await api.post<RecoveryStatus & { swept: Record<string, number> }>(
        '/security/recovery/use', { code: typed });
      setStatus(done);
      setTyped('');
      setNote('Unlocked: your conversations, memories and notes can be read again, and the key is now sealed '
        + 'for this Windows account. Your recovery code still works.');
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy('');
    }
  };

  const copy = () => {
    navigator.clipboard?.writeText(shown)
      .then(() => setNote('Copied. Paste it somewhere safe that isn\'t this PC (a password manager is ideal).'))
      .catch(() => setError("Couldn't copy it: write it down instead."));
  };

  const atPc = status?.at_pc ?? false;
  return (
    <div className="panel__section" id="jarvis-recovery">
      <div className="panel__section-title">Recovery code</div>
      {!status && !error && <div className="control__help">Reading…</div>}
      {status?.locked && status.recoverable && (
        <div className="control control--stack">
          <div className="control__help control__help--bad">
            This Windows account can't open your conversations, memories and notes -- usually because Windows was
            reset. Enter your recovery code to get them back.
          </div>
          {atPc ? (
            <>
              <input className="remote__input" value={typed} maxLength={40} placeholder="XXXXX-XXXXX-XXXXX-XXXXX"
                     autoComplete="off" spellCheck={false} aria-label="Recovery code"
                     onChange={(e) => setTyped(e.target.value)} />
              <button className="btn btn--small" disabled={!!busy || !typed.trim()} onClick={() => void use()}>
                {busy === 'use' ? 'Checking…' : 'Unlock my data'}
              </button>
            </>
          ) : (
            <div className="control__help">This only works at the PC itself.</div>
          )}
        </div>
      )}
      {status?.locked && !status.recoverable && (
        <div className="control__help control__help--bad">
          This Windows account can't open your conversations, memories and notes (usually after Windows was reset),
          and no recovery code was made for them, so they can't be read here.
        </div>
      )}
      {status && !status.locked && !status.encrypted && (
        <div className="control__help">
          Personal text isn't encrypted on this PC (Windows' own encryption isn't available), so there's nothing for
          a recovery code to open.
        </div>
      )}
      {status && !status.locked && status.encrypted && (
        <div className="control control--stack">
          {shown ? (
            <>
              <div className="control__label">Your recovery code</div>
              <div className="control__label" style={{ fontFamily: 'monospace', fontSize: '1.3em', letterSpacing: '0.08em',
                                                       userSelect: 'all' }}>
                {shown}
              </div>
              <div className="control__help">
                Shown once: JARVIS doesn't keep it. Write it down or put it in a password manager -- somewhere that
                isn't this PC. If Windows is ever reset, it's the only way to read your conversations, memories and
                notes again.
              </div>
              <div className="control">
                <button className="btn btn--small" onClick={copy}>Copy</button>
                <button className="btn btn--small" disabled={!!busy} onClick={() => void saved()}>
                  I've saved it somewhere safe
                </button>
              </div>
            </>
          ) : status.has_code ? (
            <>
              <div className="control__help">
                You have a recovery code{status.made ? `, made ${when(status.made)}` : ''}. JARVIS doesn't keep it, so
                it's wherever you saved it.
              </div>
              {atPc && !replacing && (
                <button className="btn btn--small" onClick={() => setReplacing(true)}>Make a new one</button>
              )}
              {atPc && replacing && (
                <div className="control">
                  <div className="control__help">The old code stops working once the new one is made.</div>
                  <button className="btn btn--small" disabled={!!busy} onClick={() => void make()}>
                    {busy === 'make' ? 'Making…' : 'Make the new code'}
                  </button>
                  <button className="btn btn--small" onClick={() => setReplacing(false)}>Keep the old one</button>
                </div>
              )}
            </>
          ) : (
            <>
              <div className="control__help">
                Your conversations, memories and notes are encrypted with a key tied to this Windows account. If
                Windows is ever reset, a recovery code is the only way to read them again.
              </div>
              {atPc && (
                <button className="btn btn--small" disabled={!!busy} onClick={() => void make()}>
                  {busy === 'make' ? 'Making…' : 'Make a recovery code'}
                </button>
              )}
            </>
          )}
          {!atPc && <div className="control__help">Recovery codes are made and used only at the PC itself.</div>}
        </div>
      )}
      {note && <div className="control__help">{note}</div>}
      {error && <div className="control__help control__help--bad">{error}</div>}
    </div>
  );
}
