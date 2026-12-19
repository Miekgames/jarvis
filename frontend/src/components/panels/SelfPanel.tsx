import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * JARVIS itself: what it knows about itself (version, code, uptime, its log), its GitHub
 * (releases, downloads, stars, issues), checking itself, and publishing its own updates.
 *
 * Every button does what it says through the same path as asking in chat: "Publish" always
 * asks first -- the question appears on every screen -- and only works once an update has
 * been got ready (tests passed, nothing private found). Nothing here pretends: stages come
 * from the server, and the panel follows them as they change.
 */

interface Facts {
  version: string;
  edition: 'own' | 'public';
  folder: string;
  python: string;
  uptime_s: number;
  code: { python_files: number; python_lines: number; screen_files: number; screen_lines: number; test_files: number };
  tools: number | null;
  schema: number | null;
  errors: { count: number | null; latest: { at: string; where: string; message: string }[] };
  home: string;
  release_folder: string | null;
  waiting?: { repo: string | null; changed_count?: number; commits_since_release?: number; last_release?: string;
              to_port?: number; error?: string };
}

interface GitHubInfo {
  repo: string; url: string; stars: number; forks: number; downloads: number; latest: string | null;
  newer_out: boolean;
  releases: { tag: string; name: string; published: string; url: string; downloads: number }[];
  issues: { number: number; title: string; url: string; opened: string; comments: number }[];
}

interface UpdateInfo {
  state: {
    stage?: string; version?: string; error?: string | null; log?: string[]; url?: string | null;
    scan?: { file: string; line: number; what: string }[] | null;
    tests?: { passed: boolean; summary: string; failed: string[]; minutes: number } | null;
    port?: { carried?: number; by_hand?: string[]; skipped?: boolean; why?: string } | null;
    files?: string;
  };
  notes: string | null;
  busy: boolean;
  checking: boolean;
  check: { running?: boolean; passed?: boolean; summary?: string; failed?: string[]; minutes?: number; at?: string };
  repo: string;
  release_folder: string | null;
  next: string | null;
}

const STAGES: Record<string, string> = {
  preparing: 'Being got ready…',
  ready: 'Ready to publish',
  publishing: 'Publishing…',
  watching: 'Pushed: GitHub is building the download…',
  published: 'Published',
  failed: 'Stopped with a problem',
  blocked: 'Held back: something private was found',
  tests_failed: 'Held back: the tests failed',
  needs_hand: 'Waiting for a person: files changed in both copies',
  nothing: 'Nothing new since the last release',
  stopped: 'Stopped',
  changed: 'Out of date: files changed after the tests',
  build_failed: "Pushed, but GitHub's build failed",
};

