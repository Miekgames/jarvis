import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../lib/api';
import { deskCan, rememberDesk } from '../lib/desk';
import { stageMode } from '../lib/stage';
import { useStore, type HeldOrder } from '../state/store';
import { useWidgets } from '../state/widgets';
import { inSeason, useChristmas } from './Christmas';

/**
 * The small outlined buttons along the top right. Each one does what it says, through the same code as
 * the rest of the app -- nothing here only looks like it works:
 *
 *   HISTORY      opens the History panel (Ctrl+H does the same)
 *   TIDY         puts the results board's panels square in a grid (there has to be a board)
 *   CLEAR VIEW   fades the board out, shrinks job cards to chips and brings the core back to the middle
 *   WIDGETS      the handles to add, move, resize and take off widgets (components/Widgets)
 *   CAMERA       camera mode on or off (it has its own permission; the reason is shown when it can't start); on a
 *                PC it watches for gestures too (3.0, idea 5: point and hold, thumbs up, open hand)
 *   DESK         the virtual desk on or off, on a PC (3.0, idea 53: a pinch opens your menu round your hand)
 *   CAMERA SOURCE  which camera camera mode and the desk use, from this device's own list
 *   SCREEN       screen watching on or off (also behind its own permission)
 *   CHRISTMAS    Christmas mode on or off (1 December to 6 January, and whenever it's on)
 */

export const CAMERA_SOURCE_KEY = 'jarvis.camera-source';

export function chosenCamera(): string {
  try {
    return window.localStorage.getItem(CAMERA_SOURCE_KEY) || '';
  } catch {
    return '';
  }
}

function why(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return (error as Error)?.message || 'it did not answer';
}

