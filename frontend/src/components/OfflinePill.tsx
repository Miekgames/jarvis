import { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 37): "Offline" at the top while the PC's internet is down -- what still works, and how
 *  many questions wait to be answered when it's back. Nothing shows while the internet works. */

interface OfflineState { online: boolean; waiting: string[]; still_works: string }

export function OfflinePill() {
  const [state, setState] = useState<OfflineState | null>(null);

  const load = useCallback(async () => {
    try {
      setState(await api.get<OfflineState>('/offline'));
    } catch {
      /* starting, or not signed in: the next change says */
    }
  }, []);

  useEffect(() => {
    void load();
    const changed = (event: Event) => {
      const detail = (event as CustomEvent<OfflineState>).detail;
      if (detail && typeof detail.online === 'boolean') setState(detail);
      else void load();
    };
    window.addEventListener('jarvis:offline', changed);
    return () => window.removeEventListener('jarvis:offline', changed);
  }, [load]);

  if (!state || state.online) return null;
  const waiting = state.waiting.length;
  return (
    <div className="offline-pill" role="status" title={`Still working: ${state.still_works}.`}>
      <span className="offline-pill__dot" aria-hidden />
      <span className="offline-pill__label">Offline</span>
      <span className="offline-pill__what">
        Everything on the PC still works{waiting ? ` · ${waiting} question${waiting === 1 ? '' : 's'} waiting` : ''}
      </span>
    </div>
  );
}
