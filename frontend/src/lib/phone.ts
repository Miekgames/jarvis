/** Whether this screen is a phone (3.0): the JARVIS app, a phone's browser, or a phone-sized window. The phone
 * parts (the morning card, quick buttons, the install hint) show only there. */
export function onPhone(): boolean {
  if (typeof window === 'undefined') return false;
  if ((window as any).JarvisNative) return true;
  if (/iphone|ipod|android.*mobile|windows phone/i.test(navigator.userAgent)) return true;
  return window.matchMedia?.('(max-width: 760px)').matches ?? false;
}

/** Today as YYYY-MM-DD in this phone's own time, for "put away for today". */
export function today(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
