import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import { useStore } from '../state/store';

interface LauncherStatus {
  wake_launch: boolean;
  window: 'browser' | 'app';
  exe: string;
  own_window: boolean;
  can: { ok: boolean; why: string };
  listener: { running: boolean; state: string; detail: string };
}

/**
 * Settings, under Voice (2.4): "wake up, Jarvis" while JARVIS is closed, and where JARVIS opens.
 *
 * What it says about the listener is what the listener itself last reported, not what the switch is set to.
 */
export function LauncherSettings() {
  const [state, setState] = useState<LauncherStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const notify = useStore((s) => s.notify);

  const load = useCallback(async () => {
    try { setState(await api.get<LauncherStatus>('/launcher')); } catch { setState(null); }
  }, []);
  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  if (!state) return null;

  const change = async (what: Partial<Pick<LauncherStatus, 'wake_launch' | 'window'>>) => {
    setSaving(true);
    try { setState(await api.post<LauncherStatus>('/launcher', what)); }
    catch (error) { notify((error as Error).message); await load(); }
    finally { setSaving(false); }
  };

  const { listener } = state;
  const doing = !state.wake_launch
    ? state.can.ok ? 'Off: while JARVIS is closed, nothing listens.' : state.can.why
    : !listener.running ? 'On, but the listener isn’t running yet.'
      : listener.state === 'can\'t listen' ? `On, but it can’t listen: ${listener.detail}`
        : 'On. While JARVIS is closed, this PC listens for those words by itself: nothing is recorded or sent anywhere.';

  return (
    <>
      <div className="control">
        <div>
          <div className="control__label">Open with “Wake up, Jarvis”</div>
          <div className="control__help" role="status">{doing}</div>
        </div>
        <button className={`switch ${state.wake_launch ? 'switch--on' : ''}`} aria-pressed={state.wake_launch}
                aria-label="Open with “Wake up, Jarvis”" disabled={saving || (!state.wake_launch && !state.can.ok)}
                onClick={() => void change({ wake_launch: !state.wake_launch })} />
      </div>
      <div className="control">
        <div>
          <div className="control__label">JARVIS opens in</div>
          <div className="control__help">
            {state.exe ? 'When you double-click JARVIS.exe or say “Wake up, Jarvis”' : 'JARVIS.exe is made the next time start.bat runs'}
          </div>
        </div>
        <select className="select" value={state.window} disabled={saving} aria-label="JARVIS opens in"
                onChange={(e) => void change({ window: e.target.value as LauncherStatus['window'] })}>
          <option value="browser">My browser</option>
          <option value="app" disabled={!state.own_window}>Its own window</option>
        </select>
      </div>
    </>
  );
}
