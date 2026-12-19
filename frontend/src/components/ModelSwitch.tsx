import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../lib/api';
import { useStore } from '../state/store';

/**
 * The model switcher (2.0.3): which local model talks to you, and which one
 * writes code, switched in one tap. Lives under STANDING BY on the main screen;
 * the full list with "Try it" is on the AI and models screen.
 *
 * Everything shown is real: installed models from Ollama, speeds measured on
 * this PC (from real replies, or from "Try it"), and "on the graphics card"
 * from what Ollama has loaded. Switching only ever picks an installed model.
 */
export interface SwitchModel {
  name: string;
  short: string;
  maker: string;
  size_gb: number;
  parameters: string;
  good_at: string[];
  fits: boolean;
  tools: boolean;
  jobs: string[];
  loaded: boolean;
  vram_gb?: number | null;
  measured?: { replies: number; tok_s: number; first_word_s: number | null } | null;
  tried?: { tok_s: number | null; load_s: number; seconds: number; at: string } | null;
}

export interface SwitcherView {
  ollama: boolean;
  running: boolean;
  answering: string;
  talking: string;
  coding: string;
  talking_how: string;
  coding_how: string;
  card_gb: number;
  models: SwitchModel[];
  /** The model code questions are meant for, whether it's here, and how its download is going (2.4). */
  coder?: CodingModel;
}

export interface Pull { running?: boolean; model?: string; percent?: number; error?: string }

export interface CodingModel {
  wanted: string;
  installed: boolean;
  /** "about 9 GB" */
  size: string;
  using: string;
  /** Another model made for code that is already installed. */
  other: string;
  running: boolean;
  pull: Pull;
}

export type Role = 'talking' | 'coding';

export function problem(exc: unknown): string {
  return exc instanceof ApiError ? exc.message : (exc as Error).message;
}

/** "gemma4:12b"; one pulled from Hugging Face by its own name: "hf.co/mradermacher/P1-30B-A3B-GGUF:Q4_K_M"
 *  is "P1-30B-A3B" (the same as model_switcher.short on the server). */
export function shortName(name: string): string {
  const plain = name.replace(/:latest$/, '');
  const pulled = /^hf\.co\/[^/]+\/(.+?)(?::[^:/]+)?$/.exec(plain);
  if (!pulled) return plain;
  return pulled[1]
    .replace(/[-_.](?:i\d[-_.])?gguf$/i, '')
    .replace(/[-_.]q\d(?:_[a-z0-9]+)*$/i, '')
    .replace(/^[a-z0-9]+_(?=[A-Z])/, '');
}

/** "Google · 17 GB · bigger than the graphics card · 42 tokens/s here" */
export function facts(model: SwitchModel, cardGb: number): string {
  const bits: string[] = [];
  if (model.maker) bits.push(model.maker);
  bits.push(`${model.size_gb} GB`);
  if (cardGb) bits.push(model.fits ? 'fits on the graphics card' : 'bigger than the graphics card, so slower');
  const speed = model.measured?.tok_s || model.tried?.tok_s;
  if (speed) bits.push(`${speed} tokens/s here`);
  return bits.join(' · ');
}

/** Load the switcher's view, and again whenever a model changes anywhere (phone or PC). */
export function useSwitcher() {
  const [view, setView] = useState<SwitcherView | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    try {
      setView(await api.get<SwitcherView>('/models/switcher'));
      setError('');
    } catch (exc) {
      setError(`Couldn't read the models: ${problem(exc)}`);
    }
  }, []);
  useEffect(() => {
    void load();
    const again = () => void load();
    window.addEventListener('jarvis:models', again);
    return () => window.removeEventListener('jarvis:models', again);
  }, [load]);
  return { view, setView, error, setError, load };
}

export function ModelSwitch() {
  const { view, setView, error, setError } = useSwitcher();
  const [open, setOpen] = useState(false);
  const [role, setRole] = useState<Role>('talking');
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const away = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('mousedown', away);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  if (!view || !view.ollama || !view.running || !view.talking) return null;

  const current = role === 'talking' ? view.talking : view.coding;
  const how = role === 'talking' ? view.talking_how : view.coding_how;

  const pick = async (model: string) => {
    setBusy(model || 'automatic');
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

  const moreScreen = () => {
    setOpen(false);
    useStore.setState({ panel: 'models' });
  };

  return (
    <div className="model-switch" ref={box}>
      <button type="button" className="model-switch__button" aria-expanded={open} aria-haspopup="dialog"
              aria-label={`Model switcher: talking with ${shortName(view.talking)}`}
              onClick={() => { setOpen(!open); setNote(''); }}>
        <span className="rail__label">MODEL</span>
        <span className="rail__value">{shortName(view.talking)}</span>
        <span className="model-switch__caret" aria-hidden="true">{open ? '▴' : '▾'}</span>
      </button>
      {open && (
        <div className="model-switch__menu" role="dialog" aria-label="Model switcher">
          <div className="model-switch__tabs" role="tablist">
            {(['talking', 'coding'] as Role[]).map((r) => (
              <button key={r} type="button" role="tab" aria-selected={role === r}
                      className={`model-switch__tab ${role === r ? 'model-switch__tab--on' : ''}`}
                      onClick={() => { setRole(r); setNote(''); setError(''); }}>
                {r === 'talking' ? 'Talking to you' : 'Writing code'}
              </button>
            ))}
          </div>
          {view.answering && view.answering !== 'ollama' && (
            <div className="model-switch__note">
              Replies go to {view.answering} first; these local models answer when it can't.
            </div>
          )}
          <div className="model-switch__note">
            {role === 'talking' ? 'Chat, quick answers and reasoning' : 'Coding questions, the coding specialist and changes to JARVIS itself'}
            {': '}{shortName(current)} ({how}).
          </div>
          {note && <div className="model-switch__note model-switch__note--ok" role="status">{note}</div>}
          {error && <div className="model-switch__note model-switch__note--bad" role="alert">{error}</div>}
          <ul className="model-switch__list">
            <li>
              <button type="button" className={`model-switch__item ${how === 'automatic' ? 'model-switch__item--on' : ''}`}
                      disabled={!!busy} onClick={() => void pick('')}>
                <span className="model-switch__name">Automatic</span>
                <span className="model-switch__facts">JARVIS picks the best installed model for the job</span>
              </button>
            </li>
            {view.models.map((model) => {
              const on = how !== 'automatic' && model.name === current;
              return (
                <li key={model.name}>
                  <button type="button" className={`model-switch__item ${on ? 'model-switch__item--on' : ''}`}
                          disabled={!!busy} aria-pressed={on} onClick={() => void pick(model.name)}>
                    <span className="model-switch__name">
                      {model.short}
                      {model.name === current && <span className="model-switch__tag">in use</span>}
                      {model.loaded && <span className="model-switch__tag">loaded</span>}
                      {busy === model.name && <span className="model-switch__tag">switching…</span>}
                    </span>
                    <span className="model-switch__facts">{facts(model, view.card_gb)}</span>
                    {role === 'talking' && !model.tools && (
                      <span className="model-switch__facts model-switch__facts--warn">
                        Can't use JARVIS's tools (calendar, email, the PC)
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
          <button type="button" className="model-switch__more" onClick={moreScreen}>
            Try them and see more on the AI and models screen
          </button>
        </div>
      )}
    </div>
  );
}
