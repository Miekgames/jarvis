import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 24): emails and calendar events JARVIS drafted, waiting for the owner's OK. Each can be
 *  changed first; Send / Add is the approval for exactly what is in the boxes, Discard drops it. Nothing is sent
 *  or added until a button is pressed (or the owner says yes when asked). Send is off when email isn't connected,
 *  and says why. */

interface Draft {
  id: string; number: number; kind: 'email' | 'calendar';
  to?: string; to_address?: string; subject: string; body: string; reply_to?: string;
  when?: string; note?: string; problem?: string;
}
interface Waiting { drafts: Draft[]; email: { connected: boolean; address: string } }

export function DraftsCard() {
  const [waiting, setWaiting] = useState<Waiting | null>(null);
  const [open, setOpen] = useState(false);
  const [edits, setEdits] = useState<Record<string, Partial<Draft>>>({});
  const [busy, setBusy] = useState('');
  const [said, setSaid] = useState('');

  // Opens for a draft it hasn't shown before, or when asked ("show my drafts"); not by itself on a page load.
  const known = useRef<Set<string> | null>(null);
  const load = useCallback(async (show: boolean) => {
    try {
      const got = await api.get<Waiting>('/drafts');
      const first = known.current === null;
      const fresh = !first && got.drafts.some((d) => !known.current!.has(d.id));
      known.current = new Set(got.drafts.map((d) => d.id));
      setWaiting(got);
      if ((show || fresh) && got.drafts.length) setOpen(true);
    } catch {
      /* not signed in yet, or starting: the next change will try again */
    }
  }, []);

  useEffect(() => {
    void load(false);
    const changed = (event: Event) => {
      const detail = (event as CustomEvent<{ show?: boolean }>).detail ?? {};
      if (detail.show) setSaid('');
      void load(!!detail.show);
    };
    window.addEventListener('jarvis:drafts', changed);
    return () => window.removeEventListener('jarvis:drafts', changed);
  }, [load]);

  // The last one sent / added / dropped: its answer stays a moment, then the card goes.
  const empty = !waiting?.drafts.length;
  useEffect(() => {
    if (!open || !empty) return;
    const timer = window.setTimeout(() => { setOpen(false); setSaid(''); }, said ? 5000 : 0);
    return () => window.clearTimeout(timer);
  }, [open, empty, said]);

  if (!open || !waiting || (empty && !said)) return null;

  const value = (draft: Draft, key: 'to' | 'subject' | 'body') =>
    (edits[draft.id]?.[key] as string | undefined) ?? (key === 'to' ? draft.to_address || draft.to || '' : draft[key] ?? '');
  const change = (draft: Draft, key: 'to' | 'subject' | 'body', text: string) =>
    setEdits((all) => ({ ...all, [draft.id]: { ...all[draft.id], [key]: text } }));

  const act = async (draft: Draft, action: 'send' | 'add' | 'discard') => {
    setBusy(draft.id);
    try {
      const body = action === 'send'
        ? { to: value(draft, 'to'), subject: value(draft, 'subject'), body: value(draft, 'body') }
        : action === 'add' ? { body: value(draft, 'body') } : undefined;
      const result = await api.post<{ said: string }>(`/drafts/${encodeURIComponent(draft.id)}/${action}`, body ?? {});
      setSaid(result.said);
      setEdits((all) => { const rest = { ...all }; delete rest[draft.id]; return rest; });
    } catch (error) {
      setSaid((error as Error).message || "That didn't work. The draft is kept.");
    } finally {
      setBusy('');
      void load(false);
    }
  };

  const count = waiting.drafts.length;
  return (
    <section className="drafts-card" aria-label="Drafts waiting for your OK">
      <div className="drafts-card__head">
        <span className="drafts-card__title">
          {count === 0 ? 'Drafts' : count === 1 ? 'A draft for your OK' : `${count} drafts for your OK`}
        </span>
        <button className="drafts-card__close" onClick={() => setOpen(false)} aria-label="Close">×</button>
      </div>
      {waiting.drafts.map((draft) => (
        <div className="drafts-card__item" key={draft.id}>
          <div className="drafts-card__kind">{draft.number}. {draft.kind === 'email' ? 'Email' : 'Calendar event'}</div>
          {draft.kind === 'email' ? (
            <>
              <input className="drafts-card__field" aria-label="To" placeholder="To (email address)"
                     value={value(draft, 'to')} onChange={(e) => change(draft, 'to', e.target.value)} />
              <input className="drafts-card__field" aria-label="Subject" placeholder="Subject"
                     value={value(draft, 'subject')} onChange={(e) => change(draft, 'subject', e.target.value)} />
              <textarea className="drafts-card__field" aria-label="Message" rows={5}
                        value={value(draft, 'body')} onChange={(e) => change(draft, 'body', e.target.value)} />
              {draft.reply_to && <div className="drafts-card__note">A reply to: {draft.reply_to}</div>}
              <div className="drafts-card__buttons">
                <button className="mini-action" disabled={!!busy || !waiting.email.connected}
                        title={waiting.email.connected ? `Sends it from ${waiting.email.address}` : "Email isn't connected (Email in JARVIS's menu)"}
                        onClick={() => act(draft, 'send')}>Send</button>
                <button className="mini-action" disabled={!!busy} onClick={() => act(draft, 'discard')}>Discard</button>
                {!waiting.email.connected && <span className="drafts-card__note">Email isn't connected yet.</span>}
              </div>
            </>
          ) : (
            <>
              <div className="drafts-card__when">{draft.when || draft.problem}</div>
              <input className="drafts-card__field" aria-label="Event" value={value(draft, 'body')}
                     onChange={(e) => change(draft, 'body', e.target.value)} />
              {draft.note && <div className="drafts-card__note">{draft.note}</div>}
              <div className="drafts-card__buttons">
                <button className="mini-action" disabled={!!busy} onClick={() => act(draft, 'add')}>Add to calendar</button>
                <button className="mini-action" disabled={!!busy} onClick={() => act(draft, 'discard')}>Discard</button>
              </div>
            </>
          )}
        </div>
      ))}
      {said && <p className="drafts-card__said">{said.replace(/\*\*/g, '')}</p>}
    </section>
  );
}
