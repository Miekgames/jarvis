import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * Your documents: JARVIS writes new ones, and answers from the ones you have.
 *
 * New ones are real files (Word, Excel, PDF, text) saved in your own folder. Nothing is ever
 * written over, and a change keeps the version before, so it can be undone.
 *
 * Add a folder and everything readable in it -- notes, PDFs, Word files, text, code -- is indexed
 * on this machine. The search matches words, not meanings: it finds "boiler service" in a note
 * that says "boiler service", not one that only says "heating maintenance". A folder outside the
 * ones JARVIS may use asks for your yes first, at the PC.
 */

interface Folder {
  path: string;
  status: 'waiting' | 'indexing' | 'ready' | 'error';
  files: number;
  passages: number;
  indexed_at: string | null;
  error: string;
  running: boolean;
  /** Allowed here, on this screen: stopping takes that away too. */
  allowed_here?: boolean;
}

interface Made {
  id: string;
  title: string;
  name: string;
  folder: string;
  kind: string;
  kind_name: string;
  changed_at: string;
  exists: boolean;
  undo: number;
}

interface Hit {
  file: string;
  path: string;
  section: string;
  snippet: string;
}

interface Overview {
  folders: Folder[];
  totals: { files: number; passages: number; unreadable: number };
  save_to?: string;
  save_problem?: string;
  made?: Made[];
}

const KINDS: [string, string][] = [
  ['docx', 'Word document'], ['xlsx', 'Spreadsheet'], ['pdf', 'PDF'], ['txt', 'Text file'],
];

/** JARVIS's reply without its Markdown marks: the panel shows it as plain text. */
const plain = (text: string) => text.replace(/\*\*/g, '').replace(/^> ?/gm, '');

const when = (iso: string) => {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : date.toLocaleDateString([], { day: 'numeric', month: 'short' });
};

