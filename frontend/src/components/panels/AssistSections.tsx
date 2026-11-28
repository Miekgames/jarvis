import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

// ---------------------------------------------------------------------------
interface Loop { id: string; what: string; says: string; paused: number; runs: number; kind: string }

/** Loops: anything JARVIS does again and again ("remind me to drink water every hour"). */
export function LoopsSection() {
  const [loops, setLoops] = useState<Loop[]>([]);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setLoops((await api.get<{ loops: Loop[] }>('/assist/loops').catch(() => ({ loops: [] }))).loops ?? []);
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 6000);
    return () => window.clearInterval(timer);
  }, [load]);
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try { await work(); await load(); } finally { setBusy(false); }
  };
  return (
    <div className="panel__section">
      <div className="control__label">Loops</div>
      <div className="control__help">
        Anything, again and again: “remind me to drink water every hour”, “every morning at 8, summarise my
        unread emails”, “check if my website is up every 2 hours until 5pm”. Jobs only tell you when there’s
        something to say.
      </div>
      {loops.length === 0 && <div className="control__help">No loops yet.</div>}
      {loops.map((loop) => (
        <div className="mail-row" key={loop.id}>
          <span title={`${loop.runs} run${loop.runs === 1 ? '' : 's'} so far`}>
            {loop.says.replace(/^remind you to /, '⏰ ').replace(/^do /, '🔁 ')}
          </span>
          <span>
            <button className="mini-action" disabled={busy}
                    onClick={() => void act(() => api.post(`/assist/loops/${loop.id}/pause`, { paused: !loop.paused }))}>
              {loop.paused ? 'resume' : 'pause'}
            </button>
            <button className="mini-action" disabled={busy}
                    onClick={() => void act(() => api.del(`/assist/loops/${loop.id}`))}>stop</button>
          </span>
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
interface Draft { id: string; reply_to: string; reply_name: string; subject: string; original: string; draft: string; note: string }
interface Mail {
  connected: boolean; address?: string; on: boolean; owner_address: string; copy_owner: boolean;
  waiting: number; last_error: string; drafts: Draft[]; recent: Draft[];
}

/**
 * JARVIS's own mailbox (optional). Mail you forward to it gets a drafted reply,
 * signed as your AI assistant. Nothing is sent until you press Send on the
 * exact text -- there's no setting that changes that. Codes and confirm links
 * that arrive are passed to you at once.
 */
export function MailSection() {
  const [mail, setMail] = useState<Mail | null>(null);
  const [form, setForm] = useState({ address: '', password: '', owner_address: '' });
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const load = useCallback(async () => {
    try { setMail(await api.get<Mail>('/assist/mail')); } catch { /* not available */ }
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 8000);
    return () => window.clearInterval(timer);
  }, [load]);
  const act = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try { await work(); if (done) setNote(done); await load(); }
    catch (error) { setNote(error instanceof ApiError ? error.message : (error as Error).message); }
    finally { setBusy(false); }
  };
  if (!mail) return null;
  return (
    <div className="panel__section">
      <div className="control__label">JARVIS’s own mailbox (optional)</div>
      {!mail.connected ? (
        <div className="hub-form">
          <div className="control__help">
            Make an email account just for JARVIS (Gmail works), turn on 2-step verification there and create an
            app password, then connect it here. Forward mail to it, one message or all of it with your mail’s
            forwarding setting. JARVIS drafts replies signed as your AI assistant, and you approve each one
            before it’s sent. Verification codes and confirm links that arrive are passed straight to you.
          </div>
          <input className="text-input" placeholder="JARVIS’s address" value={form.address}
                 onChange={(e) => setForm({ ...form, address: e.target.value })} />
          <input className="text-input" type="password" autoComplete="off" placeholder="Its app password"
                 value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
          <input className="text-input" placeholder="Your own address (so JARVIS recognises your forwards)"
                 value={form.owner_address} onChange={(e) => setForm({ ...form, owner_address: e.target.value })} />
          <div className="mail-foot">
            <button className="btn" disabled={busy || !form.address || !form.password}
                    onClick={() => void act(async () => {
                      await api.post('/assist/mail/connect', form);
                      setForm({ address: '', password: '', owner_address: '' });
                    }, 'Connected.')}>
              Connect
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="control__help">
            {mail.address}{mail.on ? ' · checking every minute' : ' · off'}
            {mail.last_error ? ` · last check failed: ${mail.last_error}` : ''}
          </div>
          <div className="plugin__switches">
            <label className="plugin__switch">
              <button className={`switch ${mail.on ? 'switch--on' : ''}`} role="switch" aria-checked={mail.on} disabled={busy}
                      onClick={() => void act(() => api.post('/assist/mail/settings', { on: !mail.on }))} />
              <span>Read forwarded mail and draft replies</span>
            </label>
            <label className="plugin__switch" title="You get a copy of every reply JARVIS sends.">
              <button className={`switch ${mail.copy_owner ? 'switch--on' : ''}`} role="switch" aria-checked={mail.copy_owner}
                      disabled={busy || !mail.owner_address}
                      onClick={() => void act(() => api.post('/assist/mail/settings', { copy_owner: !mail.copy_owner }))} />
              <span>Copy me on replies{mail.owner_address ? ` (${mail.owner_address})` : ''}</span>
            </label>
          </div>
          {mail.drafts.length === 0 && <div className="control__help">No replies waiting.</div>}
          {mail.drafts.map((d) => (
            <div className="hub-form" key={d.id}>
              <div className="control__help"><strong>To {d.reply_name || d.reply_to}</strong> · {d.subject}</div>
              <div className="control__help" style={{ opacity: 0.75 }}>{d.original.slice(0, 280)}</div>
              <textarea className="text-input" rows={6} value={edits[d.id] ?? d.draft}
                        onChange={(e) => setEdits({ ...edits, [d.id]: e.target.value })} />
              <div className="mail-foot">
                <button className="btn" disabled={busy || !(edits[d.id] ?? d.draft).trim()}
                        title="Sends exactly this text from JARVIS’s mailbox"
                        onClick={() => void act(() => api.post(`/assist/mail/drafts/${d.id}/send`, { text: edits[d.id] ?? d.draft }), 'Sent.')}>
                  Approve and send
                </button>
                <button className="mini-action" disabled={busy}
                        onClick={() => void act(() => api.post(`/assist/mail/drafts/${d.id}/redraft`, { how: 'make it shorter' }))}>shorter</button>
                <button className="mini-action" disabled={busy}
                        onClick={() => void act(() => api.post(`/assist/mail/drafts/${d.id}/discard`, {}), 'Discarded; nothing sent.')}>discard</button>
              </div>
            </div>
          ))}
          <div className="mail-foot">
            <button className="mini-action" disabled={busy} onClick={() => void act(() => api.post('/assist/mail/check', {}), 'Checked.')}>check now</button>
            <button className="mini-action" disabled={busy} onClick={() => void act(() => api.post('/assist/mail/disconnect', {}))}>disconnect</button>
          </div>
        </>
      )}
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}
