import { useStore } from '../state/store';

/**
 * 2.2 Ultron mode: shows while it's on, with one press back to JARVIS. Turning it
 * on only happens by asking ("activate Ultron mode"), which puts up the "are you
 * sure?" card first; turning it off never asks.
 */
export function UltronBadge() {
  const ultron = useStore((s) => s.settings.ultron);
  const updateSetting = useStore((s) => s.updateSetting);
  if (!ultron?.on) return null;
  return (
    <div className="ultron-badge" role="status">
      <span className="ultron-badge__dot" />
      <strong>ULTRON</strong>
      <button className="btn btn--small ultron-badge__off"
              onClick={() => void updateSetting('ultron', { ...ultron, on: false })}
              title="Turn off Ultron mode">
        Back to JARVIS
      </button>
    </div>
  );
}
