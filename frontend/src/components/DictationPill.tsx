import { useEffect, useState } from 'react';

import { api } from '../lib/api';

/**
 * 3.0 (the owner's list 71): while JARVIS is typing what the owner says into another app, this says so, where,
 * and how to stop -- saying "stop dictating" or pressing Stop.
 */

interface State { on: boolean; mode: 'next' | 'on' | null; window: string; typed: number; seconds_left: number }

export function DictationPill() {
  const [state, setState] = useState<State | null>(null);

  useEffect(() => {
    const changed = (event: Event) => {
      const next = (event as CustomEvent<State>).detail;
      setState(next && next.on ? next : null);
    };
    window.addEventListener('jarvis:dictation', changed);
    return () => window.removeEventListener('jarvis:dictation', changed);
  }, []);

  useEffect(() => {                                   // it stops by itself after a quiet spell: so does this
    if (!state?.seconds_left) return undefined;
    const timer = window.setTimeout(() => setState(null), (state.seconds_left + 2) * 1000);
    return () => window.clearTimeout(timer);
  }, [state]);

  if (!state) return null;
  const where = state.window ? ` into ${state.window}` : '';
  const stop = async () => {
    try { await api.post('/dictation/stop', {}); } finally { setState(null); }
  };
  return (
    <div className="dictation" role="status">
      <span className="dictation__dot" aria-hidden="true" />
      {state.mode === 'next'
        ? <>Say it: I’ll type your next words{where}.</>
        : <>Dictating{where}. Say “stop dictating” to stop.</>}
      <button type="button" className="mini-action" onClick={() => void stop()}>Stop</button>
    </div>
  );
}
