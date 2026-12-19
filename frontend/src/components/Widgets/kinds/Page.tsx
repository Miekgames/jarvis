import { useCallback, useEffect, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { useStore } from '../../../state/store';
import { said } from '../../../state/widgets';
import { PartView, type Page, type Part } from '../../panels/YourPagesPanel';

/** The page behind a widget, kept current with its panel and with what's said. */
function usePage(id: string) {
  const version = useStore((s) => s.customPagesVersion);
  const connected = useStore((s) => s.connected);
  const [page, setPage] = useState<Page | null>(null);
  const [problem, setProblem] = useState('');

  const load = useCallback(async () => {
    if (!id) return;
    try {
      setPage(await api.get<Page>(`/my-pages/${id}`));
      setProblem('');
    } catch (error) {
      setPage(null);
      setProblem(said(error));
    }
  }, [id]);
  useEffect(() => { void load(); }, [load, version, connected]);

  const act = async (part: Part, op: string, value?: unknown) => {
    try {
      setPage(await api.post<Page>(`/my-pages/${id}/change`, { part: part.id, op, value }));
      setProblem('');
    } catch (error) {
      setProblem(said(error));
    }
  };
  return { page, problem, act };
}

/** One of your pages: the same counters, numbers, checklists, logs and notes as in its panel. */
export function PageWidget({ widget }: KindProps) {
  const { page, problem, act } = usePage(String(widget.settings.page_id ?? ''));
  if (!page) return <p className="w-empty">{problem || 'Looking…'}{problem && ' Pick another in this widget’s settings (Edit widgets, then ⋯).'}</p>;
  return (
    <div className="w-page">
      {page.parts.map((part) => <div className="w-page__part" key={part.id}><PartView part={part} act={act} /></div>)}
      {problem && <div className="w-problem" role="alert">{problem}</div>}
    </div>
  );
}

/** A counter: the number, and the whole card is the button that adds to it. */
export function CounterWidget({ widget }: KindProps) {
  const { page, problem, act } = usePage(String(widget.settings.page_id ?? ''));
  const part = page?.parts.find((p) => p.kind === 'counter');
  if (!part) return <p className="w-empty">{problem || (page ? 'That page has no counter on it.' : 'Looking…')}</p>;
  const step = part.step ?? 1;
  return (
    <div className="w-counter">
      <button className="w-counter__add" onClick={() => void act(part, 'add')} aria-label={`Add ${step} to ${part.label}`}>
        <span className="w-counter__value">{part.value ?? 0}</span>
        <span className="w-counter__name">{widget.title}</span>
        <span className="w-counter__unit">
          {part.unit || (part.goal ? '' : `tap to add ${step}`)}{part.goal ? ` of ${part.goal}` : ''}{part.daily ? ' today' : ''}
        </span>
      </button>
      <button className="w-counter__less" disabled={!part.value} onClick={() => void act(part, 'subtract')}
              aria-label={`Take ${step} off ${part.label}`}>−{step}</button>
      {problem && <div className="w-problem" role="alert">{problem}</div>}
    </div>
  );
}
