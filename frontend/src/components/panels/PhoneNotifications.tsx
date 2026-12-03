import { useCallback, useEffect, useState } from 'react';

import { pushState, PushState, sendTest, turnOff, turnOn } from '../../lib/push';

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
  if (!state.supported) return <p className="row__sub">{state.reason}</p>;

  return (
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
  );
}
