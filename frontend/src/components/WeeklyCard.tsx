import { useEffect, useState } from 'react';

/**
 * 3.0 (the owner's list 80): the weekly JARVIS report -- what the owner used JARVIS for most, their top commands,
 * the busiest day, and anything that failed. Counts only; nothing leaves the PC.
 */

interface Report {
  from: string; to: string; requests: number; runs: number;
  top: { tool: string; name: string; ran: number; failed: number }[];
  asks: { text: string; times: number }[];
  failed: { tool: string; name: string; failed: number; ran: number }[];
  busiest: { day: string; name: string; runs: number } | null;
}

export function WeeklyCard() {
  const [report, setReport] = useState<Report | null>(null);

  useEffect(() => {
    const shown = (event: Event) => {
      const next = (event as CustomEvent<Report>).detail;
      if (next && Array.isArray(next.top)) setReport(next);
    };
    window.addEventListener('jarvis:weekly', shown);
    return () => window.removeEventListener('jarvis:weekly', shown);
  }, []);

  if (!report) return null;
  const most = Math.max(1, ...report.top.map((t) => t.ran));
  return (
    <section className="weekly" aria-label="Weekly report">
      <div className="vnote-card__head">
        <span className="vnote-card__title">Your week with JARVIS</span>
        <button type="button" className="vnote-card__close" aria-label="Close" onClick={() => setReport(null)}>×</button>
      </div>
      <p className="weekly__sub">
        {report.from} to {report.to} · {report.requests} request{report.requests === 1 ? '' : 's'}
        {report.busiest ? ` · busiest: ${report.busiest.name}` : ''}
      </p>
      {report.top.length > 0 ? (
        <ul className="weekly__bars">
          {report.top.map((t) => (
            <li key={t.tool}>
              <span className="weekly__name">{t.name}</span>
              <span className="weekly__bar" style={{ width: `${Math.round((t.ran / most) * 100)}%` }} />
              <span className="weekly__count">{t.ran}</span>
            </li>
          ))}
        </ul>
      ) : <p className="weekly__sub">No commands ran this week.</p>}
      {report.asks.length > 0 && (
        <>
          <div className="weekly__head">Top commands</div>
          <ol className="weekly__asks">
            {report.asks.map((a) => <li key={a.text}>“{a.text}” <span className="weekly__times">×{a.times}</span></li>)}
          </ol>
        </>
      )}
      <div className="weekly__head">What failed</div>
      {report.failed.length > 0 ? (
        <ul className="weekly__asks">
          {report.failed.map((f) => <li key={f.tool}>{f.name}: {f.failed} of {f.ran}</li>)}
        </ul>
      ) : <p className="weekly__sub">Nothing failed.</p>}
    </section>
  );
}
