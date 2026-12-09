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
      </div>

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
