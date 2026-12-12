import { useCallback, useEffect, useState } from 'react';

import { api } from '../../lib/api';
import { useStore } from '../../state/store';

interface Line { says: string }

interface Team {
  key: string;
  name: string;
  league_name: string;
  ball: string;
  live: Line | null;
  last: Line | null;
  next: Line | null;
  problem: string;
  no_feed: string;
  credit: string;
}

interface Service { service: string; name: string; gives: string; url: string; set: boolean }

interface Sports { teams: Team[]; alerts: string; keys: Service[] }

const AT_THE_PC = /^(?:localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname);

/**
 * The teams you told JARVIS about: one small part of the You page, and nothing at all when you follow none. Last
 * result, the game that's on, the next one, and whether you're told about them. Some leagues need a free key of
 * your own; those say so instead of showing nothing.
 */
export function MyTeams() {
  const [sports, setSports] = useState<Sports | null>(null);
  const [name, setName] = useState('');
  const [key, setKey] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [note, setNote] = useState('');
  const version = useStore((s) => s.sportsVersion);
  const about = useStore((s) => s.aboutVersion);

  const load = useCallback(async () => {
    try { setSports(await api.get<Sports>('/sports')); } catch { /* the rest of the page still works */ }
  }, []);
  useEffect(() => { void load(); }, [load, version, about]);

  const live = !!sports?.teams.some((team) => team.live);
  useEffect(() => {
    if (!live) return undefined;
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 60000);
    return () => window.clearInterval(timer);
  }, [live, load]);

  const run = async (work: () => Promise<Sports | { message?: string; sports: Sports }>, done = '') => {
    setBusy(true);
    setProblem('');
    setNote('');
    try {
      const result = await work();
      setSports('sports' in result ? result.sports : result);
      setNote(('sports' in result && result.message) || done);
      return true;
    } catch (error) {
      setProblem((error as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!sports || sports.teams.length === 0) return null;
  const credits = [...new Set(sports.teams.filter((t) => !t.no_feed).map((t) => t.credit).filter(Boolean))];

  return (
    <div className="panel__section">
      <div className="panel__section-title">Your teams</div>
      {problem && <p className="auto-error" role="alert">{problem}</p>}
      {note && <p className="auto-note" aria-live="polite">{note}</p>}
      {sports.teams.map((team) => (
        <div className="row teams__row" key={team.key}>
          <div className="teams__head">
            <span className="you-item__text">{team.ball} {team.name}</span>
            <button className="mini-action" disabled={busy} aria-label={`Stop following ${team.name}`}
                    onClick={() => void run(() => api.del(`/sports/teams?key=${encodeURIComponent(team.key)}`))}>Unfollow</button>
          </div>
          {team.live && <div className="teams__live">{team.live.says}</div>}
          {team.last && <div className="row__meta">{team.last.says}</div>}
          {team.next && <div className="row__meta">{team.next.says}</div>}
          {team.no_feed && <div className="row__meta">{team.no_feed}</div>}
          {team.problem && <div className="row__meta">{team.problem}</div>}
          {!team.live && !team.last && !team.next && !team.no_feed && !team.problem && <div className="row__meta">No games around now.</div>}
        </div>
      ))}

      <form className="remote__row" onSubmit={(event) => {
        event.preventDefault();
        void run(() => api.post('/sports/teams', { name: name.trim() })).then((ok) => { if (ok) setName(''); });
      }}>
        <input type="text" className="text-input about__box" value={name} maxLength={80} placeholder="Follow another team"
               aria-label="Follow another team" onChange={(event) => setName(event.target.value)} />
        <button className="btn btn--small" type="submit" disabled={busy || !name.trim()}>Follow</button>
      </form>

      <label className="teams__alerts">
        <span className="row__meta">Tell me</span>
        <select className="select" value={sports.alerts} disabled={busy}
                onChange={(event) => { const level = event.target.value; void run(() => api.put('/sports/alerts', { level }), 'Saved.'); }}>
          <option value="final">when a game ends</option>
          <option value="scores">at the start, each score and the end</option>
          <option value="off">only when I ask</option>
        </select>
      </label>

      <details className="teams__keys">
        <summary className="row__meta">Scores that need your own free key</summary>
        <p className="row__meta">Baseball, hockey and NFL results work without one.</p>
        {sports.keys.map((service) => (
          <div className="row" key={service.service}>
            <div className="you-item__text">{service.name}{service.set ? ' · added' : ''}</div>
            <div className="row__meta">
              For {service.gives}. Sign up at <a href={service.url} target="_blank" rel="noreferrer">{service.url.replace('https://', '')}</a> and
              copy your key.
            </div>
            {service.set ? (
              <div className="row__actions">
                <button className="btn btn--small" disabled={busy}
                        onClick={() => void run(() => api.del(`/sports/keys/${service.service}`), 'Key removed.')}>Remove the key</button>
              </div>
            ) : AT_THE_PC ? (
              <form className="remote__row" onSubmit={(event) => {
                event.preventDefault();
                void run(() => api.post(`/sports/keys/${service.service}`, { key: key[service.service] ?? '' }), 'The key works, and it’s saved encrypted.')
                  .then((ok) => { if (ok) setKey({ ...key, [service.service]: '' }); });
              }}>
                <input type="password" className="text-input about__box" autoComplete="off" value={key[service.service] ?? ''}
                       maxLength={200} placeholder="Paste the key" aria-label={`Key for ${service.name}`}
                       onChange={(event) => setKey({ ...key, [service.service]: event.target.value })} />
                <button className="btn btn--small" type="submit" disabled={busy || !(key[service.service] ?? '').trim()}>
                  {busy ? 'Checking…' : 'Add'}
                </button>
              </form>
            ) : (
              <div className="row__meta">Add it at the PC itself: open JARVIS at http://localhost there.</div>
            )}
          </div>
        ))}
      </details>
      {credits.length > 0 && <div className="row__meta">Scores from {credits.join(', ')}.</div>}
    </div>
  );
}
