import { useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * 3.0 personality styles, in Settings: four ready-made ways for JARVIS to talk. A style sets the tone, how formal,
 * how much humour, how long the answers are and emojis together (each can still be changed on its own below), and
 * "undo that" puts the last one back. The example line is a fixed one written for the style, not something the
 * model said. It changes how JARVIS talks, never what it may do.
 */
interface Style { key: string; label: string; blurb: string; example: string }
interface Info { styles: Style[]; current: string; summary: string }

export function PersonalityStyles({ personality }: { personality: Record<string, unknown> }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [busy, setBusy] = useState('');
  // What the last pick said, and the style it was about: hidden once the settings aren't that style any more.
  const [said, setSaid] = useState({ text: '', style: '' });
  const [problem, setProblem] = useState('');
  const seen = JSON.stringify(personality ?? {});

  useEffect(() => {
    api.get<Info>('/personality')
      .then((found) => { setInfo(found); setProblem(''); })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'The styles didn’t load.'));
  }, [seen]);

  const pick = async (key: string) => {
    setBusy(key);
    try {
      const done = await api.post<{ message: string; current: string; summary: string }>('/personality/style',
                                                                                          { style: key });
      setSaid({ text: done.message, style: done.current });
      setInfo((now) => (now ? { ...now, current: done.current, summary: done.summary } : now));
      setProblem('');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'The style wasn’t changed.');
    } finally {
      setBusy('');
    }
  };

  if (!info) return problem ? <p className="desk-settings__problem">{problem}</p> : null;
  const current = info.styles.find((style) => style.key === info.current);
  return (
    <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
      <div className="control__label" style={{ marginBottom: '0.4rem' }}>Style</div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
        {info.styles.map((style) => (
          <button key={style.key} className={`btn btn--small ${info.current === style.key ? 'btn--primary' : ''}`}
                  aria-pressed={info.current === style.key} disabled={!!busy} title={style.blurb}
                  onClick={() => void pick(style.key)}>
            {busy === style.key ? 'Changing…' : style.label}
          </button>
        ))}
      </div>
      <div className="control__help" style={{ marginTop: '0.45rem' }}>
        {current ? <>{current.blurb} For example: “{current.example}”</> : info.summary}
      </div>
      {said.text && said.style === info.current && (
        <div className="control__help" role="status" style={{ marginTop: '0.3rem' }}>{said.text}</div>
      )}
      {problem && <p className="desk-settings__problem">{problem}</p>}
    </div>
  );
}
