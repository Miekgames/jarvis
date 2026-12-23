import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 27): what was copied on the PC, newest first -- Copy puts one back on the PC's clipboard,
 *  Pin keeps it, × deletes it. It opens when asked ("show my clipboard history"). Turning it on or off is a button
 *  here or said; while it is off nothing new is kept, and the card says so. Passwords, keys, card numbers and
 *  password-manager copies are never kept (the count of skipped ones is shown). */

interface Clip { id: string; preview: string; kind: string; pinned: boolean; source_app: string; created_at: string }
interface Stats { entries: number; capturing: boolean; secrets_skipped: number; private_skipped?: number }

const ICONS: Record<string, string> = { url: '🔗', email: '✉', code: '‹›', json: '{}', path: '📁', text: '¶' };

function when(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleDateString([], { weekday: 'short' }) + ' ' + d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function ClipboardCard() {
  const [open, setOpen] = useState(false);
  const [clips, setClips] = useState<Clip[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [said, setSaid] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    try {
      const got = await api.get<{ clips: Clip[]; stats: Stats }>('/clipboard?limit=30');
      setClips(got.clips);
      setStats(got.stats);
    } catch {
      setSaid('Couldn’t load the clipboard history just now.');
    }
  }, []);

  useEffect(() => {
    const shown = (event: Event) => {
      const detail = (event as CustomEvent).detail ?? {};
      if (detail.open === false) { setOpen(false); return; }
      setOpen(true);
      setSaid('');
      void load();
    };
    const changed = () => { setOpen((now) => { if (now) void load(); return now; }); };
    window.addEventListener('jarvis:clipboard', shown);
    window.addEventListener('jarvis:clipboard-changed', changed);
    return () => {
      window.removeEventListener('jarvis:clipboard', shown);
      window.removeEventListener('jarvis:clipboard-changed', changed);
    };
  }, [load]);

  const act = async (key: string, run: () => Promise<string | void>) => {
    setBusy(key);
    try {
      const text = await run();
      if (text) setSaid(text);
      await load();
    } catch (error) {
      setSaid(error instanceof Error ? error.message : 'That didn’t work.');
    } finally {
      setBusy('');
    }
  };

  if (!open) return null;
  const skipped = (stats?.secrets_skipped ?? 0) + (stats?.private_skipped ?? 0);
  return (
    <section className="clip-card" aria-label="Clipboard history">
      <div className="clip-card__head">
        <span className="clip-card__title">Clipboard history</span>
        <span className={`clip-card__state${stats?.capturing ? ' is-on' : ''}`}>{stats?.capturing ? 'On' : 'Off'}</span>
        <button type="button" className="clip-card__close" onClick={() => setOpen(false)} aria-label="Close">×</button>
      </div>
      {!stats?.capturing && (
        <p className="clip-card__note">
          It’s off, so nothing new is kept. When it’s on, what you copy on the PC is kept here, encrypted —
          never passwords, keys, card numbers or anything from a password manager.
        </p>
      )}
      <ul className="clip-card__list">
        {clips.length === 0 && <li className="clip-card__empty">Nothing kept yet.</li>}
        {clips.map((clip, index) => (
          <li key={clip.id} className={`clip-card__clip${clip.pinned ? ' is-pinned' : ''}`}>
            <span className="clip-card__icon" aria-hidden>{ICONS[clip.kind] ?? '¶'}</span>
            <span className="clip-card__text" title={clip.preview}>
              <span className="clip-card__number">{index + 1}.</span> {clip.preview}
              <span className="clip-card__when">
                {when(clip.created_at)}{clip.source_app ? ` · ${clip.source_app.replace(/\.exe$/i, '')}` : ''}
              </span>
            </span>
            <span className="clip-card__buttons">
              <button type="button" className="mini-action" disabled={!!busy}
                onClick={() => void act(`copy${clip.id}`, async () => {
                  const done = await api.post<{ said: string }>(`/clipboard/${encodeURIComponent(clip.id)}/copy`, {});
                  return done.said;
                })}>Copy</button>
              <button type="button" className="mini-action" disabled={!!busy} aria-pressed={clip.pinned}
                onClick={() => void act(`pin${clip.id}`, async () => {
                  await api.post(`/clipboard/${encodeURIComponent(clip.id)}/pin`, { pinned: !clip.pinned });
                })}>{clip.pinned ? 'Unpin' : 'Pin'}</button>
              <button type="button" className="mini-action clip-card__delete" disabled={!!busy} aria-label="Delete"
                onClick={() => void act(`del${clip.id}`, async () => {
                  await api.del(`/clipboard/${encodeURIComponent(clip.id)}`);
                })}>×</button>
            </span>
          </li>
        ))}
      </ul>
      <div className="clip-card__foot">
        <button type="button" className="mini-action" disabled={!!busy}
          onClick={() => void act('switch', async () => {
            const turnOn = !stats?.capturing;
            const done = await api.post<{ capturing: boolean }>('/clipboard/switch', { on: turnOn });
            return done.capturing ? 'On. What you copy from now on is kept here.' : 'Off. Nothing new is kept.';
          })}>{stats?.capturing ? 'Turn off' : 'Turn on'}</button>
        {clips.length > 0 && (
          <button type="button" className="mini-action clip-card__clear" disabled={!!busy}
            onClick={() => {
              const unpinned = clips.filter((c) => !c.pinned).length;
              if (!window.confirm(`Delete ${unpinned} clipboard ${unpinned === 1 ? 'entry' : 'entries'}? Pinned ones stay. This can’t be undone.`)) return;
              void act('clear', async () => {
                const done = await api.post<{ cleared: number }>('/clipboard/clear', {});
                return `Cleared ${done.cleared}.`;
              });
            }}>Clear all</button>
        )}
        {skipped > 0 && <span className="clip-card__skipped">{skipped} private {skipped === 1 ? 'copy' : 'copies'} not kept</span>}
      </div>
      {said && <p className="clip-card__said">{said}</p>}
    </section>
  );
}
