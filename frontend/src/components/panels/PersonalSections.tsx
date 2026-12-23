import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The personal-assistant parts of the Assist panel (2.0, spec 9): how JARVIS
 * reaches you on Discord when something big happens, the important emails it
 * found, packages from shipping emails, and calendar clashes. Everything is
 * read from /api/assistant; a part that isn't connected says so.
 */

interface Sent { at: string; what: string; texted: boolean; urgent: boolean; call: string; call_only?: boolean }
interface ReachOut {
  enabled: boolean; calls: boolean; quiet: string; quiet_now: boolean;
  discord: { ready: boolean; why: string }; held_calls: number; recent: Sent[];
}
interface Flagged {
  id: string; from: string; subject: string; date: string; unread: boolean; why: string; urgent: boolean; due: string;
}
interface Clash {
  key: string; kind: string; minutes: number;
  first: { title: string; start_at: string; location: string }; second: { title: string; start_at: string; location: string };
}
interface Overview {
  reach_out: ReachOut;
  mail: { connected: boolean; watching: boolean; checked_at: string; problem: string; emails: Flagged[] };
  clashes: Clash[]; clashes_problem?: string;
}
interface Package {
  key: string; carrier: string; shop: string; status: string; eta: string; tracking: string; order: string; what: string;
  /** 3.0: the owner's name for it, whether they added it themselves, and the carrier's own tracking page. */
  label?: string; own?: boolean; link?: string;
}

