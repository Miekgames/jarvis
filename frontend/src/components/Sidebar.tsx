import { useEffect, useState } from 'react';

import { Sparkline } from './Sparkline';
import { api } from '../lib/api';
import { HIDDEN_PANELS, showing } from '../lib/showing';
import { useStore, type Panel } from '../state/store';

/**
 * The right edge, as one thing.
 *
 * System readout and panel navigation used to be two separate fixtures that
 * happened to share an edge: a block of metrics pinned top-right, and a list
 * of panel names floating at 24% opacity beside it. Together they occupied a
 * good strip of the field without ever behaving as a unit.
 *
 * Now it is a single rail that stays out of the way and opens when reached
 * for -- on hover, on keyboard focus, or whenever a panel is open.
 *
 * What it will not do is hide things that matter.
 *
 * A sidebar that needs hovering before it will admit the disk is full is
 * worse than the clutter it replaced, so the collapsed rail is not empty: it
 * keeps a health light, a mark for anything in a warning state, and the
 * badges for unread alerts and failed work. The labels and the numbers are
 * what hovering reveals -- not the fact that something wants attention.
 */

/**
 * What JARVIS can do, in groups -- and what to say to get it.
 *
 * Nothing here has to be clicked: everything can be done by saying it. The
 * line under each name is something to say that really works; clicking it
 * just says it for you. "Open <name>" opens any of them.
 */
interface Entry { key: Exclude<Panel, null>; label: string; say: string }
interface Group { title: string; entries: Entry[] }

/* 2.2: six groups that fold up instead of five long lists. Only the group you're
   in (and any you open) shows its items; a closed group still carries its
   badges, so nothing that wants attention is hidden. The wallpaper maker is
   gone; its image maker is "Image maker". Nothing else was removed: every
   screen is still here and still opens by asking. */
export const GROUPS: Group[] = [
  {
    title: 'Today',
    entries: [
      { key: 'command', label: 'Command Center', say: 'open command center' },
      { key: 'brain', label: 'Second brain', say: 'what’s on my plate?' },
      { key: 'calendar', label: 'Calendar', say: 'what’s on my calendar today?' },
      { key: 'reminders', label: 'Reminders', say: 'remind me at 7pm to call Dad' },
      { key: 'email', label: 'Email', say: 'any new emails?' },
      { key: 'notifications', label: 'Notifications', say: 'any notifications?' },
    ],
  },
  {
    title: 'Work',
    entries: [
      { key: 'tasks', label: 'Tasks', say: 'what’s running?' },
      { key: 'agents', label: 'Agents', say: 'what are the agents doing?' },
      { key: 'away', label: 'While away', say: 'while I’m away for an hour, build me a habit tracker' },
      { key: 'research', label: 'Research', say: 'research the best budget headphones' },
      { key: 'developer', label: 'Developer', say: 'what’s changed in my code?' },
      { key: 'apps', label: 'Your apps', say: 'make my snake game an exe' },
      { key: 'selfedit', label: 'Self-edit', say: 'show me how your reminders code works' },
    ],
  },
  {
    title: 'Make',
    entries: [
      { key: 'images', label: 'Image maker', say: 'make me a blue aurora for my phone' },
      { key: 'models3d', label: '3D models', say: 'show my 3D models' },
      { key: 'documents', label: 'Documents', say: 'what documents have you made?' },
      { key: 'mypages', label: 'Your pages', say: 'list my pages' },
      { key: 'checklists', label: 'Checklists', say: 'show me my checklists' },
      { key: 'countdowns', label: 'Countdowns', say: 'countdown to the World Cup 2030' },
    ],
  },
  {
    title: 'You',
    entries: [
      { key: 'you', label: 'You', say: 'get to know me' },
      { key: 'memory', label: 'Memory', say: 'what do you remember about me?' },
      { key: 'goals', label: 'Goals', say: 'how are my goals going?' },
      { key: 'history', label: 'History', say: 'open History' },
      { key: 'activity', label: 'Activity', say: 'what have you been doing?' },
    ],
  },
  {
    title: 'Around you',
    entries: [
      { key: 'assist', label: 'Assistant', say: 'watch my screen' },
      { key: 'everyday', label: 'Everyday', say: 'what time is it in Tokyo?' },
      { key: 'directions', label: 'Directions', say: 'open directions' },
    ],
  },
  {
    title: 'System',
    entries: [
      { key: 'system', label: 'System', say: 'how’s my PC doing?' },
      { key: 'security', label: 'Security', say: 'open Security' },
      { key: 'models', label: 'AI and models', say: 'which models do you use?' },
      { key: 'voice', label: 'Voice', say: 'turn on the wake word' },
      { key: 'automations', label: 'Automations', say: 'every morning at 8 tell me the weather' },
      { key: 'skills', label: 'Skills', say: 'what skills do you have?' },
      { key: 'howitworks', label: 'How JARVIS works', say: 'show me how you work' },
      { key: 'self', label: 'JARVIS itself', say: 'tell me about yourself' },
      { key: 'settings', label: 'Settings', say: 'make your answers shorter' },
    ],
  },
];

