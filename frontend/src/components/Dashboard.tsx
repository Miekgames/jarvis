import { useEffect, useState } from 'react';

import { barScale, pageText, scatter, type Board, type BoardPanel } from '../lib/stage';
import { useStore } from '../state/store';

/**
 * The results board: when research finishes, the screen fills with panels made from what it found (the
 * backend builds them from the real report, counts and sources: services/stage_board.py). They come in one
 * after another; TIDY puts them square in a grid; CLEAR VIEW fades them out and the core goes back to the
 * middle. The small arrows at a panel's foot page through it when there's more than fits.
 */

const STAGGER_MS = 100;
const LEAVE_MS = 450;

function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (n: number) => void }) {
  if (pages < 2) return null;
  return (
    <div className="board-panel__nav">
      <button onClick={() => onPage(page - 1)} disabled={page === 0} aria-label="Back a page">‹</button>
      <span>{page + 1}/{pages}</span>
      <button onClick={() => onPage(page + 1)} disabled={page >= pages - 1} aria-label="On a page">›</button>
    </div>
  );
}

function Panel({ panel }: { panel: BoardPanel }) {
  const [page, setPage] = useState(0);
  let body: JSX.Element | null = null;
  let pages = 1;

  if (panel.kind === 'text') {
    const parts = pageText(panel.body || '', 420);
    pages = parts.length;
    body = (
      <>
        {panel.title && <div className="board-panel__title">{panel.title}</div>}
        <p className="board-panel__text">{parts[Math.min(page, parts.length - 1)]}</p>
      </>
    );
  } else if (panel.kind === 'stat') {
    body = (
      <div className="board-panel__stat">
        <div className="board-panel__value">{panel.value}</div>
        {panel.caption && <div className="board-panel__caption">{panel.caption}</div>}
      </div>
    );
  } else if (panel.kind === 'bars') {
    const bars = panel.bars || [];
    const scale = barScale(bars);
    body = (
      <>
        {panel.title && <div className="board-panel__title">{panel.title}</div>}
        <div className="board-bars">
          {bars.map((bar, i) => (
            <div className="board-bars__row" key={`${i}-${bar.label}`}>
              <span className="board-bars__label" title={bar.label}>{bar.label}</span>
              <span className="board-bars__track"><span style={{ width: `${Math.max(4, scale[i] * 100)}%` }} /></span>
              <span className="board-bars__value">{bar.value}</span>
            </div>
          ))}
        </div>
      </>
    );
  } else if (panel.kind === 'sources') {
    const items = panel.items || [];
    const per = 5;
    pages = Math.max(1, Math.ceil(items.length / per));
    const shown = items.slice(page * per, page * per + per);
    body = (
      <>
        {panel.title && <div className="board-panel__title">{panel.title}</div>}
        <ol className="board-sources" start={page * per + 1}>
          {shown.map((item, i) => (
            <li key={`${page * per + i}-${item.url}`}>
              <a href={item.url} target="_blank" rel="noopener noreferrer">{item.title}</a>
              <span>{item.site}</span>
            </li>
          ))}
        </ol>
      </>
    );
  } else if (panel.kind === 'video' && panel.video_id) {
    body = (
      <>
        <div className="board-panel__video">
          <iframe title={panel.title || 'Video'} loading="lazy" allow="autoplay; encrypted-media; picture-in-picture"
                  src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(panel.video_id)}?autoplay=1&mute=1&playsinline=1&rel=0`} />
        </div>
        {panel.title && <div className="board-panel__caption">{panel.title}</div>}
      </>
    );
  }
  if (!body) return null;

  return (
    <>
      <div className="board-panel__header">{panel.header}</div>
      <div className="board-panel__content">{body}</div>
      <Pager page={page} pages={pages} onPage={setPage} />
    </>
  );
}

export function Dashboard() {
  const board = useStore((s) => s.board);
  const tidy = useStore((s) => s.boardTidy);
  // The board on screen: kept a moment after it's cleared, so it can fade out.
  const [shown, setShown] = useState<Board | null>(board);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (board) {
      setShown(board);
      setLeaving(false);
      return;
    }
    if (!shown) return;
    setLeaving(true);
    const timer = window.setTimeout(() => { setShown(null); setLeaving(false); }, LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [board]);  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    document.documentElement.classList.toggle('stage-board', !!board);
    return () => document.documentElement.classList.remove('stage-board');
  }, [board]);

  if (!shown) return null;
  return (
    <section className={`board ${tidy ? 'board--tidy' : 'board--loose'} ${leaving ? 'board--leaving' : ''}`}
             aria-label={`Results: ${shown.title}`} key={shown.id}>
      <header className="board__head">
        <span>RESULTS // {shown.title.toUpperCase()}</span>
        <span>{shown.panels.length} BLOCKS</span>
      </header>
      <div className="board__grid">
        {shown.panels.map((panel, i) => {
          const loose = scatter(i, shown.id);
          return (
            <article key={panel.id} className={`board-panel board-panel--${panel.kind}`}
                     style={{ animationDelay: `${i * STAGGER_MS}ms`,
                              ['--dx' as string]: `${loose.dx}px`, ['--dy' as string]: `${loose.dy}px`,
                              ['--rot' as string]: `${loose.rot}deg` }}>
              <Panel panel={panel} />
              <span className="board-panel__corner board-panel__corner--l" aria-hidden="true" />
              <span className="board-panel__corner board-panel__corner--r" aria-hidden="true" />
            </article>
          );
        })}
      </div>
    </section>
  );
}
