import { useCallback, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { said } from '../../../state/widgets';
import { useFresh } from '../hooks';

interface Plug { id: string; name: string; online: boolean; on: boolean | null; watts?: number }
interface Timer { id: string; says: string }
type Plugs = { connected: boolean; plugs: Plug[]; timers?: Timer[] } | { error: string };

/** The owner's smart plugs (services/smart_plugs.py), each with a real switch: a tap turns it on or off, and the
 *  state shown is what the plug says afterwards. States come from the PC, which asks Tuya at most once a minute
 *  however many screens show this. */
export function PlugsWidget(_: KindProps) {
  const [view, setView] = useState<Plugs | null>(null);
  const [busy, setBusy] = useState('');
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    try {
      setView(await api.get<{ connected: boolean; plugs: Plug[]; timers?: Timer[] }>('/smart-plugs'));
    } catch (error) {
      setView({ error: said(error) });
    }
  }, []);
  useFresh(load, ['jarvis:smart-plugs'], 10 * 60_000);

  const flip = async (plug: Plug) => {
    setBusy(plug.id);
    setProblem('');
    try {
      await api.post(`/smart-plugs/${plug.id}`, { on: !plug.on });
      await load();
    } catch (error) {
      setProblem(said(error));
    } finally {
      setBusy('');
    }
  };

  if (!view) return <p className="w-empty">Looking…</p>;
  if ('error' in view) {
    return <div className="w-empty">{view.error} <button className="w-link" onClick={() => void load()}>Try again</button></div>;
  }
  if (!view.connected) return <p className="w-empty">Your smart plugs aren’t connected yet. Say “connect my smart plugs”.</p>;
  if (!view.plugs.length) return <p className="w-empty">No plugs in your Smart Life account yet.</p>;
  const next = view.timers?.[0];
  return (
    <div className="w-plugs">
      <ul>
        {view.plugs.map((plug) => (
          <li key={plug.id}>
            <span>{plug.name}{plug.watts != null && plug.on ? <small> · {plug.watts} W</small> : null}</span>
            {!plug.online ? <small>offline</small> : plug.on === null ? <small>?</small> : (
              <button className={`w-plugs__switch${plug.on ? ' w-plugs__switch--on' : ''}`} disabled={!!busy}
                      aria-pressed={plug.on} aria-label={`${plug.name}: ${plug.on ? 'on' : 'off'}`}
                      onClick={() => void flip(plug)}>
                {busy === plug.id ? '…' : plug.on ? 'On' : 'Off'}
              </button>
            )}
          </li>
        ))}
      </ul>
      {next && <small className="w-plugs__next">⏲ {next.says}</small>}
      {problem && <small className="w-plugs__problem" role="alert">{problem}</small>}
    </div>
  );
}
