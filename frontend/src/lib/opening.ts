import { useCallback, useEffect, useRef, useState } from 'react';

import { useStore } from '../state/store';

/**
 * How the main screen opens (2.4): the core assembles, sends a wave out as it locks, the widgets fly out of it
 * to their places, the buttons and the chat bar open, and a waiting question slides in from the left.
 *
 * It starts when the start-up screen goes away, and again when JARVIS wakes from sleep. Everything that takes
 * part asks here how long to wait, so it all runs on one clock; with reduced motion nothing waits at all.
 */
export const OPENING_MS = 4200;
/** When, after the start, each part comes in. */
export const AT = {
  wave: 1150,
  widgets: 1200,
  // After the widgets have landed. On a phone the question takes their place, so there it comes before them.
  question: () => (window.innerWidth <= 860 ? 800 : 2300),
};

let startedAt = -Infinity;
let ending = 0;

export function calm(): boolean {
  return !!useStore.getState().settings.theme?.reduced_motion
    || !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}

function begin(): void {
  if (calm()) return;
  startedAt = performance.now();
  const root = document.documentElement;
  root.classList.remove('opening');
  void root.offsetWidth;                         // so a second opening runs again from the start
  root.classList.add('opening');
  window.clearTimeout(ending);
  ending = window.setTimeout(() => root.classList.remove('opening'), OPENING_MS);
  window.dispatchEvent(new CustomEvent('jarvis:opening'));
}

// Registered before any component, so the clock is already going when the first of them is drawn.
useStore.subscribe((now, was) => {
  const open = now.bootOver && !now.sleeping;
  if (open && (!was.bootOver || was.sleeping)) begin();
});

function replay(element: HTMLElement, name: string): void {
  for (const moving of element.getAnimations?.({ subtree: true }) ?? []) {
    if (moving instanceof CSSAnimation && moving.animationName.startsWith(name)) { moving.cancel(); moving.play(); }
  }
}

/** The same opening again, without loading anything again: the cards fly out of the core once more where they are,
 *  and a question that's waiting slides in again. */
export function openAgain(): void {
  const { sleeping, bootOver, cameraOn } = useStore.getState();
  if (sleeping || !bootOver || cameraOn || calm()) return;
  window.dispatchEvent(new CustomEvent('jarvis:open-again'));
  begin();
  document.querySelectorAll<HTMLElement>('.widget:not(.widget--listed)').forEach((card, turn) => {
    card.style.setProperty('--wait', `${AT.widgets + Math.min(1100, turn * 110)}ms`);
    replay(card, 'widget-');
  });
  document.querySelectorAll<HTMLElement>('.suggestion:not(.suggestion--leaving)').forEach((notice) => {
    notice.style.setProperty('--again', `${AT.question()}ms`);
    replay(notice, 'notice-');
  });
}

window.addEventListener('jarvis:show', openAgain);       // from the store, which this file already uses

/** Milliseconds from now until the opening reaches `at` (0 once it's past, or when nothing is opening). */
export function untilOpening(at: number): number {
  return Math.max(0, Math.min(OPENING_MS, startedAt + at - performance.now()));
}

/** False until the opening has reached `at`; true at once for anything that comes later. */
export function useAfterOpening(at: number): boolean {
  const bootOver = useStore((s) => s.bootOver);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!bootOver || ready) return;
    const timer = window.setTimeout(() => setReady(true), untilOpening(at));
    return () => window.clearTimeout(timer);
  }, [bootOver, at, ready]);
  return ready;
}

/**
 * For a question card: it slides in from the left by itself (global.css, `notice-in`), and this slides it back
 * out when it's answered or goes away. What leaves is a copy that can't be pressed; the real card is already gone.
 */
export function useNotice<T extends HTMLElement>() {
  const shown = useRef<T | null>(null);
  return useCallback((node: T | null) => {
    if (node) { shown.current = node; return; }
    const old = shown.current;
    shown.current = null;
    if (!old?.isConnected || calm() || useStore.getState().sleeping || typeof old.animate !== 'function') return;
    const copy = old.cloneNode(true) as HTMLElement;
    copy.classList.add('suggestion--leaving');
    copy.setAttribute('aria-hidden', 'true');
    copy.removeAttribute('role');
    copy.inert = true;
    document.body.appendChild(copy);
    const going = copy.animate([{ transform: 'none', opacity: 1 }, { transform: 'translateX(calc(-100% - 3rem))', opacity: 0.4 }],
                               { duration: 320, easing: 'cubic-bezier(0.6, 0, 0.85, 0.3)' });
    const gone = () => {
      if (!copy.isConnected) return;
      copy.remove();
      window.dispatchEvent(new Event('jarvis:notice-gone'));
    };
    going.onfinish = gone;
    going.oncancel = gone;
    window.setTimeout(gone, 600);                // a hidden tab may never finish the animation
  }, []);
}
