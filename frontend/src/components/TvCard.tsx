import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 51): live TV. JARVIS's channel list -- official free live streams, Pluto TV, Tubi, the
 *  owner's YouTube TV guide and channels they added -- each opening in the owner's browser on the PC; the owner's
 *  streaming services; and, after "turn on <a film>" without a lookup key, a search button per service. Opened by
 *  "show my channels". Every button here really opens the page it names (services/live_tv.py). */

interface Channel { id: string; name: string; url: string; kind: string; mine: boolean }
interface Known { key: string; name: string; search: boolean }
interface Status { channels: Channel[]; services: string[]; has_key: boolean; known_services: Known[] }

function why(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error ?? '');
  return text.replace(/^\d{3}\s*/, '') || 'That didn’t work just now.';
}

export function TvCard() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [search, setSearch] = useState('');
  const [said, setSaid] = useState('');
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');

  const load = useCallback(async () => {
    try {
      setStatus(await api.get<Status>('/tv'));
    } catch {
      /* starting, or not signed in: the next change will try again */
    }
  }, []);

  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent).detail ?? {};
      setOpen(true);
      setSearch(typeof detail.search === 'string' ? detail.search : '');
      setSaid('');
      void load();
    };
    const changed = () => { void load(); };
    window.addEventListener('jarvis:tv', opened);
    window.addEventListener('jarvis:tv-changed', changed);
    return () => {
      window.removeEventListener('jarvis:tv', opened);
      window.removeEventListener('jarvis:tv-changed', changed);
    };
  }, [load]);

  const run = async (work: Promise<{ message?: string }>) => {
    try {
      const done = await work;
      setSaid(done.message ?? 'Done.');
    } catch (error) {
      setSaid(why(error));
    }
  };

  const toggleService = async (service: string) => {
    if (!status) return;
    const next = status.services.includes(service)
      ? status.services.filter((s) => s !== service) : [...status.services, service];
    try {
      await api.post('/tv/services', { services: next });
      await load();
    } catch (error) {
      setSaid(why(error));
    }
  };

  const addChannel = async () => {
    try {
      await api.post('/tv/channels', { name, url });
      setName(''); setUrl(''); setAdding(false);
      setSaid('Added.');
      await load();
    } catch (error) {
      setSaid(why(error));
    }
  };

  const saveKey = async () => {
    try {
      await api.post('/tv/key', { key });
      setKey('');
      setSaid(key.trim() ? 'Saved your TMDB key (kept sealed on the PC).' : 'Removed the TMDB key.');
      await load();
    } catch (error) {
      setSaid(why(error));
    }
  };

  if (!open) return null;
  const known = status?.known_services ?? [];
  const mine = known.filter((k) => status?.services.includes(k.key));
  return (
    <section className="vnote-card tv-card" aria-label="Live TV">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Live TV</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setOpen(false)}>×</button>
      </div>
      {said && <p className="vnote-card__said" role="status">{said}</p>}
      {search && mine.length > 0 && (
        <div className="tv-card__group">
          <span className="tv-card__label">Search your services for “{search}”</span>
          <div className="tv-card__buttons">
            {mine.map((s) => (
              <button key={s.key} type="button" className="mini-action"
                onClick={() => void run(api.post('/tv/search', { service: s.key, title: search }))}>
                {s.search ? s.name : `${s.name} (home)`}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="tv-card__group tv-card__channels">
        <span className="tv-card__label">Channels — they open in your browser on the PC</span>
        <ul className="tv-card__list">
          {(status?.channels ?? []).map((c) => (
            <li key={c.id} className="tv-card__channel">
              <button type="button" className="tv-card__watch" onClick={() => void run(api.post('/tv/open', { channel: c.id }))}>
                <span className="tv-card__name">{c.name}</span>
                <span className="tv-card__kind">{c.kind}</span>
              </button>
              {c.mine && (
                <button type="button" className="mini-action" aria-label={`Remove ${c.name}`}
                  onClick={() => void run(api.del(`/tv/channels/${encodeURIComponent(c.id)}`).then(async () => {
                    await load();
                    return { message: `Took ${c.name} off.` };
                  }))}>Remove</button>
              )}
            </li>
          ))}
        </ul>
        {!adding ? (
          <button type="button" className="mini-action" onClick={() => setAdding(true)}>Add a channel</button>
        ) : (
          <div className="tv-card__form">
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Channel name" />
            <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" aria-label="Channel address" />
            <button type="button" className="mini-action" disabled={!name.trim() || !url.trim()} onClick={() => void addChannel()}>Add</button>
            <button type="button" className="mini-action" onClick={() => setAdding(false)}>Cancel</button>
          </div>
        )}
      </div>
      <div className="tv-card__group">
        <span className="tv-card__label">Your streaming services (films and shows are looked for here)</span>
        <div className="tv-card__buttons">
          {known.map((s) => (
            <button key={s.key} type="button" aria-pressed={status?.services.includes(s.key) ?? false}
              className={`mini-action${status?.services.includes(s.key) ? ' is-on' : ''}`}
              onClick={() => void toggleService(s.key)}>{s.name}</button>
          ))}
        </div>
      </div>
      <div className="tv-card__group">
        <span className="tv-card__label">
          {status?.has_key ? 'Finding which service has a film: on (your TMDB key)'
            : 'To find which of your services has a film, add your own free TMDB key (themoviedb.org)'}
        </span>
        <div className="tv-card__form">
          <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)}
            placeholder={status?.has_key ? 'New key, or empty to remove' : 'TMDB key'} aria-label="TMDB key" />
          <button type="button" className="mini-action" disabled={!key.trim() && !status?.has_key}
            onClick={() => void saveKey()}>{!key.trim() && status?.has_key ? 'Remove' : 'Save'}</button>
        </div>
      </div>
    </section>
  );
}
