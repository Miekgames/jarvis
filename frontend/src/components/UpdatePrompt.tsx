import { useEffect, useState } from 'react';

import { api, eventStream } from '../lib/api';
import { useStore } from '../state/store';

/** "This JARVIS is an older version -- want to update?" when JARVIS opens (3.0, idea 20).
 *
 * Shown once per opening when a newer release is out (and "tell me when a new version is out" is on). "Update" is
 * the same as saying "update JARVIS": it still asks on a card first, then downloads, checks and installs it. A copy
 * that can't update itself from here (a git copy) says how it's updated instead of showing an Update button. */
interface AtStart { show: boolean; current: string; latest: string; can_install: string; notes: string; page: string }

const LATER = 'jarvis.update-later';           // this opening only: a new tab or a restart asks again
const WAIT_MS = 4000;                          // after the opening animation

export function UpdatePrompt() {
  const sleeping = useStore((s) => s.sleeping);
  const [shown, setShown] = useState<AtStart | null>(null);
  const [said, setSaid] = useState('');
  const [working, setWorking] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const got = await api.get<AtStart>('/self/jarvis-update/at-start');
        if (!cancelled && got.show && sessionStorage.getItem(LATER) !== got.latest) setShown(got);
      } catch { /* not signed in yet, or JARVIS still starting: nothing to say */ }
    }, WAIT_MS);
    // What came of "Update": cancelled on the card, or why it stopped (services/jarvis_update.py says it).
    const unsubscribe = eventStream.subscribe((event) => {
      if (event.type === 'self_release.said' && event.source === 'jarvis_update' && event.data?.text) {
        const text = String(event.data.text);
        setSaid(/did not approve|not performed|cancel/i.test(text)
          ? 'Okay, not now. Nothing was changed; I’ll ask again the next time JARVIS opens.' : text);
      }
    });
    return () => { cancelled = true; window.clearTimeout(timer); unsubscribe(); };
  }, []);

  if (!shown || sleeping) return null;

  const later = () => {
    sessionStorage.setItem(LATER, shown.latest);
    setShown(null);
  };
  const update = async () => {
    setWorking(true);
    try {
      const done = await api.post<{ said?: string }>('/self/jarvis-update/install', {});
      setSaid(done.said || 'Asked: answer on the card.');
    } catch (error) {
      setSaid(`It didn't start: ${(error as Error).message}`);
    } finally {
      setWorking(false);
    }
  };

  return (
    <section className="update-prompt" role="dialog" aria-label="A newer JARVIS is out">
      <div className="update-prompt__title">This JARVIS is an older version</div>
      <div className="update-prompt__text">
        JARVIS {shown.latest} is out. You have {shown.current}. {shown.can_install ? '' : 'Want to update?'}
      </div>
      {shown.notes && <div className="update-prompt__notes">{shown.notes}</div>}
      {shown.can_install && <div className="update-prompt__text">{shown.can_install}</div>}
      {said && <div className="update-prompt__text">{said}</div>}
      <div className="update-prompt__actions">
        {!shown.can_install && !said && (
          <button className="mini-action update-prompt__go" disabled={working} onClick={() => void update()}>Update</button>
        )}
        <button className="mini-action" onClick={later}>{said ? 'Close' : 'Later'}</button>
        {shown.page && <a href={shown.page} target="_blank" rel="noreferrer">What’s new in it</a>}
      </div>
    </section>
  );
}
