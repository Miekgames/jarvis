import { useEffect, useRef, useState } from 'react';

import { onPhone, today } from '../lib/phone';

/** Install to the home screen (3.0, idea 17). On a phone's browser -- not the JARVIS app, not JARVIS already on the
 * home screen -- a small card offers it once a day at most, after the start-up and when no other card is up:
 *  - Android (Chrome): "Install" opens the browser's own install question (beforeinstallprompt);
 *  - iPhone (Safari): iOS has no button for it, so the card says where it is (Share, Add to Home Screen).
 * "Not now" waits a week; "Don't ask again" stops it on this phone. */
interface InstallEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

const OFF = 'jarvis.install-off';
const LATER = 'jarvis.install-later';
const WAIT_MS = 20000;
const BUSY = '.morning-card, .share-card, .update-prompt, .quick-edit';

export function installed(): boolean {
  return !!window.matchMedia?.('(display-mode: standalone)').matches
    || (navigator as any).standalone === true || !!(window as any).JarvisNative;
}

export function iosSafari(agent: string = navigator.userAgent): boolean {
  const ios = /iPhone|iPad|iPod/.test(agent);
  return ios && /Safari/.test(agent) && !/CriOS|FxiOS|EdgiOS|OPiOS/.test(agent);
}

function inAWeek(): string {
  const later = new Date();
  later.setDate(later.getDate() + 7);
  return today(later);
}

export function InstallPrompt() {
  const offer = useRef<InstallEvent | null>(null);
  const [show, setShow] = useState<'android' | 'ios' | null>(null);

  useEffect(() => {
    if (!onPhone() || installed() || localStorage.getItem(OFF) === '1') return;
    const later = localStorage.getItem(LATER);
    if (later && today() < later) return;
    const take = (event: Event) => { event.preventDefault(); offer.current = event as InstallEvent; };
    const done = () => { setShow(null); localStorage.setItem(OFF, '1'); };
    window.addEventListener('beforeinstallprompt', take);
    window.addEventListener('appinstalled', done);
    let timer = 0;
    const look = () => {
      if (document.querySelector(BUSY)) { timer = window.setTimeout(look, 60000); return; }
      if (offer.current) setShow('android');
      else if (iosSafari()) setShow('ios');
    };
    timer = window.setTimeout(look, WAIT_MS);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('beforeinstallprompt', take);
      window.removeEventListener('appinstalled', done);
    };
  }, []);

  if (!show) return null;

  const notNow = () => { localStorage.setItem(LATER, inAWeek()); setShow(null); };
  const never = () => { localStorage.setItem(OFF, '1'); setShow(null); };
  const install = async () => {
    const event = offer.current;
    if (!event) return;
    offer.current = null;                       // the browser's question can only be asked once
    await event.prompt();
    const { outcome } = await event.userChoice;
    if (outcome === 'accepted') localStorage.setItem(OFF, '1');
    else localStorage.setItem(LATER, inAWeek());
    setShow(null);
  };

  return (
    <section className="install-card" role="status" aria-label="Put JARVIS on your home screen">
      <div className="install-card__title">Put JARVIS on your home screen</div>
      {show === 'android' ? (
        <p className="install-card__text">It opens full screen with its own icon, and shows up in the share menu.</p>
      ) : (
        <p className="install-card__text">
          In Safari, tap Share (the square with the arrow), then “Add to Home Screen”. JARVIS then opens full screen
          with its own icon; on the iPhone, notifications need it too.
        </p>
      )}
      <div className="install-card__actions">
        {show === 'android'
          ? <button className="mini-action install-card__go" onClick={() => void install()}>Install</button>
          : <button className="mini-action install-card__go" onClick={notNow}>Got it</button>}
        {show === 'android' && <button className="mini-action" onClick={notNow}>Not now</button>}
        <button className="mini-action mini-action--quiet" onClick={never}>Don’t ask again</button>
      </div>
    </section>
  );
}