/* 3.0 (the owner, 2026-12-24: "make a addons seperate drop down, for the side bar and just condense it all into
   one option, sorted, so i can acccess everything i can connect with one thing"): everything JARVIS can be connected
   to, in one group of its own, A to Z. Each opens the screen where it's really set up -- at its own heading when it
   shares a screen (Settings, Integrations, Devices). Devices, Remote control, Discord, Integrations and Plug-ins
   moved here from "Around you" and "System"; they still open by asking ("open Discord"). */
interface Addon { id: string; label: string; panel: Exclude<Panel, null>; heading?: string; what: string }

export const ADDONS_TITLE = 'Add-ons';

export const ADDONS: Addon[] = ([] as Addon[]).concat([
  { id: 'ai-apps', label: 'AI apps', panel: 'settings', heading: 'AI apps', what: 'Claude and other AI apps, and a cloud brain' },
  { id: 'browser', label: 'Browser extension', panel: 'assist', heading: 'Browser extension (Chrome and Edge)', what: 'JARVIS in Chrome and Edge' },
  { id: 'calendars', label: 'Calendars', panel: 'calendar', heading: 'Calendars you\'ve linked', what: 'Google, Outlook and Apple calendars' },
  { id: 'calls', label: 'Calls and texts', panel: 'settings', heading: 'Calls and texts', what: 'A phone line of your own' },
  { id: 'devices', label: 'Devices', panel: 'devices', what: 'Phones and tablets paired with JARVIS' },
  { id: 'discord', label: 'Discord', panel: 'discord', what: 'Calls and texts through your own bot' },
  { id: 'email', label: 'Email', panel: 'email', what: 'Your mailbox, with an app password' },
  { id: 'github', label: 'GitHub', panel: 'integrations', heading: 'GitHub', what: 'Your repositories, with a token' },
  { id: 'home-assistant', label: 'Home Assistant', panel: 'integrations', heading: 'Home Assistant', what: 'Your smart home hub' },
  { id: 'integrations', label: 'Integrations', panel: 'integrations', what: 'Everything connected, re-checked' },
  { id: 'online', label: 'Online', panel: 'settings', heading: 'Online', what: 'Reach JARVIS away from home' },
  { id: 'phone-alerts', label: 'Phone notifications', panel: 'notifications', heading: 'On this device (phone)', what: 'Which alerts reach your phone' },
  { id: 'plugins', label: 'Plug-ins', panel: 'plugins', what: 'New skills and MCP servers' },
  { id: 'remote', label: 'Remote control', panel: 'remote', what: 'Use the PC from your phone' },
  { id: 'shopping', label: 'Shopping', panel: 'settings', heading: 'Ordering', what: 'Shops you trust, inside your limits' },
  { id: 'siri', label: 'Siri and the share sheet', panel: 'devices', heading: 'Siri and the share sheet', what: 'Ask JARVIS from Siri' },
  { id: 'smart-plugs', label: 'Smart plugs', panel: 'integrations', heading: 'Smart plugs', what: 'Smart Life and Tuya plugs' },
  { id: 'spotify', label: 'Spotify', panel: 'assist', heading: 'Spotify', what: 'Your music and playlists' },
]).sort((a, b) => a.label.localeCompare(b.label));

