import { useEffect, useState } from 'react';

import { api } from '../lib/api';
import { onPhone } from '../lib/phone';
import { useStore } from '../state/store';

/** Quick buttons on the phone (3.0, idea 12): the owner's own one-tap phrases above the message bar. A tap sends
 * it as if typed; one ending in "…" goes into the bar to be finished. ✎ edits the row (saved on JARVIS, so every
 * phone has the same buttons). */
interface Button { label: string; say: string; fill?: boolean }

export function QuickButtons() {
  const sleeping = useStore((s) => s.sleeping);
  const cameraOn = useStore((s) => s.cameraOn);
  const send = useStore((s) => s.send);
  const [buttons, setButtons] = useState<Button[] | null>(null);
  const [editing, setEditing] = useState<Button[] | null>(null);
  const [problem, setProblem] = useState('');
  const [phone] = useState(onPhone);

  useEffect(() => {
    if (!phone) return;
    api.get<{ buttons: Button[] }>('/phone/buttons').then((got) => setButtons(got.buttons)).catch(() => undefined);
  }, [phone]);

  if (!phone || sleeping || cameraOn || !buttons) return null;

  const tap = (button: Button) => {
    if (button.fill) {
      const start = button.say.replace(/(…|\.\.\.)\s*$/, '').replace(/\s*$/, ' ');
      window.dispatchEvent(new CustomEvent('jarvis:compose', { detail: start }));
    } else {
      void send(button.say);
    }
  };

  const save = async () => {
    if (!editing) return;
    try {
      const got = await api.put<{ buttons: Button[] }>('/phone/buttons', { buttons: editing });
      setButtons(got.buttons);
      setEditing(null);
      setProblem('');
    } catch (error) {
      setProblem((error as Error).message);
    }
  };

  if (editing) {
    const change = (i: number, part: Partial<Button>) =>
      setEditing(editing.map((b, j) => (j === i ? { ...b, ...part } : b)));
    return (
      <section className="quick-edit" aria-label="Edit the quick buttons">
        <div className="quick-edit__title">Quick buttons</div>
        {editing.map((button, i) => (
          <div className="quick-edit__row" key={i}>
            <input className="text-input" value={button.label} maxLength={24} placeholder="Name"
                   aria-label={`Name of button ${i + 1}`} onChange={(e) => change(i, { label: e.target.value })} />
            <input className="text-input" value={button.say} maxLength={200} placeholder="What it says"
                   aria-label={`What button ${i + 1} says`} onChange={(e) => change(i, { say: e.target.value })} />
            <button className="mini-action mini-action--danger" aria-label={`Remove ${button.label || 'this button'}`}
                    onClick={() => setEditing(editing.filter((_, j) => j !== i))}>×</button>
          </div>
        ))}
        <div className="quick-edit__help">End it with “…” to finish it in the message bar instead of sending it.</div>
        {problem && <div className="quick-edit__help">{problem}</div>}
        <div className="quick-edit__actions">
          {editing.length < 8 && (
            <button className="mini-action" onClick={() => setEditing([...editing, { label: '', say: '' }])}>Add one</button>
          )}
          <button className="mini-action" onClick={() => void save()}>Save</button>
          <button className="mini-action" onClick={() => { setEditing(null); setProblem(''); }}>Cancel</button>
        </div>
      </section>
    );
  }

  return (
    <nav className="quick-buttons" aria-label="Quick buttons">
      {buttons.map((button, i) => (
        <button key={i} className="quick-buttons__one" onClick={() => tap(button)} title={button.say}>
          {button.label}
        </button>
      ))}
      <button className="quick-buttons__one quick-buttons__edit" aria-label="Edit the quick buttons"
              onClick={() => setEditing(buttons.map(({ label, say }) => ({ label, say })))}>✎</button>
    </nav>
  );
}
