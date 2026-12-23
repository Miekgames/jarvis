import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { facts, problem, Pull, Role, shortName, SwitcherView, useSwitcher } from '../ModelSwitch';

/**
 * AI status and models (2.0 Command Center): what's loaded on the graphics
 * card, which model does which kind of work, and a picker for each.
 *
 * The owner's answer (2026-12-05): see and pick. A pick here is the owner's
 * decision; nothing switches on its own. Only installed models are offered.
 * The one download here is the coding model (2.4): it asks first, says how big
 * it is, and shows how far it has got. Removing stays out of this screen.
 */
interface Route {
  purpose: string;
  label: string;
  model: string;
  how: string;
  default?: string;
  installed?: boolean;
  /** Who answers when this one isn't installed: "the science model (deepseek-r1:latest)". */
  instead?: string;
}

interface Loaded {
  model: string;
  vram_gb: number;
  size_gb: number;
}

interface View {
  ollama: boolean;
  running: boolean;
  order: string[];
  routing: Route[];
  specialists: Route[];
  installed: string[];
  loaded: Loaded[];
}

function message(exc: unknown): string {
  return exc instanceof ApiError ? exc.message : (exc as Error).message;
}

function Picker({ route, installed, busy, onPick, automatic }: {
  route: Route; installed: string[]; busy: boolean; automatic: string;
  onPick: (purpose: string, model: string) => void;
}) {
  const options = installed.includes(route.model) || !route.model ? installed : [route.model, ...installed];
  return (
    <div className="control">
      <div>
        <div className="control__label">{route.label}</div>
        <div className={`control__help ${route.installed === false ? 'control__help--bad' : ''}`}>
          {route.installed === false
            ? `${shortName(route.model)} isn't installed, so ${route.instead ?? 'the main model'} answers instead.`
            : route.how}
        </div>
      </div>
      <select className="models__pick" value={route.how === 'automatic' || route.how === 'built in' ? '' : route.model}
              disabled={busy} aria-label={`Model for ${route.label}`}
              onChange={(event) => onPick(route.purpose, event.target.value)}>
        <option value="">{automatic}</option>
        {options.map((name) => <option key={name} value={name}>{shortName(name)}</option>)}
      </select>
    </div>
  );
}

interface Tried {
  model: string;
  answer: string;
  tok_s: number | null;
  load_s: number;
  seconds: number;
}

const JOB: Record<string, string> = {
  talking: 'Talking to you', coding: 'Writing code', pictures: 'Pictures', health: 'Health questions',
  maths: 'Maths questions', physics: 'Physics questions', engineering: 'Engineering questions',
  science: 'Science questions',
};