/** Open an add-on's screen -- left open if it already is -- and show its heading once the screen has drawn it. */
function openAddon(addon: Addon) {
  const store = useStore.getState();
  if (store.panel !== addon.panel) store.setPanel(addon.panel);
  if (!addon.heading) return;
  const wanted = addon.heading;
  const started = performance.now();
  const look = () => {
    const headings = Array.from(document.querySelectorAll<HTMLElement>(
      '.panel .panel__section-title, .panel .row__title, .panel .control__label'));
    const found = headings.find((h) => h.textContent?.trim() === wanted)
      ?? headings.find((h) => h.textContent?.trim().startsWith(wanted));
    if (found) {
      found.scrollIntoView({ behavior: 'smooth', block: 'start' });
      found.classList.add('addon-here');
      window.setTimeout(() => found.classList.remove('addon-here'), 1800);
    } else if (performance.now() - started < 4000) {
      window.setTimeout(look, 120);            // a screen loads what it shows first
    }
  };
  window.setTimeout(look, 60);
}

const OPEN_KEY = 'jarvis.sidebar.open';

/** Which groups are open: remembered on this device; "Today" to begin with. */
function useOpenGroups(): [Set<string>, (title: string) => void] {
  const [open, setOpen] = useState<Set<string>>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(OPEN_KEY) ?? 'null');
      if (Array.isArray(saved)) return new Set(saved.map(String));
    } catch { /* a broken value is just the default */ }
    return new Set(['Today']);
  });
  const toggle = (title: string) => setOpen((current) => {
    const next = new Set(current);
    if (next.has(title)) next.delete(title); else next.add(title);
    try { localStorage.setItem(OPEN_KEY, JSON.stringify([...next])); } catch { /* private mode */ }
    return next;
  });
  return [open, toggle];
}

/** Say it: exactly as if it had been typed and sent. */
function say(text: string) {
  void useStore.getState().send(text, 'text');
}

/** Put a request in the message box, ready to finish and send. */
export function compose(text: string) {
  window.dispatchEvent(new CustomEvent('jarvis:compose', { detail: text }));
}

interface SkillLine { name: string; description: string; enabled: boolean; color?: string }

/** The slash skills, for the bottom of the list. */
function useSlashSkills(open: boolean) {
  const [skills, setSkills] = useState<SkillLine[]>([]);
  useEffect(() => {
    if (!open) return;
    api.get<{ skills: SkillLine[] }>('/skills')
      .then((data) => setSkills((data.skills ?? []).filter((s) => s.enabled)))
      .catch(() => { /* the list just stays as it was */ });
  }, [open]);
  return skills;
}

