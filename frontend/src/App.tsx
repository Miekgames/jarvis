import { useEffect } from 'react';

import { BootSequence } from './components/BootSequence';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Countdowns } from './components/Countdowns';
import { CommandBar } from './components/CommandBar';
import { Confirmation } from './components/Confirmation';
import { Conversation } from './components/Conversation';
import { AtmosphereFX } from './components/AtmosphereFX';
import { DoneBurst } from './components/DoneBurst';
import { UltronBadge } from './components/UltronBadge';
import { ChristmasLights, ChristmasSnow } from './components/Christmas';
import { ModeBadges } from './components/ModeBadges';
import { HudFrame } from './components/HudFrame';
import { HudCore } from './components/HudCore';
import { TopBar } from './components/TopBar';
import { WorkCard } from './components/WorkCard';
import { Dashboard } from './components/Dashboard';
import { Login } from './components/Login';
import { Moments } from './components/Moments';
import { Navigation } from './components/Navigation';
import { SetupScreen } from './components/SetupScreen';
import { ParticleStage } from './components/ParticleStage';
import { ThemeFader } from './components/ThemeFader';
import { SleepVeil } from './components/SleepVeil';
import { Palette } from './components/Palette';
import { Shortcuts } from './components/Shortcuts';
import { Sidebar } from './components/Sidebar';
import { StatusRail } from './components/StatusRail';
import { WidgetArea } from './components/Widgets/WidgetArea';
import { Suggestions } from './components/Suggestions';
import { useStore } from './state/store';
import { api } from './lib/api';
import { paceAnimations } from './lib/frames';
import { later } from './lib/later';
import { lookFor } from './lib/mood';
import { showing, studying } from './lib/showing';

// Not in the first download: the panels (settings, 3D models and the rest) and the camera.
const Panels = later('The panels', () => import('./components/Panels').then((m) => m.Panels),
                     <aside className="panel" aria-busy="true"><div className="panel__body"><div className="empty">Opening…</div></div></aside>);
const CameraMode = later('Camera mode', () => import('./components/CameraMode').then((m) => m.CameraMode));

const WhatsNew = later('What’s new', () => import('./components/WhatsNew').then((m) => m.WhatsNew));
const HowItWorks = later('How JARVIS works', () => import('./components/HowItWorks').then((m) => m.HowItWorks));

/** Camera mode, once it's on. On a reload while it was on, the PC says so and it's picked up again. */
function Camera() {
  const on = useStore((s) => s.cameraOn);
  useEffect(() => {
    api.get<{ on: boolean }>('/camera/status')
      .then((status) => { if (status.on) useStore.setState({ cameraOn: true }); })
      .catch(() => undefined);
  }, []);
  return <CameraMode needed={on} />;
}

