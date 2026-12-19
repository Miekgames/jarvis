import { useCallback, useState } from 'react';

import type { KindProps } from '.';
import { api } from '../../../lib/api';
import { whenText } from '../../../lib/widgets';
import { useStore } from '../../../state/store';
import { said } from '../../../state/widgets';
import { useFresh, useTick } from '../hooks';

interface CalendarEvent { id: string; title: string; start_at: string; end_at: string; all_day: boolean | number; location?: string }

/** What's next on the calendar, and the one or two after it when there's room. */
export function EventWidget(_props: KindProps) {
  const [events, setEvents] = useState<CalendarEvent[] | null>(null);
  const [problem, setProblem] = useState('');
  const setPanel = useStore((s) => s.setPanel);
  const panel = useStore((s) => s.panel);
  const now = new Date(useTick(true, 60_000));

  const load = useCallback(async () => {
    try {
      setEvents((await api.get<{ events: CalendarEvent[] }>('/calendar?range=upcoming&limit=6')).events);
      setProblem('');
    } catch (error) {
      setProblem(said(error));
    }
  }, []);
  useFresh(load, ['jarvis:calendar'], 5 * 60_000);

  if (problem && !events) return <p className="w-empty">{problem}</p>;
  if (!events) return <p className="w-empty">Looking…</p>;
  const next = events.filter((e) => !e.end_at || new Date(e.end_at).getTime() > now.getTime());
  if (!next.length) return <p className="w-empty">Nothing coming up on your calendar.</p>;
  return (
    <button className="w-events" onClick={() => { if (panel !== 'calendar') setPanel('calendar'); }} title="Open the calendar">
      {next.slice(0, 5).map((event) => (
        <span className="w-event" key={`${event.id}-${event.start_at}`}>
          <span className="w-event__when">{whenText(event.start_at, !!event.all_day, now)}</span>
          <span className="w-event__title">{event.title}</span>
          {event.location && <span className="w-event__where">{event.location}</span>}
        </span>
      ))}
    </button>
  );
}
