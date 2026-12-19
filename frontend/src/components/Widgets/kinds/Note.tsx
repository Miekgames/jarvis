import { useEffect, useRef, useState } from 'react';

import type { KindProps } from '.';
import { said, useWidgets } from '../../../state/widgets';

const SAVE_AFTER_MS = 700;

/** A note to type in. It's kept a moment after you stop typing, and shows on every screen. */
export function NoteWidget({ widget }: KindProps) {
  const change = useWidgets((s) => s.change);
  const kept = String(widget.settings.text ?? '');
  const [text, setText] = useState(kept);
  const [problem, setProblem] = useState('');
  const typing = useRef(false);
  const timer = useRef(0);
  const latest = useRef(text);
  latest.current = text;

  // What another screen wrote shows here, but never over what's being typed.
  useEffect(() => { if (!typing.current) setText(kept); }, [kept]);

  const save = async () => {
    window.clearTimeout(timer.current);
    timer.current = 0;
    const sent = latest.current;
    try {
      await change(widget.id, { settings: { text: sent } });
      setProblem('');
      if (latest.current === sent) typing.current = false;
    } catch (error) {
      setProblem(`Not saved: ${said(error)}`);
    }
  };
  const saveRef = useRef(save);
  saveRef.current = save;
  // Leaving the page or taking the card off mid-sentence still keeps it.
  useEffect(() => () => { if (timer.current) void saveRef.current(); }, []);

  return (
    <div className="w-note">
      <textarea value={text} placeholder="Type a note" aria-label={widget.title} spellCheck
                onChange={(event) => {
                  typing.current = true;
                  setText(event.target.value);
                  window.clearTimeout(timer.current);
                  timer.current = window.setTimeout(() => void saveRef.current(), SAVE_AFTER_MS);
                }}
                onBlur={() => { if (timer.current) void saveRef.current(); }} />
      {problem && <div className="w-problem" role="alert">{problem}</div>}
    </div>
  );
}
