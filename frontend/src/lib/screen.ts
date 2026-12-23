/**
 * 3.0: this screen's own id -- one per browser tab, kept through a reload. The owner, 2026-12-23: camera mode
 * opens "only on the screen that asked", and "each [screen] that everyone has should always be separate".
 * It goes with every request (X-Jarvis-Screen) and with the live connection, so the PC knows which screen asked.
 */
const KEY = 'jarvis.screen';
const SHAPE = /^[A-Za-z0-9_-]{6,64}$/;

function make(): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  return `s-${random}`;
}

function load(): string {
  try {
    const kept = window.sessionStorage.getItem(KEY);
    if (kept && SHAPE.test(kept)) return kept;
    const made = make();
    window.sessionStorage.setItem(KEY, made);
    return made;
  } catch {
    return make();                       // private mode: a new one each time the page loads
  }
}

export const SCREEN_ID = load();

/** Is something that belongs to one screen (camera mode) for this one? None named means every screen, as before. */
export function forThisScreen(screen: unknown): boolean {
  return !screen || screen === SCREEN_ID;
}