export function TopBar() {
  const panel = useStore((s) => s.panel);
  const setPanel = useStore((s) => s.setPanel);
  const board = useStore((s) => s.board);
  const boardTidy = useStore((s) => s.boardTidy);
  const works = useStore((s) => s.works);
  const chipped = useStore((s) => s.chipped);
  const cameraOn = useStore((s) => s.cameraOn);
  const deskOn = useStore((s) => s.deskOn);
  const onlineLink = useStore((s) => s.onlineLink);
  const heldOrders = useStore((s) => s.heldOrders);
  const [now, setNow] = useState(Date.now());
  const screenWatch = useStore((s) => s.screenWatch);
  const notify = useStore((s) => s.notify);
  const tidyBoard = useStore((s) => s.tidyBoard);
  const clearView = useStore((s) => s.clearView);
  const editing = useWidgets((s) => s.editing);
  const setEditing = useWidgets((s) => s.setEditing);
  const christmas = useChristmas();

  const [cameras, setCameras] = useState<{ id: string; label: string }[]>([]);
  const [source, setSource] = useState(chosenCamera());
  const [busy, setBusy] = useState('');

  // This device's cameras. Listing them doesn't open any; names appear once camera mode has been allowed.
  const list = useCallback(async () => {
    try {
      const devices = await navigator.mediaDevices?.enumerateDevices?.();
      const found = (devices || []).filter((d) => d.kind === 'videoinput')
        .map((d, i) => ({ id: d.deviceId, label: d.label || `Camera ${i + 1}` }))
        .filter((d) => d.id);
      setCameras(found);
    } catch {
      setCameras([]);
    }
  }, []);

  useEffect(() => {
    void list();
    navigator.mediaDevices?.addEventListener?.('devicechange', list);
    return () => navigator.mediaDevices?.removeEventListener?.('devicechange', list);
  }, [list, cameraOn]);

  const pickCamera = (id: string) => {
    setSource(id);
    try {
      if (id) window.localStorage.setItem(CAMERA_SOURCE_KEY, id);
      else window.localStorage.removeItem(CAMERA_SOURCE_KEY);
    } catch { /* private mode: it lasts until the page closes */ }
    window.dispatchEvent(new CustomEvent('jarvis:camera-source', { detail: id }));
  };

  const toggleCamera = async () => {
    setBusy('camera');
    try {
      await api.post(cameraOn ? '/camera/stop' : '/camera/start', {});
      if (cameraOn) useStore.setState({ cameraOn: false, cameraInfo: null });
    } catch (error) {
      notify(`Camera mode didn't ${cameraOn ? 'stop' : 'start'}: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  // 3.0 JARVIS online: the sign shows while a public link is on; one click takes JARVIS offline (no asking).
  useEffect(() => {
    api.get<{ link: boolean }>('/online/brief')
      .then((found) => useStore.setState({ onlineLink: !!found.link }))
      .catch(() => { /* older backend, or not signed in yet */ });
  }, []);
  // 3.0 ordering: an order waiting out its undo window shows here, counting down, with Cancel.
  useEffect(() => {
    api.get<{ held: HeldOrder[] }>('/shopping/held')
      .then((found) => useStore.setState({ heldOrders: found.held }))
      .catch(() => { /* older backend, or not signed in yet */ });
  }, []);
  useEffect(() => {
    if (!heldOrders.length) return undefined;
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, [heldOrders.length]);
  const waiting = heldOrders[0];
  const left = waiting ? Math.max(0, Math.round((new Date(waiting.until).getTime() - now) / 1000)) : 0;
  const cancelOrder = async () => {
    if (!waiting) return;
    setBusy('order');
    try {
      const done = await api.post<{ message: string }>('/shopping/cancel', { id: waiting.id });
      useStore.setState((s) => ({ heldOrders: s.heldOrders.filter((o) => o.id !== waiting.id) }));
      notify(done.message);
    } catch (error) {
      notify(`The order didn't cancel: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  const takeOffline = async () => {
    setBusy('online');
    try {
      const done = await api.post<{ message: string; link: boolean }>('/online/link', { on: false });
      useStore.setState({ onlineLink: done.link });
      notify(done.message);
    } catch (error) {
      notify(`The public link didn't turn off: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  const desk = deskCan();
  const toggleDesk = async () => {
    setBusy('desk');
    try {
      if (deskOn) {
        rememberDesk(false);
        useStore.setState({ deskOn: false });
        await api.post('/desk/off', {});
      } else {
        await api.post('/desk/on', {});
        rememberDesk(true);
        useStore.setState({ deskOn: true });
      }
    } catch (error) {
      notify(`The virtual desk didn't ${deskOn ? 'stop' : 'start'}: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  const toggleScreen = async () => {
    setBusy('screen');
    try {
      await api.post('/assist/screen_watch', { on: !screenWatch });
      useStore.setState({ screenWatch: !screenWatch });
    } catch (error) {
      notify(`Screen watching didn't ${screenWatch ? 'stop' : 'start'}: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  const toggleChristmas = async () => {
    setBusy('christmas');
    try {
      const done = await api.post<{ said?: string }>('/christmas-mode', { on: !christmas });
      if (done?.said) notify(done.said);
    } catch (error) {
      notify(`Christmas mode didn't ${christmas ? 'turn off' : 'come on'}: ${why(error)}`);
    } finally {
      setBusy('');
    }
  };

  const shown = works.filter((w) => !chipped.includes(w.id));
  const canClear = stageMode(shown, board, Date.now()) !== 'idle';

  return (
    <nav className="topbar" aria-label="Quick controls">
      <button className={`pill ${panel === 'history' ? 'pill--on' : ''}`} onClick={() => setPanel('history')}
              aria-pressed={panel === 'history'}>History</button>
      <button className={`pill ${boardTidy ? 'pill--on' : ''}`} onClick={tidyBoard} disabled={!board || boardTidy}
              title={board ? 'Put the panels square in a grid' : 'Tidies the results board when there is one'}>
        Tidy
      </button>
      <button className="pill" onClick={() => void clearView()} disabled={!canClear}
              title={canClear ? 'Clear the board and cards off the screen' : 'Nothing on the screen to clear'}>
        Clear view
      </button>
      <button className={`pill ${editing ? 'pill--on' : ''}`} onClick={() => setEditing(!editing)} aria-pressed={editing}
              disabled={cameraOn}
              title={cameraOn ? 'Widgets come back when the camera stops' : 'Add, move, resize or take off widgets'}>Widgets</button>
      {waiting && (
        <button className="pill pill--on pill--order" onClick={() => void cancelOrder()} disabled={busy === 'order'}
                title={`${waiting.quantity > 1 ? `${waiting.quantity} × ` : ''}${waiting.item} from ${waiting.shop_title}: click to cancel it before it goes`}>
          {`Ordering in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} · Cancel`}
        </button>
      )}
      {onlineLink && (
        <button className="pill pill--on pill--online" onClick={() => void takeOffline()} disabled={busy === 'online'}
                aria-pressed title="A public link leads to JARVIS's connector door. Click to take JARVIS offline.">
          Online
        </button>
      )}
      <button className={`pill ${cameraOn ? 'pill--on' : ''}`} onClick={() => void toggleCamera()}
              disabled={busy === 'camera'} aria-pressed={cameraOn}
              title={cameraOn ? 'Stop camera mode (the camera turns off)'
                : 'Camera mode: tap or point at something and JARVIS says what it is'}>Camera</button>
      {desk && (
        <button className={`pill ${deskOn ? 'pill--on' : ''}`} onClick={() => void toggleDesk()}
                disabled={busy === 'desk'} aria-pressed={deskOn}
                title={deskOn ? 'Stop the virtual desk (the camera turns off)'
                  : 'The virtual desk: the camera watches for a pinch, which opens your menu round your hand'}>Desk</button>
      )}
      <label className="topbar__label" htmlFor="topbar-camera">Camera source</label>
      <select id="topbar-camera" className="pill pill--select" value={source} aria-label="Camera source"
              onChange={(e) => pickCamera(e.target.value)}
              onFocus={() => void list()}>
        <option value="">Default camera</option>
        {cameras.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
      </select>
      <button className={`pill ${screenWatch ? 'pill--on' : ''}`} onClick={() => void toggleScreen()}
              disabled={busy === 'screen'} aria-pressed={screenWatch}
              title="Screen watching: JARVIS keeps an eye on what's on your screen">Screen</button>
      {(christmas || inSeason()) && (
        <button className={`pill pill--christmas ${christmas ? 'pill--on' : ''}`} onClick={() => void toggleChristmas()}
                disabled={busy === 'christmas'} aria-pressed={christmas}
                title={christmas ? 'Christmas mode is on: press to take the hat off and stop the snow'
                                 : 'Christmas mode: a Santa hat, lights, falling snow and Christmas music'}>Christmas</button>
      )}
    </nav>
  );
}
