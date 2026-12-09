import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore, type Panel } from '../../state/store';

/**
 * The Command Center (2.0, spec section 18): every part of JARVIS on one page,
 * a live tile each. A tap opens that part's full panel.
 *
 * Each tile is read from the part itself when the page asks (every 10 s while
 * it's open). A part that can't be read says so on its tile -- never a made-up
 * number.
 */
interface Tile {
  key: string;
  title: string;
  panel: string;
  value: string;
  detail: string;
  tone: 'ok' | 'warn' | 'bad' | 'unknown';
}

const REFRESH_MS = 10_000;

export function CommandCenter() {
  const setPanel = useStore((s) => s.setPanel);
  const [tiles, setTiles] = useState<Tile[] | null>(null);
  const [error, setError] = useState('');
  const [readAt, setReadAt] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      const result = await api.get<{ tiles: Tile[] }>('/command-center');
      setTiles(result.tiles);
      setReadAt(new Date());
      setError('');
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : `Couldn't read the parts: ${(exc as Error).message}`);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { void load(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const attention = (tiles ?? []).filter((t) => t.tone === 'bad' || t.tone === 'warn');

  return (
    <div className="cc">
      <div className="cc__head">
        <div className="control__help">
          {attention.length === 0 && tiles ? 'Everything is running normally.'
            : attention.length > 0 ? `${attention.length} part${attention.length === 1 ? '' : 's'} need a look: `
              + attention.map((t) => t.title).join(', ') + '.'
              : ''}
        </div>
        {readAt && (
          <div className="control__help cc__time">
            Read {readAt.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
          </div>
        )}
      </div>
      {error && <div className="control__help control__help--bad">{error}</div>}
      {!tiles && !error && <div className="control__help">Reading every part…</div>}
      <div className="cc__grid">
        {(tiles ?? []).map((tile) => (
          <button key={tile.key} className={`cc__tile cc__tile--${tile.tone}`}
                  onClick={() => setPanel(tile.panel as Panel)}
                  title={`Open ${tile.title}`}>
            <span className="cc__title">{tile.title}</span>
            <span className="cc__value">{tile.value}</span>
            {tile.detail && <span className="cc__detail">{tile.detail}</span>}
          </button>
        ))}
      </div>
    </div>
  );
}
