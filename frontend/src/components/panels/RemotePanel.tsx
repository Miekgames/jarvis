import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Remote control of the PC: watch the real screen, give JARVIS a job, tap to
 * click, type -- from the phone (once it's been authorized at the PC) or at
 * the PC itself.
 *
 * Stop, pause and "disconnect all devices" always work, from any signed-in
 * device. Everything else needs this device to be authorized for it, and every
 * tap and keystroke still passes the Security Guardian. While JARVIS is in
 * control a banner shows on the PC, Ctrl+Alt+End stops it, and moving the
 * mouse there pauses it.
 */

interface Device { id: string; name: string; kind: string; can_view: boolean; can_control: boolean; last_seen: string }
interface Status {
  enabled: boolean;
  available: boolean;
  authorized: boolean;
  state: string;
  reason?: string;
  goal?: string;
  steps?: { at: string; step: string }[];
  stop_key?: string;
  you: { local: boolean; device: Device | null };
}

function message(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : 'That didn’t work.';
}

export function RemotePanel() {
  const [status, setStatus] = useState<Status | null>(null);
  const [problem, setProblem] = useState('');
  const [code, setCode] = useState('');
  const [shownCode, setShownCode] = useState('');
  const [devices, setDevices] = useState<Device[]>([]);
  const [watching, setWatching] = useState(false);
  const [shot, setShot] = useState('');
  const [tapToClick, setTapToClick] = useState(false);
  const [text, setText] = useState('');
  const [goal, setGoal] = useState('');
  const busy = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const next = await api.get<Status>('/remote/status');
      setStatus(next);
      if (next.authorized) {
        const listed = await api.get<{ devices: Device[] }>('/remote/devices');
        setDevices(listed.devices);
      }
    } catch (error) {
      setProblem(message(error));
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => window.clearInterval(timer);
  }, [refresh]);

  // The live view: a fresh screenshot every 1.5 s while watching.
  useEffect(() => {
    if (!watching) return undefined;
    let stopped = false;
    const tick = async () => {
      if (busy.current || stopped) return;
      busy.current = true;
      try {
        const live = await api.post<{ id: string }>('/remote/live');
        if (!stopped) setShot(`/api/remote/shot/${live.id}`);
      } catch (error) {
        setProblem(message(error));
        setWatching(false);
      } finally {
        busy.current = false;
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 1500);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [watching]);

  const act = async (path: string, body?: unknown) => {
    setProblem('');
    try {
      const result = await api.post<{ ok?: boolean; message?: string; detail?: string }>(path, body);
      if (result && result.ok === false && result.message) setProblem(result.message);
      await refresh();
    } catch (error) {
      setProblem(message(error));
    }
  };

  const onTap = (event: React.MouseEvent<HTMLImageElement>) => {
    if (!tapToClick) return;
    const box = event.currentTarget.getBoundingClientRect();
    void act('/remote/tap', { x: (event.clientX - box.left) / box.width, y: (event.clientY - box.top) / box.height });
  };

  if (!status) return <p className="empty">Loading…</p>;
  const inControl = status.state !== 'idle';
  const canControl = status.you.local || !!status.you.device?.can_control;

  return (
    <div className="remote">
      {inControl && (
        <div className="panel__section remote__live">
          <div className="panel__section-title">
            JARVIS is {status.state === 'paused' ? 'paused' : 'working'}: {status.goal}
          </div>
          {status.reason && <p className="remote__hint">{status.reason}</p>}
          <div className="remote__buttons">
            <button className="btn btn--danger remote__stop" onClick={() => void act('/remote/stop')}>Stop</button>
            {status.state === 'paused'
              ? <button className="btn" disabled={!canControl} onClick={() => void act('/remote/resume')}>Resume</button>
              : <button className="btn" onClick={() => void act('/remote/pause')}>Pause</button>}
          </div>
          <ol className="remote__steps">
            {(status.steps ?? []).slice(-6).map((s) => <li key={s.at + s.step}>{s.step}</li>)}
          </ol>
        </div>
      )}

      {!status.available && <p className="empty">Remote control works on Windows only.</p>}
      {status.available && !status.enabled && (
        <p className="remote__hint">
          Remote control is off. At the PC, say “turn on remote control”. Once it’s on it stays on, but
          stopping always works: {status.stop_key ?? 'Ctrl+Alt+End'}, “stop”, or the Stop button here.
        </p>
      )}

      {status.enabled && !status.authorized && (
        <div className="panel__section">
          <div className="panel__section-title">Pair this device</div>
          <p className="remote__hint">At the PC, say “authorize my phone”, then enter the 6-digit code it shows.</p>
          <div className="remote__row">
            <input className="remote__input" inputMode="numeric" maxLength={6} value={code}
                   placeholder="123456" onChange={(e) => setCode(e.target.value)} />
            <button className="btn" disabled={code.trim().length < 6}
                    onClick={() => void act('/remote/pair', { code, name: 'My phone' })}>Pair</button>
          </div>
        </div>
      )}

      {status.enabled && status.authorized && (
        <>
          <div className="panel__section">
            <div className="remote__row">
              <button className="btn" onClick={() => setWatching(!watching)}>
                {watching ? 'Stop watching' : 'Watch the screen'}
              </button>
              {canControl && (
                <label className="remote__toggle">
                  <input type="checkbox" checked={tapToClick} onChange={(e) => setTapToClick(e.target.checked)} />
                  Tap to click
                </label>
              )}
            </div>
            {watching && shot && (
              <img className={`remote__screen ${tapToClick ? 'remote__screen--tap' : ''}`} src={shot}
                   alt="Your PC's screen" onClick={onTap} />
            )}
          </div>

          {canControl && (
            <div className="panel__section">
              <div className="panel__section-title">Ask JARVIS to do something on the PC</div>
              <div className="remote__row">
                <input className="remote__input" value={goal} placeholder="open Notepad and write a shopping list"
                       onChange={(e) => setGoal(e.target.value)} />
                <button className="btn" disabled={!goal.trim() || inControl}
                        onClick={() => { void act('/remote/task', { goal }); setGoal(''); }}>Do it</button>
              </div>
              <div className="remote__row">
                <input className="remote__input" value={text} placeholder="Type on the PC…"
                       onChange={(e) => setText(e.target.value)} />
                <button className="btn" disabled={!text}
                        onClick={() => { void act('/remote/type', { text }); setText(''); }}>Type</button>
              </div>
              <div className="remote__keys">
                {['enter', 'esc', 'tab', 'backspace', 'ctrl+c', 'ctrl+v', 'alt+tab'].map((k) => (
                  <button key={k} className="btn btn--small" onClick={() => void act('/remote/keys', { keys: k })}>{k}</button>
                ))}
              </div>
            </div>
          )}

          <div className="panel__section">
            <div className="panel__section-title">Devices</div>
            {status.you.local && (
              <div className="remote__row">
                <button className="btn btn--small" onClick={async () => {
                  try {
                    const pairing = await api.post<{ code: string }>('/remote/pair/start', { kind: 'phone', control: true });
                    setShownCode(pairing.code);
                  } catch (error) { setProblem(message(error)); }
                }}>Authorize a phone</button>
                {shownCode && <span className="remote__code">Code: <strong>{shownCode}</strong> (5 minutes)</span>}
              </div>
            )}
            {devices.length === 0 && <p className="remote__hint">No device is authorized.</p>}
            <ul className="remote__devices">
              {devices.map((d) => (
                <li key={d.id}>
                  {d.name} · {d.can_control ? 'watch and control' : 'watch only'}
                  {status.you.local && (
                    <button className="btn btn--small" onClick={() => void act(`/remote/devices/${d.id}/revoke`)}>
                      Disconnect
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        </>
      )}

      {status.enabled && (
        <div className="panel__section">
          <button className="btn btn--small btn--danger" onClick={() => {
            if (window.confirm('Disconnect every phone and Discord account from the PC now?')) void act('/remote/disconnect');
          }}>Disconnect all devices</button>
        </div>
      )}
      {problem && <p className="remote__problem">{problem}</p>}
    </div>
  );
}
