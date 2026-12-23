import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 34 and 35): the phone drop. "From your PC" is what JARVIS sent to the phone (a screenshot,
 *  a file) with Download; "From your phone" is what the phone sent, saved on the PC in Downloads\From your phone.
 *  "Send a file to the PC" picks a file here and sends it. Opened by "show the phone drop", a tap on the phone's
 *  notification, or JARVIS sending something. */

interface DropItem {
  id: string; name: string; size: number; size_words: string; kind: string; to: 'phone' | 'pc';
  created_at: string; here: boolean; where: string;
}
interface Shelf { to_phone: DropItem[]; to_pc: DropItem[]; received_folder: string }

const MAX_BYTES = 200_000_000;

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const today = new Date().toDateString() === d.toDateString();
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  return today ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${time}`;
}

/** Send one file to the PC (it is saved in Downloads\From your phone). Returns what was saved, or throws why not. */
export async function sendFileToPc(file: Blob, name: string): Promise<DropItem> {
  if (file.size > MAX_BYTES) throw new Error('That’s more than 200 MB, so it can’t go this way.');
  const response = await api.raw('/drop', {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(name || 'file') },
    body: file,
  });
  if (!response.ok) {
    let why = '';
    try { why = (await response.json()).detail; } catch { /* not JSON */ }
    throw new Error(why || 'It couldn’t be sent to the PC.');
  }
  return response.json();
}

export function DropCard() {
  const [open, setOpen] = useState(false);
  const [shelf, setShelf] = useState<Shelf | null>(null);
  const [said, setSaid] = useState('');
  const [sending, setSending] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      setShelf(await api.get<Shelf>('/drop'));
    } catch {
      /* starting, or not signed in: the next change will try again */
    }
  }, []);

  useEffect(() => {
    const opened = () => { setOpen(true); setSaid(''); void load(); };
    const changed = () => { void load(); };
    window.addEventListener('jarvis:drop', opened);
    window.addEventListener('jarvis:drop-changed', changed);
    return () => {
      window.removeEventListener('jarvis:drop', opened);
      window.removeEventListener('jarvis:drop-changed', changed);
    };
  }, [load]);

  const send = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setSending(true);
    const sent: string[] = [];
    try {
      for (const file of Array.from(files)) {
        setSaid(`Sending “${file.name}”…`);
        const item = await sendFileToPc(file, file.name);
        sent.push(item.name);
      }
      setSaid(`On the PC, in Downloads\\From your phone: ${sent.join(', ')}.`);
    } catch (error) {
      const why = error instanceof Error ? error.message : 'It couldn’t be sent to the PC.';
      setSaid(sent.length ? `Sent ${sent.join(', ')}; the next one didn’t go: ${why}` : why);
    } finally {
      setSending(false);
      if (picker.current) picker.current.value = '';
      void load();
    }
  };

  const remove = async (item: DropItem) => {
    const ask = item.to === 'phone'
      ? `Take “${item.name}” off the drop? The copy for the phone is deleted (the PC’s own file isn’t touched).`
      : `Take “${item.name}” off the drop? The file stays on the PC in Downloads\\From your phone.`;
    if (!window.confirm(ask)) return;
    try {
      await api.del(`/drop/${encodeURIComponent(item.id)}`);
      void load();
    } catch {
      setSaid('That couldn’t be taken off just now.');
    }
  };

  if (!open) return null;
  const row = (item: DropItem) => (
    <li key={item.id} className="drop-card__item">
      <div className="drop-card__row">
        <span className="drop-card__name">{item.name}</span>
        <span className="drop-card__when">{when(item.created_at)}</span>
      </div>
      <div className="drop-card__meta">{item.kind} · {item.size_words}{item.to === 'pc' && item.where ? ` · ${item.where}` : ''}</div>
      <div className="drop-card__buttons">
        {item.here ? (
          <a className="mini-action" href={`/api/drop/${encodeURIComponent(item.id)}/file`} download={item.name}>
            Download
          </a>
        ) : (
          <span className="drop-card__gone">{item.to === 'pc' ? 'Moved or deleted on the PC' : 'No longer here'}</span>
        )}
        <button type="button" className="mini-action" onClick={() => void remove(item)}>Take off</button>
      </div>
    </li>
  );
  return (
    <section className="drop-card" aria-label="Phone drop">
      <div className="drop-card__head">
        <span className="drop-card__title">Phone drop</span>
        <button type="button" className="drop-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      <div className="drop-card__send">
        <input ref={picker} type="file" multiple hidden onChange={(e) => void send(e.target.files)} />
        <button type="button" className="mini-action" disabled={sending} onClick={() => picker.current?.click()}>
          {sending ? 'Sending…' : 'Send a file to the PC'}
        </button>
      </div>
      {said && <p className="drop-card__said">{said}</p>}
      <div className="drop-card__group">From your PC</div>
      <ul className="drop-card__list">
        {!shelf?.to_phone.length && <li className="drop-card__empty">Nothing yet. Say “send a screenshot to my phone”.</li>}
        {shelf?.to_phone.map(row)}
      </ul>
      <div className="drop-card__group">From your phone</div>
      <ul className="drop-card__list">
        {!shelf?.to_pc.length && <li className="drop-card__empty">Nothing yet.</li>}
        {shelf?.to_pc.map(row)}
      </ul>
      <p className="drop-card__note">Things leave the drop after a week.</p>
    </section>
  );
}
