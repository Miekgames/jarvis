import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../lib/api';
import { useNotice } from '../lib/opening';
import { useStore } from '../state/store';

interface Card {
  id: string;
  kind: 'app' | 'command';
  title: string;
  body: string;
  why: string;
  command: string;
  confidence: number;
}

interface Question {
  id: string;
  noticed: string;
  ask: string;
  why: string;
  source: string;
}

const EVERY = 5 * 60 * 1000;

/**
 * The digital twin's quiet card (2.0 stage 10): a guess at what you'll want
 * now ("Open Spotify? You usually open it around 9:00"), or the one question it
 * asks once ("want me to do that for you?"). No sound, no notification: it sits
 * where proactive suggestions sit, only when there isn't one already, one card
 * at a time. Tapping a card runs it through the normal conversation, so
 * permissions and confirmations still apply.
 */
export function TwinCard() {
  const [cards, setCards] = useState<Card[]>([]);
  const [question, setQuestion] = useState<Question | null>(null);
  const [showWhy, setShowWhy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');

  const send = useStore((s) => s.send);
  const notice = useNotice<HTMLDivElement>();

  const load = useCallback(async () => {
    try {
      const result = await api.get<{ cards: Card[]; question: Question | null }>('/twin/cards');
      setCards(result.cards ?? []);
      setQuestion(result.question ?? null);
    } catch { /* transient: try again next time */ }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, EVERY);
    const onVisible = () => { if (!document.hidden) void load(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisible); };
  }, [load]);

  useEffect(() => {
    if (!said) return undefined;
    const timer = window.setTimeout(() => setSaid(''), 7000);
    return () => window.clearTimeout(timer);
  }, [said]);

  const answerCard = async (card: Card, used: boolean) => {
    setBusy(true);
    setShowWhy(false);
    setCards((current) => current.filter((c) => c.id !== card.id));
    try {
      await api.post(`/twin/cards/${card.id}`, { answer: used ? 'used' : 'dismissed' });
    } catch { /* the card is gone either way; the next look sorts it out */ }
    setBusy(false);
    if (used) void send(card.command, 'suggestion');
  };

  const answerQuestion = async (yes: boolean) => {
    if (!question) return;
    setBusy(true);
    setShowWhy(false);
    try {
      const result = await api.post<{ message: string }>(`/twin/questions/${question.id}`, { yes });
      setSaid(result.message);
      setQuestion(null);
    } catch (error) {
      setSaid(error instanceof ApiError ? error.message : `That didn't work: ${(error as Error).message}`);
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

  const card = cards[0];
  if (card) {
    return (
      <div className="suggestion twin-card" role="status" key={card.id} ref={notice}>
        <div className="suggestion__kind">Usually around now</div>
        <div className="suggestion__title">{card.title}</div>
        <div className="suggestion__body">{card.body}</div>
        {showWhy && <div className="suggestion__reason">{card.why}</div>}
        <div className="suggestion__actions">
          <button className="mini-action" disabled={busy} onClick={() => void answerCard(card, true)}>Yes</button>
          <button className="mini-action" disabled={busy} onClick={() => void answerCard(card, false)}>Not now</button>
          <button className="mini-action" onClick={() => setShowWhy(!showWhy)}>{showWhy ? 'Hide why' : 'Why?'}</button>
          {cards.length > 1 && <span className="row__meta">+{cards.length - 1} more</span>}
        </div>
      </div>
    );
  }

  if (question) {
    return (
      <div className="suggestion twin-card" role="status" key={question.id} ref={notice}>
        <div className="suggestion__kind">I noticed</div>
        <div className="suggestion__title">{question.noticed}</div>
        <div className="suggestion__body">{question.ask}</div>
        {showWhy && <div className="suggestion__reason">From {question.source.toLowerCase()}: {question.why}</div>}
        <div className="suggestion__actions">
          <button className="mini-action" disabled={busy} onClick={() => void answerQuestion(true)}>Yes</button>
          <button className="mini-action" disabled={busy} onClick={() => void answerQuestion(false)}>No</button>
          <button className="mini-action" onClick={() => setShowWhy(!showWhy)}>{showWhy ? 'Hide why' : 'Why?'}</button>
        </div>
      </div>
    );
  }

  return null;
}
