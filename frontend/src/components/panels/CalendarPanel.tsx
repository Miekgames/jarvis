import { useCallback, useEffect, useMemo, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * The calendar: a month to look at, the picked day's events, and everything
 * to add, change or cancel one -- including repeating ones ("every Tuesday"),
 * all-day ones and stays over several days.
 *
 * Also: calendar files in and out (.ics, which Google, Outlook and Apple all
 * read), calendars linked by their private address (read only, checked every
 * half hour; linking one is at the PC itself because the address is a key),
 * and birthdays from "get to know you".
 */

type Every = 'day' | 'week' | 'month' | 'year';
interface Rule { every: Every; interval?: number; days?: number[]; nth?: number; weekday?: number; until?: string; count?: number }

interface CalEvent {
  id: string; title: string; start_at: string; end_at: string; all_day: boolean;
  location?: string; link?: string; description?: string; source?: string;
  repeat?: Rule | null; repeat_text?: string; alert?: number | null;
  series_id?: string; occurrence?: string;
}
interface Birthday { id: string; title: string; day: string; end_day: string }
interface Feed { id: string; name: string; site: string; checked?: string; problem?: string; count?: number }

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const NTH = ['', 'first', 'second', 'third', 'fourth'];
const ALERTS: [string, string][] = [
  ['', 'The usual (15 and 5 minutes before)'], ['0', 'No alert'], ['5', '5 minutes before'],
  ['10', '10 minutes before'], ['15', '15 minutes before'], ['30', '30 minutes before'],
  ['60', 'An hour before'], ['120', '2 hours before'], ['1440', 'A day before'],
];

// -- days -------------------------------------------------------------------
const pad = (n: number) => String(n).padStart(2, '0');
const keyOf = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const dateOf = (key: string) => new Date(`${key}T00:00:00`);
const plusDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const pyWeekday = (d: Date) => (d.getDay() + 6) % 7;            // Monday 0, as the server counts

function weekStartsOn(): number {
  try {
    const locale = new Intl.Locale(navigator.language) as any;
    const info = locale.getWeekInfo?.() ?? locale.weekInfo;
    if (info?.firstDay) return info.firstDay % 7;               // 7 = Sunday -> 0
  } catch { /* older browsers */ }
  return /-(US|CA|MX|BR|JP|PH|IL)$/i.test(navigator.language) ? 0 : 1;
}

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const shortDay = (d: Date) => d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
const longDay = (d: Date) => d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' });

function whenText(e: CalEvent): string {
  const start = new Date(e.start_at);
  const end = new Date(e.end_at);
  if (e.all_day) {
    const last = plusDays(end, -1);
    return keyOf(last) > keyOf(start) ? `All day, ${shortDay(start)} to ${shortDay(last)}` : 'All day';
  }
  return keyOf(end) !== keyOf(start) && end.getTime() - 1 > start.getTime()
    ? `${clock(e.start_at)} to ${shortDay(end)} ${clock(e.end_at)}`
    : `${clock(e.start_at)}–${clock(e.end_at)}`;
}

function alertText(e: CalEvent): string {
  if (e.alert === 0) return 'No alert';
  if (e.alert == null) return e.all_day ? 'No alert' : 'Alerts 15 and 5 minutes before';
  return `Alert ${ALERTS.find(([v]) => v === String(e.alert))?.[1].toLowerCase() ?? `${e.alert} minutes before`}`;
}

/** The days an event is on, from the first to the last (an end at midnight belongs to the day before). */
function daysOf(e: CalEvent): string[] {
  const start = new Date(e.start_at);
  const last = new Date(new Date(e.end_at).getTime() - 1);
  const out: string[] = [];
  for (let d = dateOf(keyOf(start)); keyOf(d) <= keyOf(last) && out.length < 62; d = plusDays(d, 1)) out.push(keyOf(d));
  return out.length ? out : [keyOf(start)];
}

// -- repeats ----------------------------------------------------------------
type RepeatKind = 'none' | 'day' | 'weekdays' | 'week' | 'weeks2' | 'month' | 'nth' | 'year' | 'kept';

function ordinal(n: number): string {
  const tens = n % 100;
  return `${n}${tens >= 11 && tens <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;
}

function nthOf(d: Date): number {
  const n = Math.ceil(d.getDate() / 7);
  return n <= 4 ? n : -1;
}

function repeatLabel(kind: RepeatKind, d: Date, kept: string): string {
  const weekday = WEEKDAYS[pyWeekday(d)];
  const nth = nthOf(d);
  return {
    none: "Doesn't repeat", day: 'Every day', weekdays: 'Every weekday (Monday to Friday)',
    week: `Every week on ${weekday}`, weeks2: `Every 2 weeks on ${weekday}`,
    month: `Every month on the ${ordinal(d.getDate())}`,
    nth: `Every month on the ${nth === -1 ? 'last' : NTH[nth]} ${weekday}`,
    year: `Every year on ${d.toLocaleDateString([], { day: 'numeric', month: 'long' })}`,
    kept: `As it is: ${kept}`,
  }[kind];
}

function ruleFor(kind: RepeatKind, d: Date, until: string, kept: Rule | null): Rule | null {
  const end = until ? { until } : {};
  switch (kind) {
    case 'day': return { every: 'day', interval: 1, ...end };
    case 'weekdays': return { every: 'week', interval: 1, days: [0, 1, 2, 3, 4], ...end };
    case 'week': return { every: 'week', interval: 1, days: [pyWeekday(d)], ...end };
    case 'weeks2': return { every: 'week', interval: 2, days: [pyWeekday(d)], ...end };
    case 'month': return { every: 'month', interval: 1, ...end };
    case 'nth': return { every: 'month', interval: 1, nth: nthOf(d), weekday: pyWeekday(d), ...end };
    case 'year': return { every: 'year', interval: 1, ...end };
    case 'kept': return kept ? { ...kept, ...(until ? { until } : {}) } : null;
    default: return null;
  }
}

function kindOf(rule: Rule | null | undefined): RepeatKind {
  if (!rule) return 'none';
  const n = rule.interval ?? 1;
  if (rule.count) return 'kept';
  if (rule.every === 'day' && n === 1) return 'day';
  if (rule.every === 'week' && n === 1 && rule.days?.join() === '0,1,2,3,4') return 'weekdays';
  if (rule.every === 'week' && (rule.days?.length ?? 1) === 1) return n === 1 ? 'week' : n === 2 ? 'weeks2' : 'kept';
  if (rule.every === 'month' && n === 1) return rule.nth ? 'nth' : 'month';
  if (rule.every === 'year' && n === 1) return 'year';
  return 'kept';
}

// -- the form -----------------------------------------------------------------
interface Draft {
  title: string; day: string; allDay: boolean; from: string; to: string; lastDay: string;
  repeat: RepeatKind; until: string; alert: string; where: string; notes: string;
}

function blankDraft(day: string): Draft {
  const now = new Date();
  const hour = day === keyOf(now) ? Math.min(now.getHours() + 1, 23) : 9;
  return { title: '', day, allDay: false, from: `${pad(hour)}:00`, to: `${pad(Math.min(hour + 1, 23))}:${hour === 23 ? '59' : '00'}`,
           lastDay: day, repeat: 'none', until: '', alert: '', where: '', notes: '' };
}

function draftOf(e: CalEvent): Draft {
  const start = new Date(e.start_at);
  const end = new Date(e.end_at);
  return {
    title: e.title, day: keyOf(start), allDay: e.all_day,
    from: `${pad(start.getHours())}:${pad(start.getMinutes())}`, to: `${pad(end.getHours())}:${pad(end.getMinutes())}`,
    lastDay: keyOf(e.all_day ? plusDays(end, -1) : end), repeat: kindOf(e.repeat), until: e.repeat?.until ?? '',
    alert: e.alert == null ? '' : String(e.alert), where: e.link || e.location || '', notes: e.description ?? '',
  };
}

function bodyOf(d: Draft, kept: Rule | null, withRepeat: boolean): Record<string, unknown> {
  const isLink = /^https?:\/\//i.test(d.where.trim());
  const body: Record<string, unknown> = {
    title: d.title.trim(), all_day: d.allDay, alert: d.alert === '' ? null : Number(d.alert),
    location: isLink ? '' : d.where.trim(), link: isLink ? d.where.trim() : '', description: d.notes.trim(),
  };
  if (d.allDay) {
    body.start_at = d.day;
    body.end_at = keyOf(plusDays(dateOf(d.lastDay >= d.day ? d.lastDay : d.day), 1));   // the day after the last
  } else {
    const start = new Date(`${d.day}T${d.from}`);
    let end = new Date(`${d.day}T${d.to}`);
    if (end <= start) end = new Date(end.getTime() + 86400000);                      // 11pm to 1am
    body.start_at = start.toISOString();
    body.end_at = end.toISOString();
  }
  if (withRepeat) body.repeat = ruleFor(d.repeat, dateOf(d.day), d.until, kept);
  return body;
}

function EventForm({ draft, kept, keptText, onChange, showRepeat }: {
  draft: Draft; kept: Rule | null; keptText: string; onChange: (d: Draft) => void; showRepeat: boolean;
}) {
  const set = (patch: Partial<Draft>) => onChange({ ...draft, ...patch });
  const day = dateOf(draft.day);
  const kinds: RepeatKind[] = ['none', 'day', 'weekdays', 'week', 'weeks2', 'month', 'nth', 'year'];
  if (kept && kindOf(kept) === 'kept') kinds.push('kept');
  return (
    <div className="cd-form">
      <label className="cd-form__row">What
        <input className="text-input" value={draft.title} maxLength={200} placeholder="Dentist"
               onChange={(e) => set({ title: e.target.value })} />
      </label>
      <div className="cd-form__pair">
        <label className="cd-form__row">{draft.allDay ? 'First day' : 'Day'}
          <input className="text-input" type="date" value={draft.day} required
                 onChange={(e) => e.target.value && set({ day: e.target.value, lastDay: draft.lastDay < e.target.value ? e.target.value : draft.lastDay })} />
        </label>
        {draft.allDay && (
          <label className="cd-form__row">Last day
            <input className="text-input" type="date" value={draft.lastDay} min={draft.day}
                   onChange={(e) => e.target.value && set({ lastDay: e.target.value })} />
          </label>
        )}
      </div>
      {!draft.allDay && (
        <div className="cd-form__pair">
          <label className="cd-form__row">From
            <input className="text-input" type="time" value={draft.from} onChange={(e) => e.target.value && set({ from: e.target.value })} />
          </label>
          <label className="cd-form__row">To
            <input className="text-input" type="time" value={draft.to} onChange={(e) => e.target.value && set({ to: e.target.value })} />
          </label>
        </div>
      )}
      <label className="plugin__switch cal-form__allday">
        <input type="checkbox" checked={draft.allDay}
               onChange={(e) => set({ allDay: e.target.checked,
                                      ...(!e.target.checked && draft.from === draft.to ? { from: '09:00', to: '10:00' } : {}) })} /> All day
      </label>
      {showRepeat && (
        <div className="cd-form__pair">
          <label className="cd-form__row">Repeats
            <select className="select" value={draft.repeat} onChange={(e) => set({ repeat: e.target.value as RepeatKind })}>
              {kinds.map((k) => <option key={k} value={k}>{repeatLabel(k, day, keptText)}</option>)}
            </select>
          </label>
          {draft.repeat !== 'none' && (
            <label className="cd-form__row">Until (optional)
              <input className="text-input" type="date" value={draft.until} min={draft.day}
                     onChange={(e) => set({ until: e.target.value })} />
            </label>
          )}
        </div>
      )}
      <label className="cd-form__row">Alert
        <select className="select" value={draft.alert} onChange={(e) => set({ alert: e.target.value })}>
          {ALERTS.map(([v, label]) => (
            <option key={v} value={v}>{v === '' && draft.allDay ? 'The usual (none for all-day events)' : label}</option>
          ))}
        </select>
      </label>
      <label className="cd-form__row">Where, or a meeting link (optional)
        <input className="text-input" value={draft.where} maxLength={500} onChange={(e) => set({ where: e.target.value })} />
      </label>
      <label className="cd-form__row">Notes (optional)
        <textarea className="text-input" rows={2} value={draft.notes} maxLength={4000}
                  onChange={(e) => set({ notes: e.target.value })} />
      </label>
    </div>
  );
}

// -- the screen ---------------------------------------------------------------
interface Editing { event: CalEvent | null; draft: Draft; which: 'this' | 'all'; kept: Rule | null; keptText: string }

const editingOf = (e: CalEvent, which: 'this' | 'all'): Editing =>
  ({ event: e, draft: draftOf(e), which, kept: e.repeat ?? null, keptText: e.repeat_text ?? '' });

export function CalendarPanel() {
  const today = keyOf(new Date());
  const firstWeekday = useMemo(weekStartsOn, []);
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [picked, setPicked] = useState(today);
  const [events, setEvents] = useState<CalEvent[]>([]);
  const [birthdays, setBirthdays] = useState<Birthday[]>([]);
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [atPc, setAtPc] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [open, setOpen] = useState<string | null>(null);               // the event shown in full
  const [editing, setEditing] = useState<Editing | null>(null);
  const [asking, setAsking] = useState<string | null>(null);           // "cancel it?" for this id
  const [busy, setBusy] = useState(false);
  const [words, setWords] = useState('');
  const [understood, setUnderstood] = useState<{ event: Record<string, unknown>; says: string; assumed: string[] } | null>(null);

  // The weeks on screen: from the start of the week the 1st is in, to the end of the week the last day is in.
  const gridStart = useMemo(() => plusDays(month, -((month.getDay() - firstWeekday + 7) % 7)), [month, firstWeekday]);
  const gridDays = useMemo(() => {
    const last = new Date(month.getFullYear(), month.getMonth() + 1, 0);
    const end = plusDays(last, (firstWeekday + 6 - last.getDay() + 7) % 7);
    const out: Date[] = [];
    for (let d = gridStart; d <= end; d = plusDays(d, 1)) out.push(d);
    return out;
  }, [month, gridStart, firstWeekday]);

  const load = useCallback(async () => {
    const first = keyOf(gridDays[0]);
    const last = keyOf(gridDays[gridDays.length - 1]);
    try {
      const found = await api.get<{ events: CalEvent[]; birthdays?: Birthday[] }>(`/calendar?from=${first}&to=${last}`);
      setEvents(found.events);
      setBirthdays(found.birthdays ?? []);
      setLoaded(true);
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : 'The calendar could not be read.');
    }
  }, [gridDays]);

  const loadFeeds = useCallback(async () => {
    try {
      const found = await api.get<{ feeds: Feed[]; at_pc: boolean }>('/calendar/feeds');
      setFeeds(found.feeds);
      setAtPc(found.at_pc);
    } catch { /* shown as none */ }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadFeeds(); }, [loadFeeds]);
  useEffect(() => {
    const onChange = () => { void load(); };
    window.addEventListener('jarvis:calendar', onChange);
    return () => window.removeEventListener('jarvis:calendar', onChange);
  }, [load]);

  const byDay = useMemo(() => {
    const map = new Map<string, { events: CalEvent[]; birthdays: Birthday[] }>();
    const slot = (k: string) => { if (!map.has(k)) map.set(k, { events: [], birthdays: [] }); return map.get(k)!; };
    for (const e of events) for (const k of daysOf(e)) slot(k).events.push(e);
    for (const b of birthdays) slot(b.day).birthdays.push(b);
    for (const v of map.values()) v.events.sort((a, b) => Number(b.all_day) - Number(a.all_day) || a.start_at.localeCompare(b.start_at));
    return map;
  }, [events, birthdays]);

  const feedName = (source?: string) => feeds.find((f) => `feed:${f.id}` === source)?.name ?? 'a linked calendar';
  const fromFeed = (e: CalEvent) => (e.source ?? '').startsWith('feed:');

  const run = async (work: () => Promise<string | void>) => {
    setBusy(true); setError(''); setNote('');
    try {
      const said = await work();
      if (said) setNote(said);
      await load();
      return true;
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : 'That did not work.');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const pick = (key: string) => {
    setPicked(key); setOpen(null); setAsking(null);
    const d = dateOf(key);
    if (d.getMonth() !== month.getMonth() || d.getFullYear() !== month.getFullYear()) setMonth(new Date(d.getFullYear(), d.getMonth(), 1));
  };
  const goMonth = (step: number) => {
    const next = new Date(month.getFullYear(), month.getMonth() + step, 1);
    setMonth(next);
    setPicked(keyOf(next.getMonth() === new Date().getMonth() && next.getFullYear() === new Date().getFullYear() ? new Date() : next));
    setOpen(null);
  };

  const save = async () => {
    if (!editing) return;
    const { event, draft, which, kept } = editing;
    if (!draft.title.trim()) { setError('It needs a name.'); return; }
    const done = await run(async () => {
      if (!event) {
        await api.post('/calendar', bodyOf(draft, kept, true));
        setWords('');
        return `Added ${draft.title.trim()}.`;
      }
      const oneOfMany = !!event.series_id;
      const id = event.id;
      await api.patch(`/calendar/${encodeURIComponent(id)}?which=${oneOfMany ? which : 'this'}`,
                      bodyOf(draft, kept, !oneOfMany || which === 'all'));
      return oneOfMany && which === 'this' ? 'Changed this time only.' : 'Saved.';
    });
    if (done) { pick(draft.day); setEditing(null); }
  };

  const cancel = (e: CalEvent, which: 'this' | 'following' | 'all') => run(async () => {
    await api.del(`/calendar/${encodeURIComponent(e.id)}?which=${which}`);
    setAsking(null); setOpen(null);
    return which === 'this' && e.series_id ? `Cancelled ${e.title} on ${shortDay(new Date(e.start_at))}; the others stay.`
      : which === 'following' ? `Cancelled ${e.title} from ${shortDay(new Date(e.start_at))} on.` : `Cancelled ${e.title}.`;
  });

  const understand = () => run(async () => {
    setUnderstood(null);
    const found = await api.post<{ event: Record<string, unknown>; says: string; assumed: string[] }>('/calendar/understand', { words });
    setUnderstood(found);
  });
  const addUnderstood = () => understood && run(async () => {
    await api.post('/calendar', understood.event);
    const start = String(understood.event.start_at);
    const key = start.length === 10 ? start : keyOf(new Date(start));
    setUnderstood(null); setWords('');
    pick(key);
    return `Added: ${understood.says}`;
  });

  const bringIn = async (file: File | undefined) => {
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) { setError('That file is bigger than 5 MB.'); return; }
    const text = await file.text();
    await run(async () => (await api.post<{ message: string }>('/calendar/import', { text })).message);
  };

  const day = byDay.get(picked) ?? { events: [], birthdays: [] };
  const pickedDate = dateOf(picked);
  const dows = Array.from({ length: 7 }, (_, i) => plusDays(gridStart, i).toLocaleDateString([], { weekday: 'short' }));

  return (
    <>
      <div className="panel__section">
        <div className="cal-head">
          <button className="mini-action" onClick={() => goMonth(-1)} aria-label="The month before">‹</button>
          <strong>{month.toLocaleDateString([], { month: 'long', year: 'numeric' })}</strong>
          <button className="mini-action" onClick={() => goMonth(1)} aria-label="The month after">›</button>
          <button className="mini-action" onClick={() => pick(today)} disabled={picked === today}>Today</button>
        </div>
        <div className="cal-grid" role="grid" aria-label="Month">
          {dows.map((name) => <div className="cal-grid__dow" key={name}>{name}</div>)}
          {gridDays.map((d) => {
            const k = keyOf(d);
            const here = byDay.get(k);
            const all = [...(here?.birthdays ?? []).map((b) => ({ id: b.id, title: b.title, kind: 'birthday' })),
                         ...(here?.events ?? []).map((e) => ({ id: e.id, title: e.title, kind: fromFeed(e) ? 'feed' : 'own' }))];
            return (
              <button key={k} role="gridcell" aria-selected={k === picked}
                      aria-label={`${longDay(d)}${all.length ? `, ${all.length} on` : ''}`}
                      className={`cal-day${d.getMonth() !== month.getMonth() ? ' cal-day--other' : ''}`
                                 + `${k === today ? ' cal-day--today' : ''}${k === picked ? ' cal-day--picked' : ''}`}
                      onClick={() => pick(k)}>
                <span className="cal-day__n">{d.getDate()}</span>
                {all.slice(0, 2).map((x) => <span key={x.id} className={`cal-day__chip cal-day__chip--${x.kind}`}>{x.title}</span>)}
                {all.length > 2 && <span className="cal-day__more">+{all.length - 2}</span>}
                {all.length > 0 && (
                  <span className="cal-day__dots">
                    {all.slice(0, 3).map((x) => <i key={x.id} className={`cal-dot cal-dot--${x.kind}`} />)}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        {!loaded && !error && <p className="control__help">Reading the calendar…</p>}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">{picked === today ? 'Today' : longDay(pickedDate)}</div>
        {note && <p className="cd-form__found" role="status">{note}</p>}
        {error && <p className="cd-form__error" role="alert">{error}</p>}
        {loaded && day.events.length === 0 && day.birthdays.length === 0 && <p className="empty">Nothing on.</p>}
        {day.birthdays.map((b) => (
          <div className="cd-row" key={b.id}>
            <div className="cd-row__top"><strong>🎂 {b.title}</strong><span className="row__meta">All day</span></div>
            <div className="control__help">From “get to know you” (Your people); change it there.</div>
          </div>
        ))}
        {day.events.map((e) => {
          const isOpen = open === e.id;
          const readOnly = fromFeed(e);
          return (
            <div className="cd-row" key={e.id}>
              <button className="cal-event" onClick={() => { setOpen(isOpen ? null : e.id); setAsking(null); }} aria-expanded={isOpen}
                      aria-label={`${e.title}, ${whenText(e)}${e.repeat_text ? `, ${e.repeat_text}` : ''}`}>
                <span className="cd-row__top">
                  <strong>{e.title}</strong>
                  <span className="row__meta">{whenText(e)}</span>
                </span>
                {(e.repeat_text || e.location || readOnly) && (
                  <span className="control__help">
                    {[e.repeat_text && `↻ ${e.repeat_text}`, e.location, readOnly && `from ${feedName(e.source)}`].filter(Boolean).join(' · ')}
                  </span>
                )}
              </button>
              {isOpen && (
                <div className="cal-event__more">
                  <div className="control__help">{alertText(e)}</div>
                  {e.link && <div className="control__help"><a href={e.link} target="_blank" rel="noreferrer">{e.link}</a></div>}
                  {e.description && <div className="control__help cal-event__notes">{e.description}</div>}
                  {readOnly ? (
                    <div className="control__help">This comes from {feedName(e.source)}; change or cancel it there.</div>
                  ) : asking === e.id ? (
                    <div className="cd-row__actions">
                      {e.series_id ? (
                        <>
                          <button className="mini-action mini-action--danger" disabled={busy} onClick={() => void cancel(e, 'this')}>Cancel this time</button>
                          <button className="mini-action mini-action--danger" disabled={busy} onClick={() => void cancel(e, 'following')}>This and later ones</button>
                          <button className="mini-action mini-action--danger" disabled={busy} onClick={() => void cancel(e, 'all')}>Every time</button>
                        </>
                      ) : (
                        <button className="mini-action mini-action--danger" disabled={busy} onClick={() => void cancel(e, 'this')}>Yes, cancel it</button>
                      )}
                      <button className="mini-action" onClick={() => setAsking(null)}>Keep it</button>
                    </div>
                  ) : (
                    <div className="cd-row__actions">
                      {e.series_id ? (
                        <>
                          <button className="mini-action" onClick={() => setEditing(editingOf(e, 'this'))}>Change this time</button>
                          <button className="mini-action" onClick={() => setEditing(editingOf(e, 'all'))}>Change every time</button>
                        </>
                      ) : (
                        <button className="mini-action" onClick={() => setEditing(editingOf(e, 'this'))}>Change</button>
                      )}
                      <button className="mini-action mini-action--danger" onClick={() => setAsking(e.id)}>Cancel…</button>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
        {!editing && (
          <div className="cd-row__actions">
            <button className="btn btn--primary" onClick={() => { setEditing({ event: null, draft: blankDraft(picked), which: 'this', kept: null, keptText: '' }); setUnderstood(null); }}>
              Add on {picked === today ? 'today' : shortDay(pickedDate)}
            </button>
          </div>
        )}
      </div>

      {editing && (
        <div className="panel__section">
          <div className="panel__section-title">
            {!editing.event ? 'A new event' : editing.event.series_id
              ? (editing.which === 'this' ? `Change ${editing.event.title} on ${shortDay(new Date(editing.event.start_at))} only`
                                          : `Change every ${editing.event.title}`)
              : `Change ${editing.event.title}`}
          </div>
          {editing.event?.series_id && editing.which === 'all' && (
            <p className="control__help">A new time or day moves every one of them by the same amount.</p>
          )}
          <EventForm draft={editing.draft} kept={editing.kept} keptText={editing.keptText || 'as you said it'}
                     showRepeat={!editing.event?.series_id || editing.which === 'all'}
                     onChange={(draft) => setEditing({ ...editing, draft })} />
          <div className="cd-row__actions">
            <button className="btn btn--primary" disabled={busy || !editing.draft.title.trim()} onClick={() => void save()}>
              {editing.event ? 'Save' : 'Add it'}
            </button>
            <button className="btn" disabled={busy} onClick={() => setEditing(null)}>Never mind</button>
          </div>
        </div>
      )}

      <div className="panel__section">
        <div className="panel__section-title">Or just say it</div>
        <div className="cd-form">
          <div className="cd-form__find">
            <input className="text-input" style={{ flex: 1 }} value={words} maxLength={300}
                   placeholder="football every Tuesday at 7pm"
                   onChange={(e) => { setWords(e.target.value); setUnderstood(null); }}
                   onKeyDown={(e) => { if (e.key === 'Enter' && words.trim()) void understand(); }} />
            <button className="mini-action" disabled={busy || !words.trim()} onClick={() => void understand()}>Read it</button>
          </div>
          {understood && (
            <>
              <div className="cd-form__found">{understood.says}
                {understood.assumed.length > 0 && <> ({understood.assumed.join('; ')})</>}
              </div>
              <div className="cd-form__actions">
                <button className="btn btn--primary" disabled={busy} onClick={() => void addUnderstood()}>Add it</button>
                <button className="btn" disabled={busy} onClick={() => {
                  const ev = understood.event as any;
                  const start = String(ev.start_at);
                  const shown: CalEvent = { id: '', title: ev.title, all_day: !!ev.all_day, repeat: ev.repeat, alert: ev.alert, location: ev.location,
                    start_at: start.length === 10 ? dateOf(start).toISOString() : start,
                    end_at: String(ev.end_at).length === 10 ? dateOf(String(ev.end_at)).toISOString() : String(ev.end_at) };
                  setEditing({ event: null, draft: draftOf(shown), which: 'this', kept: ev.repeat ?? null, keptText: '' });
                  setUnderstood(null);
                }}>Change it first</button>
              </div>
            </>
          )}
          <p className="control__help">The same works by voice or in the chat: “add the dentist on Friday at 3pm to my calendar”,
            “what’s on this weekend?”, “cancel football this week”.</p>
        </div>
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Calendars you've linked</div>
        <p className="control__help">
          Google, Outlook and Apple calendars, read only and checked every half hour. Their events show here and in
          your brief; change them in the calendar they come from.
        </p>
        {feeds.length === 0 && <p className="empty">None linked.</p>}
        {feeds.map((f) => (
          <div className="cd-row" key={f.id}>
            <div className="cd-row__top">
              <strong>{f.name}</strong>
              <span className="row__meta">{f.count ?? 0} event{f.count === 1 ? '' : 's'}</span>
            </div>
            <div className="control__help">
              {f.site}{f.checked && ` · checked ${new Date(f.checked).toLocaleString([], { hour: 'numeric', minute: '2-digit', day: 'numeric', month: 'short' })}`}
            </div>
            {f.problem && <div className="cd-form__error">{f.problem}</div>}
            <div className="cd-row__actions">
              <button className="mini-action mini-action--danger" disabled={busy}
                      onClick={() => void run(async () => { await api.del(`/calendar/feeds/${f.id}`); await loadFeeds(); return `Unlinked ${f.name}; its events are gone from here.`; })}>
                Unlink
              </button>
            </div>
          </div>
        ))}
        {feeds.length > 0 && (
          <div className="cd-row__actions">
            <button className="mini-action" disabled={busy}
                    onClick={() => void run(async () => { await api.post('/calendar/feeds/refresh'); await loadFeeds(); return 'Checked them all.'; })}>
              Check them now
            </button>
          </div>
        )}
        {atPc ? <LinkFeed busy={busy} run={run} onLinked={loadFeeds} /> : (
          <p className="control__help">
            Link one at the PC itself: a calendar’s private address is a key to it, so it’s only typed in there.
            You can unlink one from anywhere.
          </p>
        )}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Calendar files</div>
        <p className="control__help">
          A .ics file is what every calendar app reads. Save JARVIS's calendar as one to copy it into another app, or
          bring one in (the same file again brings its events up to date rather than doubling them).
        </p>
        <div className="cd-row__actions">
          <a className="btn" href="/api/calendar/file.ics" download="JARVIS calendar.ics">Save as a .ics file</a>
          <label className="btn cal-file">
            Bring in a .ics file
            <input type="file" accept=".ics,text/calendar" disabled={busy}
                   onChange={(e) => { void bringIn(e.target.files?.[0]); e.target.value = ''; }} />
          </label>
        </div>
      </div>
    </>
  );
}

function LinkFeed({ busy, run, onLinked }: {
  busy: boolean; run: (work: () => Promise<string | void>) => Promise<boolean>; onLinked: () => Promise<void>;
}) {
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [linking, setLinking] = useState(false);
  const link = async () => {
    setLinking(true);
    const done = await run(async () => {
      const feed = await api.post<Feed>('/calendar/feeds', { url: url.trim(), name: name.trim() });
      await onLinked();
      return `Linked ${feed.name}: ${feed.count ?? 0} event${feed.count === 1 ? '' : 's'}.`;
    });
    setLinking(false);
    if (done) { setUrl(''); setName(''); }
  };
  return (
    <div className="cd-form">
      <label className="cd-form__row">The calendar's private address (iCal / .ics)
        <input className="text-input" value={url} type="url" autoComplete="off" spellCheck={false}
               placeholder="https://calendar.google.com/calendar/ical/…/basic.ics" onChange={(e) => setUrl(e.target.value)} />
      </label>
      <label className="cd-form__row">A name for it (optional; otherwise the calendar's own)
        <input className="text-input" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </label>
      <div className="cd-form__actions">
        <button className="btn btn--primary" disabled={busy || !/^(https?|webcal):\/\//i.test(url.trim())} onClick={() => void link()}>
          {linking ? 'Reading it…' : 'Link it'}
        </button>
      </div>
      <details className="control__help">
        <summary>Where's that address?</summary>
        <p><b>Google Calendar</b> (on a computer): Settings → pick the calendar under “Settings for my calendars” →
          Integrate calendar → “Secret address in iCal format”.</p>
        <p><b>Outlook.com</b>: Settings → Calendar → Shared calendars → Publish a calendar → pick “Can view all
          details” → Publish → copy the ICS link.</p>
        <p><b>iCloud</b>: in the Calendar app, share the calendar → turn on Public Calendar → copy the link.</p>
        <p>The address is kept sealed and never shown again, even here.</p>
      </details>
    </div>
  );
}
