/**
 * Show mode and study mode (2.5), on the screen. The PC decides both (backend/services/show_mode.py and study.py) and
 * keeps them as settings; this is what follows from them here.
 */
export interface ShowMode { on?: boolean; since?: string; conversation?: string | null; before?: string | null }
export interface StudyState { on?: boolean; minutes?: number; label?: string }

/** Panels that are made of what's private. The PC has the same list, for "open my email". */
export const HIDDEN_PANELS: readonly string[] = [
  'email', 'brain', 'memory', 'history', 'notifications', 'activity', 'voice', 'you', 'away', 'command', 'assist',
  'documents', 'calendar', 'reminders', 'countdowns', 'checklists', 'goals', 'research', 'tasks', 'automations',
  'integrations', 'discord',
];

const HINT = 'jarvis.showing';

/** Until the settings have arrived, what it was the last time this screen was open: nothing private shows in between. */
export function showing(settings: Record<string, any> | undefined): boolean {
  if (settings && Object.keys(settings).length) return settings.show_mode?.on === true;
  try { return localStorage.getItem(HINT) === '1'; } catch { return false; }
}

export function rememberShowing(on: boolean): void {
  try {
    if (on) localStorage.setItem(HINT, '1');
    else localStorage.removeItem(HINT);
  } catch { /* private browsing: nothing is remembered */ }
}

export function studying(settings: Record<string, any> | undefined): boolean {
  return settings?.study?.on === true;
}

/** What's left on the screen of a conversation when show mode comes or goes: only the exchange that asked for it, if
 *  that's the one still going on. */
export function lastExchange<T extends { role: string; ts: number }>(said: T[], now: number): T[] {
  let at = said.length - 1;
  while (at >= 0 && said[at].role !== 'user') at -= 1;
  return at >= 0 && now - said[at].ts < 90_000 ? said.slice(at) : [];
}
