/**
 * What's new in this version, one thing at a time (2.5): "what's new?".
 *
 * A card, not a screen of its own: the rest of JARVIS stays usable, so each thing can be tried while it's up.
 * The words are this version's list in the guide that ships with it (GET /whats-new). "Try it" only puts the words
 * in the message bar; sending them is up to you. Arrows go back and on, Esc closes it.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../lib/api';
import { useStore } from '../state/store';
import '../styles/started.css';

interface News { name: string; what: string; say: string }

export function WhatsNew() {
  const open = useStore((s) => s.tour);
  const [news, setNews] = useState<{ version: string; items: News[] } | null>(null);
  const [problem, setProblem] = useState('');
  const [at, setAt] = useState(0);
  const card = useRef<HTMLDivElement>(null);

  const close = useCallback(() => useStore.setState({ tour: false }), []);
  const load = useCallback(() => {
    setProblem('');
    api.get<{ version: string; items: News[] }>('/whats-new').then(setNews)
      .catch((error) => setProblem((error as Error)?.message || 'JARVIS isn’t answering.'));
  }, []);
  useEffect(() => {
    if (!open) return;
    setAt(0);
    load();
    card.current?.focus({ preventScroll: true });
  }, [open, load]);

  const count = news?.items.length ?? 0;
  const go = useCallback((by: number) => setAt((was) => Math.max(0, Math.min(count - 1, was + by))), [count]);
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey || document.querySelector('.confirm-layer, .palette, .how')) return;
      const typing = (event.target as HTMLElement | null)?.closest?.('input, textarea, select, [contenteditable="true"]');
      // While words are being typed the arrows are the box's; Esc closes the card only when there's nothing to lose.
      if (typing && (event.key !== 'Escape' || (typing as HTMLInputElement).value)) return;
      if (event.key === 'ArrowRight') go(1);
      else if (event.key === 'ArrowLeft') go(-1);
      else if (event.key === 'Escape' && !useStore.getState().panel) close();
      else return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, go, close]);

  if (!open) return null;
  const item = news?.items[at];
  const last = at === count - 1;

  return (
    <div className="tour" role="dialog" aria-label="What’s new" ref={card} tabIndex={-1}>
      <div className="tour__head">
        <span className="tour__label">New in JARVIS {news?.version ?? ''}</span>
        {count > 0 && <span className="tour__count">{at + 1} of {count}</span>}
        <button className="tour__x" onClick={close} aria-label="Close what’s new" title="Close">×</button>
      </div>
      {item ? (
        <div className="tour__body" key={at} aria-live="polite">
          <h2 className="tour__name">{item.name}</h2>
          <p className="tour__what">{item.what}</p>
        </div>
      ) : (
        <div className="tour__body">
          <p className="tour__what">
            {problem ? `The list can’t be shown right now: ${problem}` : news ? 'This copy has no list of what’s new.' : 'Looking it up…'}
          </p>
          {problem && <button className="btn btn--small" onClick={load}>Try again</button>}
        </div>
      )}
      {item && (
        <div className="tour__foot">
          {item.say && (
            <button className="btn btn--small tour__try" title="Puts it in the message bar, ready to send"
                    onClick={() => window.dispatchEvent(new CustomEvent('jarvis:compose', { detail: item.say }))}>
              Try “{item.say}”
            </button>
          )}
          <span className="tour__steps">
            <button className="btn btn--small" onClick={() => go(-1)} disabled={at === 0}>Back</button>
            <button className="btn btn--small btn--primary" onClick={() => (last ? close() : go(1))}>{last ? 'Done' : 'Next'}</button>
          </span>
        </div>
      )}
    </div>
  );
}
