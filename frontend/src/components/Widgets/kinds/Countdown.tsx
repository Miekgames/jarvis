import type { KindProps } from '.';
import { inOrder, left, partsOf, targetParts } from '../../../lib/countdown';
import { daysUntil } from '../../../lib/widgets';
import { Arrived, Units, useCountdowns } from '../../Countdowns';
import { useTick } from '../hooks';

/** Days until one day ("days until Christmas"), or every countdown there is. */
export function CountdownWidget({ widget }: KindProps) {
  return widget.settings.until ? <Days until={String(widget.settings.until)} to={widget.title.replace(/^(?:days?\s+)?(?:until|till|to)\s+/i, '')} /> : <Every />;
}

function Days({ until, to }: { until: string; to: string }) {
  const now = new Date(useTick(true, 60_000));
  const days = daysUntil(until, now);
  if (days === null) return <p className="w-empty">That day isn’t a date I can count to.</p>;
  const [year, month, day] = until.split('-').map(Number);
  return (
    <div className="w-big">
      <div className="w-big__value">{Math.abs(days)}</div>
      <div className="w-big__name">
        {days === 0 ? `days: ${to} is today` : `${Math.abs(days) === 1 ? 'day' : 'days'} ${days < 0 ? 'since' : 'until'} ${to}`}
      </div>
      <div className="w-big__note">
        {new Date(year, month - 1, day).toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })}
      </div>
    </div>
  );
}

function Every() {
  const { items } = useCountdowns();
  const now = new Date(useTick(items.length > 0));
  if (!items.length) return <p className="w-empty">No countdowns. Say “countdown to my birthday”.</p>;
  const here = partsOf(now);
  return (
    <div className="w-list">
      {inOrder(items, here).map((item) => {
        const l = left(here, targetParts(item));
        return (
          <div className="w-count" key={item.id}>
            <div className="w-count__name">{item.title}</div>
            {l ? <Units l={l} /> : <Arrived item={item} now={now} />}
          </div>
        );
      })}
    </div>
  );
}
