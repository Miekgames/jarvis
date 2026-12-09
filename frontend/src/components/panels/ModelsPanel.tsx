import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * AI status and models (2.0 Command Center): what's loaded on the graphics
 * card, which model does which kind of work, and a picker for each.
 *
 * The owner's answer (2026-12-05): see and pick. A pick here is the owner's
 * decision; nothing switches on its own. Only installed models are offered;
 * downloading and removing stay out of this screen.
 */
interface Route {
  purpose: string;
  label: string;
  model: string;
  how: string;
  default?: string;
  installed?: boolean;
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
          {route.installed === false ? `${route.model} isn't installed, so the main model answers instead.`
            : route.how}
        </div>
      </div>
      <select className="models__pick" value={route.how === 'automatic' || route.how === 'built in' ? '' : route.model}
              disabled={busy} aria-label={`Model for ${route.label}`}
              onChange={(event) => onPick(route.purpose, event.target.value)}>
        <option value="">{automatic}</option>
        {options.map((name) => <option key={name} value={name}>{name}</option>)}
      </select>
    </div>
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

  useEffect(() => { void load(); }, [load]);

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
          <div className="control__help control__help--bad">
            Ollama isn't running, so local models can't answer. Start it from the Start menu.
          </div>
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
                      automatic={`Built in (${route.default})`}
                      onPick={(purpose, model) => void pick(purpose, model)} />
            ))}
            <div className="control__help">
              {view.installed.length} model{view.installed.length === 1 ? '' : 's'} installed. Downloading or
              removing one isn't done from here.
            </div>
          </div>
        </>
      )}
    </>
  );
}
