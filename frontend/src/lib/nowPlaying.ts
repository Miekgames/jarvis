/** When the "Now playing" widget asks Spotify again by itself: once when a song should be over, and when the page comes back
 *  into view. Never on a timer, so it stays well inside what Spotify allows. */
export interface Song { playing: boolean; at: number; length: number }

/** Two asks by itself are never closer together than this. */
export const APART_MS = 20_000;

/** How far the song is now, in seconds (`heard` is when Spotify said where it was). */
export const atNow = (song: Song, heard: number, now: number): number => song.at + (song.playing ? Math.max(0, now - heard) / 1000 : 0);

/** The song should have ended by now. */
export const isOver = (song: Song, heard: number, now: number): boolean =>
  song.playing && song.length > 0 && atNow(song, heard, now) >= song.length + 1;

/** Ask by itself now? Once for each answer, and not when that answer was about a song that was over already. */
export function shouldAsk(song: Song | null, heard: number, now: number, asked: number, inView: boolean): boolean {
  if (!song || !inView || !isOver(song, heard, now)) return false;
  return song.at < song.length && asked < heard && now - asked >= APART_MS;
}

/** Back in view: what's on the screen may be old. */
export const isOld = (heard: number, now: number): boolean => now - heard >= APART_MS;