function uptime(seconds: number): string {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days} d ${hours} h`;
  if (hours) return `${hours} h ${minutes} min`;
  return `${minutes} min`;
}

function day(iso: string | undefined | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

interface JarvisUpdateState {
  current: string;
  downloaded: boolean;
  can_install: string;
  tell_me: boolean;
  undo?: { version: string; from: string; files: number } | null;
  latest: string;
  newer: boolean;
  problem: string;
  release: { version: string; page: string; published: string; size: number; notes: string;
             checksum?: boolean; unchecked?: string } | null;
}

/** Updating this copy from the download (2.1): what's out, the alerts switch, and "Update" -- which asks first,
 *  exactly as saying "update JARVIS" does. */
function UpdatingJarvis() {
  const [state, setState] = useState<JarvisUpdateState | null>(null);
  const [checked, setChecked] = useState(false);
  const [looking, setLooking] = useState(false);
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');

  const load = useCallback(async (fresh = false) => {
    setProblem('');
    if (fresh) setLooking(true);
    try {
      setState(await api.get<JarvisUpdateState>(`/self/jarvis-update${fresh ? '?fresh=true' : ''}`));
      if (fresh) setChecked(true);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setLooking(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const alerts = async (on: boolean) => {
    setProblem('');
    try {
      const done = await api.put<{ said?: string }>('/self/jarvis-update/alerts', { on });
      setNote(done.said ?? '');
      void load();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    }
  };

  const install = async () => {
    setProblem('');
    try {
      const done = await api.post<{ said?: string }>('/self/jarvis-update/install', {});
      setNote(done.said ?? '');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    }
  };

  // 2.1.1: put the version before the last update back. It asks on a card first, like updating.
  const undo = async () => {
    setProblem('');
    try {
      const done = await api.post<{ said?: string }>('/self/jarvis-update/undo', {});
      setNote(done.said ?? '');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Updating JARVIS</div>
      {!state && !problem && <div className="control__help">Loading…</div>}
      {state && (
        <>
          <div className="control__help">
            You have <strong>JARVIS {state.current}</strong>.{' '}
            {checked && !state.problem && (state.newer && state.release
              ? <>Version <strong>{state.release.version}</strong> is out
                  {state.release.size ? ` (${Math.round(state.release.size / 1048576)} MB)` : ''}.{' '}
                  <a href={state.release.page} target="_blank" rel="noreferrer">What's in it</a></>
              : state.latest ? 'That is the newest version.' : 'No Windows download was found on GitHub.')}
          </div>
          {state.problem && <div className="control__help control__help--warn">{state.problem}</div>}
          {state.can_install && <div className="control__help">{state.can_install}</div>}
          {checked && state.newer && !state.can_install && state.release?.unchecked && (
            <div className="control__help control__help--warn">{state.release.unchecked}</div>
          )}
          <div className="checklist__actions">
            <button className="btn btn--small" disabled={looking} onClick={() => void load(true)}>
              {looking ? 'Looking…' : 'Look for an update'}
            </button>
            {checked && state.newer && !state.can_install && !state.release?.unchecked && (
              <button className="btn btn--small btn--primary" onClick={() => void install()}>
                Update to {state.release?.version}
              </button>
            )}
            {state.undo && (
              <button className="btn btn--small" onClick={() => void undo()}
                      title={`Puts back the ${state.undo.files} files the ${state.undo.from} update changed`}>
                Undo last update (back to {state.undo.version})
              </button>
            )}
          </div>
          <label className="plugin__switch">
            <button className={`switch ${state.tell_me ? 'switch--on' : ''}`} role="switch"
                    aria-checked={state.tell_me} onClick={() => void alerts(!state.tell_me)} />
            <span>Tell me when a new version is out{state.downloaded ? '' : ' (only copies installed from the download look by themselves)'}</span>
          </label>
          <div className="control__help">
            Updating asks you first, then downloads the new version from GitHub, checks it, and restarts.
            Your conversations, memories, notes and settings stay as they are.
          </div>
        </>
      )}
      {note && <div className="control__help" role="status">{note}</div>}
      {problem && <div className="control__help control__help--warn">{problem}</div>}
    </div>
  );
}

/** The problem report (2.1): read exactly what's in it, then save it to the desktop. It's never sent. */
function ProblemReport() {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [problem, setProblem] = useState('');

  const run = async (what: 'look' | 'save') => {
    setBusy(what);
    setProblem('');
    setNote('');
    try {
      if (what === 'look') {
        setText((await api.get<{ text: string }>('/self/problem-report')).text);
      } else {
        const done = await api.post<{ said?: string }>('/self/problem-report', {});
        setNote(done.said ?? 'Saved.');
      }
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : (error as Error).message);
    } finally {
      setBusy('');
    }
  };

  return (
    <div className="panel__section">
      <div className="panel__section-title">Problem report</div>
      <div className="control__help">
        One text file for whoever helps you with JARVIS: version, start-up, what's switched on, the AI set-up and
        recent errors. No conversations, memories, notes, emails or keys, and names, emails, addresses and folder
        names are taken out. JARVIS sends it nowhere -- you choose who gets it.
      </div>
      <div className="checklist__actions">
        <button className="btn btn--small" disabled={!!busy} onClick={() => void run('look')}>
          {busy === 'look' ? 'Putting it together…' : text ? 'Look again' : "See what's in it"}
        </button>
        <button className="btn btn--small" disabled={!!busy} onClick={() => void run('save')}>
          {busy === 'save' ? 'Saving…' : 'Save it to my desktop'}
        </button>
        {text && <button className="mini-action" onClick={() => setText('')}>hide</button>}
      </div>
      {text && (
        <pre className="control__help" style={{ maxHeight: 320, overflow: 'auto', whiteSpace: 'pre-wrap',
                                                 fontFamily: 'monospace', fontSize: '0.85em' }}>{text}</pre>
      )}
      {note && <div className="control__help" role="status">{note}</div>}
      {problem && <div className="control__help control__help--warn">{problem}</div>}
    </div>
  );
}

export function SelfPanel() {
  const version = useStore((s) => s.selfReleaseVersion);
  const said = useStore((s) => s.selfReleaseSaid);
  const [facts, setFacts] = useState<Facts | null>(null);
  const [github, setGithub] = useState<GitHubInfo | null>(null);
  const [githubProblem, setGithubProblem] = useState('');
  const [update, setUpdate] = useState<UpdateInfo | null>(null);
  const [notes, setNotes] = useState('');
  const [notesDirty, setNotesDirty] = useState(false);
  const [wantedVersion, setWantedVersion] = useState('');
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');
  const [sending, setSending] = useState(false);

  const fail = (error: unknown) =>
    setProblem(error instanceof ApiError ? error.message : (error as Error).message);

  const loadFacts = useCallback(async () => {
    try {
      setFacts(await api.get<Facts>('/self'));
    } catch (error) {
      fail(error);
    }
  }, []);

  const loadGithub = useCallback(async (fresh = false) => {
    setGithubProblem('');
    try {
      setGithub(await api.get<GitHubInfo>(`/self/github${fresh ? '?fresh=true' : ''}`));
    } catch (error) {
      setGithubProblem(error instanceof ApiError ? error.message : 'GitHub could not be reached.');
    }
  }, []);

  const loadUpdate = useCallback(async () => {
    try {
      const info = await api.get<UpdateInfo>('/self/update');
      setUpdate(info);
      if (!notesDirty) setNotes(info.notes ?? '');
    } catch (error) {
      fail(error);
    }
  }, [notesDirty]);

  useEffect(() => { void loadFacts(); void loadGithub(); }, [loadFacts, loadGithub]);
  useEffect(() => { void loadUpdate(); }, [version]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (said) setNote(said); }, [said]);

  const post = async (path: string, body: unknown, after?: (data: { said?: string }) => void) => {
    setProblem('');
    setNote('');
    setSending(true);
    try {
      const done = await api.post<{ said?: string; started?: boolean }>(path, body);
      after?.(done);
      if (done.said) setNote(done.said);
      void loadUpdate();
      void loadFacts();
    } catch (error) {
      fail(error);
    } finally {
      setSending(false);
    }
  };

  const saveNotes = async () => {
    setProblem('');
    try {
      await api.put('/self/update/notes', { text: notes });
      setNotesDirty(false);
      setNote('Notes saved.');
    } catch (error) {
      fail(error);
    }
  };

  const state = update?.state ?? {};
  const stage = state.stage ?? '';
  const busy = !!update?.busy;
  const ready = stage === 'ready' && !busy;
  const target = state.version ?? update?.next ?? '';
  const notesOpen = !!state.version && !['publishing', 'watching', 'published', 'nothing'].includes(stage);

  return (
    <>
      {/* -- about it ------------------------------------------------------------------ */}
      <div className="panel__section">
        <div className="panel__section-title">About me</div>
        {!facts && <div className="control__help">Loading…</div>}
        {facts && (
          <>
            <div className="control__help">
              <strong>JARVIS {facts.version}</strong> — {facts.edition === 'own' ? 'your own copy, with everything allowed'
                : 'the public edition'}. Up {uptime(facts.uptime_s)}, Python {facts.python}.
            </div>
            <div className="control__help">
              {facts.code.python_files} Python files ({facts.code.python_lines.toLocaleString()} lines),{' '}
              {facts.code.screen_files} screen files ({facts.code.screen_lines.toLocaleString()} lines),{' '}
              {facts.code.test_files} test files. {facts.tools ?? '—'} tools; database version {facts.schema ?? '—'}.
            </div>
            <div className={`control__help${facts.errors.count ? ' control__help--warn' : ''}`}>
              {facts.errors.count === null ? 'My log could not be read.'
                : facts.errors.count === 0 ? 'No errors in my log in the last day.'
                  : `${facts.errors.count} error(s) in my log in the last day. Latest: ${
                    facts.errors.latest[facts.errors.latest.length - 1]?.message ?? ''}`}
            </div>
            <div className="control__help reliability__folder">{facts.folder}</div>
          </>
        )}
        <div className="checklist__actions">
          <button className="btn btn--small" onClick={() => useStore.getState().setPanel('howitworks')}>How JARVIS works</button>
          <button className="btn btn--small" onClick={() => useStore.getState().setPanel('whatsnew')}>What’s new</button>
        </div>
      </div>

      <UpdatingJarvis />

      <ProblemReport />

      {/* -- checking itself ------------------------------------------------------------ */}
      <div className="panel__section">
        <div className="panel__section-title">Check myself</div>
        <div className="control__help">Runs my whole test suite and reads my log. It takes about a quarter of an hour.</div>
        {update?.check?.summary && !update.checking && (
          <div className={`control__help${update.check.passed ? '' : ' control__help--bad'}`}>
            Last check{update.check.at ? ` (${day(update.check.at)})` : ''}: {update.check.passed ? 'all passed' : 'problems'} —{' '}
            {update.check.summary}
            {update.check.failed?.length ? `: ${update.check.failed.slice(0, 4).join('; ')}` : ''}
          </div>
        )}
        <div className="checklist__actions">
          {update?.checking
            ? <>
                <span className="control__help">Checking now…</span>
                <button className="btn btn--small" onClick={() => void post('/self/update/stop', {})}>Stop</button>
              </>
            : <button className="btn btn--small" disabled={sending} onClick={() => void post('/self/check', {})}>
                Check myself for bugs
              </button>}
        </div>
      </div>

      {/* -- GitHub ------------------------------------------------------------------------ */}
      <div className="panel__section">
        <div className="panel__section-title">On GitHub</div>
        {githubProblem && <div className="control__help control__help--warn">{githubProblem}</div>}
        {github && (
          <>
            <div className="control__help">
              <a href={github.url} target="_blank" rel="noreferrer">github.com/{github.repo}</a> — ⭐ {github.stars},{' '}
              {github.forks} fork(s), {github.downloads} download(s) of the last {github.releases.length} release(s).
            </div>
            {github.newer_out && (
              <div className="control__help control__help--warn">
                A newer version ({github.latest}) is out than this one ({facts?.version}).
              </div>
            )}
            {github.releases.slice(0, 4).map((release) => (
              <div className="row" key={release.tag}>
                <div className="row__head">
                  <a className="row__title" href={release.url} target="_blank" rel="noreferrer">{release.tag}</a>
                  <span className="row__meta">{day(release.published)} · {release.downloads} download(s)</span>
                </div>
              </div>
            ))}
            <div className="control__help">
              {github.issues.length === 0 ? 'No open issues.' : `${github.issues.length} open issue(s):`}
            </div>
            {github.issues.slice(0, 6).map((issue) => (
              <div className="row" key={issue.number}>
                <div className="row__head">
                  <a className="row__title" href={issue.url} target="_blank" rel="noreferrer">#{issue.number} {issue.title}</a>
                  <span className="row__meta">{day(issue.opened)}</span>
                </div>
              </div>
            ))}
          </>
        )}
        <button className="mini-action" onClick={() => void loadGithub(true)}>refresh</button>
      </div>

      {/* -- publishing an update --------------------------------------------------------- */}
      <div className="panel__section">
        <div className="panel__section-title">Publish an update</div>
        {update && !update.release_folder && (
          <div className="control__help">
            This copy isn't a git clone of a GitHub repository, so there's nowhere to publish to. Updates for it come
            from github.com/{update.repo}/releases.
          </div>
        )}
        {update?.release_folder && (
          <>
            {facts?.waiting && !facts.waiting.error && (
              <div className="control__help">
                Since {facts.waiting.last_release || 'the first release'}: {facts.waiting.changed_count ?? 0} changed
                file(s) in the public copy
                {facts.waiting.to_port ? `, ${facts.waiting.to_port} changed here and not carried over yet` : ''}.
              </div>
            )}
            {stage && (
              <div className={`control__help${['failed', 'blocked', 'tests_failed', 'needs_hand', 'build_failed']
                .includes(stage) ? ' control__help--bad' : ''}`} role="status">
                {target ? `v${target}: ` : ''}{STAGES[stage] ?? stage}
                {state.error && !['ready', 'published', 'watching'].includes(stage) ? ` — ${state.error}` : ''}
              </div>
            )}
            {stage === 'published' && state.url && (
              <div className="control__help">
                <a href={state.url} target="_blank" rel="noreferrer">{state.url}</a>{state.files ? ` — ${state.files}` : ''}
              </div>
            )}
            {state.tests && (
              <div className="control__help">Tests: {state.tests.summary} ({state.tests.minutes} min)</div>
            )}
            {state.scan && state.scan.length > 0 && (
              <div className="control__help control__help--bad">
                Must stay private:
                {state.scan.slice(0, 12).map((hit) => (
                  <div key={`${hit.file}:${hit.line}:${hit.what}`}>{hit.file}{hit.line ? `:${hit.line}` : ''} — {hit.what}</div>
                ))}
              </div>
            )}
            {state.port?.by_hand && state.port.by_hand.length > 0 && (
              <div className="control__help control__help--warn">
                Changed in both copies (for a person): {state.port.by_hand.slice(0, 10).join(', ')}
              </div>
            )}
            {busy && state.log && state.log.length > 0 && (
              <div className="control__help">{state.log[state.log.length - 1]}</div>
            )}

            {notesOpen && (
              <div className="control control--stack">
                <label className="control__label" htmlFor="release-notes">Release notes for v{state.version}</label>
                <textarea id="release-notes" className="text-input mypage__note" rows={10} value={notes}
                          onChange={(event) => { setNotes(event.target.value); setNotesDirty(true); }} />
                <div className="checklist__actions">
                  <button className="btn btn--small" disabled={!notesDirty} onClick={() => void saveNotes()}>
                    Save notes
                  </button>
                </div>
              </div>
            )}

            <div className="checklist__actions">
              {busy
                ? <button className="btn btn--small" onClick={() => void post('/self/update/stop', {})}>Stop</button>
                : (
                  <>
                    <input className="text-input" style={{ maxWidth: '7rem' }} placeholder={update.next ?? 'version'}
                           aria-label="Version to publish" value={wantedVersion}
                           onChange={(event) => setWantedVersion(event.target.value)} />
                    <button className="btn btn--small" disabled={sending}
                            onClick={() => void post('/self/update/prepare', { version: wantedVersion })}>
                      {ready ? 'Get it ready again' : `Get ${wantedVersion ? `v${wantedVersion}` : 'an update'} ready`}
                    </button>
                    <button className="btn btn--primary" disabled={!ready || sending || notesDirty}
                            title={ready ? 'Asks you before anything goes to GitHub'
                              : 'Get an update ready first: the tests must pass and nothing private may be in it'}
                            onClick={() => void post('/self/update/publish', { version: '' },
                              () => setNote('Asking you first — answer the question to publish it.'))}>
                      Publish v{state.version ?? target}
                    </button>
                  </>
                )}
            </div>
            <div className="control__help">
              Publishing always asks you first, never force-pushes, and stops if GitHub has commits this copy doesn't.
            </div>
          </>
        )}
      </div>

      {note && <div className="panel__section"><div className="control__help" role="status">{note}</div></div>}
      {problem && <div className="panel__section"><div className="control__help control__help--warn">{problem}</div></div>}
    </>
  );
}
