import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * Every device that reaches JARVIS, and what each one may do (2.0 stage 8).
 *
 * Away from the PC the riskiest things -- shutting the PC down, deleting
 * files, the terminal, changing JARVIS's own code -- are off until allowed for
 * that device. Switching something off works from any device; switching it on
 * only at the PC itself, so a lost phone can't give itself more. The server
 * enforces both: these switches only show what it will accept.
 *
 * A change can be for a while ("For how long"): the server turns the switch back when the
 * time is up, and the switch shows until when.
 */

interface Switch { key: string; label: string; description: string; allowed: boolean; default: boolean; until?: string }
interface Device {
  id: string; name: string; kind: string; paired: boolean; about?: string;
  last_seen?: string; remote?: { can_view: boolean; can_control: boolean; can_approve: boolean };
  switches: Switch[];
}
interface Listing {
  here: { at_pc: boolean; device: string | null; name: string };
  devices: Device[];
  others: Device[];
  extension: { paired: boolean; connected: boolean; browser: string;
               browsers?: { id: string; name: string; connected: boolean }[] } | null;
}

const REMOTE: { key: 'can_view' | 'can_control' | 'can_approve'; label: string }[] = [
  { key: 'can_view', label: 'See the screen' },
  { key: 'can_control', label: 'Use the mouse and keyboard' },
  { key: 'can_approve', label: 'Answer approval questions' },
];

function message(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return error instanceof Error ? error.message : 'That didn’t work.';
}

const LASTING: { minutes: number; label: string }[] = [
  { minutes: 0, label: 'until I change it' },
  { minutes: 15, label: 'for 15 minutes' },
  { minutes: 60, label: 'for an hour' },
  { minutes: 240, label: 'for 4 hours' },
  { minutes: 1440, label: 'for a day' },
];

