/**
 * Is everything set up? (2.5): what works, what's switched off and what needs a look, in plain words.
 *
 * Every line is looked at when the panel opens (GET /setup-check). "Turn it on" does it the way asking for it
 * does, with the same permission, and then everything is looked at again: a line only turns green when it works.
 */
import { useCallback, useEffect, useState } from 'react';

import { api } from '../../lib/api';
import { useStore, type Panel } from '../../state/store';
import '../../styles/started.css';

interface Item {
  id: string; name: string; state: 'ok' | 'off' | 'problem'; say: string; how: string;
  fix?: { label: string; ask: string }; open?: { panel: Panel; label: string };
}
interface Check { items: Item[]; said: string }

const MARK = { ok: '✓', off: '–', problem: '!' } as const;
const WORD = { ok: 'Works', off: 'Off', problem: 'Needs a look' } as const;
/** Some things (the microphone) take a moment to get going after they're switched on. */
const SETTLE_MS = 4000;

export function SetupCheckPanel() {
  const [check, setCheck] = useState<Check | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState('');
  const [said, setSaid] = useState<{ id: string; text: string; ok: boolean } | null>(null);
  const [word, setWord] = useState('');
  const setPanel = useStore((s) => s.setPanel);

  const look = useCallback(async () => {
    setProblem('');
    try { setCheck(await api.get<Check>('/setup-check')); }
    catch (error) { setProblem((error as Error)?.message || 'JARVIS isn’t answering.'); }
  }, []);
  useEffect(() => { void look(); }, [look]);

  const again = async () => { setBusy('*'); setSaid(null); await look(); setBusy(''); };
  const fix = async (item: Item) => {
    setBusy(item.id);
    setSaid(null);
    try {
      const done = await api.post<{ ok: boolean; said: string; check: Check }>(`/setup-check/${item.id}/fix`, { word });
      setCheck(done.check);
      setSaid({ id: item.id, text: done.said, ok: done.ok });
      if (done.ok) { setWord(''); window.setTimeout(() => void look(), SETTLE_MS); }
    } catch (error) {
      setSaid({ id: item.id, text: (error as Error)?.message || 'That didn’t work.', ok: false });
    }
    setBusy('');
  };

  if (!check) {
    return (
      <div className="panel__section">
        <div className="control__help">{problem ? `The check can’t be done right now: ${problem}` : 'Looking at everything…'}</div>
        {problem && <div className="checklist__actions"><button className="btn btn--small" onClick={() => void look()}>Try again</button></div>}
      </div>
    );
  }

  return (
    <div className="panel__section">
      <p className="setupcheck__said" role="status">{check.said}</p>
      <ul className="setupcheck">
        {check.items.map((item) => (
          <li key={item.id} className={`setupcheck__item setupcheck__item--${item.state}`}>
            <span className="setupcheck__mark" role="img" aria-label={WORD[item.state]} title={WORD[item.state]}>{MARK[item.state]}</span>
            <div className="setupcheck__words">
              <strong>{item.name}</strong>
              <div>{item.say}</div>
              {item.how && item.state !== 'ok' && <div className="control__help">{item.how}</div>}
              {item.fix && (
                <form className="setupcheck__fix" onSubmit={(event) => { event.preventDefault(); void fix(item); }}>
                  {item.fix.ask && (
                    <input className="text-input" value={word} maxLength={80} placeholder={item.fix.ask} aria-label={item.fix.ask}
                           onChange={(event) => setWord(event.target.value)} />
                  )}
                  <button className="btn btn--small" type="submit" disabled={!!busy || (!!item.fix.ask && !word.trim())}>
                    {busy === item.id ? 'One moment…' : item.fix.label}
                  </button>
                </form>
              )}
              {item.open && (
                <div className="setupcheck__fix">
                  <button className="btn btn--small" onClick={() => setPanel(item.open!.panel)}>{item.open.label}</button>
                </div>
              )}
              {said?.id === item.id && <div className={`control__help${said.ok ? '' : ' control__help--bad'}`} role="status">{said.text}</div>}
            </div>
          </li>
        ))}
      </ul>
      {problem && <div className="control__help control__help--bad">{problem}</div>}
      <div className="checklist__actions">
        <button className="btn btn--small" onClick={() => void again()} disabled={!!busy}>{busy === '*' ? 'Checking…' : 'Check again'}</button>
      </div>
    </div>
  );
}
