import { lazy, Suspense, useEffect, useState, type ComponentType, type ReactNode } from 'react';

import { ErrorBoundary } from '../components/ErrorBoundary';

/** Fetches a part of JARVIS when it's needed. A dropped connection gets two more tries before it's a problem. */
async function fetched<T>(load: () => Promise<T>): Promise<T> {
  for (const wait of [700, 2500]) {
    try {
      return await load();
    } catch {
      await new Promise((resolve) => window.setTimeout(resolve, wait));
    }
  }
  return load();
}

/**
 * A screen that isn't part of the first download (2.4): its file comes when `needed` is first true, or in the
 * background a few seconds after JARVIS has opened, whichever is first. Once there it stays, so it can tidy up
 * after itself (the camera's does).
 */
export function later(where: string, load: () => Promise<ComponentType>, loading: ReactNode = null) {
  const get = () => fetched(load);
  const Part = lazy(async () => ({ default: await get() }));
  return function Later({ needed }: { needed: boolean }) {
    const [wanted, setWanted] = useState(needed);
    useEffect(() => { if (needed) setWanted(true); }, [needed]);
    useEffect(() => {
      // Fetched ahead, so the first time it's opened it's simply there (a failure here waits for the real need).
      const timer = window.setTimeout(() => { load().catch(() => undefined); }, 4000);
      return () => window.clearTimeout(timer);
    }, []);
    if (!wanted && !needed) return null;
    return (
      <ErrorBoundary where={where}>
        <Suspense fallback={loading}><Part /></Suspense>
      </ErrorBoundary>
    );
  };
}
