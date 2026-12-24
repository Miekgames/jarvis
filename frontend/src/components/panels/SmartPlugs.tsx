import { useCallback, useEffect, useState } from 'react';

import { api } from '../../lib/api';

interface Plug { id: string; name: string; kind: string; online: boolean; on: boolean | null; watts?: number }
interface Region { key: string; name: string }
interface Timer { id: string; plug: string; says: string }
interface InRoutine { id: string; name: string; on: boolean }
interface Scene { key: string; name: string; plugs: InRoutine[] }
interface Overview {
  connected: boolean; region?: string; regions: Region[]; plugs: Plug[]; problem?: string;
  timers?: Timer[]; routines?: Record<string, InRoutine[]>; routine_names?: Record<string, string>; scenes?: Scene[];
  allowed?: boolean; hot_hours?: number; has_hot?: boolean;
}

const AT_THE_PC = /^(?:localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname);

/**
 * Integrations → Smart plugs: Smart Life / Tuya plugs (Aoycocr and other Wi-Fi plugs). Connected with the keys of a
 * free Tuya cloud project the owner makes themselves -- entered here at the PC, checked with Tuya, sealed on the PC.
 * Then every plug is listed with a real switch, and "turn off the desk lamp" works by the name in the app.
 */
export function SmartPlugs() {
  const [view, setView] = useState<Overview | null>(null);
  const [accessId, setAccessId] = useState('');
  const [secret, setSecret] = useState('');
  const [region, setRegion] = useState('us');
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try { setView(await api.get<Overview>('/smart-plugs')); } catch (error) { setProblem((error as Error).message); }
  }, []);
  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener('jarvis:smart-plugs', again);
    return () => window.removeEventListener('jarvis:smart-plugs', again);
  }, [load]);

  const run = async (what: string, work: () => Promise<unknown>) => {
    setBusy(what);
    setProblem('');
    setNote('');
    try {
      const result = await work() as { message?: string } | undefined;
      if (result?.message) setNote(result.message);
      await load();
      return true;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    } finally {
      setBusy('');
    }
  };

  if (!view) return null;
  return (
    <div className="row">
      <div className="row__head">
        <span className="row__title">Smart plugs</span>
        <span className={`status-chip status-chip--${view.connected ? 'completed' : 'queued'}`}>
          {view.connected ? 'connected' : 'not connected'}
        </span>
      </div>
      <div className="row__sub">Smart Life and Tuya Smart plugs, including Aoycocr: on and off by asking, by the name they have in the app.</div>

      {!view.connected && (
        <>
          <ol className="row__sub smart-plugs__steps">
            <li>Make a free account at <a href="https://iot.tuya.com" target="_blank" rel="noreferrer">iot.tuya.com</a> (you do this part; JARVIS never signs up for you).</li>
            <li>Cloud → Development → Create Cloud Project: any name, industry “Smart Home”, and the data centre for your area (“Western America” in most of the US).</li>
            <li>In the project: Devices → Link App Account → Add App Account, then scan the code with the Smart Life app (Me → the scan button at the top).</li>
            <li>From the project’s Overview, copy the Access ID and Access Secret into here.</li>
          </ol>
          {AT_THE_PC ? (
            <form className="smart-plugs__keys" onSubmit={(event) => {
              event.preventDefault();
              void run('connect', () => api.post('/smart-plugs/keys', { access_id: accessId, secret, region }))
                .then((done) => { if (done) { setAccessId(''); setSecret(''); } });
            }}>
              <input className="text-input" autoComplete="off" value={accessId} maxLength={80} placeholder="Access ID"
                     aria-label="Tuya Access ID" onChange={(event) => setAccessId(event.target.value)} />
              <input type="password" className="text-input" autoComplete="off" value={secret} maxLength={160}
                     placeholder="Access Secret" aria-label="Tuya Access Secret" onChange={(event) => setSecret(event.target.value)} />
              <select className="select" value={region} aria-label="Data centre" onChange={(event) => setRegion(event.target.value)}>
                {view.regions.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}
              </select>
              <button className="btn btn--small" type="submit" disabled={!!busy || !accessId.trim() || !secret.trim()}>
                {busy === 'connect' ? 'Checking with Tuya…' : 'Connect'}
              </button>
            </form>
          ) : (
            <div className="row__sub">Add the keys at the PC itself: open JARVIS at http://localhost there.</div>
          )}
        </>
      )}

      {view.connected && (
        <>
          {view.problem && <div className="row__sub" style={{ color: 'var(--ink-ghost)' }}>{view.problem}</div>}
          {view.plugs.length === 0 && <div className="row__sub">No devices in your Smart Life account yet.</div>}
          {view.plugs.map((plug) => (
            <div className="smart-plugs__plug" key={plug.id}>
              <span>{plug.name} <small className="row__meta">{plug.kind}{plug.watts != null ? ` · ${plug.watts} W` : ''}</small></span>
              {!plug.online ? <span className="row__meta">offline</span> : plug.on === null ? <span className="row__meta">can’t read it</span> : (
                <button className={`mini-action ${plug.on ? 'mini-action--on' : ''}`} disabled={!!busy}
                        aria-pressed={plug.on}
                        onClick={() => void run(plug.id, () => api.post(`/smart-plugs/${plug.id}`, { on: !plug.on }))}>
                  {busy === plug.id ? '…' : plug.on ? 'On' : 'Off'}
                </button>
              )}
            </div>
          ))}
          {view.allowed === false && (
            <div className="row__sub">“Control smart home” is off in Settings → Permissions, so timers, routines and scenes won’t switch anything.</div>
          )}

          {view.has_hot && (
            <label className="smart-plugs__plug">
              <span className="row__meta">Tell me when something that heats has been on for</span>
              <select className="select" value={view.hot_hours ?? 2} disabled={!!busy} aria-label="Left-on warning"
                      onChange={(event) => { const hot_hours = Number(event.target.value); void run('hot', () => api.put('/smart-plugs/settings', { hot_hours })); }}>
                <option value={0}>never mind</option>
                {[1, 2, 3, 4, 6].map((h) => <option key={h} value={h}>{h} hour{h === 1 ? '' : 's'}</option>)}
              </select>
            </label>
          )}

          {(view.timers ?? []).length > 0 && (
            <div className="smart-plugs__group">
              <div className="row__meta">Timers</div>
              {(view.timers ?? []).map((timer) => (
                <div className="smart-plugs__plug" key={timer.id}>
                  <span>{timer.says}</span>
                  <button className="mini-action" disabled={!!busy}
                          onClick={() => void run(timer.id, () => api.del(`/smart-plugs/timers/${timer.id}`))}>Cancel</button>
                </div>
              ))}
            </div>
          )}

          {view.plugs.length > 0 && view.routine_names && (
            <details className="smart-plugs__group">
              <summary className="row__meta">Routines: switch plugs when you leave, say goodnight, or your alarm goes off</summary>
              {Object.entries(view.routine_names).map(([routine, words]) => (
                <div key={routine} className="smart-plugs__routine">
                  <div className="row__meta">{words[0].toUpperCase() + words.slice(1)}</div>
                  {view.plugs.map((plug) => {
                    const now = (view.routines?.[routine] ?? []).find((p) => p.id === plug.id);
                    const value = now ? (now.on ? 'on' : 'off') : '';
                    return (
                      <label className="smart-plugs__plug" key={plug.id}>
                        <span>{plug.name}</span>
                        <select className="select" value={value} disabled={!!busy} aria-label={`${plug.name} ${words}`}
                                onChange={(event) => {
                                  const pick = event.target.value;
                                  void run(`${routine}-${plug.id}`, () => api.post('/smart-plugs/routines', {
                                    routine, plug_id: plug.id, on: pick === '' ? null : pick === 'on',
                                  }));
                                }}>
                          <option value="">leave it</option>
                          <option value="off">turn off</option>
                          <option value="on">turn on</option>
                        </select>
                      </label>
                    );
                  })}
                </div>
              ))}
            </details>
          )}

          <div className="smart-plugs__group">
            <div className="row__meta">Scenes{(view.scenes ?? []).length === 0 ? ': set the plugs how you like them, then say “save this as movie time”.' : ''}</div>
            {(view.scenes ?? []).map((scene) => (
              <div className="smart-plugs__plug" key={scene.key}>
                <span>{scene.name} <small className="row__meta">{scene.plugs.map((p) => `${p.name} ${p.on ? 'on' : 'off'}`).join(', ')}</small></span>
                <span className="row__actions">
                  <button className="mini-action" disabled={!!busy}
                          onClick={() => void run(`scene-${scene.key}`, () => api.post(`/smart-plugs/scenes/${scene.key}/run`))}>
                    {busy === `scene-${scene.key}` ? '…' : 'Run'}
                  </button>
                  <button className="mini-action mini-action--danger" disabled={!!busy}
                          onClick={() => void run(`del-${scene.key}`, () => api.del(`/smart-plugs/scenes/${scene.key}`))}>Delete</button>
                </span>
              </div>
            ))}
          </div>

          <div className="row__actions">
            <button className="mini-action" disabled={!!busy}
                    onClick={() => void run('look', async () => { setView(await api.get<Overview>('/smart-plugs?fresh=true')); })}>Re-check</button>
            <button className="mini-action mini-action--danger" disabled={!!busy}
                    onClick={() => void run('off', () => api.del('/smart-plugs/keys'))}>Disconnect</button>
          </div>
        </>
      )}
      {problem && <p className="auto-error" role="alert">{problem}</p>}
      {note && <p className="auto-note" aria-live="polite">{note}</p>}
    </div>
  );
}
