import { useCallback, useEffect, useState } from 'react';

import { api } from '../../lib/api';
import { pushState, PushState, sendTest, turnOff, turnOn } from '../../lib/push';

interface PhoneRules {
  groups: Record<string, boolean>;
  quiet: { on: boolean; from: string; to: string };
  away_only: boolean;
}
interface RulesReply { rules: PhoneRules; groups: { key: string; label: string }[] }

/** The morning card on this phone (3.0): on unless "Don’t show it in the mornings" was pressed. */
function MorningCardSwitch() {
  const [off, setOff] = useState(() => localStorage.getItem('jarvis.morning-card-off') === '1');
  return (
    <label className="row__sub" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' }}>
      <input type="checkbox" checked={!off} onChange={() => {
        if (off) localStorage.removeItem('jarvis.morning-card-off'); else localStorage.setItem('jarvis.morning-card-off', '1');
        setOff(!off);
      }} />
      The morning card on this phone (your day, until noon)
    </label>
  );
}

/** Which notifications come to the phones, quiet hours there, only while away (3.0). Saved on JARVIS, so it's
 * the same on every phone; JARVIS's own list still has everything. */
function PhoneRulesPart() {
  const [shown, setShown] = useState<RulesReply | null>(null);
  const [note, setNote] = useState('');

  useEffect(() => {
    api.get<RulesReply>('/push/rules').then(setShown)
      .catch((error) => setNote(`Couldn't load what comes to the phone: ${(error as Error).message}`));
  }, []);

  const save = async (rules: PhoneRules) => {
    setShown((was) => (was ? { ...was, rules } : was));
    try {
      setShown(await api.put<RulesReply>('/push/rules', rules));
      setNote('Saved.');
    } catch (error) {
      setNote(`Not saved: ${(error as Error).message}`);
    }
  };

  if (!shown) return note ? <div className="row__sub">{note}</div> : null;
  const { rules } = shown;
  const line = { display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' } as const;
  return (
    <div className="row phone-rules">
      <div className="row__head"><span className="row__title">What comes to your phone</span></div>
      {shown.groups.map((group) => (
        <label key={group.key} className="row__sub" style={line}>
          <input type="checkbox" checked={!!rules.groups[group.key]}
                 onChange={() => void save({ ...rules, groups: { ...rules.groups, [group.key]: !rules.groups[group.key] } })} />
          {group.label}
        </label>
      ))}
      <label className="row__sub" style={line}>
        <input type="checkbox" checked={rules.quiet.on}
               onChange={() => void save({ ...rules, quiet: { ...rules.quiet, on: !rules.quiet.on } })} />
        Quiet hours from
        <input className="text-input auto-time" type="time" value={rules.quiet.from} disabled={!rules.quiet.on}
               onChange={(e) => e.target.value && void save({ ...rules, quiet: { ...rules.quiet, from: e.target.value } })} />
        to
        <input className="text-input auto-time" type="time" value={rules.quiet.to} disabled={!rules.quiet.on}
               onChange={(e) => e.target.value && void save({ ...rules, quiet: { ...rules.quiet, to: e.target.value } })} />
      </label>
      <label className="row__sub" style={line}>
        <input type="checkbox" checked={rules.away_only}
               onChange={() => void save({ ...rules, away_only: !rules.away_only })} />
        Only while I’m away from the PC
      </label>
      <div className="row__sub">
        Critical ones always come through. A tap opens what it’s about. The rest stays in JARVIS’s list.
      </div>
      <MorningCardSwitch />
      {note && <div className="row__sub">{note}</div>}
    </div>
  );
}

/** Notifications on this device: on, off, a test -- or why they can't work here. */
export function PhoneNotifications() {
  const [state, setState] = useState<PushState | null>(null);
  const [note, setNote] = useState('');
  const [working, setWorking] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await pushState());
    } catch (error) {
      setState({ supported: false, reason: `Couldn't check: ${(error as Error).message}`, subscribed: false });
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const run = async (what: () => Promise<string | void>) => {
    setWorking(true);
    setNote('');
    try {
      const problem = await what();
      if (problem) setNote(problem);
    } catch (error) {
      setNote(`That didn't work: ${(error as Error).message}`);
    } finally {
      setWorking(false);
      await load();
    }
  };

  if (!state) return <p className="row__sub">Checking what this browser allows…</p>;
  if (!state.supported) return <><p className="row__sub">{state.reason}</p><PhoneRulesPart /></>;

  return (
    <>
    <div className="row">
      <div className="row__head">
        <span className="row__title">{state.subscribed ? 'On for this device' : 'Off for this device'}</span>
      </div>
      <div className="row__sub">
        Reminders, “Rest's up” and other notifications from JARVIS arrive here even when the app is closed.
      </div>
      <div className="row__actions">
        {!state.subscribed && (
          <button className="mini-action" disabled={working} onClick={() => void run(turnOn)}>Turn on</button>
        )}
        {state.subscribed && (
          <button className="mini-action" disabled={working}
                  onClick={() => void run(async () => {
                    const result = await sendTest();
                    return result.ok ? 'Sent. It should appear in a moment.'
                      : 'JARVIS couldn\'t reach this device. Turn it off and on again.';
                  })}>
            Send a test
          </button>
        )}
        {state.subscribed && (
          <button className="mini-action mini-action--danger" disabled={working}
                  onClick={() => void run(turnOff)}>Turn off</button>
        )}
      </div>
      {note && <div className="row__sub">{note}</div>}
    </div>
    <PhoneRulesPart />
    </>
  );
}