export function DocumentsPanel() {
  const version = useStore((s) => s.documentsVersion);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [totals, setTotals] = useState({ files: 0, passages: 0, unreadable: 0 });
  const [saveTo, setSaveTo] = useState('');
  const [made, setMade] = useState<Made[]>([]);
  const [path, setPath] = useState('');
  const [asking, setAsking] = useState('');
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.get<Overview>('/documents');
      setFolders(data.folders);
      setTotals(data.totals);
      setSaveTo(data.save_to ?? '');
      setMade(data.made ?? []);
    } catch (exc) {
      setError((exc as Error).message);
    }
  }, []);

  useEffect(() => { void load(); }, [load, version]);

  // While anything is being read, keep the counts moving.
  const working = folders.some((f) => f.running || f.status === 'indexing' || f.status === 'waiting');
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => void load(), 2500);
    return () => window.clearInterval(timer);
  }, [working, load]);

  const add = async (allow: boolean) => {
    setBusy(true);
    setError('');
    setAsking('');
    try {
      await api.post('/documents/folders', { path, allow });
      setPath('');
      await load();
    } catch (exc) {
      if (exc instanceof ApiError && exc.status === 409) setAsking(exc.message);
      else setError(exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const search = async () => {
    if (!query.trim()) return;
    try {
      setHits((await api.get<{ results: Hit[] }>(
        `/documents/search?q=${encodeURIComponent(query)}&limit=8`)).results);
    } catch (exc) {
      setError((exc as Error).message);
    }
  };

  const remove = async (folder: Folder) => {
    const also = folder.allowed_here ? ' JARVIS also stops being allowed to use that folder.' : '';
    if (!window.confirm(`Stop indexing ${folder.path}? Your files are not touched.${also}`)) return;
    await api.del(`/documents/folders?path=${encodeURIComponent(folder.path)}`);
    await load();
  };

  const saveHere = async (folder: Folder) => {
    try {
      await api.put('/documents/save-to', { path: folder.path });
      await load();
    } catch (exc) {
      setError((exc as Error).message);
    }
  };

  return (
    <>
      <WriteOne saveTo={saveTo} onDone={load} />

      {made.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Written by JARVIS</div>
          {made.slice(0, 30).map((item) => <MadeRow key={item.id} item={item} onDone={load} />)}
          {made.length > 30 && <div className="control__help">and {made.length - 30} older.</div>}
        </div>
      )}

      <div className="panel__section">
        <div className="panel__section-title">Your folders</div>
        <div className="control__help">
          Add a folder and JARVIS can answer from what is in it — notes, PDFs, Word documents,
          text and code — and say which file each answer came from. Everything stays on this
          machine. Ask in chat, e.g. “what does my lease say about notice?”.
        </div>
        <div className="control" style={{ gap: '0.5rem' }}>
          <input className="text-input" style={{ flex: 1, maxWidth: 'none' }}
                 placeholder="A folder, e.g. D:\Documents"
                 value={path} onChange={(event) => { setPath(event.target.value); setAsking(''); }}
                 onKeyDown={(event) => { if (event.key === 'Enter' && path.trim()) void add(false); }}
                 aria-label="Folder to add" />
          <button className="btn btn--small" disabled={busy || !path.trim()}
                  onClick={() => void add(false)}>{busy ? 'Adding…' : 'Add'}</button>
        </div>
        {asking && (
          <div className="plugin" role="alert">
            <div className="control__help">{asking}</div>
            <div className="plugin__switches">
              <button className="btn btn--small" disabled={busy} onClick={() => void add(true)}>Allow and add</button>
              <button className="mini-action" onClick={() => setAsking('')}>Not now</button>
            </div>
          </div>
        )}
        {error && <div className="control__help control__help--bad" role="alert">{error}</div>}
        {folders.length === 0 && <p className="empty">No folders yet.</p>}
        {folders.map((folder) => (
          <div className="plugin" key={folder.path}>
            <div className="plugin__head">
              <span className={`wake-dot wake-dot--${folder.status === 'ready' ? 'ok'
                : folder.status === 'error' ? 'bad' : 'idle'}`} />
              <span className="plugin__name" style={{ overflowWrap: 'anywhere' }}>{folder.path}</span>
            </div>
            <div className="control__help">
              {folder.status === 'ready' && `${folder.files} file(s) · ${folder.passages} passages`}
              {(folder.status === 'indexing' || folder.running) && 'Reading files…'}
              {folder.status === 'waiting' && !folder.running && 'Waiting to start…'}
              {folder.status === 'error' && folder.error}
              {folder.path === saveTo && ' · new documents are saved here'}
            </div>
            <div className="plugin__switches">
              {folder.path !== saveTo && (
                <button className="mini-action" onClick={() => void saveHere(folder)}>Save new documents here</button>
              )}
              <span style={{ flex: 1 }} />
              <button className="mini-action mini-action--danger" onClick={() => void remove(folder)}>
                Stop indexing
              </button>
            </div>
          </div>
        ))}
        <div className="control__help">
          {totals.files} file(s) · {totals.passages.toLocaleString()} passages indexed
          {totals.unreadable > 0 && ` · ${totals.unreadable} could not be read`}
        </div>
        {folders.length > 0 && (
          <button className="mini-action" onClick={async () => {
            await api.post('/documents/refresh', {});
            await load();
          }}>Check for changes now</button>
        )}
      </div>

      {totals.passages > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Try a search</div>
          <div className="control" style={{ gap: '0.5rem' }}>
            <input className="text-input" style={{ flex: 1, maxWidth: 'none' }}
                   placeholder="e.g. boiler warranty" value={query}
                   onChange={(event) => setQuery(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter') void search(); }}
                   aria-label="Search your documents" />
            <button className="btn btn--small" onClick={() => void search()}>Search</button>
          </div>
          {hits && hits.length === 0 && <p className="empty">Nothing matched.</p>}
          {hits?.map((hit, index) => (
            <div className="doc-hit" key={`${hit.path}-${index}`}>
              <div className="doc-hit__file" title={hit.path}>
                {hit.file}{hit.section ? ` · ${hit.section}` : ''}
              </div>
              <div className="doc-hit__snippet">{highlight(hit.snippet)}</div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

/** Ask for a document, or save your own words as one. */
function WriteOne({ saveTo, onDone }: { saveTo: string; onDone: () => Promise<void> }) {
  const [what, setWhat] = useState('');
  const [title, setTitle] = useState('');
  const [kind, setKind] = useState('docx');
  const [busy, setBusy] = useState<'' | 'write' | 'save'>('');
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');

  const go = async (exact: boolean) => {
    setBusy(exact ? 'save' : 'write');
    setSaid('');
    setProblem('');
    try {
      const done = await api.post<{ said: string }>('/documents/made', { what: what.trim(), kind, title: title.trim(), exact });
      setSaid(plain(done.said));
      setWhat('');
      setTitle('');
      await onDone();
    } catch (exc) {
      setProblem((exc as Error).message);
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Write a document</div>
      <textarea className="text-input doc-write" rows={4} value={what} maxLength={20000}
                placeholder="e.g. a letter to my landlord about the broken heating"
                onChange={(event) => setWhat(event.target.value)} aria-label="What the document should be about" />
      <div className="doc-write__row">
        <select className="select" value={kind} onChange={(event) => setKind(event.target.value)} aria-label="Kind of file">
          {KINDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <input className="text-input" value={title} maxLength={80} placeholder="Name (optional)"
               onChange={(event) => setTitle(event.target.value)} aria-label="Name of the document" />
      </div>
      <div className="doc-write__row">
        <button className="btn btn--small" disabled={!!busy || !what.trim()} onClick={() => void go(false)}>
          {busy === 'write' ? 'Writing it…' : 'Write it for me'}
        </button>
        <button className="btn btn--small" disabled={!!busy || !what.trim()} onClick={() => void go(true)}>
          {busy === 'save' ? 'Saving…' : 'Save my words as they are'}
        </button>
      </div>
      {problem && <div className="control__help control__help--bad" role="alert">{problem}</div>}
      {said && <div className="control__help doc-said" role="status">{said}</div>}
      <div className="control__help">
        {saveTo ? <>Saved in <span style={{ overflowWrap: 'anywhere' }}>{saveTo}</span>. </> : null}
        What JARVIS doesn’t know is left in [brackets] for you. In chat: “make a spreadsheet of my bills”,
        “save that as a Word doc”.
      </div>
    </div>
  );
}

/** One document JARVIS wrote. */
function MadeRow({ item, onDone }: { item: Made; onDone: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [change, setChange] = useState('');
  const [busy, setBusy] = useState('');
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');

  const run = async (label: string, work: () => Promise<{ said?: string } | void>) => {
    setBusy(label);
    setSaid('');
    setProblem('');
    try {
      const done = await work();
      if (done?.said) setSaid(plain(done.said));
      await onDone();
    } catch (exc) {
      setProblem((exc as Error).message);
    } finally {
      setBusy('');
    }
  };

  const base = `/documents/made/${item.id}`;
  return (
    <div className="plugin">
      <div className="plugin__head">
        <span className="plugin__name" style={{ overflowWrap: 'anywhere' }}>{item.name}</span>
        <span className="row__meta">{when(item.changed_at)}</span>
      </div>
      <div className="control__help" style={{ overflowWrap: 'anywhere' }}>
        {item.exists ? item.folder : `Not in ${item.folder} any more.`}
      </div>
      <div className="plugin__switches">
        {item.exists && (
          <>
            <a className="mini-action" href={`/api${base}/file`} download={item.name}>Download</a>
            <button className="mini-action" disabled={!!busy}
                    onClick={() => void run('open', () => api.post<{ said: string }>(`${base}/open`))}>Open on the PC</button>
            <button className="mini-action" aria-expanded={open} onClick={() => setOpen(!open)}>Change</button>
            {item.undo > 0 && (
              <button className="mini-action" disabled={!!busy}
                      onClick={() => void run('undo', () => api.post<{ said: string }>(`${base}/undo`))}>
                {busy === 'undo' ? 'Undoing…' : 'Undo last change'}
              </button>
            )}
          </>
        )}
        <span style={{ flex: 1 }} />
        {item.exists && (
          <button className="mini-action mini-action--danger" disabled={!!busy} onClick={() => {
            if (window.confirm(`Delete ${item.name}? It goes to JARVIS's trash, and its earlier versions go for good.`)) {
              void run('delete', async () => { await api.del(`${base}?file=true`); });
            }
          }}>{busy === 'delete' ? 'Waiting for your yes…' : 'Delete'}</button>
        )}
        <button className="mini-action" disabled={!!busy} title="Takes it off this list. The file stays where it is."
                onClick={() => {
                  if (window.confirm(`Take ${item.name} off this list? The file stays; its earlier versions are deleted.`)) {
                    void run('forget', async () => { await api.del(base); });
                  }
                }}>Take off the list</button>
      </div>
      {open && item.exists && (
        <div className="control" style={{ gap: '0.5rem' }}>
          <input className="text-input" style={{ flex: 1, maxWidth: 'none' }} value={change} maxLength={4000}
                 placeholder="e.g. add sunscreen, or make it more formal"
                 onChange={(event) => setChange(event.target.value)} aria-label={`What to change in ${item.name}`} />
          <button className="btn btn--small" disabled={!!busy || change.trim().length < 2}
                  onClick={() => void run('change', async () => {
                    const done = await api.post<{ said: string }>(`${base}/change`, { change: change.trim() });
                    setChange('');
                    return done;
                  })}>{busy === 'change' ? 'Changing it…' : 'Change it'}</button>
        </div>
      )}
      {problem && <div className="control__help control__help--bad" role="alert">{problem}</div>}
      {said && <div className="control__help doc-said" role="status">{said}</div>}
    </div>
  );
}

/** The search engine marks matches with [ ]; show them as highlights. */
function highlight(snippet: string) {
  return snippet.split(/(\[[^\]]*\])/g).map((part, index) =>
    part.startsWith('[') && part.endsWith(']')
      ? <mark key={index} className="palette__hit">{part.slice(1, -1)}</mark>
      : <span key={index}>{part}</span>);
}
