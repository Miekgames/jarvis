import { useEffect } from 'react';
import { ambient, duckAmbient, play, soundSettings, unlockSounds } from '../lib/sounds';
import { useStore } from '../state/store';

const DONE = new Set(['completed', 'done', 'succeeded', 'finished']);
const FAILED = new Set(['failed', 'error']);

/**
 * 3.0: the screen's sounds (lib/sounds.ts), from what changes on it -- a notice slides in, a reply arrives, a task
 * finishes, a panel opens, camera mode starts -- and the quiet ambient bed under it all. Draws nothing.
 */
export function SoundFX() {
  // Sound can only start after a tap or a key press: the first one wakes it, and the ambient bed with it.
  useEffect(() => {
    const unlock = () => {
      unlockSounds();
      window.setTimeout(() => ambient(canHum()), 300);
    };
    window.addEventListener('pointerdown', unlock);
    window.addEventListener('keydown', unlock);
    return () => {
      window.removeEventListener('pointerdown', unlock);
      window.removeEventListener('keydown', unlock);
    };
  }, []);

  useEffect(() => useStore.subscribe((now, before) => {
    if (now.toast && now.toast !== before.toast) play('swoosh');
    else if (!now.toast && before.toast) play('unswoosh');

    if (now.notifications.length > before.notifications.length && !now.toast) play('swoosh');

    // A new last line -- not earlier messages loaded above it.
    const latest = now.utterances[now.utterances.length - 1];
    if (latest && latest.id !== before.utterances[before.utterances.length - 1]?.id) {
      if (latest.role === 'user') play('send');
      else if (latest.role === 'orion') play('pop');
    }

    if (now.tasks !== before.tasks) {
      const was = new Map(before.tasks.map((task) => [task.id, task.status]));
      for (const task of now.tasks) {
        const old = was.get(task.id);
        if (old === task.status || old === undefined) continue;
        if (DONE.has(task.status)) { play('done'); break; }
        if (FAILED.has(task.status)) { play('failed'); break; }
      }
    }

    if (now.confirmations.length > before.confirmations.length) play('attention');
    if (now.panel && now.panel !== before.panel) play('open');
    else if (!now.panel && before.panel) play('close');
    if (now.cameraOn !== before.cameraOn) play(now.cameraOn ? 'power-up' : 'power-down');

    // The bed steps aside while ORION listens or talks, and is off while it sleeps or isn't connected.
    const listening = now.state === 'listening' || now.state === 'speaking';
    const wasListening = before.state === 'listening' || before.state === 'speaking';
    if (listening !== wasListening) duckAmbient(listening);
    if (now.sleeping !== before.sleeping || now.connected !== before.connected || now.bootOver !== before.bootOver) {
      ambient(canHum());
    }
  }), []);

  // Switched on or off in the Voice panel; and quiet while the page is in the background.
  useEffect(() => {
    const changed = () => ambient(canHum());
    window.addEventListener('orion:sounds-changed', changed);
    document.addEventListener('visibilitychange', changed);
    return () => {
      window.removeEventListener('orion:sounds-changed', changed);
      document.removeEventListener('visibilitychange', changed);
      ambient(false);
    };
  }, []);

  return null;
}

function canHum(): boolean {
  const state = useStore.getState();
  return soundSettings().ambient && !document.hidden && !state.sleeping && state.connected && state.bootOver;
}
