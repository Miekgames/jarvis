import { useCallback, useEffect, useState } from 'react';

import { api, eventStream } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * The owner's apps (stage 7): every project JARVIS knows, with what's really
 * there -- its snapshots, a packaged Windows .exe, whether it installs on a
 * phone, and where it was published. All of it is read from the project's
 * files and git each time; nothing here is remembered or assumed.
 *
 * The buttons say the same words the owner would say in the chat, so every
 * permission, confirmation, the Security Guardian and the audit log apply
 * exactly as they do there. Going back and publishing always ask first.
 */

interface Snapshot { number: number; label: string; when: string }
interface App {
  name: string;
  folder: string;
  short: string;
  kind: 'web' | 'python' | 'other';
  checks: '' | 'tests' | 'build';
  snapshots: number;
  latest_snapshot: Snapshot | null;
  exe: { name: string; path: string; size_mb: number } | null;
  installable: boolean;
  published: { repo: string; url: string; when: string } | null;
}

function day(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  const today = new Date();
  const time = when.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return when.toDateString() === today.toDateString() ? `today ${time}` : `${when.toLocaleDateString()} ${time}`;
}

export function YourAppsPanel() {
  const [apps, setApps] = useState<App[] | null>(null);
  const [error, setError] = useState('');
  const say = (text: string) => void useStore.getState().send(text, 'text');

  const load = useCallback(async () => {
    try {
      setApps((await api.get<{ projects: App[] }>('/dev/projects')).projects);
      setError('');
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
    return eventStream.subscribe((event) => {
      if (event.type.startsWith('task.')) void load();
    });
  }, [load]);

  if (error) return <p className="empty">{error}</p>;
  if (!apps) return <p className="empty">Loading…</p>;
  if (!apps.length) {
    return (
      <p className="empty" style={{ textAlign: 'left', lineHeight: 1.7 }}>
        No apps yet. Say “build me a tip calculator app” and Claude Code makes one; it shows up here.
      </p>
    );
  }

  return (
    <>
      <div className="panel__section-title">{apps.length} app{apps.length === 1 ? '' : 's'}</div>
      {apps.map((app) => {
        const name = app.short;
        return (
          <div className="row" key={app.folder}>
            <div className="row__head">
              <span className="row__title">{app.name}</span>
              <span className="status-chip status-chip--queued">
                {app.kind === 'web' ? 'web app' : app.kind === 'python' ? 'Python' : 'project'}
              </span>
            </div>
            <div className="row__sub" style={{ fontFamily: 'var(--mono)', fontSize: '0.7rem' }}>{app.folder}</div>
            <div className="row__sub">
              {app.latest_snapshot
                ? `${app.snapshots} snapshot${app.snapshots === 1 ? '' : 's'}; latest #${app.latest_snapshot.number} `
                  + `“${app.latest_snapshot.label}”, ${day(app.latest_snapshot.when)}`
                : 'No snapshots yet'}
            </div>
            {app.exe && <div className="row__sub">Windows app: {app.exe.name} ({app.exe.size_mb} MB)</div>}
            {app.kind === 'web' && (
              <div className="row__sub">{app.installable ? 'Installs on a phone (works offline)' : 'Not installable on a phone yet'}</div>
            )}
            {app.published && (
              <div className="row__sub">
                Published to <a href={app.published.url} target="_blank" rel="noreferrer">{app.published.url}</a>
                {' '}({day(app.published.when)})
              </div>
            )}
            <div className="row__actions">
              <button className="mini-action" onClick={() => say(`snapshot the project ${name}`)}>Snapshot</button>
              {app.checks && (
                <button className="mini-action" onClick={() => say(`check the project ${name} and fix it if its ${app.checks} fail`)}>
                  Check &amp; fix
                </button>
              )}
              {app.snapshots > 0 && (
                <button className="mini-action" onClick={() => say(`what snapshots does the project ${name} have?`)}>
                  Snapshots…
                </button>
              )}
              {app.kind === 'web' && !app.installable && (
                <button className="mini-action" onClick={() => say(`make the project ${name} installable on my phone`)}>
                  Make installable
                </button>
              )}
              {app.kind !== 'other' && (
                <button className="mini-action" onClick={() => say(`package the project ${name} as a Windows exe`)}>
                  {app.exe ? 'Rebuild .exe' : 'Make .exe'}
                </button>
              )}
              {app.kind === 'web' && (
                <button className="mini-action" onClick={() => say(`publish the project ${name} to GitHub Pages`)}>
                  {app.published ? 'Publish again' : 'Publish'}
                </button>
              )}
            </div>
          </div>
        );
      })}
    </>
  );
}