export function Sidebar() {
  const panel = useStore((s) => s.panel);
  const tasks = useStore((s) => s.tasks);
  const notifications = useStore((s) => s.notifications);
  const sleep = useStore((s) => s.sleep);
  // Phone only: whether the drawer is showing. Desktop opens on hover and
  // never consults this.
  const [drawer, setDrawer] = useState(false);
  const metrics = useStore((s) => s.metrics);
  const metricHistory = useStore((s) => s.metricHistory);
  const overall = useStore((s) => s.overall);

  const activeTasks = tasks.filter((t) =>
    ['running', 'queued', 'paused', 'waiting'].includes(t.status)).length;
  const failedTasks = tasks.filter((t) => t.status === 'failed').length;
  const unread = notifications.filter((n) => !n.read).length;

  const away = useAwayWatch(panel === 'away');
  const [openGroups, toggleGroup] = useOpenGroups();
  // Loaded when the list is first reached for, not on every page load.
  const [reached, setReached] = useState(false);
  const slashSkills = useSlashSkills(reached || drawer);
  const unreadMail = useUnreadMail();

  const shown = useStore((s) => showing(s.settings));

  const badge = (key: string): { count: number | string; warn: boolean; live?: boolean } | null => {
    if (shown && HIDDEN_PANELS.includes(key)) return null;           // how much mail there is, is private too
    if (key === 'tasks' && (activeTasks || failedTasks)) {
      return { count: activeTasks || failedTasks, warn: activeTasks === 0 && failedTasks > 0 };
    }
    if (key === 'notifications' && unread) return { count: unread, warn: false };
    if (key === 'email' && unreadMail) return { count: unreadMail > 99 ? '99+' : unreadMail, warn: false };
    if (key === 'away' && away === 'ready') return { count: '✓', warn: false };
    if (key === 'away' && away === 'running') return { count: '•', warn: false, live: true };
    return null;
  };

  useEffect(() => {
    if (!drawer) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setDrawer(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawer]);

  const series = (key: keyof typeof metrics) =>
    metricHistory.map((m) => m[key] as number | null | undefined);

  const readings: Reading[] = [
    { label: 'CPU', value: `${fmt(metrics.cpu)}%`, tone: tone(metrics.cpu, 85),
      trend: series('cpu') },
    { label: 'MEM', value: `${fmt(metrics.mem)}%`, tone: tone(metrics.mem, 88),
      trend: series('mem') },
  ];
  if (metrics.gpu != null) {
    readings.push({
      label: 'GPU',
      value: `${fmt(metrics.gpu)}%${metrics.gpu_temp != null
        ? ` · ${Math.round(metrics.gpu_temp)}°` : ''}`,
      tone: tone(metrics.gpu, 90),
      trend: series('gpu'),
    });
  }
  readings.push({ label: 'DISK', value: `${fmt(metrics.disk)}%`,
                  tone: tone(metrics.disk, 92), trend: series('disk') });
  if (metrics.battery != null) {
    readings.push({
      label: 'BATT',
      value: `${Math.round(metrics.battery)}%`,
      tone: metrics.battery < 20 ? 'warn' : '',
      trend: series('battery'),
    });
  }

  // What the collapsed rail has to carry: anything the user would be annoyed
  // to discover only after hovering.
  const pressing = readings.filter((r) => r.tone).length;

  return (
    <>
      {/* On a phone there is no hover and no room for a permanent column, so
          the rail becomes a drawer behind an explicit button. Hidden on
          anything wider, where reaching for the edge already works. */}
      <button
        className={`sidebar-toggle ${drawer ? 'sidebar-toggle--on' : ''}`}
        onClick={() => setDrawer((open) => !open)}
        aria-expanded={drawer}
        aria-label={drawer ? 'Close menu' : 'Open menu'}
      >
        <span /><span /><span />
      </button>

      {drawer && (
        <button className="sidebar-scrim" aria-label="Close menu" tabIndex={-1}
                onClick={() => setDrawer(false)} />
      )}

    <aside
      className={`sidebar ${panel ? 'sidebar--open' : ''} ${panel === 'command' ? 'sidebar--wide' : ''} ${drawer ? 'sidebar--drawer' : ''}`}
      onPointerEnter={() => setReached(true)}
      onFocus={() => setReached(true)}
      aria-label="System status and panels"
    >
      {/* ------------------------------------------------- system readout */}
      <div className="sidebar__section">
        <div className="sidebar__rail-marks" aria-hidden="true">
          <span className={`sidebar__health sidebar__health--${healthTone(overall)}`} />
          {pressing > 0 && (
            <span className="sidebar__alert" title={`${pressing} reading(s) over threshold`} />
          )}
        </div>

        <div className="sidebar__body">
          {readings.map((reading) => (
            <div className="sidebar__row" key={reading.label}>
              <span className="sidebar__key">{reading.label}</span>
              <Sparkline
                values={reading.trend}
                className={reading.tone ? `spark--${reading.tone}` : ''}
              />
              <span className={`sidebar__val ${reading.tone ? `sidebar__val--${reading.tone}` : ''}`}>
                {reading.value}
              </span>
            </div>
          ))}
          <div className="sidebar__row">
            <span className="sidebar__key">HEALTH</span>
            <span className={`sidebar__val sidebar__val--${healthTone(overall)}`}>
              {overall.toUpperCase()}
            </span>
          </div>
          <button className="sidebar__more" onClick={() => window.dispatchEvent(new CustomEvent('jarvis:pcstats'))}>
            All stats
          </button>
        </div>
      </div>

      <div className="sidebar__divider" aria-hidden="true" />

      {/* ---------------------------------------------- what it can do */}
      <nav className="sidebar__nav" aria-label="What JARVIS can do">
        <div className="sidebar__heading">Just say it</div>
        {GROUPS.map((group) => {
          const here = group.entries.some((entry) => entry.key === panel);
          const shown = here || openGroups.has(group.title);
          // A closed group still shows what wants attention inside it.
          const marks = group.entries.map((entry) => badge(entry.key)).filter(Boolean) as
            { count: number | string; warn: boolean; live?: boolean }[];
          const summary = marks.length === 0 ? null
            : marks.length === 1 ? marks[0]
              : { count: marks.length, warn: marks.some((m) => m.warn), live: marks.some((m) => m.live) };
          return (
          <div className={`sidebar__group ${shown ? 'sidebar__group--open' : ''}`} key={group.title}>
            <button
              className="sidebar__item sidebar__group-toggle"
              aria-expanded={shown}
              onClick={() => toggleGroup(group.title)}
              title={shown ? `Fold up ${group.title}` : `Show ${group.title}: ${group.entries.map((e) => e.label).join(', ')}`}
            >
              <span className="sidebar__marker">
                {!shown && summary
                  ? (
                    <span className={`sidebar__badge ${summary.warn ? 'sidebar__badge--warn' : ''} ${summary.live ? 'sidebar__badge--live' : ''}`}>
                      {summary.count}
                    </span>
                  )
                  : <span className="sidebar__group-chevron" aria-hidden="true">{shown ? '▾' : '▸'}</span>}
              </span>
              <span className="sidebar__label sidebar__group-title">{group.title}</span>
            </button>
            {shown && group.entries.map((entry) => {
              const marker = badge(entry.key);
              return (
                <button
                  key={entry.key}
                  className={`sidebar__skill ${panel === entry.key ? 'sidebar__item--active' : ''}`}
                  onClick={() => { say(entry.say); setDrawer(false); }}
                  title={`Says “${entry.say}” — or say it yourself`}
                >
                  <span className="sidebar__item">
                    <span className="sidebar__marker">
                      {marker
                        ? (
                          <span className={`sidebar__badge ${marker.warn ? 'sidebar__badge--warn' : ''} ${marker.live ? 'sidebar__badge--live' : ''}`}>
                            {marker.count}
                          </span>
                        )
                        : <span className="sidebar__tick" aria-hidden="true" />}
                    </span>
                    <span className="sidebar__label">{entry.label}</span>
                  </span>
                  <span className="sidebar__say">“{entry.say}”</span>
                </button>
              );
            })}
          </div>
          );
        })}

        {(() => {
          // Open by itself only for a screen that's nowhere else in the menu (Discord, Plug-ins...), not for Settings.
          const elsewhere = GROUPS.some((g) => g.entries.some((entry) => entry.key === panel));
          const here = !elsewhere && ADDONS.some((addon) => addon.panel === panel);
          const shown = here || openGroups.has(ADDONS_TITLE);
          return (
            <div className={`sidebar__group ${shown ? 'sidebar__group--open' : ''}`}>
              <button
                className="sidebar__item sidebar__group-toggle"
                aria-expanded={shown}
                onClick={() => toggleGroup(ADDONS_TITLE)}
                title={shown ? `Fold up ${ADDONS_TITLE}` : 'Everything JARVIS can connect to, A to Z'}
              >
                <span className="sidebar__marker">
                  <span className="sidebar__group-chevron" aria-hidden="true">{shown ? '▾' : '▸'}</span>
                </span>
                <span className="sidebar__label sidebar__group-title">{ADDONS_TITLE}</span>
              </button>
              {shown && ADDONS.map((addon) => (
                <button
                  key={addon.id}
                  className={`sidebar__skill ${panel === addon.panel && !addon.heading ? 'sidebar__item--active' : ''}`}
                  onClick={() => { openAddon(addon); setDrawer(false); }}
                  title={`${addon.what} — opens where it's set up`}
                >
                  <span className="sidebar__item">
                    <span className="sidebar__marker"><span className="sidebar__tick" aria-hidden="true" /></span>
                    <span className="sidebar__label">{addon.label}</span>
                  </span>
                  <span className="sidebar__say">{addon.what}</span>
                </button>
              ))}
            </div>
          );
        })()}

        {slashSkills.length > 0 && (
          <div className="sidebar__group">
            <div className="sidebar__group-title">Skills · say / and the name</div>
            {slashSkills.map((skill) => (
              <button key={skill.name} className="sidebar__say sidebar__say--skill"
                      title={`${skill.description} The screen turns this colour while it's in use.`}
                      onClick={() => { compose(`/${skill.name} `); setDrawer(false); }}>
                <span className="sidebar__skill-colour" aria-hidden="true"
                      style={{ background: skill.color ?? 'var(--accent)' }} />
                /{skill.name}
              </button>
            ))}
          </div>
        )}

        <button
          className="sidebar__item"
          onClick={() => { setDrawer(false); void sleep(); }}
          title="Sleep — the display goes black and rendering stops; background services keep running"
        >
          <span className="sidebar__marker">
            <span className="sidebar__tick" aria-hidden="true" />
          </span>
          <span className="sidebar__label">Sleep</span>
        </button>
      </nav>
    </aside>
    </>
  );
}

/**
 * Whether unattended work is going on, or has finished and not been looked at.
 *
 * Before this, a run that finished said so only inside its own panel. With
 * the panel closed -- which is how anyone leaves a screen they have walked
 * away from -- nothing changed when it was done.
 *
 * Now the menu carries it: a pulsing mark while it works, a tick when it
 * has finished, until the While away panel is opened. And at the moment it
 * finishes, a message on screen, and a mark in the browser tab's title if
 * the tab is in the background, removed when you come back to it.
 */
/**
 * Unread email, for the badge. Asked once on load, then every few minutes --
 * the server answers from a one-minute cache, so this is one cheap IMAP
 * STATUS at most. The Email panel announces fresher counts as it learns them.
 * Not connected means no badge and no further asking.
 */
function useUnreadMail(): number {
  const [unread, setUnread] = useState(0);

  useEffect(() => {
    let connected = false;
    let cancelled = false;
    const ask = () => {
      void api.get<{ connected: boolean; unread: number }>('/email/unread')
        .then((data) => {
          if (cancelled) return;
          connected = data.connected;
          setUnread(data.connected ? data.unread : 0);
        })
        .catch(() => { /* unknown is no badge, not a wrong one */ });
    };
    ask();
    const timer = window.setInterval(() => { if (connected) ask(); }, 3 * 60_000);
    const onAnnounce = (event: Event) => {
      const value = (event as CustomEvent<{ unread: number | null }>).detail?.unread;
      connected = value != null;
      setUnread(value ?? 0);
    };
    window.addEventListener('jarvis:email', onAnnounce);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener('jarvis:email', onAnnounce);
    };
  }, []);

  return unread;
}

