import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 26): the focus session on the screen -- what it is for, the time left, and End. A nudge
 *  ("Back to your essay?") shows under it for a few seconds when they drift; when it ends, the wrap-up shows here
 *  (how long, how often they drifted, what waited). The time comes from JARVIS, so it is the same on every screen. */

interface FocusState { on: boolean; goal?: string; minutes?: number; left_s?: number; drifts?: number }

function clock(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

export function FocusPill() {
  const [state, setState] = useState<FocusState>({ on: false });
  const [endsAt, setEndsAt] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const noteTimer = useRef<number | undefined>(undefined);

  const take = useCallback((got: FocusState) => {
    setState(got);
    if (got.on && typeof got.left_s === 'number') setEndsAt(Date.now() + got.left_s * 1000);
  }, []);

  const load = useCallback(async () => {
    try {
      take(await api.get<FocusState>('/focus/now'));
    } catch {
      /* not signed in yet, or starting: the next change will say */
    }
  }, [take]);

  const show = useCallback((text: string, seconds: number) => {
    if (!text) return;
    setNote(text);
    window.clearTimeout(noteTimer.current);
    noteTimer.current = window.setTimeout(() => setNote(''), seconds * 1000);
  }, []);

  useEffect(() => {
    void load();
    const heard = (event: Event) => {
      const detail = ((event as CustomEvent).detail ?? {}) as FocusState & { type?: string; text?: string; said?: string };
      if (detail.type === 'focus.changed') take(detail);
      else if (detail.type === 'focus.nudge') show(detail.text ?? '', 12);
      else if (detail.type === 'focus.done') show(detail.said ?? '', 25);
    };
    const back = () => { if (document.visibilityState === 'visible') void load(); };
    window.addEventListener('jarvis:focus', heard);
    document.addEventListener('visibilitychange', back);
    return () => {
      window.removeEventListener('jarvis:focus', heard);
      document.removeEventListener('visibilitychange', back);
      window.clearTimeout(noteTimer.current);
    };
  }, [load, take, show]);

  // The seconds tick here; if the end time passes and no word came (a dropped connection), ask again.
  useEffect(() => {
    if (!state.on) return;
    const tick = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t > endsAt + 8000 && (Math.floor(t / 1000) % 5 === 0)) void load();
    }, 1000);
    return () => window.clearInterval(tick);
  }, [state.on, endsAt, load]);

  const end = async () => {
    setBusy(true);
    try {
      const result = await api.post<{ said?: string }>('/focus/end', { status: 'ended' });
      if (result?.said) show(result.said, 25);
      take({ on: false });
    } catch {
      show('Couldn’t end it just now — say “stop focusing”.', 8);
    } finally {
      setBusy(false);
    }
  };

  if (!state.on && !note) return null;
  return (
    <div className="focus-pill-wrap" role="status" aria-live="polite">
      {state.on && (
        <div className="focus-pill">
          <span className="focus-pill__dot" aria-hidden />
          <span className="focus-pill__label">Focus</span>
          {state.goal && <span className="focus-pill__goal">{state.goal}</span>}
          <span className="focus-pill__time">{clock(endsAt - now)} left</span>
          <button type="button" className="focus-pill__end" onClick={() => void end()} disabled={busy}>
            End
          </button>
        </div>
      )}
      {note && <div className="focus-pill__note">{note}</div>}
    </div>
  );
}