/** Every installed model: switch the two big jobs to it, or time it on this PC. */
export function SwitchModels() {
  const { view, setView, error, setError } = useSwitcher();
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [tried, setTried] = useState<Record<string, Tried>>({});

  const load = useCallback(() => window.dispatchEvent(new Event('jarvis:models')), []);

  if (error && !view) return <div className="panel__section"><div className="control__help control__help--bad">{error}</div></div>;
  if (!view || !view.ollama || !view.running) return null;

  const pick = async (role: Role, model: string) => {
    setBusy(`${role}:${model}`);
    setNote('');
    setError('');
    try {
      const result = await api.put<{ message: string; switcher: SwitcherView }>('/models/switch', { role, model });
      setView(result.switcher);
      setNote(result.message);
    } catch (exc) {
      setError(problem(exc));
    } finally {
      setBusy('');
    }
  };

  const tryIt = async (model: string) => {
    setBusy(`try:${model}`);
    setNote('');
    setError('');
    try {
      const result = await api.post<Tried & { switcher: SwitcherView }>('/models/try', { model });
      setView(result.switcher);
      setTried((was) => ({ ...was, [model]: result }));
    } catch (exc) {
      setError(problem(exc));
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Switch models</div>
      <div className="control__help">
        Talking to you: <strong>{shortName(view.talking)}</strong> ({view.talking_how}). Writing code:{' '}
        <strong>{shortName(view.coding)}</strong> ({view.coding_how}). Speeds are measured on this PC, from real
        replies or from Try it, which asks one short question and then gives the graphics card back.
      </div>
      {note && <div className="control__help" role="status">{note}</div>}
      {error && <div className="control__help control__help--bad" role="alert">{error}</div>}
      <CodingDownload view={view} busy={!!busy} onUse={(model) => void pick('coding', model)} onDone={load} />
      {view.models.map((model) => {
        const result = tried[model.name];
        return (
          <div className="switch-card" key={model.name}>
            <div className="switch-card__top">
              <span className="switch-card__name">{model.short}</span>
              {model.jobs.map((job) => <span className="model-switch__tag" key={job}>{JOB[job] ?? job}</span>)}
              {model.loaded && <span className="model-switch__tag">loaded</span>}
            </div>
            <div className="model-switch__facts">{facts(model, view.card_gb)}</div>
            {model.good_at.length > 0 && <div className="model-switch__facts">{model.good_at.join(', ')}</div>}
            {model.measured && (
              <div className="model-switch__facts">
                From {model.measured.replies} repl{model.measured.replies === 1 ? 'y' : 'ies'} in the last 30 days:{' '}
                {model.measured.tok_s} tokens/s{model.measured.first_word_s !== null ? `, first word after ${model.measured.first_word_s}s` : ''}.
              </div>
            )}
            {model.tried && !result && (
              <div className="model-switch__facts">
                Last Try it: {model.tried.tok_s ?? '?'} tokens/s, {model.tried.seconds}s in all ({model.tried.load_s}s loading).
              </div>
            )}
            {result && (
              <div className="switch-card__answer">
                {result.tok_s ?? '?'} tokens/s, {result.seconds}s in all ({result.load_s}s loading). It said: “{result.answer}”
              </div>
            )}
            <div className="switch-card__actions">
              <button type="button" className="btn" disabled={!!busy || model.name === view.talking}
                      onClick={() => void pick('talking', model.name)}>
                {busy === `talking:${model.name}` ? 'Switching…' : model.name === view.talking ? 'Talking with this' : 'Talk with this'}
              </button>
              <button type="button" className="btn" disabled={!!busy || model.name === view.coding}
                      onClick={() => void pick('coding', model.name)}>
                {busy === `coding:${model.name}` ? 'Switching…' : model.name === view.coding ? 'Coding with this' : 'Code with this'}
              </button>
              <button type="button" className="btn" disabled={!!busy} onClick={() => void tryIt(model.name)}>
                {busy === `try:${model.name}` ? 'Trying… (loading can take a minute)' : 'Try it'}
              </button>
            </div>
          </div>
        );
      })}
      <div className="switch-card__actions" style={{ marginTop: '0.5rem' }}>
        <button type="button" className="btn" disabled={!!busy || view.talking_how === 'automatic'}
                onClick={() => void pick('talking', '')}>Talking: back to automatic</button>
        <button type="button" className="btn" disabled={!!busy || view.coding_how === 'automatic'}
                onClick={() => void pick('coding', '')}>Coding: back to automatic</button>
      </div>
    </div>
  );
}

/** Code questions have a model of their own. When it isn't installed this says so, and gets it (it asks first). */
function CodingDownload({ view, busy, onUse, onDone }: {
  view: SwitcherView; busy: boolean; onUse: (model: string) => void; onDone: () => void;
}) {
  const coder = view.coder;
  const [pull, setPull] = useState<Pull>(coder?.pull ?? {});
  const [asking, setAsking] = useState(false);
  const [said, setSaid] = useState<{ ok: boolean; message: string } | null>(null);
  useEffect(() => { setPull(coder?.pull ?? {}); }, [coder]);
  useEffect(() => {
    const step = (event: Event) => {
      const now = (event as CustomEvent<Pull>).detail;
      setPull(now);
      if (!now.running) { setSaid(null); onDone(); }
    };
    window.addEventListener('jarvis:models-pull', step);
    return () => window.removeEventListener('jarvis:models-pull', step);
  }, [onDone]);
  if (!coder || !coder.wanted || coder.installed) return null;

  const ask = async (stop = false) => {
    setAsking(!stop);
    setSaid(null);
    try {
      setSaid(await api.post<{ ok: boolean; message: string }>(`/models/coding/get${stop ? '?stop=true' : ''}`));
    } catch (exc) {
      setSaid({ ok: false, message: message(exc) });
    } finally {
      setAsking(false);
    }
  };
  return (
    <div className="switch-card">
      <div className="switch-card__top">
        <span className="switch-card__name">{shortName(coder.wanted)}</span>
        <span className="model-switch__tag">{pull.running ? `downloading, ${pull.percent ?? 0}%` : 'not installed'}</span>
      </div>
      <div className="model-switch__facts">
        Your coding model isn’t on this PC, so {coder.using ? shortName(coder.using) : 'the everyday model'} answers code questions until it is.
        {coder.other ? ` ${shortName(coder.other)} is made for code too, and is already here.` : ''}
      </div>
      {pull.running && (
        <div className="w-stat__track" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pull.percent ?? 0}
             aria-label={`Downloading ${coder.wanted}`}><span style={{ width: `${pull.percent ?? 0}%` }} /></div>
      )}
      {!pull.running && pull.error && pull.error !== 'stopped' && (
        <div className="control__help control__help--bad" role="alert">The download stopped: {pull.error}. What’s here is kept, so it carries on from there.</div>
      )}
      {said && <div className={`control__help ${said.ok ? '' : 'control__help--bad'}`} role="status">{said.message}</div>}
      <div className="switch-card__actions">
        {pull.running
          ? <button type="button" className="btn" onClick={() => void ask(true)}>Stop the download</button>
          : (
            <button type="button" className="btn" disabled={busy || asking} onClick={() => void ask()}>
              {asking ? 'Waiting for your yes…' : `Get it (${coder.size})`}
            </button>
          )}
        {coder.other && view.coding !== coder.other && (
          <button type="button" className="btn" disabled={busy || asking} onClick={() => onUse(coder.other)}>
            Code with {shortName(coder.other)} instead
          </button>
        )}
      </div>
    </div>
  );
}

