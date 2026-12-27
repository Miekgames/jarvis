/** Holiday themes by date (3.0, the owner's list 78). The same dates as backend/services/holidays.py. */

export type Holiday = 'newyear' | 'valentine' | 'stpatrick' | 'easter' | 'july4' | 'halloween' | 'thanksgiving' | 'birthday';

export const HOLIDAY_NAMES: Record<Holiday, string> = {
  newyear: 'New Year', valentine: "Valentine's Day", stpatrick: "St Patrick's Day", easter: 'Easter',
  july4: 'the Fourth of July', halloween: 'Halloween', thanksgiving: 'Thanksgiving', birthday: 'your birthday',
};

/** Easter Sunday (the Anonymous Gregorian algorithm), as [month 1-12, day]. */
export function easterSunday(year: number): [number, number] {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return [month, day];
}

/** The fourth Thursday of November. */
export function thanksgivingDay(year: number): number {
  const first = new Date(year, 10, 1).getDay();          // 0 = Sunday
  const firstThursday = 1 + ((4 - first + 7) % 7);
  return firstThursday + 21;
}

function sameDay(a: Date, month: number, day: number): boolean {
  return a.getMonth() + 1 === month && a.getDate() === day;
}

/** Which theme a day has: birthday is "MM-DD" or "". */
export function holidayOn(day: Date, birthday = ''): Holiday | null {
  const mm = String(day.getMonth() + 1).padStart(2, '0');
  const dd = String(day.getDate()).padStart(2, '0');
  if (birthday && `${mm}-${dd}` === birthday) return 'birthday';
  if (sameDay(day, 12, 31) || sameDay(day, 1, 1)) return 'newyear';
  if (sameDay(day, 2, 14)) return 'valentine';
  if (sameDay(day, 3, 17)) return 'stpatrick';
  const [em, ed] = easterSunday(day.getFullYear());
  const easter = new Date(day.getFullYear(), em - 1, ed);
  const saturday = new Date(easter.getFullYear(), easter.getMonth(), easter.getDate() - 1);
  if (sameDay(day, em, ed) || sameDay(day, saturday.getMonth() + 1, saturday.getDate())) return 'easter';
  if (sameDay(day, 7, 4)) return 'july4';
  if (day.getMonth() === 9 && day.getDate() >= 24) return 'halloween';
  if (sameDay(day, 11, thanksgivingDay(day.getFullYear()))) return 'thanksgiving';
  return null;
}

interface HolidaySetting { on?: boolean; birthday?: string; preview?: { name?: string; until?: string } | null }

/** The theme to show now, from the settings: none while Christmas mode is on, a preview first, else by date. */
export function themeNow(settings: Record<string, unknown>, now: Date = new Date()): Holiday | null {
  if ((settings.christmas as { on?: boolean } | undefined)?.on) return null;
  const setting = (settings.holiday_themes as HolidaySetting | undefined) ?? {};
  const preview = setting.preview;
  if (preview?.name && preview.until && Date.parse(preview.until) > now.getTime() && preview.name in HOLIDAY_NAMES) {
    return preview.name as Holiday;
  }
  if (setting.on === false) return null;
  return holidayOn(now, setting.birthday ?? '');
}

/** What each theme draws: falling or rising shapes, their colours (never red: red is ORION's own), how many. */
export interface ThemeLook { shape: 'bat' | 'ember' | 'confetti' | 'heart' | 'shamrock' | 'egg' | 'spark' | 'leaf' | 'balloon';
  colours: string[]; rise: boolean; per100k: number; also?: ThemeLook }

export const LOOKS: Record<Holiday, ThemeLook> = {
  halloween: { shape: 'ember', colours: ['#ff9a3c', '#ffb85c', '#ffd27a'], rise: true, per100k: 5,
    also: { shape: 'bat', colours: ['#8a6bb8', '#6a5096'], rise: false, per100k: 0.6 } },
  newyear: { shape: 'confetti', colours: ['#ffd76a', '#ffffff', '#8fd3ff', '#c9a6ff'], rise: false, per100k: 7,
    also: { shape: 'spark', colours: ['#ffe9a8', '#9ad8ff'], rise: true, per100k: 1.2 } },
  valentine: { shape: 'heart', colours: ['#ff8fc7', '#ffb3d9', '#f6a5ff'], rise: true, per100k: 3.5 },
  stpatrick: { shape: 'shamrock', colours: ['#3ecf6e', '#69e08f', '#2fa85a'], rise: false, per100k: 3.5 },
  easter: { shape: 'egg', colours: ['#b8e1ff', '#ffe6a6', '#d9c2ff', '#bff0c8'], rise: false, per100k: 2.5 },
  july4: { shape: 'spark', colours: ['#ffffff', '#6fb6ff', '#ffd76a'], rise: true, per100k: 3,
    also: { shape: 'confetti', colours: ['#ffffff', '#6fb6ff', '#ffd76a'], rise: false, per100k: 3 } },
  thanksgiving: { shape: 'leaf', colours: ['#e0913a', '#c9772b', '#f0b35a', '#a8642a'], rise: false, per100k: 3 },
  birthday: { shape: 'balloon', colours: ['#8fd3ff', '#ffd76a', '#c9a6ff', '#9ff0c0', '#ff9fd2'], rise: true, per100k: 1.4,
    also: { shape: 'confetti', colours: ['#ffd76a', '#8fd3ff', '#ff9fd2', '#ffffff'], rise: false, per100k: 4 } },
};

/** How many of a shape fit a screen this size: a light touch, 6 to 90. */
export function pieceCount(look: ThemeLook, width: number, height: number): number {
  return Math.max(6, Math.min(90, Math.round((width * height) / 100000 * look.per100k)));
}
