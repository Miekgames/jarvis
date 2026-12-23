import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import { useStore } from '../state/store';

interface WakeUpStatus {
  wake_launch: boolean;
  can: { ok: boolean; why: string };
  listener: { running: boolean; state: string; detail: string };
  clap_only?: boolean;
}

/**
 * Settings, under Voice (2.4): "wake up, Jarvis" while JARVIS is closed.
 *
 * What it says about the listener is what the listener itself last reported, not what the switch is set to.
 */
export function WakeUpSettings() {
  const [state, setState] = useState<WakeUpStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const notify = useStore((s) => s.notify);

  const load = useCallback(async () => {
    try { setState(await api.get<WakeUpStatus>('/wake-up')); } catch { setState(null); }
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (!state) return null;

  const change = async (on: boolean) => {
    setSaving(true);
    try { setState(await api.post<WakeUpStatus>('/wake-up', { wake_launch: on })); }
    catch (error) { notify((error as Error).message); await load(); }
    finally { setSaving(false); }
  };

  const clapOnly = async (on: boolean) => {          // 3.0 (82): only after two claps
    setSaving(true);
    try { setState(await api.post<WakeUpStatus>('/wake-up', { clap_only: on })); }
    catch (error) { notify((error as Error).message); await load(); }
    finally { setSaving(false); }
  };

  const { listener } = state;
  const doing = !state.wake_launch
    ? state.can.ok ? 'Off: while JARVIS is closed, nothing listens.' : state.can.why
    : !listener.running ? 'On, but the listener isn’t running yet.'
      : listener.state === 'can\'t listen' ? `On, but it can’t listen: ${listener.detail}`
        : 'On. While JARVIS is closed, this PC listens for those words by itself and opens JARVIS in your browser. '
          + 'Nothing is recorded or sent anywhere.';

  return (
    <>
      <div className="control">
        <div>
          <div className="control__label">Open with “Wake up, Jarvis”</div>
          <div className="control__help" role="status">{doing}</div>
        </div>
        <button className={`switch ${state.wake_launch ? 'switch--on' : ''}`} aria-pressed={state.wake_launch}
                aria-label="Open with “Wake up, Jarvis”" disabled={saving || (!state.wake_launch && !state.can.ok)}
                onClick={() => void change(!state.wake_launch)} />
      </div>
      {state.wake_launch ? (
        <div className="control">
          <div>
            <div className="control__label">Only after two claps</div>
            <div className="control__help">
              {state.clap_only
                ? 'Clap twice, then say “Wake up, Jarvis” within a few seconds. Without the claps, the words alone don’t open it.'
                : 'Two claps before the words always help it hear you. Turn this on so the words open JARVIS only after them.'}
            </div>
          </div>
          <button className={`switch ${state.clap_only ? 'switch--on' : ''}`} aria-pressed={!!state.clap_only}
                  aria-label="Only after two claps" disabled={saving}
                  onClick={() => void clapOnly(!state.clap_only)} />
        </div>
      ) : null}
    </>
  );
}
