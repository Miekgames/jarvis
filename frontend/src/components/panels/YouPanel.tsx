import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { AboutYou } from './AboutYou';

interface Item {
  id: string;
  kind: string;
  label: string;
  text: string;
  learned: string;
  corrected: boolean;
  evidence: string;
  confidence: number;
  muted: boolean;
  offer: string;
}

interface Source {
  key: string;
  label: string;
  what: string;
  learning: boolean;
  items: Item[];
}

interface Question {
  id: string;
  kind: string;
  noticed: string;
  ask: string;
  why: string;
  source: string;
}

interface Rule {
  id: string;
  says: string;
  kind: string;
  noticed: string;
  made_at: string;
}

interface Profile {
  sources: Source[];
  questions: Question[];
  rules: Rule[];
  said_no: number;
  deleted: number;
  cards: boolean;
  refreshed_at: string;
}

const when = (iso: string) => {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
};

/**
 * The You page: what you've told JARVIS about yourself (AboutYou, 2.0.3), then what it has noticed about how
 * you work (2.0 stage 10).
 *
 * Every item says where it came from, and each one can be corrected in your own
 * words or deleted for good. A whole kind of learning can be switched off, which
 * also forgets what it learned. Questions JARVIS asks once wait here too, and the
 * rules you said yes to can be undone from here.
 */
