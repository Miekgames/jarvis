import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../../lib/api';
import { useStore } from '../../state/store';
import { MyTeams } from './MyTeams';

interface Question {
  key: string;
  label: string;
  ask: string;
  used_for: string;
  example: string;
  choices: { value: string; label: string }[];
  answer: string;
  shown: string;
  skipped: boolean;
}

interface More { id: string; question: string; answer: string }

interface Opens {
  items: { kind: 'app' | 'site'; name: string; url?: string }[];
  missing: string[];
  when: string;
  automation: boolean;
}

interface About {
  questions: Question[];
  left: string[];
  next: string;
  answered: number;
  started: boolean;
  more: More[];
  next_more: string;
  opens: Opens;
  online: boolean;
  share_online: boolean;
  now_and_then: boolean;
}

/** The ones people answer in a sentence or two. */
const LONG = new Set(['days', 'people', 'goals', 'anything', 'interests', 'food']);

/**
 * Getting to know you (2.0.3), at the top of the You page: one question at a time, what you've told JARVIS and
 * what each thing is used for, and a switch for everything it does with it. The same questions can be answered
 * by talking ("get to know me"); both write to the same place.
 */
export function AboutYou() {
  const [about, setAbout] = useState<About | null>(null);
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState('');          // a question picked from the list, instead of the next one
  const [going, setGoing] = useState(false);         // they've just answered one: the next box is ready to type in
  const [deleting, setDeleting] = useState('');
  const [changing, setChanging] = useState<{ id: string; text: string } | null>(null);
  const top = useRef<HTMLDivElement>(null);
  const version = useStore((s) => s.aboutVersion);
  const send = useStore((s) => s.send);
  const setPanel = useStore((s) => s.setPanel);

  const load = useCallback(async () => {
    try {
      setAbout(await api.get<About>('/about-you'));
    } catch (error) {
      setProblem(`Couldn't load your answers: ${(error as Error).message}`);
    }
  }, []);
  useEffect(() => { void load(); }, [load, version]);

  /** Runs one change; what JARVIS says about it goes under the question. False when it didn't work. */
  const run = async (work: () => Promise<{ about?: About; message?: string; says?: string }>, done = ''): Promise<boolean> => {
    setBusy(true);
    setProblem('');
    setNote('');
    try {
      const result = await work();
      if (result.about) setAbout(result.about);
      setNote(result.says || result.message || done);
      return true;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!about) return problem ? <p className="auto-error" role="alert">{problem}</p> : <p className="empty">Loading…</p>;

  const find = (key: string) => about.questions.find((q) => q.key === key);
  const current = find(asking) ?? find(about.next);
  const answered = about.questions.filter((q) => q.answer);
  const skipped = about.questions.filter((q) => q.skipped && !q.answer && q.key !== current?.key);
  const handled = about.questions.length - about.left.length;

  const answer = async (question: Question, text: string) => {
    let again = false;
    const ok = await run(async () => {
      const result = await api.post<{ says: string; again: boolean; about: About }>('/about-you/answers', { key: question.key, text });
      again = result.again;
      return result;
    });
    if (ok) { setAsking(again ? question.key : ''); setGoing(true); }
    return ok;
  };

  /** One from the list, in the question box at the top. */
  const open = (key: string) => {
    setAsking(key);
    setNote('');
    setProblem('');
    top.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <div className="about" ref={top}>
      <div className="panel__section">
        <div className="you-source__head">
          <div className="panel__section-title">Getting to know you</div>
          <span className="row__meta">{handled} of {about.questions.length}</span>
        </div>
        <div className="about__bar" role="progressbar" aria-label="Questions done" aria-valuemin={0}
             aria-valuemax={about.questions.length} aria-valuenow={handled}>
          <span style={{ width: `${(handled / about.questions.length) * 100}%` }} />
        </div>
        {!about.started && (
          <p className="remote__hint">
            A few quick questions so JARVIS can fit your day. Skip any you like. Your answers are kept encrypted on
            this PC, and you can change or delete each one.
          </p>
        )}

        {note && <p className="auto-note" aria-live="polite">{note}</p>}
        {problem && <p className="auto-error" role="alert">{problem}</p>}

        {current ? (
          <AskOne key={current.key} question={current} busy={busy} picked={!!asking} ready={going || !!asking}
                  onAnswer={(text) => answer(current, text)}
                  onSkip={() => (asking && current.answer
                    ? setAsking('')
                    : void run(() => api.post(`/about-you/answers/${current.key}/skip`)).then((ok) => ok && setAsking('')))} />
        ) : (
          <AskMore question={about.next_more} busy={busy} run={run} />
        )}

        {about.left.length > 0 && (
          <div className="row__meta">
            Rather talk?{' '}
            <button className="mini-action" disabled={busy}
                    onClick={() => { setPanel(null); void send('get to know me'); }}>Ask me in the chat</button>
          </div>
        )}
      </div>

      {answered.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">What you’ve told me</div>
          {answered.map((question) => (
            <div className="row about__row" key={question.key}>
              <div className="about__head">
                <div className="you-item__label">{question.label}</div>
                <div className="about__acts">
                  {deleting === question.key ? (
                    <>
                      <button className="mini-action mini-action--danger" disabled={busy}
                              onClick={() => void run(() => api.del(`/about-you/answers/${question.key}`)).then(() => setDeleting(''))}>
                        Delete it
                      </button>
                      <button className="mini-action" onClick={() => setDeleting('')}>Keep it</button>
                    </>
                  ) : (
                    <>
                      <button className="mini-action" disabled={busy} aria-label={`Change: ${question.label}`} onClick={() => open(question.key)}>Change</button>
                      <button className="mini-action" disabled={busy} aria-label={`Delete: ${question.label}`}
                              onClick={() => setDeleting(question.key)}>Delete</button>
                    </>
                  )}
                </div>
              </div>
              <div className="you-item__text about__said">{question.shown}</div>
              <div className="row__meta">{question.used_for}</div>
              {question.key === 'opens' && <OpensNow opens={about.opens} busy={busy} run={run} />}
            </div>
          ))}
          {about.more.map((item) => (
            <div className="row about__row" key={item.id}>
              <div className="about__head">
                <div className="row__meta">{item.question}</div>
                {changing?.id !== item.id && (
                  <div className="about__acts">
                    <button className="mini-action" disabled={busy} aria-label={`Change: ${item.question}`}
                            onClick={() => setChanging({ id: item.id, text: item.answer })}>Change</button>
                    <button className="mini-action" disabled={busy} aria-label={`Delete: ${item.question}`}
                            onClick={() => void run(() => api.patch(`/about-you/more/${item.id}`, { text: '' }), 'Deleted.')}>Delete</button>
                  </div>
                )}
              </div>
              {changing?.id === item.id ? (
                <form className="remote__row" onSubmit={(event) => {
                  event.preventDefault();
                  void run(() => api.patch(`/about-you/more/${item.id}`, { text: changing.text }), 'Changed.')
                    .then((ok) => ok && setChanging(null));
                }}>
                  <input className="remote__input you-item__input" value={changing.text} maxLength={1000} autoFocus
                         aria-label={item.question} onChange={(e) => setChanging({ id: item.id, text: e.target.value })} />
                  <button className="btn btn--small" type="submit" disabled={busy || !changing.text.trim()}>Save</button>
                  <button className="btn btn--small" type="button" onClick={() => setChanging(null)}>Cancel</button>
                </form>
              ) : (
                <div className="you-item__text about__said">{item.answer}</div>
              )}
            </div>
          ))}
        </div>
      )}

      {skipped.length > 0 && (
        <div className="about__skipped">
          <span className="row__meta">Skipped:</span>
          {skipped.map((question) => (
            <button key={question.key} className="about__chip" disabled={busy}
                    onClick={() => open(question.key)}>{question.label}</button>
          ))}
        </div>
      )}

      <MyTeams />

      {about.started && (
        <div className="panel__section">
          <div className="you-source__head">
            <div className="panel__section-title">Ask me something now and then</div>
            <label className="plugin__switch">
              <button className={`switch ${about.now_and_then ? 'switch--on' : ''}`} role="switch" aria-checked={about.now_and_then}
                      aria-label="Ask me something now and then" disabled={busy}
                      onClick={() => void run(() => api.put('/about-you/settings', { now_and_then: !about.now_and_then }),
                                              about.now_and_then ? 'No more questions on the screen.' : 'One small question a day at most.')} />
              <span>{about.now_and_then ? 'On' : 'Off'}</span>
            </label>
          </div>
          <div className="row__meta">One small question a day at most, on the JARVIS screen. No sound, no notification.</div>

          {(about.online || about.share_online) && (
            <>
              <div className="you-source__head about__gap">
                <div className="panel__section-title">Let the online AI use this</div>
                <label className="plugin__switch">
                  <button className={`switch ${about.share_online ? 'switch--on' : ''}`} role="switch" aria-checked={about.share_online}
                          aria-label="Let the online AI use this" disabled={busy}
                          onClick={() => void run(() => api.put('/about-you/settings', { share_online: !about.share_online }),
                                                  about.share_online ? 'Your answers stay on this PC.' : 'The online AI is told what you’ve told me.')} />
                  <span>{about.share_online ? 'On' : 'Off'}</span>
                </label>
              </div>
              <div className="row__meta">
                Your answers come from an online AI. Off: it isn’t told any of this. On: your answers are sent to it with
                your messages, so its replies fit you.
              </div>
            </>
          )}

          <div className="row__actions about__gap">
            {deleting === 'everything' ? (
              <>
                <button className="btn btn--small btn--danger" disabled={busy}
                        onClick={() => void run(() => api.del('/about-you')).then(() => { setDeleting(''); setAsking(''); })}>
                  Forget all of it
                </button>
                <button className="btn btn--small" onClick={() => setDeleting('')}>Keep it</button>
                <span className="row__meta">Deletes every answer above and undoes what they set up.</span>
              </>
            ) : (
              <button className="btn btn--small" disabled={busy} onClick={() => setDeleting('everything')}>Forget everything I told you</button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

const lower = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/** One question: a box, its choices as buttons, and (for what you open first) the apps you really use. */
function AskOne({ question, busy, picked, ready, onAnswer, onSkip }: {
  question: Question;
  busy: boolean;
  picked: boolean;
  ready: boolean;
  onAnswer: (text: string) => Promise<boolean>;
  onSkip: () => void;
}) {
  const typed = question.choices.some((c) => c.value === question.answer) || question.answer === 'none' ? '' : question.answer;
  const [text, setText] = useState(typed);
  const [apps, setApps] = useState<string[]>([]);
  const box = useRef<HTMLInputElement & HTMLTextAreaElement>(null);

  useEffect(() => {
    if (ready) box.current?.focus({ preventScroll: !picked });
    if (question.key !== 'opens') return;
    let gone = false;
    api.get<{ apps: string[] }>('/about-you/often-open').then((r) => { if (!gone) setApps(r.apps ?? []); }).catch(() => undefined);
    return () => { gone = true; };
  }, [question.key, picked, ready]);

  // Choices only, no box: "how do you like your answers", "when should I open them" also takes a time.
  const onlyChoices = question.key === 'style';
  const listed = text.split(',').map((t) => t.trim()).filter(Boolean);
  const has = (app: string) => listed.some((t) => t.toLowerCase() === app.toLowerCase());
  const toggle = (app: string) => setText((has(app) ? listed.filter((t) => t.toLowerCase() !== app.toLowerCase()) : [...listed, app]).join(', '));

  const save = () => { if (text.trim() && !busy) void onAnswer(text.trim()).then((ok) => { if (ok) setText(''); }); };

  const boxProps = {
    ref: box, value: text, maxLength: 1000, 'aria-label': question.ask, className: 'text-input about__box',
    placeholder: question.key === 'opens_when' ? 'or a time, e.g. 8:15' : question.example ? `e.g. ${question.example}` : '',
    onChange: (event: { target: { value: string } }) => setText(event.target.value),
  };

  return (
    <form className="about__ask" onSubmit={(event) => { event.preventDefault(); save(); }}>
      <div className="about__question">{question.ask}</div>
      {question.choices.length > 0 && (
        <div className="about__choices">
          {question.choices.map((choice) => (
            <button key={choice.value} type="button" disabled={busy} aria-pressed={question.answer === choice.value}
                    className={`about__chip ${question.answer === choice.value ? 'about__chip--on' : ''}`}
                    onClick={() => void onAnswer(choice.value)}>{choice.label}</button>
          ))}
        </div>
      )}
      {apps.length > 0 && (
        <div className="about__choices" role="group" aria-label="Apps you use a lot">
          {apps.map((app) => (
            <button key={app} type="button" disabled={busy} aria-pressed={has(app)}
                    className={`about__chip ${has(app) ? 'about__chip--on' : ''}`} onClick={() => toggle(app)}>{app}</button>
          ))}
        </div>
      )}
      {!onlyChoices && (LONG.has(question.key) ? <textarea rows={2} {...boxProps} onKeyDown={(event) => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); save(); }
      }} /> : <input type="text" {...boxProps} />)}
      <div className="row__meta">Used for: {lower(question.used_for)}</div>
      <div className="row__actions">
        {!onlyChoices && <button className="btn btn--small btn--primary" type="submit" disabled={busy || !text.trim()}>{busy ? 'Saving…' : 'Save'}</button>}
        <button className="btn btn--small" type="button" disabled={busy} onClick={onSkip}>{picked && question.answer ? 'Cancel' : 'Skip'}</button>
      </div>
    </form>
  );
}

/** After the main ones: a small follow-up, when they ask for it. */
function AskMore({ question, busy, run }: {
  question: string;
  busy: boolean;
  run: (work: () => Promise<{ about?: About; message?: string }>, done?: string) => Promise<boolean>;
}) {
  const [asked, setAsked] = useState(question);
  const [text, setText] = useState('');
  useEffect(() => { setAsked(question); }, [question]);

  const another = () => run(async () => {
    const result = await api.post<{ question: string }>('/about-you/more');
    setAsked(result.question);
    return { message: result.question ? '' : 'I’ve run out of questions for now.' };
  });

  if (!asked) {
    return (
      <div className="row__actions">
        <span className="you-item__text">That’s the main things. Tell me anything new whenever you like.</span>
        <button className="btn btn--small" disabled={busy} onClick={() => void another()}>{busy ? 'Thinking…' : 'Ask me something'}</button>
      </div>
    );
  }
  return (
    <form className="about__ask" onSubmit={(event) => {
      event.preventDefault();
      void run(() => api.post('/about-you/more/answer', { question: asked, text })).then((ok) => { if (ok) { setText(''); setAsked(''); } });
    }}>
      <div className="about__question">{asked}</div>
      <input type="text" className="text-input about__box" value={text} maxLength={1000} aria-label={asked}
             onChange={(event) => setText(event.target.value)} />
      <div className="row__actions">
        <button className="btn btn--small btn--primary" type="submit" disabled={busy || !text.trim()}>Save</button>
        <button className="btn btn--small" type="button" disabled={busy}
                onClick={() => void run(() => api.post('/about-you/more/pass', { question: asked }), 'I won’t ask that again.').then((ok) => ok && setAsked(''))}>
          Not that one
        </button>
      </div>
    </form>
  );
}

/** What gets opened, and when; with a button that does it now, on the PC. */
function OpensNow({ opens, busy, run }: {
  opens: Opens;
  busy: boolean;
  run: (work: () => Promise<{ message?: string }>, done?: string) => Promise<boolean>;
}) {
  if (!opens.items.length) return null;
  const when = opens.when === 'first' ? 'the first time you’re at the PC each day'
    : opens.when && opens.when !== 'asked' ? `at ${opens.when} each day` : 'when you say “start my day”';
  return (
    <>
      <div className="row__meta">Opens {when}.{opens.missing.length > 0 && ` Not found on this PC: ${opens.missing.join(', ')}.`}</div>
      <div className="row__actions">
        <button className="btn btn--small" disabled={busy}
                onClick={() => void run(() => api.post('/about-you/open-now'), 'Opened.')}>Open them now on the PC</button>
      </div>
    </>
  );
}
