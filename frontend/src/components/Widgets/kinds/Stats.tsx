import type { KindProps } from '.';
import { useStore } from '../../../state/store';

/** How busy this PC is: the same live readings as the side menu's. */
export function StatsWidget(_props: KindProps) {
  const metrics = useStore((s) => s.metrics);
  const rows: [string, number | null | undefined, string?][] = [
    ['CPU', metrics.cpu], ['RAM', metrics.mem, metrics.mem_used_gb && metrics.mem_total_gb
      ? `${metrics.mem_used_gb.toFixed(1)} of ${Math.round(metrics.mem_total_gb)} GB` : undefined],
    ['GPU', metrics.gpu, metrics.gpu_temp != null ? `${Math.round(metrics.gpu_temp)}°C` : undefined], ['Disk', metrics.disk],
  ];
  const known = rows.filter(([, value]) => typeof value === 'number') as [string, number, string?][];
  if (!known.length) return <p className="w-empty">No readings from the PC yet.</p>;
  return (
    <div className="w-stats">
      {known.map(([name, value, note]) => (
        <div className={`w-stat ${value >= 90 ? 'w-stat--high' : ''}`} key={name} title={note}>
          <span className="w-stat__name">{name}</span>
          <span className="w-stat__track"><span style={{ width: `${Math.max(1, Math.min(100, value))}%` }} /></span>
          <span className="w-stat__value">{Math.round(value)}%</span>
        </div>
      ))}
    </div>
  );
}
