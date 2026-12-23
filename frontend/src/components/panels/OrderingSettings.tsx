import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * 3.0 ordering from trusted shops, in Settings: the limits JARVIS orders inside without asking, and the order log.
 * Everything shown comes from the backend; JARVIS keeps only a card's name and last 4 digits.
 */
interface Config {
  alone: boolean; per_order: number; per_month: number; currency: string; trusted: string[];
  card: { label: string; last4: string }; undo_s: number;
}
interface Shop { name: string; title: string; pretend: boolean; can_cancel: boolean }
interface Order {
  id: string; at: string; status: string; shop_title: string; item: string; quantity: number; total: number;
  currency: string; pretend: boolean; asked: boolean; number: string; note: string; until?: string;
}
interface Status { config: Config; allowed: boolean; undo_choices: number[]; shops: Shop[]; spent: number; orders: Order[] }

export const money = (cents: number, currency: string) => {
  try {
    return new Intl.NumberFormat([], { style: 'currency', currency }).format(cents / 100);
  } catch {
    return `${(cents / 100).toFixed(2)} ${currency}`;
  }
};
const windowWords = (s: number) => (s < 60 ? `${s} seconds` : s === 60 ? '1 minute' : `${s / 60} minutes`);

export function OrderingSettings() {
  const heldOrders = useStore((s) => s.heldOrders);
  const [status, setStatus] = useState<Status | null>(null);
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');
  const [asking, setAsking] = useState(false);
  const [card, setCard] = useState({ label: '', last4: '' });

  const load = useCallback(() => {
    api.get<Status>('/shopping')
      .then((found) => { setStatus(found); setCard(found.config.card); setProblem(''); })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'Ordering didn’t load.'));
  }, []);
  useEffect(() => { load(); }, [load, heldOrders.length]);

  const save = async (changes: Partial<Config>) => {
    setAsking(false);
    try {
      const done = await api.post<{ message: string }>('/shopping/settings', changes);
      setSaid(done.message);
      setProblem('');
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'That didn’t save.');
    } finally {
      load();
    }
  };
  const cancel = async (id: string) => {
    try {
      const done = await api.post<{ message: string }>('/shopping/cancel', { id });
      setSaid(done.message);
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'It didn’t cancel.');
    } finally {
      load();
    }
  };

  if (!status) {
    return (
      <div className="panel__section">
        <div className="panel__section-title">Ordering</div>
        {problem ? <p className="desk-settings__problem">{problem}</p> : <div className="control__help">Loading…</div>}
      </div>
    );
  }
  const { config } = status;
  return (
    <div className="panel__section">
      <div className="panel__section-title">Ordering</div>
      <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.9rem' }}>
        JARVIS can order from shops you trust without asking, inside these limits. Anything outside them asks
        first. Every order waits {windowWords(config.undo_s)} before it goes: say “cancel that order” to stop it.
        JARVIS never signs in to shops, never types card details and never uses a shop’s website: a shop is a
        plugin that talks to the shop’s own ordering service, or the practice shop (pretend).
      </p>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Order on its own</div>
        <div className="control__help">
          {config.alone ? 'On: orders inside your limits go without asking.' : 'Off: every order asks you first.'}
          {!status.allowed && ' It needs the “Order on its own” permission (Permissions).'}
        </div>
        <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
          {config.alone ? (
            <button className="btn btn--small btn--primary" onClick={() => void save({ alone: false })}>Turn it off</button>
          ) : asking ? (
            <>
              <span className="control__help" style={{ flexBasis: '100%' }}>
                JARVIS will spend up to {money(Math.round(config.per_order * 100), config.currency)} an order and{' '}
                {money(Math.round(config.per_month * 100), config.currency)} a month at your trusted shops, on your
                limited card, without asking. Turn it on?
              </span>
              <button className="btn btn--small btn--primary" onClick={() => void save({ alone: true })}>Yes, turn it on</button>
              <button className="btn btn--small" onClick={() => setAsking(false)}>Cancel</button>
            </>
          ) : (
            <button className="btn btn--small" disabled={!status.allowed} onClick={() => setAsking(true)}>Turn on…</button>
          )}
        </div>
      </div>

      <div className="control">
        <div>
          <div className="control__label">Limit per order</div>
          <div className="control__help">In {config.currency}</div>
        </div>
        <input className="text-input" type="number" min={0} step={1} defaultValue={config.per_order} key={`po${config.per_order}`}
               aria-label="Limit per order" style={{ width: '6rem' }}
               onBlur={(e) => { const v = Number(e.target.value); if (v !== config.per_order) void save({ per_order: v }); }} />
      </div>
      <div className="control">
        <div>
          <div className="control__label">Limit per month</div>
          <div className="control__help">{money(status.spent, config.currency)} so far this month</div>
        </div>
        <input className="text-input" type="number" min={0} step={1} defaultValue={config.per_month} key={`pm${config.per_month}`}
               aria-label="Limit per month" style={{ width: '6rem' }}
               onBlur={(e) => { const v = Number(e.target.value); if (v !== config.per_month) void save({ per_month: v }); }} />
      </div>
      <div className="control">
        <div>
          <div className="control__label">Undo window</div>
          <div className="control__help">How long an order waits before it goes</div>
        </div>
        <select className="text-input" value={config.undo_s} aria-label="Undo window"
                onChange={(e) => void save({ undo_s: Number(e.target.value) })}>
          {status.undo_choices.map((s) => <option key={s} value={s}>{windowWords(s)}</option>)}
        </select>
      </div>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Limited card</div>
        <div className="control__help">
          Use a separate card with its own low limit at your shops (many banks give virtual cards). JARVIS keeps only
          its name and last 4 digits, to check a shop charges that card and no other.
        </div>
        <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
          <input className="text-input" placeholder="Name, e.g. Shopping card" value={card.label} maxLength={40}
                 aria-label="Card name" onChange={(e) => setCard({ ...card, label: e.target.value })} />
          <input className="text-input" placeholder="Last 4" value={card.last4} maxLength={4} inputMode="numeric"
                 aria-label="Last 4 digits" style={{ width: '5rem' }}
                 onChange={(e) => setCard({ ...card, last4: e.target.value.replace(/\D/g, '').slice(0, 4) })} />
          <button className="btn btn--small" onClick={() => void save({ card })}
                  disabled={card.label === config.card.label && card.last4 === config.card.last4}>Save card</button>
        </div>
      </div>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Trusted shops</div>
        {status.shops.map((shop) => {
          const trusted = config.trusted.includes(shop.name);
          return (
            <label key={shop.name} className="control__help" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' }}>
              <input type="checkbox" checked={trusted}
                     onChange={() => void save({ trusted: trusted ? config.trusted.filter((n) => n !== shop.name) : [...config.trusted, shop.name] })} />
              {shop.title}{shop.pretend ? ' (pretend: nothing is bought, no money moves)' : ''}
            </label>
          );
        })}
        {status.shops.length === 1 && (
          <div className="control__help" style={{ marginTop: '0.3rem' }}>
            For a real shop, add a shop plugin (Plugins).
          </div>
        )}
      </div>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Order log</div>
        {status.orders.length === 0 && <div className="control__help">Nothing’s been ordered yet.</div>}
        {status.orders.slice(0, 12).map((order) => (
          <div key={order.id} className="control__help" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' }}>
            <span style={{ flex: 1 }}>
              {order.quantity > 1 ? `${order.quantity} × ` : ''}{order.item} from {order.shop_title},{' '}
              {money(order.total, order.currency)}: {order.status}
              {order.number ? ` (order ${order.number})` : ''}{order.asked ? ', you said yes' : ''}
              {order.note && order.status !== 'cancelled' ? ` (${order.note})` : ''}
              {' · '}{new Date(order.at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}
            </span>
            {order.status === 'held' && (
              <button className="btn btn--small btn--primary" onClick={() => void cancel(order.id)}>Cancel</button>
            )}
          </div>
        ))}
      </div>
      {said && <div className="control__help" role="status" style={{ marginTop: '0.3rem' }}>{said}</div>}
      {problem && <p className="desk-settings__problem">{problem}</p>}
    </div>
  );
}