const when = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' });
};
const day = (iso: string) => {
  const d = new Date(`${iso}T12:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
};

export function PersonalSections() {
  const [data, setData] = useState<Overview | null>(null);
  const [packages, setPackages] = useState<{ connected: boolean; packages: Package[]; why?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setData(await api.get<Overview>('/assistant')); } catch { /* not running */ }
  }, []);
  const loadPackages = useCallback(async (refresh: boolean) => {
    try { setPackages(await api.get(`/assistant/packages${refresh ? '?refresh=true' : ''}`)); } catch { /* not running */ }
  }, []);

  useEffect(() => {
    void load();
    void loadPackages(false);
    const timer = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(timer);
  }, [load, loadPackages]);

  const act = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try { await work(); if (done) setNote(done); await load(); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); }
  };

  if (!data) return null;
  const reach = data.reach_out;
  const mail = data.mail;

  return (
    <>
      <div className="panel__section">
        <div className="control__label">Reaching you (Discord)</div>
        <div className="control__help">
          A text when project work finishes, fails or gets stuck, for deploys, broken tests and big emails. A call only
          when it can’t wait: an email needing an answer today, or a project that broke while I worked on it.
          No calls {reach.quiet}: they wait for the morning. Through JARVIS’s own bot, never your account.
        </div>
        <div className="extension__row">
          <span className={`extension__dot ${reach.discord.ready ? 'extension__dot--on' : ''}`} aria-hidden />
          <span className="extension__state">
            {reach.discord.ready ? 'Discord is ready' : reach.discord.why}
            {reach.quiet_now ? ' · quiet hours now' : ''}
            {reach.held_calls ? ` · ${reach.held_calls} call${reach.held_calls === 1 ? '' : 's'} held for the morning` : ''}
          </span>
        </div>
        <div className="plugin__switches">
          <label className="plugin__switch">
            <button className={`switch ${reach.enabled ? 'switch--on' : ''}`} role="switch" aria-checked={reach.enabled}
                    disabled={busy} onClick={() => void act(() => api.put('/assistant/reach-out', { enabled: !reach.enabled }))} />
            <span>Text me when something big happens</span>
          </label>
          <label className="plugin__switch">
            <button className={`switch ${reach.calls ? 'switch--on' : ''}`} role="switch" aria-checked={reach.calls}
                    disabled={busy || !reach.enabled}
                    onClick={() => void act(() => api.put('/assistant/reach-out', { calls: !reach.calls }))} />
            <span>Call me when it can’t wait</span>
          </label>
        </div>
        {reach.recent.length > 0 && (
          <ul className="personal__list">
            {reach.recent.slice(0, 6).map((r, i) => (
              <li key={`${r.at}-${i}`}>
                <span className="personal__when">{when(r.at)}</span> {r.what}
                <span className="personal__meta">
                  {r.call_only ? '' : r.texted ? ' · texted' : ' · not texted (Discord didn’t send it)'}{r.call ? ` · ${r.call}` : ''}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="panel__section">
        <div className="control__label">Important email</div>
        {!mail.connected ? (
          <div className="control__help">Connect your email under Email and I’ll watch it for what matters: people you
            write back to, money, deadlines and deliveries. Read-only, worked out on this PC.</div>
        ) : (
          <>
            <div className="control__help">
              {mail.watching ? 'Checked as new mail arrives (a quick look every minute and a half), read-only.' : 'Not watching right now.'}
              {mail.checked_at ? ` Last look ${when(mail.checked_at)}.` : ' Not looked yet.'}
              {mail.problem ? ` ${mail.problem}` : ''}
            </div>
            <div className="plugin__switches">
              <label className="plugin__switch">
                <button className={`switch ${mail.watching ? 'switch--on' : ''}`} role="switch" aria-checked={mail.watching}
                        disabled={busy}
                        onClick={() => void act(() => api.put('/assistant/mail-watch', { watching: !mail.watching }))} />
                <span>Watch my inbox</span>
              </label>
            </div>
            {mail.emails.length === 0
              ? <div className="control__help">{mail.checked_at ? 'Nothing important among the newest emails.' : ''}</div>
              : (
                <ul className="personal__list">
                  {mail.emails.slice(0, 10).map((e) => (
                    <li key={e.id} className={e.urgent ? 'personal__urgent' : ''}>
                      <strong>{e.from}</strong>: {e.subject}
                      <span className="personal__meta"> · {e.why}{e.due ? `, due ${day(e.due)}` : ''}{e.urgent ? ' · needs an answer today' : ''}</span>
                    </li>
                  ))}
                </ul>
              )}
            <div className="mail-foot">
              <button className="btn" disabled={busy || !mail.watching}
                      onClick={() => void act(() => api.post('/assistant/mail/check', {}), 'Looked at the newest mail.')}>
                Check now
              </button>
            </div>
          </>
        )}
      </div>

      <div className="panel__section">
        <div className="control__label">Packages</div>
        <div className="control__help">
          From your shipping emails of the last three weeks, and the tracking numbers you give me (“track 1Z… as the
          new keyboard”). Track opens the carrier’s own page.
        </div>
        {packages && !packages.connected && packages.packages.length === 0
          && <div className="control__help">Connect your email to see packages, or give me a tracking number.</div>}
        {packages?.connected && packages.why && <div className="control__help">{packages.why}</div>}
        {packages?.connected && packages.packages.length === 0 && !packages.why
          && <div className="control__help">No packages in your shipping emails.</div>}
        {packages && packages.packages.length > 0 && (
          <ul className="personal__list">
            {packages.packages.slice(0, 10).map((p) => (
              <li key={p.key}>
                <strong>{p.label || p.shop || p.carrier || 'A package'}</strong>
                {p.carrier && p.carrier !== (p.label || p.shop) ? ` via ${p.carrier}` : ''}
                {p.own ? ': added by you' : `: ${p.status}`}
                {p.eta && p.status !== 'delivered' ? `, expected ${day(p.eta)}` : ''}
                <span className="personal__meta">{p.tracking ? ` · ${p.tracking}` : p.order ? ` · order ${p.order}` : ''}</span>
                {p.link && (
                  <> · <a href={p.link} target="_blank" rel="noopener noreferrer">Track</a></>
                )}
                {p.own && (
                  <> · <button type="button" className="mini-action" disabled={busy}
                    onClick={() => void act(async () => {
                      await api.del(`/assistant/packages/${encodeURIComponent(p.tracking)}`);
                      await loadPackages(false);
                    })}>Stop tracking</button></>
                )}
              </li>
            ))}
          </ul>
        )}
        {packages?.connected && (
          <div className="mail-foot">
            <button className="btn" disabled={busy}
                    onClick={() => void act(() => loadPackages(true))}>Look again</button>
          </div>
        )}
      </div>

      <div className="panel__section">
        <div className="control__label">Calendar clashes (next 7 days)</div>
        {data.clashes_problem && <div className="control__help">{data.clashes_problem}</div>}
        {data.clashes.length === 0
          ? <div className="control__help">{data.clashes_problem ? '' : 'None: nothing overlaps, and there’s time to get between places.'}</div>
          : (
            <ul className="personal__list">
              {data.clashes.map((c) => (
                <li key={c.key}>
                  {c.kind === 'overlap'
                    ? <>“{c.first.title}” ({when(c.first.start_at)}) overlaps “{c.second.title}” by {c.minutes} min</>
                    : <>Only {c.minutes} min from “{c.first.title}” ({c.first.location}) to “{c.second.title}” at {when(c.second.start_at)} ({c.second.location})</>}
                </li>
              ))}
            </ul>
          )}
      </div>
      {note && <div className="panel__section"><div className="control__help">{note}</div></div>}
    </>
  );
}
