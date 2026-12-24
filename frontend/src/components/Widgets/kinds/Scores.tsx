import { useCallback, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { said } from '../../../state/widgets';
import { useFresh } from '../hooks';

interface Game { says: string; state: string }
interface Team { key: string; name: string; nick: string; ball: string; live: Game | null; last: Game | null;
                 next: Game | null; problem: string; no_feed: string }
type Scores = { teams: Team[] } | { error: string };

/** 3.0 (90): live scores and game times for the teams the owner follows (services/sports.py). The PC asks the
 *  leagues at most once a minute while a game is on, and every few hours otherwise, however many screens show it. */
export function ScoresWidget(_: KindProps) {
  const [scores, setScores] = useState<Scores | null>(null);

  const load = useCallback(async () => {
    try {
      setScores(await api.get<{ teams: Team[] }>('/sports'));
    } catch (error) {
      setScores({ error: said(error) });
    }
  }, []);
  useFresh(load, ['jarvis:sports'], 60_000);

  if (!scores) return <p className="w-empty">Looking…</p>;
  if ('error' in scores) {
    return <div className="w-empty">{scores.error} <button className="w-link" onClick={() => void load()}>Try again</button></div>;
  }
  if (!scores.teams.length) return <p className="w-empty">No teams yet. Say “follow the Cubs” (any team) and their scores show here.</p>;
  return (
    <ul className="w-scores">
      {scores.teams.map((team) => {
        const line = team.live ?? team.next ?? team.last;
        const what = team.no_feed ? team.no_feed : line ? line.says : team.problem || 'No games coming up.';
        return (
          <li key={team.key} className={team.live ? 'w-scores__live' : ''}>
            <b>{team.ball} {team.nick || team.name}</b>
            <span>{team.live ? '● ' : ''}{what}</span>
          </li>
        );
      })}
    </ul>
  );
}
