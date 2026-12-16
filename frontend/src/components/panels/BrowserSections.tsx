import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * The browser parts of the Assist panel: JARVIS's own browser, the JARVIS
 * extension in Chrome and Edge (each browser paired on its own, each can be
 * forgotten on its own), and the details JARVIS fills into forms in its own browser.
 */

interface OwnBrowserState {
  available: boolean; reason: string; allowed: boolean; open: boolean; busy?: boolean; url?: string; title?: string;
}

/** JARVIS's own browser: a separate window on the PC with its own profile, not the owner's Chrome. */
export function OwnBrowserSection() {
  const [state, setState] = useState<OwnBrowserState | null>(null);
  const [failed, setFailed] = useState('');
  const [go, setGo] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    try {
      setState(await api.get<OwnBrowserState>('/own-browser'));
      setFailed('');
    } catch (error) {
      setFailed(error instanceof ApiError ? error.message : (error as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
    // The owner can close the window themselves, so look again now and then.
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  const run = async (path: string, body?: unknown) => {
    setBusy(true);
    setNote('');
    try {
      setState(await api.post<OwnBrowserState>(path, body));
      if (path.endsWith('/open')) setGo('');
    } catch (error) {
      setNote(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const usable = !!state?.available && state.allowed;
  let where = '';
  if (state?.open) where = state.busy ? 'Open, loading a page.' : `Open on ${state.title || state.url || 'a page'}.`;
  else if (state) where = 'Closed.';

  return (
    <div className="panel__section">
      <div className="control__label">JARVIS’s own browser</div>
      <div className="control__help">
        A separate browser window on your PC with its own profile: not your Chrome, so none of your logins or history.
        JARVIS uses it when you say “open bbc.co.uk in your browser” or “search Amazon for a wall clock in your browser”,
        and you can watch it work. If a site needs an account, sign in in that window yourself. JARVIS never types
        passwords or card numbers, and asks before sending a form.
      </div>
      {failed && <div className="control__help">Couldn’t check it: {failed}</div>}
      {state && !state.available && <div className="control__help">{state.reason}</div>}
      {state?.available && !state.allowed && (
        <div className="control__help">It’s turned off in Security (“JARVIS’s own browser”).</div>
      )}
      {usable && (
        <>
          <div className="control__help">
            {where}
            {state?.open && state.url && state.title ? ` (${state.url})` : ''}
          </div>
          <form className="mail-foot" onSubmit={(e) => { e.preventDefault(); void run('/own-browser/open', { go }); }}>
            <input className="text-input" value={go} maxLength={2000} placeholder="A website or a search"
                   aria-label="Website or search for JARVIS's browser" onChange={(e) => setGo(e.target.value)} />
            <button className="btn" type="submit" disabled={busy}>{state?.open ? 'Go' : 'Open'}</button>
            {state?.open && (
              <>
                <button className="mini-action" type="button" disabled={busy} onClick={() => void run('/own-browser/back')}>back</button>
                <button className="mini-action" type="button" disabled={busy} onClick={() => void run('/own-browser/close')}>close it</button>
              </>
            )}
          </form>
        </>
      )}
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}

export interface PairedBrowser { id: string; name: string; paired_at: string; connected: boolean; version: string }
export interface Extension {
  paired: boolean; connected: boolean; browser: string; pairing: boolean; browsers?: PairedBrowser[];
}

export function ExtensionSection({ extension, reload }: { extension: Extension | null; reload: () => Promise<void> }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const browsers = extension?.browsers ?? [];

  const run = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try {
      await work();
      if (done) setNote(done);
      await reload();
    } catch (error) {
      setNote(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel__section">
      <div className="control__label">Browser extension (Chrome and Edge)</div>
      <div className="control__help">
        {browsers.length
          ? 'Ask about the tab you’re on, your selection, tabs, bookmarks, history and downloads. It also has the '
            + 'address of each site you open checked for look-alike fakes, and warns you on the page.'
          : 'Lets JARVIS read the tab you’re on, your selection, tabs, bookmarks, history and downloads when you '
            + 'ask, and warns you about fake sites. Load it once per browser: chrome://extensions (or '
            + 'edge://extensions in Edge) → Developer mode → Load unpacked → the extensions\\chrome folder in JARVIS.'}
      </div>
      {browsers.map((b) => (
        <div key={b.id} className="extension__row">
          <span className={`extension__dot ${b.connected ? 'extension__dot--on' : ''}`} aria-hidden />
          <span className="extension__name">{b.name}</span>
          <span className="extension__state">
            {b.connected ? `connected${b.name === extension?.browser && browsers.filter((x) => x.connected).length > 1 ? ', in use' : ''}`
              : `paired, not open right now`}
          </span>
          <button className="mini-action" disabled={busy}
                  onClick={() => void run(() => api.post(`/extension/unpair?id=${encodeURIComponent(b.id)}`, {}),
                                          `Forgot ${b.name}. Its extension can ask to connect again.`)}>
            forget
          </button>
        </div>
      ))}
      {code && <div className="control__help">Type <strong>{code}</strong> into the extension (5 minutes).</div>}
      <div className="mail-foot">
        <button className="btn" disabled={busy}
                onClick={() => void run(async () => setCode((await api.post<{ code: string }>('/extension/code', {})).code))}>
          {browsers.length ? 'Pair another browser' : 'Get a pairing code'}
        </button>
      </div>
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}

const DETAILS: { key: string; label: string; type?: string; autoComplete: string }[] = [
  { key: 'name', label: 'Full name', autoComplete: 'name' },
  { key: 'email', label: 'Email', type: 'email', autoComplete: 'email' },
  { key: 'phone', label: 'Phone', type: 'tel', autoComplete: 'tel' },
  { key: 'address', label: 'Address', autoComplete: 'address-line1' },
  { key: 'address2', label: 'Address line 2', autoComplete: 'address-line2' },
  { key: 'city', label: 'City', autoComplete: 'address-level2' },
  { key: 'region', label: 'State or region', autoComplete: 'address-level1' },
  { key: 'postcode', label: 'Postcode or ZIP', autoComplete: 'postal-code' },
  { key: 'country', label: 'Country', autoComplete: 'country-name' },
];

export function FormDetailsSection() {
  const saved = useStore((s) => (s.settings?.form_details ?? {}) as Record<string, string>);
  const updateSetting = useStore((s) => s.updateSetting);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [note, setNote] = useState('');

  useEffect(() => { setDraft({ ...saved }); }, [JSON.stringify(saved)]); // eslint-disable-line react-hooks/exhaustive-deps

  const changed = DETAILS.some((d) => (draft[d.key] ?? '') !== (saved[d.key] ?? ''));
  const save = async () => {
    const clean = Object.fromEntries(DETAILS.map((d) => [d.key, (draft[d.key] ?? '').trim().slice(0, 200)]));
    await updateSetting('form_details', clean);
    setNote('Saved. Say “fill in the form on the page” when JARVIS’s browser is on a form.');
  };

  return (
    <div className="panel__section">
      <div className="control__label">Your details for forms</div>
      <div className="control__help">
        What JARVIS fills into forms in its own browser. It shows you what went where and asks before sending.
        Passwords, card numbers and ID numbers are never filled: leave those to type yourself.
      </div>
      <div className="form-details">
        {DETAILS.map((d) => (
          <label key={d.key} className="form-details__field">
            <span>{d.label}</span>
            <input className="text-input" type={d.type ?? 'text'} autoComplete={d.autoComplete} value={draft[d.key] ?? ''}
                   maxLength={200} onChange={(e) => { setNote(''); setDraft({ ...draft, [d.key]: e.target.value }); }} />
          </label>
        ))}
      </div>
      <div className="mail-foot">
        <button className="btn" disabled={!changed} onClick={() => void save()}>Save</button>
      </div>
      {note && <div className="control__help">{note}</div>}
    </div>
  );
}
