import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';
import { LoopsSection, MailSection } from './AssistSections';

/**
 * The assistant layer in one place: screen watching, pictures found by look,
 * the Chrome extension, your own APIs, and JARVIS's self-check. Everything
 * here can also be said ("watch my screen", "index my pictures", "pair the
 * Chrome extension", "run diagnostics").
 */

interface Finding { area: string; problem: string; fix: string; severity: string; repaired: string }
interface Status {
  screen_watch?: { on: boolean; running: boolean; moments: number; keeps_hours: number };
  pictures?: { running: boolean; described: number; todo?: number; current?: string; folders: string[] };
  graph?: { nodes: Record<string, number>; links: number };
  doctor?: { checked_at?: string; findings?: Finding[]; passed?: string[] };
}
interface Extension { paired: boolean; connected: boolean; browser: string; pairing: boolean }
interface Api {
  name: string; base_url: string; auth: string; key_name: string; description: string; has_key: boolean;
}

const BLANK = { name: '', base_url: '', auth: 'bearer', key: '', key_name: '', description: '' };

export function AssistPanel() {
  const [status, setStatus] = useState<Status>({});
  const [extension, setExtension] = useState<Extension | null>(null);
  const [apis, setApis] = useState<Api[]>([]);
  const [code, setCode] = useState('');
  const [form, setForm] = useState(BLANK);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    const [s, e, a] = await Promise.all([
      api.get<Status>('/assist/status').catch(() => ({} as Status)),
      api.get<Extension>('/extension').catch(() => null),
      api.get<{ apis: Api[] }>('/hub/apis').catch(() => ({ apis: [] })),
    ]);
    setStatus(s);
    setExtension(e);
    setApis(a.apis ?? []);
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  const run = async (work: () => Promise<unknown>, done = '') => {
    setBusy(true);
    setNote('');
    try {
      await work();
      if (done) setNote(done);
      await load();
    } catch (error) {
      setNote(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy(false);
    }
  };

  // Buttons say it, so the answer appears in the conversation like anything asked.
  const say = (text: string) => void useStore.getState().send(text, 'text');
  const compose = (text: string) => window.dispatchEvent(new CustomEvent('jarvis:compose', { detail: text }));
  const watch = status.screen_watch;
  const pictures = status.pictures;
  const findings = status.doctor?.findings ?? [];

  return (
    <>
      <LoopsSection />
      <MailSection />

      <div className="panel__section">
        <div className="control__label">Screen watching</div>
        <div className="control__help">
          While on, JARVIS notes what changes on screen, so “what just happened?” and “what was
          that error?” have answers, and it can offer help with an error. Password managers,
          private windows and games are skipped; notes stay on this PC for {watch?.keeps_hours ?? 2} hours.
          {watch?.on ? ` ${watch.moments} moment${watch.moments === 1 ? '' : 's'} noted.` : ''}
        </div>
        <div className="plugin__switches">
          <label className="plugin__switch">
            <button className={`switch ${watch?.on ? 'switch--on' : ''}`} role="switch" aria-checked={!!watch?.on}
                    disabled={busy || !watch}
                    onClick={() => void run(() => api.post('/assist/screen_watch', { on: !watch?.on }))} />
            <span>Watch my screen</span>
          </label>
        </div>
      </div>

      <div className="panel__section">
        <div className="control__label">Pictures by look</div>
        <div className="control__help">
          {pictures?.described
            ? `${pictures.described} picture${pictures.described === 1 ? '' : 's'} described`
            : 'No pictures described yet'}
          {pictures?.running ? ` · working: ${pictures.todo ?? 0} to go` : ''}
          {pictures?.folders?.length ? ` · from ${pictures.folders.map((f) => f.split(/[\\/]/).pop()).join(', ')}` : ''}.
          The local vision model takes a few seconds per picture.
        </div>
        <div className="mail-foot">
          <button className="btn" disabled={busy} onClick={() => say(pictures?.running ? 'stop indexing my pictures' : 'index my pictures')}>
            {pictures?.running ? 'Stop' : 'Describe my pictures'}
          </button>
          <button className="mini-action" onClick={() => compose('find the picture of ')}>find one…</button>
        </div>
      </div>

      <div className="panel__section">
        <div className="control__label">Chrome extension</div>
        <div className="control__help">
          {extension?.connected ? `Connected (${extension.browser || 'Chrome'}). “Summarise this tab”, “what did I select?” and “what tabs do I have open?” work.`
            : extension?.paired ? 'Paired, but Chrome isn’t connected right now (open Chrome).'
            : 'Lets JARVIS read the tab you’re on, your selection and your open tabs when you ask. Load it once: chrome://extensions → Developer mode → Load unpacked → the extensions\\chrome folder in JARVIS.'}
        </div>
        {code && <div className="control__help">Type <strong>{code}</strong> into the extension (5 minutes).</div>}
        <div className="mail-foot">
          <button className="btn" disabled={busy}
                  onClick={() => void run(async () => setCode((await api.post<{ code: string }>('/extension/code', {})).code))}>
            {extension?.paired ? 'Pair again' : 'Get a pairing code'}
          </button>
          {extension?.paired && (
            <button className="mini-action" disabled={busy}
                    onClick={() => void run(() => api.post('/extension/unpair', {}), 'Unpaired.')}>unpair</button>
          )}
        </div>
      </div>

      <div className="panel__section">
        <div className="control__label">Your APIs</div>
        <div className="control__help">
          Any web service with an API: add it once, then ask (“ask my weather API for /forecast”).
          Keys are sealed on this PC and never shown again; anything but reading asks you first.
        </div>
        {apis.map((item) => (
          <div className="mail-row" key={item.name}>
            <span title={item.description}>{item.name} · {item.base_url}{item.has_key ? ' · key sealed' : ''}</span>
            <span>
              <button className="mini-action" disabled={busy}
                      onClick={() => void run(async () => {
                        const r = await api.post<{ ok: boolean; status: number; error?: string }>(`/hub/apis/${encodeURIComponent(item.name)}/test`, {});
                        setNote(r.ok ? `${item.name} answered (${r.status}).` : `${item.name}: ${r.error || `status ${r.status}`}`);
                      })}>test</button>
              <button className="mini-action" disabled={busy}
                      onClick={() => void run(() => api.del(`/hub/apis/${encodeURIComponent(item.name)}`))}>remove</button>
            </span>
          </div>
        ))}
        <div className="hub-form">
          <input className="text-input" placeholder="Name (e.g. Weather)" value={form.name}
                 onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="text-input" placeholder="https://api.example.com/v1" value={form.base_url}
                 onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
          <select className="select" value={form.auth} onChange={(e) => setForm({ ...form, auth: e.target.value })}>
            <option value="bearer">Key as a bearer token</option>
            <option value="header">Key in a header</option>
            <option value="query">Key in the address</option>
            <option value="none">No key</option>
          </select>
          {(form.auth === 'header' || form.auth === 'query') && (
            <input className="text-input" placeholder={form.auth === 'header' ? 'Header name (e.g. X-API-Key)' : 'Parameter name (e.g. apikey)'}
                   value={form.key_name} onChange={(e) => setForm({ ...form, key_name: e.target.value })} />
          )}
          {form.auth !== 'none' && (
            <input className="text-input" type="password" autoComplete="off" placeholder="Key (sealed, never shown again)"
                   value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
          )}
          <input className="text-input" placeholder="What it's for (helps JARVIS pick it)" value={form.description}
                 onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <div className="mail-foot">
            <button className="btn" disabled={busy || !form.name.trim() || !form.base_url.trim()}
                    onClick={() => void run(async () => { await api.post('/hub/apis', form); setForm(BLANK); }, 'Added.')}>
              Add API
            </button>
          </div>
        </div>
      </div>

      <div className="panel__section">
        <div className="control__label">Self-check</div>
        <div className="control__help">
          {status.doctor?.checked_at
            ? (findings.length ? `${findings.length} thing${findings.length === 1 ? '' : 's'} found:` : 'Nothing wrong found.')
            : 'Runs every 30 minutes; problems arrive as one notification each, with the fix.'}
        </div>
        {findings.map((f) => (
          <div className={`control__help ${f.severity === 'error' ? 'control__help--warn' : ''}`} key={f.area + f.problem}>
            <strong>{f.area}</strong>: {f.repaired || f.problem} {f.repaired ? '' : <em>Fix: {f.fix}</em>}
          </div>
        ))}
        {status.graph && (
          <div className="control__help">
            Knowledge graph: {Object.entries(status.graph.nodes).map(([k, n]) => `${n} ${k}${n === 1 ? '' : 's'}`).join(', ') || 'empty'}, {status.graph.links} links.
          </div>
        )}
        <div className="mail-foot">
          <button className="btn" disabled={busy} onClick={() => say('run diagnostics')}>Check now</button>
        </div>
      </div>

      {note && <div className="panel__section"><div className="control__help">{note}</div></div>}
    </>
  );
}
