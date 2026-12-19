import { useEffect, useState } from 'react';

import { api, ApiError } from '../lib/api';
import { showing, studying } from '../lib/showing';
import { useStore } from '../state/store';

type Mode = 'show-mode' | 'study-mode';

/** Ends it the same way as saying so, and shows what that answers. */
function useEnd(): [Mode | '', (what: Mode) => Promise<void>] {
  const notify = useStore((s) => s.notify);
  const [busy, setBusy] = useState<Mode | ''>('');
  const end = async (what: Mode) => {
    setBusy(what);
    try {
      const done = await api.post<{ said?: string }>(`/${what}`, { on: false });
      if (done.said) notify(done.said.replace(/\*\*/g, ''));
    } catch (error) {
      notify(error instanceof ApiError ? error.message : 'JARVIS didn’t answer. Try again.');
    } finally {
      setBusy('');
    }
  };
  return [busy, end];
}

/**
 * Show mode and study mode (2.5): while one is on, a small label at the top says so, with the one press that ends it.
 */
export function ModeBadges() {
  const settings = useStore((s) => s.settings);
  const [busy, end] = useEnd();
  const show = showing(settings);
  const study = studying(settings);
  const ultron = settings.ultron?.on === true;
  const rows = (show ? 1 : 0) + (study ? 1 : 0);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle('showing', show);
    root.classList.toggle('studying', study);
    // The same room Ultron mode's badge gets, for each of these (global.css).
    if (rows) root.style.setProperty('--badge', `${(rows + (ultron ? 1 : 0)) * 3}rem`);
    else root.style.removeProperty('--badge');
  }, [show, study, rows, ultron]);

  if (!rows) return null;

  return (
    <div className={`mode-badges ${ultron ? 'mode-badges--lower' : ''}`}>
      {show && (
        <div className="mode-badge" role="status">
          <span className="mode-badge__dot" />
          <span>Show mode</span>
          <button className="btn btn--small" disabled={busy === 'show-mode'} onClick={() => void end('show-mode')}
                  title="Put your email, notes, memory and chats back on the screen">
            I’m done showing
          </button>
        </div>
      )}
      {study && (
        <div className="mode-badge" role="status">
          <span className="mode-badge__dot" />
          <span>Study mode</span>
          <button className="btn btn--small" disabled={busy === 'study-mode'} onClick={() => void end('study-mode')}
                  title="End it now: the timer stops, and what waited comes in">
            Done studying
          </button>
        </div>
      )}
    </div>
  );
}

/** Instead of a panel that's private, while show mode is on. */
export function HiddenWhileShowing() {
  const [busy, end] = useEnd();
  return (
    <div className="empty hidden-panel">
      <strong>Hidden while you’re showing JARVIS</strong>
      <span>It’s back as soon as you’re done.</span>
      <button className="btn btn--small" disabled={!!busy} onClick={() => void end('show-mode')}>I’m done showing</button>
    </div>
  );
}