/** Ollama isn't running: start it from here (the same as "start Ollama"). */
function StartIt({ onStarted }: { onStarted: () => void }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState('');
  const start = async () => {
    setBusy(true);
    setSaid('');
    try {
      const result = await api.post<{ ok: boolean; message: string }>('/models/ollama/start');
      setSaid(result.message);
      if (result.ok) onStarted();
    } catch (exc) {
      setSaid(message(exc));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="control__help control__help--bad">Ollama isn’t running, so local models can’t answer.</div>
      <div className="switch-card__actions">
        <button type="button" className="btn" disabled={busy} onClick={() => void start()}>{busy ? 'Starting Ollama…' : 'Start Ollama'}</button>
      </div>
      {said && <div className="control__help" role="status">{said}</div>}
    </>
  );
}

export function ModelsPanel() {
  const [view, setView] = useState<View | null>(null);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api.get<View>('/models'));
      setError('');
    } catch (exc) {
      setError(`Couldn't read the models: ${message(exc)}`);
    }
  }, []);

  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener('jarvis:models', again);       // switched from the main screen, the phone or by voice
    return () => window.removeEventListener('jarvis:models', again);
  }, [load]);

  const pick = async (purpose: string, model: string) => {
    setBusy(true);
    setNote('');
    setError('');
    try {
      const result = await api.put<{ message: string; models: View }>('/models', { purpose, model });
      setView(result.models);
      setNote(result.message);
    } catch (exc) {
      setError(message(exc));
    } finally {
      setBusy(false);
    }
  };

  const vram = (view?.loaded ?? []).reduce((sum, m) => sum + (m.vram_gb || 0), 0);

  return (
    <>
      <div className="panel__section">
        <div className="panel__section-title">AI status</div>
        {error && <div className="control__help control__help--bad">{error}</div>}
        {!view && !error && <div className="control__help">Reading…</div>}
        {view && !view.ollama && <div className="control__help">Local models (Ollama) aren't set up here.</div>}
        {view && view.ollama && !view.running && (
          <StartIt onStarted={() => window.dispatchEvent(new Event('jarvis:models'))} />
        )}
        {view && view.running && (
          <>
            <div className="control__help">
              Answering with {view.order[0] === 'ollama' ? 'local models on this PC' : view.order[0] || 'nothing'}
              {view.order.length > 1 ? ` (then ${view.order.slice(1).join(', ')} if that fails)` : ''}.
            </div>
            {view.loaded.length === 0 && <div className="control__help">Nothing loaded on the graphics card right now.</div>}
            {view.loaded.map((model) => (
              <div className="control" key={model.model}>
                <div className="control__label">{model.model}</div>
                <span className="row__meta">{model.vram_gb} GB on the graphics card</span>
              </div>
            ))}
            {view.loaded.length > 0 && (
              <div className="control__help">{vram.toFixed(1)} GB of graphics memory in use by models.</div>
            )}
          </>
        )}
      </div>

      <SwitchModels />

      {view && view.running && (
        <>
          <div className="panel__section">
            <div className="panel__section-title">Which model does what</div>
            {note && <div className="control__help">{note}</div>}
            {view.routing.map((route) => (
              <Picker key={route.purpose} route={route} installed={view.installed} busy={busy}
                      automatic={`Automatic${route.how === 'automatic' && route.model ? ` (${route.model})` : ''}`}
                      onPick={(purpose, model) => void pick(purpose, model)} />
            ))}
          </div>
          <div className="panel__section">
            <div className="panel__section-title">Specialists</div>
            <div className="control__help">
              Questions on these subjects go to their own model, and JARVIS says so when it hands one over.
            </div>
            {view.specialists.map((route) => (
              <Picker key={route.purpose} route={route} installed={view.installed} busy={busy}
                      automatic={`Built in (${shortName(route.default ?? '')})`}
                      onPick={(purpose, model) => void pick(purpose, model)} />
            ))}
            <div className="control__help">
              {view.installed.length} model{view.installed.length === 1 ? '' : 's'} installed. Removing one,
              or downloading any but the coding model, isn't done from here.
            </div>
          </div>
        </>
      )}
    </>
  );
}