function useAwayWatch(looking: boolean): 'running' | 'ready' | null {
  const [state, setState] = useState<'running' | 'ready' | null>(null);
  const notify = useStore((s) => s.notify);

  useEffect(() => {
    let cancelled = false;
    // What is going on already, for a page opened mid-run.
    void api.get<{ busy?: boolean }>('/autonomy')
      .then((status) => { if (!cancelled && status?.busy) setState('running'); })
      .catch(() => { /* not available: no mark, which is the truth */ });

    const onProgress = (event: Event) => {
      const detail = (event as CustomEvent<{ running?: boolean; phase?: string }>).detail ?? {};
      if (detail.running) {
        setState('running');
        return;
      }
      if (!['done', 'stopped', 'failed'].includes(detail.phase ?? '')) return;
      setState('ready');
      notify(detail.phase === 'failed'
        ? 'Work while you were away stopped with an error.'
        : 'Finished working while you were away — tap to see what it made.', 'away');
      if (document.hidden && !document.title.includes('✓ ')) {
        document.title = `✓ ${document.title}`;
      }
    };
    // Its own mark, wherever it ended up: unread replies put a count there too.
    const onVisible = () => {
      if (!document.hidden && document.title.includes('✓ ')) {
        document.title = document.title.replace('✓ ', '');
      }
    };
    window.addEventListener('jarvis:autonomy', onProgress);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      cancelled = true;
      window.removeEventListener('jarvis:autonomy', onProgress);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [notify]);

  // Opening the panel is reading the news.
  useEffect(() => {
    if (looking && state === 'ready') setState(null);
  }, [looking, state]);

  return state;
}

interface Reading {
  label: string;
  value: string;
  tone: string;
  /** Oldest first, for the trend line. */
  trend: (number | null | undefined)[];
}

// ---------------------------------------------------------------------------
function fmt(value?: number | null): string {
  return value == null ? '—' : String(Math.round(value));
}

/** '', 'warn' or 'danger' for a reading against its threshold. */
function tone(value: number | null | undefined, threshold: number): string {
  if (value == null) return '';
  if (value >= threshold + 8) return 'danger';
  if (value >= threshold) return 'warn';
  return '';
}

function healthTone(overall: string): string {
  if (overall === 'online') return 'ok';
  if (overall === 'degraded') return 'warn';
  if (overall === 'error' || overall === 'offline') return 'danger';
  return 'idle';
}
