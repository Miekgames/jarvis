import { useCallback, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { whenText } from '../../../lib/widgets';
import { useStore } from '../../../state/store';
import { said } from '../../../state/widgets';
import { useFresh, useTick } from '../hooks';

interface Work { title: string; course: string; due: string; time: string }
interface Answer { ok: boolean; message?: string; connect?: boolean; due?: Work[]; days?: number }

/** School work that's due in the next days, out of the owner's email, the soonest first. Only ever read. */
export function DueWidget(_props: KindProps) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [problem, setProblem] = useState('');
  const setPanel = useStore((s) => s.setPanel);
  const panel = useStore((s) => s.panel);
  const now = new Date(useTick(true, 60_000));

  const load = useCallback(async () => {
    try {
      const got = await api.get<Answer>('/widgets/due');
      if (typeof got?.ok !== 'boolean') return;
      setAnswer(got);
      setProblem('');
    } catch (error) {
      setProblem(said(error));
    }
  }, []);
  useFresh(load, [], 10 * 60_000);

  const openMail = () => { if (panel !== 'email') setPanel('email'); };
  if (problem && !answer) return <p className="w-empty">{problem}</p>;
  if (!answer) return <p className="w-empty">Looking through your email…</p>;
  if (!answer.ok) {
    return (
      <div className="w-empty">
        <p>{answer.message}</p>
        {answer.connect && <button className="w-link" onClick={openMail}>Connect email</button>}
      </div>
    );
  }
  const list = (answer.due ?? []).filter((work) => new Date(`${work.due}T23:59:59`).getTime() > now.getTime());
  if (!list.length) return <p className="w-empty">Nothing found in your email for the next {answer.days ?? 7} days.</p>;
  return (
    <button className="w-events w-due" onClick={openMail} title="From your email. Open it to read more.">
      {list.slice(0, 8).map((work) => {
        const day = whenText(`${work.due}T00:00:00`, true, now);
        return (
          <span className={`w-event ${day === 'today' || day === 'tomorrow' ? 'w-event--near' : ''}`} key={`${work.title}-${work.due}`}>
            <span className="w-event__when">{work.time ? whenText(`${work.due}T${work.time}:00`, false, now) : day}</span>
            <span className="w-event__title">{work.title}</span>
            {work.course && <span className="w-event__where">{work.course}</span>}
          </span>
        );
      })}
    </button>
  );
}
