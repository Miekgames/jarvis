import { useEffect, useState } from 'react';

import { api } from '../lib/api';
import { addedText, clockText, hexId, primary, type WorkItem } from '../lib/stage';
import { useStore } from '../state/store';

/**
 * While JARVIS works: a card slides in from the right with the job's kind and state, an elapsed timer, its
 * name, what it's doing now, a segmented progress bar and its live counts. Everything on it comes from the
 * job's own events (lib/stage.ts); a count the job doesn't report shows as a dash, not a guess.
 *
 * The card can shrink to a chip in the bottom-left corner (and come back from it), which also lets the core
 * go back to the middle. Other jobs running at the same time sit there as chips too.
 */

const SEGMENTS = 24;

const STATE_WORD: Record<WorkItem['state'], string> = {
  active: 'ACTIVE', paused: 'PAUSED', done: 'DONE', failed: 'STOPPED',
};

function useNow(every = 1000): number {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), every);
    return () => window.clearInterval(timer);
  }, [every]);
  return now;
}

function Counter({ value, label }: { value: number | null; label: string }) {
  return (
    <span className="work-card__count">
      <b>{value === null ? '—' : value}</b> {label}
    </span>
  );
}

export function WorkCard() {
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const chipWork = useStore((s) => s.chipWork);
  const board = useStore((s) => s.board);
  const pruneWorks = useStore((s) => s.pruneWorks);
  const now = useNow();

  // Research that went quiet, and finished cards after their moment, come off.
  useEffect(() => { pruneWorks(); }, [now, pruneWorks]);

  // While the results board is up it has the screen: a finished job is on the board already, and anything
  // still running waits as a chip.
  const listed = board ? works.filter((w) => w.state === 'active' || w.state === 'paused') : works;
  const big = board ? undefined : primary(listed.filter((w) => !chipped.includes(w.id)));
  const chips = listed.filter((w) => w !== big);
  if (!big && !chips.length) return null;

  const elapsed = (w: WorkItem) => clockText((w.endedAt ?? now) - w.startedAt);
  const filled = big ? Math.round(Math.max(0, Math.min(1, big.progress)) * SEGMENTS) : 0;
  const counted = big && (big.counts.blocks !== null || big.counts.sources !== null);

  return (
    <>
      {big && (
        <div className={`work-card work-card--${big.state}`} key={big.id} role="status" aria-live="polite">
          <div className="work-card__marker" aria-hidden="true">
            <span className="work-card__arrow" />
            <span className="work-card__dot" />
            <span className="work-card__dot" />
          </div>
          <div className="work-card__body">
            <div className="work-card__top">
              <span>{big.kind} // <span className="work-card__state">{STATE_WORD[big.state]}</span></span>
              <span className="work-card__timer">{elapsed(big)}</span>
            </div>
            <div className="work-card__title">{big.title}</div>
            <div className="work-card__step">{big.step || 'Starting'}</div>
            <div className={`work-card__bar ${big.state === 'active' ? 'work-card__bar--live' : ''}`}
                 role="progressbar" aria-valuemin={0} aria-valuemax={100}
                 aria-valuenow={Math.round(big.progress * 100)}>
              {Array.from({ length: SEGMENTS }, (_, i) => (
                <span key={i} className={i < filled ? 'on' : ''} />
              ))}
            </div>
            <div className="work-card__foot">
              {counted ? (
                <>
                  <Counter value={big.counts.blocks} label="BLOCKS" />
                  <Counter value={big.counts.sources} label="SOURCES" />
                </>
              ) : (
                <>
                  <span className="work-card__count"><b>{Math.round(big.progress * 100)}%</b> DONE</span>
                  <span className="work-card__count">{big.kind}</span>
                </>
              )}
            </div>
            <button className="work-card__shrink" onClick={() => chipWork(big.id, true)}
                    aria-label={`Shrink ${big.title} to a chip`} title="Shrink to a chip">–</button>
            {big.kind === 'ROUTINE' && big.state === 'active' && (
              // A routine's run is stopped like any automation's (the steps already done stay done).
              <button className="work-card__stop" onClick={() => void api.post(`/automations-live/${big.id}/stop`).catch(() => undefined)}
                      aria-label={`Stop ${big.title}`} title="Stop the routine">Stop</button>
            )}
            {big.kind !== 'ROUTINE' && big.state === 'active' && (
              // 3.0: any job can be stopped from its card (a task: research and the like).
              <button className="work-card__stop" onClick={() => void api.post(`/tasks/${big.id}/cancel`).catch(() => undefined)}
                      aria-label={`Stop ${big.title}`} title="Stop it">Stop</button>
            )}
          </div>
          <div className="work-card__meta">
            {addedText(now - big.startedAt)} · {hexId(big.id)} · {Math.round(big.progress * 100)}%
          </div>
        </div>
      )}
      {chips.length > 0 && (
        <div className="work-chips">
          {chips.map((w) => (
            <button key={w.id} className={`work-chip work-chip--${w.state}`}
                    onClick={() => works.forEach((o) => chipWork(o.id, o.id !== w.id))}
                    disabled={!!board} aria-disabled={!!board}
                    title={`${w.title}: ${w.step}`}>
              <span className="work-chip__kind">{w.kind}</span>
              <span className="work-chip__title">{w.title}</span>
              <span className="work-chip__timer">{elapsed(w)}</span>
            </button>
          ))}
        </div>
      )}
    </>
  );
}
