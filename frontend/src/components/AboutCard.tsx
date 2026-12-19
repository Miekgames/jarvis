import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import { useNotice } from '../lib/opening';
import { useStore } from '../state/store';
import { TwinCard } from './TwinCard';

interface Card {
  kind: 'start' | 'continue' | 'question' | '';
  title: string;
  body: string;
}

const EVERY = 10 * 60 * 1000;

/**
 * Getting to know you, as one small card (2.0.3): an offer to start or carry on, which opens the You page, or
 * once that's done a single question a day. It sits where suggestions sit, makes no sound, and "No thanks" is
 * for good. With nothing to ask, the digital twin's card has the spot.
 */
export function AboutCard() {
  const [card, setCard] = useState<Card | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');
  const version = useStore((s) => s.aboutVersion);
  const panel = useStore((s) => s.panel);
  const setPanel = useStore((s) => s.setPanel);
  const notice = useNotice<HTMLDivElement>();
  const asked = useNotice<HTMLFormElement>();

  const load = useCallback(async () => {
    try { setCard(await api.get<Card>('/about-you/card')); } catch { setCard(null); }
  }, []);
  useEffect(() => {
    void load();
    const look = () => { if (!document.hidden) void load(); };
    const timer = window.setInterval(look, EVERY);
    document.addEventListener('visibilitychange', look);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', look); };
  }, [load, version]);

  useEffect(() => {
    if (!said) return undefined;
    const timer = window.setTimeout(() => setSaid(''), 6000);
    return () => window.clearTimeout(timer);
  }, [said]);

  const run = async (work: () => Promise<{ message?: string } | unknown>, done = '') => {
    setBusy(true);
    try {
      const result = await work();
      setCard(null);
      setText('');
      setSaid((result as { message?: string })?.message || done);
    } catch (error) {
      setSaid((error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (said) {
    return (
      <div className="suggestion twin-card" role="status">
        <div className="suggestion__kind">You</div>
        <div className="suggestion__body">{said}</div>
      </div>
    );
  }
  if (!card?.kind) return <TwinCard />;
  if (panel === 'you') return null;                 // they're already there

  if (card.kind === 'question') {
    return (
      <form className="suggestion twin-card" key={card.title} ref={asked} onSubmit={(event) => {
        event.preventDefault();
        if (text.trim()) void run(() => api.post('/about-you/more/answer', { question: card.title, text: text.trim() }), 'Good to know.');
      }}>
        <div className="suggestion__kind">Getting to know you</div>
        <div className="suggestion__title">{card.title}</div>
        <input type="text" className="text-input about-card__box" value={text} maxLength={1000} aria-label={card.title}
               onChange={(event) => setText(event.target.value)} />
        <div className="suggestion__actions">
          <button className="mini-action" type="submit" disabled={busy || !text.trim()}>Answer</button>
          <button className="mini-action" type="button" disabled={busy}
                  onClick={() => void run(() => api.post('/about-you/more/pass', { question: card.title }))}>Skip</button>
          <button className="mini-action" type="button" disabled={busy}
                  onClick={() => void run(() => api.put('/about-you/settings', { now_and_then: false }),
                                          'I’ll stop asking. You can switch it back on on the You page.')}>Stop asking</button>
        </div>
      </form>
    );
  }

  return (
    <div className="suggestion twin-card" role="status" key={card.title} ref={notice}>
      <div className="suggestion__kind">Getting to know you</div>
      <div className="suggestion__title">{card.title}</div>
      <div className="suggestion__body">{card.body}</div>
      <div className="suggestion__actions">
        <button className="mini-action" disabled={busy} onClick={() => setPanel('you')}>{card.kind === 'start' ? 'Let’s go' : 'Carry on'}</button>
        <button className="mini-action" disabled={busy} onClick={() => void run(() => api.post('/about-you/card', { answer: 'later' }))}>Later</button>
        <button className="mini-action" disabled={busy}
                onClick={() => void run(() => api.post('/about-you/card', { answer: 'no' }), 'Okay. It’s on the You page if you change your mind.')}>No thanks</button>
      </div>
    </div>
  );
}
