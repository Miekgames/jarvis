/**
 * JARVIS is now ORION (3.0). A screen that was used as JARVIS keeps what it had: its saved choices (kept under
 * "jarvis.*" names in this browser) move to ORION's names once, and the iPhone app built before the rename (it
 * announces itself as JarvisNative) is used as it is until it's updated.
 */
export function fromJarvis(): void {
  const page = window as any;
  if (page.JarvisNative && !page.OrionNative) page.OrionNative = page.JarvisNative;
  for (const store of [safe(() => window.localStorage), safe(() => window.sessionStorage)]) {
    if (!store) continue;
    try {
      const old: string[] = [];
      for (let i = 0; i < store.length; i++) {
        const key = store.key(i);
        if (key && /jarvis/i.test(key)) old.push(key);
      }
      for (const key of old) {
        const renamed = key.replace(/jarvis/g, 'orion').replace(/Jarvis/g, 'Orion').replace(/JARVIS/g, 'ORION');
        const value = store.getItem(key);
        if (value !== null && store.getItem(renamed) === null) store.setItem(renamed, value);
        store.removeItem(key);
      }
    } catch {
      // private browsing, or storage turned off: nothing was saved, so nothing to move
    }
  }
}

function safe<T>(get: () => T): T | null {
  try {
    return get();
  } catch {
    return null;
  }
}

fromJarvis();