export function YouPanel() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [deleting, setDeleting] = useState('');
  const [turningOff, setTurningOff] = useState('');

  const load = useCallback(async () => {
    try {
      setProfile(await api.get<Profile>('/twin'));
      setProblem('');
    } catch (error) {
      setProblem(`Couldn't load the You page: ${(error as Error).message}`);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const run = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try {
      const result = await work();
      const message = (result as { message?: string } | undefined)?.message;
      setNote(message || done);
      await load();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : `That didn't work: ${(error as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  const lookAgain = () => run(async () => {
    const result = await api.post<{ learned: Record<string, number | null>; profile: Profile }>('/twin/refresh');
    const failed = Object.entries(result.learned).filter(([, n]) => n === null).map(([k]) => k);
    return { message: failed.length ? `Looked again. Couldn't read: ${failed.join(', ')}.` : 'Looked again.' };
  });

  const setLearning = (source: Source, on: boolean) => run(
    () => api.put('/twin/settings', { learning: { [source.key]: on } }),
    on ? `Learning from ${source.label.toLowerCase()} again.`
       : `Stopped learning from ${source.label.toLowerCase()}, and forgot what it learned.`,
  ).then(() => setTurningOff(''));

  if (!profile) {
    return (
      <div className="you-page">
        <AboutYou />
        <p className="empty">{problem || 'Loading…'}</p>
      </div>
    );
  }

  const anything = profile.sources.some((s) => s.items.length > 0);

  return (
    <div className="you-page">
      <AboutYou />
      <h3 className="you-page__noticed">What JARVIS has noticed by itself</h3>
      <p className="remote__hint">
        How you work, going by what you do here. It's learned and kept on this PC, and only a local model
        is ever told about it, never a cloud one. Correct anything that's wrong, or delete it for good.
      </p>
      <div className="row__actions">
        <button className="btn btn--small" disabled={busy} onClick={() => void lookAgain()}>
          {busy ? 'Working…' : 'Look again now'}
        </button>
        <span className="row__meta">
          {profile.refreshed_at ? `Last looked ${when(profile.refreshed_at)}` : 'Looks every few hours'}
        </span>
      </div>
      {problem && <p className="auto-error" role="alert">{problem}</p>}
      {note && <p className="auto-note" aria-live="polite">{note}</p>}

      {profile.questions.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Waiting for your answer</div>
          {profile.questions.map((question) => (
            <div className="row you-question" key={question.id}>
              <div className="you-item__text">{question.noticed}</div>
              <div className="you-question__ask">{question.ask}</div>
              <div className="row__meta">From {question.source.toLowerCase()}: {question.why}</div>
              <div className="row__actions">
                <button className="btn btn--small" disabled={busy}
                        onClick={() => void run(() => api.post(`/twin/questions/${question.id}`, { yes: true }))}>
                  Yes
                </button>
                <button className="btn btn--small" disabled={busy}
                        onClick={() => void run(() => api.post(`/twin/questions/${question.id}`, { yes: false }))}>
                  No
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {profile.rules.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Rules you said yes to</div>
          {profile.rules.map((rule) => (
            <div className="row" key={rule.id}>
              <div className="you-item__text">{rule.says}</div>
              {rule.noticed && <div className="row__meta">Because: {rule.noticed}</div>}
              <div className="row__actions">
                <button className="btn btn--small" disabled={busy}
                        onClick={() => void run(() => api.post(`/twin/rules/${rule.id}/undo`))}>
                  Undo
                </button>
                {rule.made_at && <span className="row__meta">Set up {when(rule.made_at)}</span>}
              </div>
            </div>
          ))}
        </div>
      )}

      {!anything && (
        <p className="empty">
          Nothing learned yet. It takes a few days of using the PC and JARVIS; things show up here as they're noticed.
        </p>
      )}

      {profile.sources.map((source) => (
        <div className="panel__section" key={source.key}>
          <div className="you-source__head">
            <div className="panel__section-title">{source.label}</div>
            <label className="plugin__switch" title={source.learning ? 'Switch off and forget' : 'Switch on'}>
              <button className={`switch ${source.learning ? 'switch--on' : ''}`} role="switch"
                      aria-checked={source.learning} aria-label={`Learn from ${source.label.toLowerCase()}`}
                      disabled={busy}
                      onClick={() => (source.learning ? setTurningOff(source.key) : void setLearning(source, true))} />
              <span>{source.learning ? 'Learning' : 'Off'}</span>
            </label>
          </div>
          <div className="row__meta">{source.what}</div>
          {turningOff === source.key && (
            <div className="you-confirm" role="alert">
              <span>Stop learning from {source.label.toLowerCase()} and forget what JARVIS learned from it?
                Rules you said yes to stay until you undo them.</span>
              <div className="row__actions">
                <button className="btn btn--small btn--danger" disabled={busy}
                        onClick={() => void setLearning(source, false)}>Turn off and forget</button>
                <button className="btn btn--small" disabled={busy} onClick={() => setTurningOff('')}>Keep it on</button>
              </div>
            </div>
          )}
          {source.learning && source.items.length === 0 && <div className="row__meta">Nothing noticed here yet.</div>}
          {source.items.map((item) => (
            <div className="row you-item" key={item.id}>
              <div className="you-item__label">{item.label}{item.corrected ? ' · your words' : ''}</div>
              {editing?.id === item.id ? (
                <div className="remote__row">
                  <input className="remote__input you-item__input" value={editing.text} maxLength={300}
                         aria-label="What's actually true"
                         onChange={(e) => setEditing({ id: item.id, text: e.target.value })} />
                  <button className="btn btn--small" disabled={busy || !editing.text.trim()}
                          onClick={() => void run(() => api.patch(`/twin/items/${item.id}`, { text: editing.text }),
                                                  'Corrected.').then(() => setEditing(null))}>
                    Save
                  </button>
                  <button className="btn btn--small" onClick={() => setEditing(null)}>Cancel</button>
                </div>
              ) : (
                <div className="you-item__text">{item.text}</div>
              )}
              {item.corrected && <div className="row__meta">JARVIS had learned: {item.learned}</div>}
              <div className="row__meta">Where it came from: {item.evidence}</div>
              {item.muted && (
                <div className="row__meta">
                  JARVIS stopped suggesting this on screen because you didn't use it.{' '}
                  <button className="mini-action" disabled={busy}
                          onClick={() => void run(() => api.post(`/twin/items/${item.id}/unmute`), 'It can be suggested again.')}>
                    Suggest it again
                  </button>
                </div>
              )}
              <div className="row__actions">
                {editing?.id !== item.id && (
                  <button className="btn btn--small" disabled={busy}
                          onClick={() => setEditing({ id: item.id, text: item.text })}>Correct</button>
                )}
                {item.corrected && (
                  <button className="btn btn--small" disabled={busy}
                          onClick={() => void run(() => api.patch(`/twin/items/${item.id}`, { text: '' }),
                                                  'Back to what JARVIS learned.')}>
                    Use what JARVIS learned
                  </button>
                )}
                {deleting === item.id ? (
                  <>
                    <button className="btn btn--small btn--danger" disabled={busy}
                            onClick={() => void run(() => api.del(`/twin/items/${item.id}`),
                                                    'Deleted. JARVIS won’t learn it again.').then(() => setDeleting(''))}>
                      Delete for good
                    </button>
                    <button className="btn btn--small" onClick={() => setDeleting('')}>Cancel</button>
                  </>
                ) : (
                  <button className="btn btn--small" disabled={busy} onClick={() => setDeleting(item.id)}>Delete</button>
                )}
              </div>
            </div>
          ))}
        </div>
      ))}

      <div className="panel__section">
        <div className="you-source__head">
          <div className="panel__section-title">Quiet cards</div>
          <label className="plugin__switch">
            <button className={`switch ${profile.cards ? 'switch--on' : ''}`} role="switch" aria-checked={profile.cards}
                    aria-label="Show quiet cards" disabled={busy}
                    onClick={() => void run(() => api.put('/twin/settings', { cards: !profile.cards }),
                                            profile.cards ? 'No more cards on the screen.' : 'Cards are back on.')} />
            <span>{profile.cards ? 'On' : 'Off'}</span>
          </label>
        </div>
        <div className="row__meta">
          Small cards on the JARVIS screen, like “Open Spotify? You usually open it around 9:00.” No sound and no
          notifications. One you keep ignoring stops showing.
        </div>
      </div>

      {(profile.deleted > 0 || profile.said_no > 0) && (
        <div className="panel__section">
          {profile.said_no > 0 && (
            <div className="row__meta">
              You said no to {profile.said_no} suggestion{profile.said_no === 1 ? '' : 's'}; JARVIS won't ask about
              {profile.said_no === 1 ? ' it' : ' them'} again.
            </div>
          )}
          {profile.deleted > 0 && (
            <div className="row__actions">
              <span className="row__meta">
                {profile.deleted} deleted item{profile.deleted === 1 ? '' : 's'} won't be learned again.
              </span>
              <button className="btn btn--small" disabled={busy}
                      onClick={() => void run(() => api.post('/twin/relearn'), 'JARVIS may learn those again.')}>
                Let JARVIS learn {profile.deleted === 1 ? 'it' : 'them'} again
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
