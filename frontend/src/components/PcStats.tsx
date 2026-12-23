import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { useStore, type Metrics } from '../state/store';
import { Sparkline } from './Sparkline';

/** 3.0 (the owner's list 22): the live PC stats on the side of the screen -- processor, graphics card, video memory,
 *  memory, drive, temperatures, uptime and JARVIS's version -- from the same readings the side menu has, every few
 *  seconds. "Show my PC stats" / "hide the stats", or "All stats" in the side menu. The health check button asks
 *  /system/pc-health, which only reads. */

interface Finding { level: 'act' | 'watch'; what: string; do: string; key: string }
interface Health { summary: string; findings: Finding[]; now: string; version: string }

const KEPT = 'jarvis.pcstats';

function kb(value?: number): string {
  if (!value) return '0 KB/s';
  if (value > 1_048_576) return `${(value / 1_048_576).toFixed(1)} MB/s`;
  return `${(value / 1024).toFixed(0)} KB/s`;
}

function upFor(seconds?: number): string {
  if (seconds == null) return '—';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days} d ${hours} h`;
  if (hours) return `${hours} h ${minutes} min`;
  return `${minutes} min`;
}

const pct = (value?: number | null) => (typeof value === 'number' ? `${Math.round(value)}%` : '—');

export function PcStats() {
  const [open, setOpen] = useState(() => localStorage.getItem(KEPT) === 'on');
  const metrics = useStore((s) => s.metrics);
  const history = useStore((s) => s.metricHistory);
  const [version, setVersion] = useState('');
  const [health, setHealth] = useState<Health | null>(null);
  const [checking, setChecking] = useState(false);
  const [problem, setProblem] = useState('');

  useEffect(() => {
    const toggle = (event: Event) => {
      const on = (event as CustomEvent<{ on?: boolean }>).detail?.on;
      setOpen((was) => (typeof on === 'boolean' ? on : !was));
    };
    window.addEventListener('jarvis:pcstats', toggle);
    return () => window.removeEventListener('jarvis:pcstats', toggle);
  }, []);

  useEffect(() => {
    try { localStorage.setItem(KEPT, open ? 'on' : 'off'); } catch { /* private mode */ }
  }, [open]);

  useEffect(() => {
    if (!open || version) return;
    api.get<{ jarvis_version?: string }>('/system/info')
      .then((info) => setVersion(info.jarvis_version ?? ''))
      .catch(() => {});
  }, [open, version]);

  if (!open) return null;

  const series = (key: keyof Metrics) => history.map((m) => m[key] as number | null | undefined);
  const temps = Object.values(metrics.temps ?? {}).filter((t) => typeof t === 'number') as number[];
  const hottest = temps.length ? Math.max(...temps) : null;

  const rows: { name: string; value: string; note?: string; trend?: (number | null | undefined)[]; high?: boolean }[] = [
    { name: 'CPU', value: pct(metrics.cpu), trend: series('cpu'), high: (metrics.cpu ?? 0) >= 90,
      note: hottest != null ? `${Math.round(hottest)}°C` : 'temp not reported by Windows' },
  ];
  if (metrics.gpu != null) {
    rows.push({ name: 'GPU', value: `${pct(metrics.gpu)}${metrics.gpu_temp != null ? ` · ${Math.round(metrics.gpu_temp)}°C` : ''}`,
                trend: series('gpu'), high: (metrics.gpu_temp ?? 0) >= 85, note: metrics.gpu_name ?? undefined });
  }
  if (metrics.gpu_mem_used_gb != null && metrics.gpu_mem_total_gb) {
    rows.push({ name: 'VRAM', value: `${metrics.gpu_mem_used_gb.toFixed(1)} / ${Math.round(metrics.gpu_mem_total_gb)} GB`,
                trend: series('gpu_mem'), high: (metrics.gpu_mem ?? 0) >= 95 });
  }
  rows.push({ name: 'RAM', value: metrics.mem_used_gb != null && metrics.mem_total_gb
      ? `${metrics.mem_used_gb.toFixed(1)} / ${Math.round(metrics.mem_total_gb)} GB` : pct(metrics.mem),
    trend: series('mem'), high: (metrics.mem ?? 0) >= 92, note: pct(metrics.mem) });
  rows.push({ name: 'DISK', value: metrics.disk_free_gb != null ? `${Math.round(metrics.disk_free_gb)} GB free` : pct(metrics.disk),
    trend: series('disk'), high: (metrics.disk ?? 0) >= 92,
    note: metrics.disk_total_gb ? `of ${Math.round(metrics.disk_total_gb)} GB (${pct(metrics.disk)} used)` : undefined });
  if (metrics.battery != null) {
    rows.push({ name: 'BATT', value: pct(metrics.battery), high: metrics.battery < 20,
                note: metrics.power_plugged ? 'plugged in' : 'on battery' });
  }

  const checkHealth = async () => {
    setChecking(true);
    setProblem('');
    try {
      setHealth(await api.get<Health>('/system/pc-health'));
    } catch {
      setProblem("The health check didn't answer. Try again in a moment.");
    } finally {
      setChecking(false);
    }
  };

  return (
    <aside className="pcstats" aria-label="PC stats">
      <div className="pcstats__head">
        <span className="pcstats__title">PC</span>
        <button className="pcstats__close" onClick={() => setOpen(false)} aria-label="Hide the PC stats">×</button>
      </div>
      {metrics.cpu == null ? (
        <p className="pcstats__empty">No readings from the PC yet.</p>
      ) : (
        <div className="pcstats__rows">
          {rows.map((row) => (
            <div className={`pcstats__row ${row.high ? 'pcstats__row--high' : ''}`} key={row.name} title={row.note}>
              <span className="pcstats__name">{row.name}</span>
              {row.trend ? <Sparkline values={row.trend} width={54} height={14} /> : <span />}
              <span className="pcstats__value">{row.value}</span>
              {row.note && <span className="pcstats__note">{row.note}</span>}
            </div>
          ))}
          <div className="pcstats__row">
            <span className="pcstats__name">NET</span><span />
            <span className="pcstats__value">↑ {kb(metrics.net_up)} ↓ {kb(metrics.net_down)}</span>
          </div>
          <div className="pcstats__row">
            <span className="pcstats__name">UP</span><span />
            <span className="pcstats__value">{upFor(metrics.uptime_seconds)}</span>
          </div>
          <div className="pcstats__row">
            <span className="pcstats__name">JARVIS</span><span />
            <span className="pcstats__value">{version ? `v${version}` : '—'}</span>
          </div>
        </div>
      )}
      <button className="mini-action pcstats__check" onClick={checkHealth} disabled={checking}>
        {checking ? 'Checking…' : 'Check its health'}
      </button>
      {problem && <p className="pcstats__problem">{problem}</p>}
      {health && (
        <div className="pcstats__health">
          <p className="pcstats__summary">{health.summary}</p>
          {health.findings.map((finding) => (
            <p className={`pcstats__finding pcstats__finding--${finding.level}`} key={finding.key}>
              {finding.what} <span>{finding.do}</span>
            </p>
          ))}
        </div>
      )}
    </aside>
  );
}