export default function App() {
  const init = useStore((s) => s.init);
  const sleeping = useStore((s) => s.sleeping);
  const toast = useStore((s) => s.toast);
  const toastLink = useStore((s) => s.toastLink);
  const toastPanel = toastLink && toastLink.message === toast ? toastLink.panel : null;
  const stale = useStore((s) => s.stale);
  const authRequired = useStore((s) => s.authRequired);
  const notify = useStore((s) => s.notify);
  const wakeMessage = useStore((s) => s.wakeMessage);
  const settings = useStore((s) => s.settings);
  const stopAll = useStore((s) => s.stopAll);
  const sleep = useStore((s) => s.sleep);
  const mood = useStore((s) => s.mood);
  const panelOpen = useStore((s) => s.panel !== null);
  const howOpen = useStore((s) => s.howItWorks);
  const tourOpen = useStore((s) => s.tour);
  // Show mode (what's private is off the screen) and study mode (nothing but the timer): neither has cards coming in.
  const quiet = showing(settings) || studying(settings);
  // The look: the particle field with the core's rings round it (the default), or the particles on their own
  // (Settings > Theme).
  const look: 'core' | 'classic' = settings.theme?.look === 'classic' ? 'classic' : 'core';

  useEffect(() => { void init(); }, [init]);
  useEffect(() => paceAnimations(), []);

  // Auto-dismiss toasts.
  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => notify(null), 6000);
    return () => window.clearTimeout(timer);
  }, [toast, notify]);

  // Theme variables driven by settings.
  useEffect(() => {
    const theme = settings.theme ?? {};
    const root = document.documentElement;
    // The accent colours are the ThemeFader's: it fades them to a skill's
    // colour while the skill is in use, and back to the theme's after.
    root.style.setProperty('--font-scale', String(theme.font_scale ?? 1));
    root.classList.toggle('high-contrast', !!theme.high_contrast);
    // 2.2: Settings → "Reduce motion" now calms the whole screen, not only the particles.
    root.classList.toggle('reduce-motion', !!theme.reduced_motion);
    root.classList.toggle('look-core', theme.look !== 'classic');
  }, [settings.theme]);

  // Cards and panels come in more gently late at night, snappier in the morning (lib/mood.ts).
  useEffect(() => {
    document.documentElement.style.setProperty('--entrance-ms', `${Math.round(lookFor(mood).entranceMs)}ms`);
  }, [mood]);

  // Global shortcuts that aren't owned by the command bar.
  useEffect(() => {
    const shortcuts = settings.shortcuts ?? {};
    const onKeyDown = (event: KeyboardEvent) => {
      const parts: string[] = [];
      if (event.ctrlKey) parts.push('ctrl');
      if (event.altKey) parts.push('alt');
      if (event.shiftKey) parts.push('shift');
      if (event.metaKey) parts.push('meta');
      const key = event.key === ' ' ? 'space' : event.key.toLowerCase();
      if (!['control', 'alt', 'shift', 'meta'].includes(key)) parts.push(key);
      const combo = parts.join('+');

      if (combo === (shortcuts.sleep ?? 'ctrl+shift+s')) {
        event.preventDefault();
        void sleep();
      } else if (combo === (shortcuts.stop_all ?? 'ctrl+shift+x')) {
        event.preventDefault();
        void stopAll();
      } else if (combo === (shortcuts.history ?? 'ctrl+h')) {
        event.preventDefault();
        useStore.getState().setPanel('history');
      } else if (combo === (shortcuts.command_center ?? 'ctrl+shift+j')) {
        // While the JARVIS tab is in front (the owner's choice, 2026-12-05). setPanel toggles it.
        event.preventDefault();
        useStore.getState().setPanel('command');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [settings.shortcuts, sleep, stopAll]);

  return (
    <>
      <ThemeFader />
      <ParticleStage />
      {look === 'core' && !authRequired && <HudCore />}

      {authRequired && <Login />}

      {!sleeping && !authRequired && (
        <>
          <AtmosphereFX />
          <ChristmasSnow />
          <ChristmasLights />
          <Camera />
          <Dashboard />
          <UltronBadge />
          <ModeBadges />
          <DoneBurst />
          <Moments />
          <HudFrame />
          <StatusRail />
          {!quiet && <Countdowns />}
          <WidgetArea />
          {wakeMessage && !quiet && <div className="greeting">{wakeMessage}</div>}
          <Conversation />
          <WorkCard />
          <TopBar />
          {!quiet && <Suggestions />}
          <CommandBar />
          <Sidebar />
          <Panels needed={panelOpen} />
          <HowItWorks needed={howOpen} />
          <WhatsNew needed={tourOpen} />
          <ErrorBoundary where="Directions">
            <Navigation />
          </ErrorBoundary>
        </>
      )}

      {/* Nothing else while locked: the command palette, the confirmation
          queue and the boot readout all speak about a system this browser has
          not been let into yet. */}
      {!authRequired && (
        <>
          <Palette />
          <Shortcuts />
          <Confirmation />
          <SleepVeil />
          <BootSequence />
          <SetupScreen />
        </>
      )}

      {/* The backend has restarted since this page loaded, so the page is
          running older code. It stays until acted on: a stale page has
          already been the cause of real misbehaviour here. */}
      {stale && (
        <div className="stale-bar" role="alert">
          <span>
            JARVIS restarted since this page was opened, so it is running an older
            version.
          </span>
          <button className="btn btn--small" onClick={() => window.location.reload()}>
            Reload
          </button>
        </div>
      )}

      {toast && (
        <div className={`toast ${toastPanel ? 'toast--action' : ''}`} role="status"
             onClick={() => {
               // A toast that names a place goes there when tapped; any
               // other one is just dismissed.
               const panel = toastPanel;
               notify(null);
               if (panel && useStore.getState().panel !== panel) {
                 useStore.getState().setPanel(panel);
               }
             }}>
          {toast}
          {toastPanel && <span className="toast__go">Open ›</span>}
        </div>
      )}
    </>
  );
}