function untilSaid(iso?: string): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const sameDay = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(undefined, sameDay ? { hour: '2-digit', minute: '2-digit' }
    : { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

function ago(iso?: string): string {
  if (!iso) return '';
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!Number.isFinite(seconds)) return '';
  if (seconds < 90) return 'seen just now';
  if (seconds < 3600) return `seen ${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `seen ${Math.round(seconds / 3600)} h ago`;
  return `seen ${Math.round(seconds / 86400)} d ago`;
}

const IN_THE_APP = typeof navigator !== 'undefined' && /JarvisiOS/.test(navigator.userAgent);

export function DevicesPanel() {
  const [listing, setListing] = useState<Listing | null>(null);
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [shownCode, setShownCode] = useState('');
  const [withControl, setWithControl] = useState(false);
  const [keyName, setKeyName] = useState('Siri');
  const [madeKey, setMadeKey] = useState<{ key: string; steps: { siri: string[]; share: string[]; android: string } } | null>(null);
  const [widget, setWidget] = useState<{ script: string; steps: string[] } | null>(null);
  const [code, setCode] = useState('');
  const [name, setName] = useState(IN_THE_APP ? 'iPhone app' : 'My phone');
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [lasting, setLasting] = useState(0);

  const refresh = useCallback(async () => {
    try {
      setListing(await api.get<Listing>('/devices'));
    } catch (error) {
      setProblem(message(error));
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 10000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
    try {
      const next = await work();
      if (next && typeof next === 'object' && 'devices' in (next as object)) setListing(next as Listing);
      else await refresh();
    } catch (error) {
      setProblem(message(error));
    } finally {
      setBusy(false);
    }
  };

  if (!listing) return problem ? <p className="empty">{problem}</p> : <p className="empty">Loading…</p>;
  const atPc = listing.here.at_pc;

  const flip = (device: Device, sw: Switch) =>
    run(() => api.put<Listing>(`/devices/${device.id}/switches`, {
      switches: { [sw.key]: !sw.allowed },
      // a change for a while: only a change away from the default has anything to run out
      ...(lasting && !sw.allowed !== sw.default ? { minutes: lasting } : {}),
    }));
  const flipRemote = (device: Device, key: string, value: boolean) =>
    run(() => api.put<Listing>(`/devices/${device.id}/switches`, { remote: { [key]: !value } }));

  const switchRow = (on: boolean, label: string, help: string, onClick: () => void, key: string, until = '') => {
    const locked = !on && !atPc;     // giving more: only at the PC
    return (
      <label className="plugin__switch" key={key} title={locked ? 'Allowing more only works at the PC itself.' : help}>
        <button className={`switch ${on ? 'switch--on' : ''}`} role="switch" aria-checked={on}
                disabled={busy || locked} onClick={onClick} />
        <span>{label}{locked ? ' · at the PC' : ''}{until ? ` · until ${untilSaid(until)}` : ''}</span>
      </label>
    );
  };

  const card = (device: Device) => {
    const isOpen = open === device.id;
    const off = device.switches.filter((s) => !s.allowed).length;
    const here = listing.here.device === device.id;
    return (
      <div className="row" key={device.id}>
        <div className="row__head">
          <button className="row__title" style={{ textAlign: 'left' }} onClick={() => setOpen(isOpen ? null : device.id)}>
            {device.name}{here ? ' (this device)' : ''}
          </button>
          <span className="row__meta">{off ? `${off} switched off` : 'everything allowed'}</span>
        </div>
        <div className="row__meta">
          {device.paired ? `${device.kind} · ${ago(device.last_seen)}` : device.about}
        </div>
        {isOpen && (
          <div className="panel__section">
            {device.remote && (
              <>
                <div className="control__label">Remote control</div>
                <div className="plugin__switches">
                  {REMOTE.map((r) => switchRow(!!device.remote?.[r.key], r.label, '',
                    () => void flipRemote(device, r.key, !!device.remote?.[r.key]), r.key))}
                </div>
              </>
            )}
            <div className="control__label">What it may do</div>
            <div className="remote__row">
              <span className="row__meta">A change lasts</span>
              <select className="select" value={lasting} aria-label="How long a change lasts"
                      onChange={(e) => setLasting(Number(e.target.value))}>
                {LASTING.map((l) => <option key={l.minutes} value={l.minutes}>{l.label}</option>)}
              </select>
            </div>
            <div className="plugin__switches">
              {device.switches.map((s) => switchRow(s.allowed, s.label, s.description, () => void flip(device, s), s.key,
                s.until))}
            </div>
            {device.paired && (
              <div className="remote__row">
                {renaming?.id === device.id ? (
                  <>
                    <input className="remote__input" value={renaming.name}
                           onChange={(e) => setRenaming({ id: device.id, name: e.target.value })} />
                    <button className="btn btn--small" disabled={busy || !renaming.name.trim()}
                            onClick={() => void run(async () => {
                              const next = await api.post<Listing>(`/devices/${device.id}/rename`, { name: renaming.name });
                              setRenaming(null);
                              return next;
                            })}>Save</button>
                  </>
                ) : (
                  <button className="btn btn--small" onClick={() => setRenaming({ id: device.id, name: device.name })}>Rename</button>
                )}
                <button className="btn btn--small btn--danger" disabled={busy}
                        onClick={() => {
                          if (window.confirm(`Disconnect ${device.name}? It will have to be paired again at the PC.`)) {
                            void run(() => api.del<Listing>(`/devices/${device.id}`));
                          }
                        }}>Disconnect</button>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const pairedHere = listing.here.device !== null && listing.devices.some((d) => d.id === listing.here.device);

  return (
    <div className="device-panel">
      <p className="remote__hint">
        {atPc ? 'You’re at the PC: nothing is limited here, and you can allow devices more.'
          : `You’re on ${listing.here.name}. You can switch things off from here; allowing more only works at the PC.`}
      </p>
      {problem && <p className="remote__hint" role="alert">{problem}</p>}

      {atPc && (
        <div className="panel__section">
          <div className="panel__section-title">Pair a device</div>
          <p className="remote__hint">
            A paired phone (or the iPhone app) gets its own switches. Start here, then type the code into
            Devices on the other device within 5 minutes.
          </p>
          <label className="remote__toggle">
            <input type="checkbox" checked={withControl} onChange={(e) => setWithControl(e.target.checked)} />
            Also let it watch and control the PC (remote control)
          </label>
          <div className="remote__row">
            <button className="btn" disabled={busy} onClick={() => void run(async () => {
              const started = await api.post<{ code: string }>('/remote/pair/start', { kind: 'phone', control: withControl });
              setShownCode(started.code);
            })}>Show a pairing code</button>
            {shownCode && <strong className="remote__code" aria-live="polite">{shownCode}</strong>}
          </div>
        </div>
      )}

      {atPc && (
        <div className="panel__section">
          <div className="panel__section-title">Siri and the share sheet</div>
          <p className="remote__hint">
            A key lets a Shortcut on the iPhone ask JARVIS (“Hey Siri, Ask JARVIS”) and share links or text to it.
            It’s shown once, it’s listed under Paired devices with its own switches, and Disconnect turns it off at once.
          </p>
          <div className="remote__row">
            <input className="remote__input" value={keyName} maxLength={60} onChange={(e) => setKeyName(e.target.value)}
                   aria-label="Name for the key" />
            <button className="btn" disabled={busy} onClick={() => void run(async () => {
              const made = await api.post<{ key: string; steps: { siri: string[]; share: string[]; android: string } }>(
                '/phone/shortcut-key', { name: keyName.trim() || 'Siri' });
              setMadeKey({ key: made.key, steps: made.steps });
            })}>Make a key</button>
          </div>
          {madeKey && (
            <div className="shortcut-key">
              <div className="shortcut-key__label">The key (shown once; copy it into the shortcut):</div>
              <code className="shortcut-key__key" aria-label="The key">{madeKey.key}</code>
              <div className="remote__row">
                <button className="btn" onClick={() => void navigator.clipboard?.writeText(madeKey.key)}>Copy the key</button>
                <button className="btn" onClick={() => setMadeKey(null)}>Done</button>
              </div>
              <div className="shortcut-key__label">Ask JARVIS (Siri)</div>
              <ol className="shortcut-key__steps">{madeKey.steps.siri.map((step) => <li key={step}>{step}</li>)}</ol>
              <div className="shortcut-key__label">Share to JARVIS (iPhone)</div>
              <ol className="shortcut-key__steps">{madeKey.steps.share.map((step) => <li key={step}>{step}</li>)}</ol>
              <p className="remote__hint">{madeKey.steps.android}</p>
            </div>
          )}
        </div>
      )}

      {atPc && (
        <div className="panel__section">
          <div className="panel__section-title">Home screen widget</div>
          <p className="remote__hint">
            A widget on the iPhone’s home screen with the day’s few lines: weather, what’s on the calendar, today’s
            reminders, your plate. It uses Scriptable (a free app, no account) and a widget key that can only read
            those lines. Android has no widgets for web apps.
          </p>
          <div className="remote__row">
            <button className="btn" disabled={busy} onClick={() => void run(async () => {
              const made = await api.post<{ script: string; steps: string[] }>('/phone/widget-key', { name: 'Widget' });
              setWidget({ script: made.script, steps: made.steps });
            })}>Make a widget key</button>
          </div>
          {widget && (
            <div className="shortcut-key">
              <ol className="shortcut-key__steps">{widget.steps.map((step) => <li key={step}>{step}</li>)}</ol>
              <div className="shortcut-key__label">The script (shown once; it has the key in it):</div>
              <pre className="shortcut-key__key shortcut-key__script" aria-label="The widget script">{widget.script}</pre>
              <div className="remote__row">
                <button className="btn" onClick={() => void navigator.clipboard?.writeText(widget.script)}>Copy the script</button>
                <button className="btn" onClick={() => setWidget(null)}>Done</button>
              </div>
            </div>
          )}
        </div>
      )}

      {!atPc && !pairedHere && (
        <div className="panel__section">
          <div className="panel__section-title">Pair this device</div>
          <p className="remote__hint">At the PC, open Devices and press “Show a pairing code”, then enter it here.</p>
          <div className="remote__row">
            <input className="remote__input" value={name} maxLength={60} onChange={(e) => setName(e.target.value)}
                   aria-label="Name for this device" />
            <input className="remote__input" inputMode="numeric" maxLength={6} value={code} placeholder="123456"
                   onChange={(e) => setCode(e.target.value)} aria-label="Pairing code" />
            <button className="btn" disabled={busy || code.trim().length < 6}
                    onClick={() => void run(async () => {
                      await api.post('/remote/pair', { code, name: name.trim() || 'My phone' });
                      setCode('');
                    })}>Pair</button>
          </div>
        </div>
      )}

      <div className="panel__section">
        <div className="panel__section-title">Paired devices</div>
        {listing.devices.length ? listing.devices.map(card) : <p className="empty">None yet.</p>}
      </div>

      <div className="panel__section">
        <div className="panel__section-title">Everything else</div>
        {listing.others.map(card)}
      </div>

      {listing.extension && (
        <div className="panel__section">
          <div className="panel__section-title">Browser extension</div>
          <p className="remote__hint">
            {listing.extension.paired
              ? (listing.extension.browsers ?? []).map((b) => `${b.name}: ${b.connected ? 'connected' : 'not open right now'}`).join(' · ')
                + '. It only carries out browser steps JARVIS was asked for, and checks the addresses of sites you open for fakes; '
                + 'it can’t start anything itself. Forget a browser in the Assist panel.'
              : 'Not paired. Say “pair the browser extension” at the PC.'}
          </p>
        </div>
      )}
    </div>
  );
}
