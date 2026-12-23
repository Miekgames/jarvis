import { useStore, type Panel } from '../state/store';

/** A tap on a phone notification opens what it's about (3.0, idea 10). The service worker opens "/?open=reminders"
 * in a new window, or tells a window that's already open; either way the panel opens here, once. */
const OPENS: Panel[] = ['reminders', 'email', 'security', 'notifications', 'calendar', 'tasks', 'research', 'brain'];

export function openPanelNamed(name: string | null | undefined, missed = false): boolean {
  if (name === 'share') {
    // Share to JARVIS: what the share menu sent waits on the phone (components/ShareCard.tsx).
    window.dispatchEvent(new CustomEvent('jarvis:share', { detail: { missed } }));
    return true;
  }
  if (name === 'drop') {
    // The phone drop: a screenshot or a file from the PC (components/DropCard.tsx).
    window.dispatchEvent(new CustomEvent('jarvis:drop'));
    return true;
  }
  if (name === 'morning') {
    // "Good morning": the morning card (components/MorningCard.tsx), at any hour.
    window.dispatchEvent(new CustomEvent('jarvis:morning-card'));
    return true;
  }
  const panel = OPENS.find((p) => p === name);
  if (!panel) return false;
  if (useStore.getState().panel !== panel) useStore.getState().setPanel(panel);
  return true;
}

export function panelFromAddress(href: string): string | null {
  try {
    return new URL(href, window.location.origin).searchParams.get('open');
  } catch {
    return null;
  }
}

export function openFromNotifications(): void {
  const asked = panelFromAddress(window.location.href);
  if (asked) {
    const url = new URL(window.location.href);
    const missed = url.searchParams.get('missed') === '1';
    url.searchParams.delete('open');
    url.searchParams.delete('missed');
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
    // After the start-up has drawn the screen, so the panel isn't closed again by it.
    window.setTimeout(() => openPanelNamed(asked, missed), 600);
  }
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', (event) => {
      const data = event.data as { type?: string; url?: string } | null;
      if (data && data.type === 'jarvis:open' && data.url) openPanelNamed(panelFromAddress(data.url));
    });
  }
}
