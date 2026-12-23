import { useCallback, useEffect, useState } from 'react';

import { api } from '../lib/api';
import { onPhone, today } from '../lib/phone';
import { useStore } from '../state/store';

/** The morning card on the phone (3.0, idea 11): the morning brief as a card at the top, in the morning, until
 * "Got it" (for today, on this phone). A tap on the "Good morning" notification opens it at any hour. */
interface Card { morning: boolean; title: string; lines: { icon: string; text: string }[]; said: string }

const PUT_AWAY = 'jarvis.morning-card';      // the day it was put away
const TURNED_OFF = 'jarvis.morning-card-off';

export function MorningCard() {
  const sleeping = useStore((s) => s.sleeping);
  const [card, setCard] = useState<Card | null>(null);
  const [asked, setAsked] = useState(false);
  const [problem, setProblem] = useState('');

  const load = useCallback(async (anyHour: boolean) => {
    try {
      const got = await api.get<Card>('/phone/morning');
      if (got.morning || anyHour) setCard(got);
      setProblem('');
    } catch (error) {
      if (anyHour) setProblem(`Couldn't get your morning: ${(error as Error).message}`);
    }
  }, []);

  useEffect(() => {
    if (onPhone() && localStorage.getItem(TURNED_OFF) !== '1' && localStorage.getItem(PUT_AWAY) !== today()) {
      void load(false);
    }
    const open = () => { setAsked(true); void load(true); };
    window.addEventListener('jarvis:morning-card', open);
    return () => window.removeEventListener('jarvis:morning-card', open);
  }, [load]);

  if (sleeping || (!card && !problem)) return null;

  const putAway = () => {
    localStorage.setItem(PUT_AWAY, today());
    setCard(null);
    setProblem('');
    setAsked(false);
  };

  return (
    <section className="morning-card" aria-label="Your morning">
      {card && (
        <>
          <div className="morning-card__title">{card.title}</div>
          <ul className="morning-card__lines">
            {card.lines.map((line, i) => (
              <li key={i}>
                <span className="morning-card__icon" aria-hidden="true">{line.icon || '•'}</span>
                <span className="morning-card__text">{line.text}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {problem && <div className="morning-card__text">{problem}</div>}
      <div className="morning-card__actions">
        {card && (
          <button className="mini-action"
                  onClick={() => window.dispatchEvent(new CustomEvent('jarvis:speak', { detail: card.said }))}>
            Read it to me
          </button>
        )}
        <button className="mini-action" onClick={putAway}>Got it</button>
        {!asked && (
          <button className="mini-action mini-action--quiet"
                  onClick={() => { localStorage.setItem(TURNED_OFF, '1'); putAway(); }}>
            Don’t show it in the mornings
          </button>
        )}
      </div>
    </section>
  );
}
