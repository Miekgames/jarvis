import type { ComponentType } from 'react';

import type { WidgetRecord } from '../../../lib/widgets';
import { ChecklistWidget } from './Checklist';
import { ClockWidget } from './Clock';
import { CountdownWidget } from './Countdown';
import { DueWidget } from './Due';
import { EventWidget } from './Event';
import { MusicWidget } from './Music';
import { NoteWidget } from './Note';
import { CounterWidget, PageWidget } from './Page';
import { PlugsWidget } from './Plugs';
import { SantaWidget } from './Santa';
import { ScoresWidget } from './Scores';
import { StatsWidget } from './Stats';
import { TimersWidget } from './Timers';
import { WeatherWidget } from './Weather';

export interface KindProps { widget: WidgetRecord }

/** What draws each kind (the kinds themselves are in backend/services/widgets.py). */
export const KINDS: Record<string, ComponentType<KindProps>> = {
  clock: ClockWidget, timers: TimersWidget, countdowns: CountdownWidget, weather: WeatherWidget, event: EventWidget,
  due: DueWidget,
  music: MusicWidget, note: NoteWidget, checklist: ChecklistWidget, counter: CounterWidget, stats: StatsWidget, page: PageWidget,
  santa: SantaWidget, scores: ScoresWidget, plugs: PlugsWidget,
};
