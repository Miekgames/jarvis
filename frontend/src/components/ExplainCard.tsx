import { useEffect, useMemo, useState } from 'react';

import { useStore } from '../state/store';

/** 3.0 (the owner's list 72): "explain this" with something highlighted on the PC. A small card shows what was
 *  highlighted and fills with JARVIS's explanation as it comes (the same words it says out loud). The text was
 *  read through UI Automation by the PC; nothing is kept once the card closes. */

interface Picked { app: string; title: string; text: string; at: number }

export function ExplainCard() {
  const [picked, setPicked] = useState<Picked | null>(null);
  const utterances = useStore((s) => s.utterances);

  useEffect(() => {
    const onExplain = (event: Event) => {
      const data = (event as CustomEvent).detail as Partial<Picked>;
      if (!data?.text) return;
      setPicked({ app: data.app ?? '', title: data.title ?? '', text: data.text, at: Date.now() });
    };
    window.addEventListener('jarvis:explain', onExplain);
    return () => window.removeEventListener('jarvis:explain', onExplain);
  }, []);

  useEffect(() => {                                   // gone after three minutes, like the other small cards
    if (!picked) return undefined;
    const timer = window.setTimeout(() => setPicked(null), 180_000);
    return () => window.clearTimeout(timer);
  }, [picked]);

  const answer = useMemo(() => {
    if (!picked) return null;
    return utterances.find((u) => u.role === 'jarvis' && u.ts >= picked.at - 3000 && u.text.trim()) ?? null;
  }, [picked, utterances]);

  if (!picked) return null;
  const code = /[{};=<>()]|^\s{2,}\S/m.test(picked.text);
  const shown = picked.text.length > 400 ? `${picked.text.slice(0, 399)}…` : picked.text;
  return (
    <section className="explain" aria-label="Explain this" aria-live="polite">
      <div className="vnote-card__head">
        <span className="vnote-card__title">You highlighted{picked.app ? ` in ${picked.app}` : ''}</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setPicked(null)}>×</button>
      </div>
      {code ? <pre className="explain__picked">{shown}</pre> : <blockquote className="explain__picked">{shown}</blockquote>}
      <p className="explain__answer">{answer ? answer.text : 'Thinking about it…'}</p>
    </section>
  );
}
