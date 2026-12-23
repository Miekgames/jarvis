import { useEffect, useState } from 'react';

import { useStore } from '../state/store';
import { sendFileToPc } from './DropCard';

/** Share to JARVIS (3.0, idea 13). Android's share menu hands what was shared to the service worker (sw.js), which
 * keeps it on the phone and opens "/?open=share"; this card asks what to do with it. Nothing goes to JARVIS until a
 * button here is pressed. */
interface Shared { title: string; text: string; url: string; at: number }

const CACHE = 'jarvis-v2';
const LEAD = 'Shared from my phone:';

function contentOf(item: Shared): string {
  const parts: string[] = [];
  for (const value of [item.title, item.url, item.text].map((v) => (v || '').trim())) {
    if (value && !parts.some((seen) => seen.includes(value))) parts.push(value);
  }
  return parts.join('\n').slice(0, 4000);
}

async function forget(): Promise<void> {
  if (!('caches' in window)) return;
  const cache = await caches.open(CACHE);
  await cache.delete('/shared/item');
  await cache.delete('/shared/photo');
}

export function ShareCard() {
  const send = useStore((s) => s.send);
  const sendPhoto = useStore((s) => s.sendPhoto);
  const [open, setOpen] = useState(false);
  const [missed, setMissed] = useState(false);
  const [item, setItem] = useState<Shared | null>(null);
  const [photo, setPhoto] = useState<File | null>(null);
  const [photoUrl, setPhotoUrl] = useState('');
  const [ask, setAsk] = useState('');
  const [saved, setSaved] = useState('');

  useEffect(() => {
    const load = async (event: Event) => {
      const wasMissed = !!(event as CustomEvent<{ missed?: boolean }>).detail?.missed;
      setOpen(true);
      setMissed(wasMissed);
      setItem(null);
      setPhoto(null);
      setSaved('');
      if (wasMissed || !('caches' in window)) return;
      const cache = await caches.open(CACHE);
      const kept = await cache.match('/shared/item');
      if (kept) setItem((await kept.json()) as Shared);
      const picture = await cache.match('/shared/photo');
      if (picture) {
        const blob = await picture.blob();
        setPhoto(new File([blob], `shared.${(blob.type.split('/')[1] || 'jpg').replace('jpeg', 'jpg')}`, { type: blob.type }));
      }
    };
    window.addEventListener('jarvis:share', load);
    return () => window.removeEventListener('jarvis:share', load);
  }, []);

  useEffect(() => {
    if (!photo) { setPhotoUrl(''); return; }
    const made = URL.createObjectURL(photo);
    setPhotoUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [photo]);

  if (!open) return null;

  const close = () => { void forget(); setOpen(false); setAsk(''); };
  const content = item ? contentOf(item) : '';
  const nothing = !missed && !content && !photo;
  const go = (message: string) => { void send(message); close(); };

  return (
    <section className="share-card" role="dialog" aria-label="Shared with JARVIS">
      <div className="share-card__title">Shared with JARVIS</div>
      {missed && (
        <p className="share-card__note">
          That share didn’t reach JARVIS: open JARVIS from the home screen once, so it can take shares, then share again.
        </p>
      )}
      {nothing && <p className="share-card__note">Nothing is waiting here: it was already used or put away.</p>}
      {photoUrl && <img className="share-card__photo" src={photoUrl} alt="The shared photo" />}
      {content && <pre className="share-card__what">{content}</pre>}
      {(content || photo) && (
        <>
          <input className="text-input" value={ask} placeholder="What should JARVIS do with it?"
                 aria-label="What should JARVIS do with it?" onChange={(e) => setAsk(e.target.value)} />
          <div className="share-card__actions">
            {photo ? (
              <button className="mini-action share-card__go" onClick={() => {
                void sendPhoto(photo, [ask.trim() || 'What is this?', content].filter(Boolean).join('\n\n'));
                close();
              }}>Ask about the photo</button>
            ) : null}
            {photo ? (
              <button className="mini-action" disabled={saved === 'Sending…'} onClick={() => {
                setSaved('Sending…');
                sendFileToPc(photo, photo.name.replace(/^shared\./, `Photo ${new Date().toISOString().slice(0, 10)}.`))
                  .then((item) => setSaved(`Saved on the PC: Downloads\\From your phone\\${item.name}`))
                  .catch((error) => setSaved(error instanceof Error ? error.message : 'It couldn’t be saved on the PC.'));
              }}>Save it on the PC</button>
            ) : (
              <>
                <button className="mini-action share-card__go" disabled={!ask.trim()}
                        onClick={() => go(`${ask.trim()}\n\n${LEAD}\n${content}`)}>Ask</button>
                <button className="mini-action" onClick={() => go(`Summarize this for me.\n\n${LEAD}\n${content}`)}>
                  Summarize it
                </button>
                <button className="mini-action" onClick={() => go(`Note: ${content}`)}>Save it as a note</button>
              </>
            )}
          </div>
        </>
      )}
      {saved && <p className="share-card__note">{saved}</p>}
      <button className="mini-action share-card__close" onClick={close}>Put it away</button>
    </section>
  );
}
