/**
 * Application state.
 *
 * One store, wired to the backend event stream. Everything the particle field
 * and the interface react to lives here, so the UI has a single source of
 * truth for "what is ORION doing right now".
 */
import { create } from 'zustand';

import { api, ApiError, BusEvent, eventStream, streamChat } from '../lib/api';
import { moment } from '../lib/moments';
import type { FieldContext, FieldState } from '../gl/ParticleField';
import type { ActiveSkill } from './skillColours';
import { isMood, type Mood } from '../lib/mood';
import { lastExchange, rememberShowing, showing, type ShowMode } from '../lib/showing';
import { prune, reduceWork, seedFromTasks, type Board, type WorkItem } from '../lib/stage';
import { deskCan, deskWanted, rememberDesk, type DeskItem } from '../lib/desk';
import { voice } from '../lib/voice';
import { forThisScreen, SCREEN_ID } from '../lib/screen';

/** Live state of the wake word, so the UI can show it honestly. */
/** 3.0 ordering: an order in its undo window. */
export interface HeldOrder {
  id: string; item: string; quantity: number; shop_title: string; total: number; currency: string; until: string;
}

export interface WakeStatus {
  /** 'off' — not enabled. 'starting' — opening the microphone.
   *  'armed' — listening. 'triggered' — just heard. 'silent' — the device is
   *  open but no sound is reaching it, which is the failure that used to be
   *  invisible. 'failed' — it cannot run at all. */
  phase: 'off' | 'starting' | 'armed' | 'triggered' | 'silent' | 'failed';
  /** Why it is off, silent or failed. Empty when armed. */
  detail: string;
  /** The last thing the recogniser returned, whether or not it matched.
   *  Only the browser fallback produces this; the local spotter has no
   *  transcript, it has a score. */
  heard: string;
  /** When the wake word last actually fired. */
  lastTrigger: number | null;
  /** Which engine is actually running. 'local' is the openWakeWord spotter in
   *  the backend; 'browser' is the Web Speech fallback. */
  engine: 'local' | 'browser' | 'none';
  /** The input device in use, so a silent microphone is nameable. */
  device: string;
  /** Live input level, 0–1. Non-zero means audio really is arriving. */
  level: number;
  /** Confidence of the last scored frame, 0–1. Local engine only. */
  score: number;
}

/** Live status of the local keyword spotter running in the backend. */
export interface HotwordStatus {
  running: boolean;
  phase: 'off' | 'starting' | 'listening' | 'silent' | 'failed';
  detail: string;
  engine: string;
  model: string;
  threshold: number;
  device: { index: number; name: string; signal: boolean; rms: number } | null;
  level: number;
  score: number;
  detections: number;
  last_detection: string | null;
  suspended: boolean;
  available: boolean;
  /** Whether the backend captures and transcribes the command itself. */
  local_commands: boolean;
  /** Whether this screen is on the PC whose microphone that is. A phone uses its own. */
  here?: boolean;
  capturing: boolean;
  last_command: string | null;
  /** 2.0: paused by the owner (the microphone is off), and until when. */
  held?: boolean;
  held_until?: string;
  /** 2.0: waiting by itself -- "on a Discord call", "playing ...". */
  auto_paused?: string;
}

export interface Utterance {
  id: string;
  role: 'user' | 'orion';
  text: string;
  ts: number;
  streaming?: boolean;
  tools?: { name: string; ok?: boolean; summary?: string;
            flagged?: boolean; flagLevel?: string; redacted?: number;
            input?: Record<string, unknown>; durationMs?: number;
            sources?: { title: string; url: string; source: string }[] }[];
  error?: boolean;
  /** What would put the error right, when ORION can do it itself: a button under the message. */
  fix?: string;
  /** Measured cost of producing this reply (ORION turns only). */
  telemetry?: import('../lib/api').Telemetry;
  /** Pictures with this message: sent by the owner, or shown by ORION. */
  photos?: { id: string; caption?: string; src?: string }[];
  /** Buttons a tool offered with this answer ("Sign in to Spotify"). */
  links?: { label: string; url: string }[];
  /** When it was saved, exactly as the server has it: where paging back starts. */
  createdAt?: string;
  /** Where it was said, when not here: 'discord' (one conversation everywhere). */
  via?: string;
  /** "Tell me more": the press, and the long answer it brought (2.0.3). */
  more?: boolean;
  /** Never read aloud, whatever the last input was: the long answer is for reading. */
  quiet?: boolean;
}

/** A message from /ai/timeline: what was said earlier, on screen or by voice. */
interface PastMessage { id: string; conversation_id: string; role: string; text: string; created_at: string;
                        photos?: { id: string; caption?: string }[]; links?: { label: string; url: string }[];
                        source?: string }

/** 'discord' for anything said on Discord (a chat or a call), else nothing. */
function viaOf(source?: string): string | undefined {
  return source && source.startsWith('discord') ? 'discord' : undefined;
}

/** The answer the server kept for `asked` in a conversation, once it's there (or null after a few minutes). */
async function savedReply(conversationId: string, asked: string, waitMs = 240_000): Promise<PastMessage | null> {
  const until = Date.now() + waitMs;
  while (Date.now() < until) {
    await new Promise((resolve) => window.setTimeout(resolve, 2500));
    try {
      const { messages } = await api.get<{ messages: PastMessage[] }>('/ai/timeline?limit=12');
      // Found by what was asked, not by the clock: a phone's clock and the PC's can differ.
      let at = -1;
      for (let i = messages.length - 1; i >= 0; i -= 1) {
        const m = messages[i];
        if (m.conversation_id === conversationId && m.role === 'user' && m.text.trim() === asked) { at = i; break; }
      }
      const reply = at < 0 ? undefined
        : messages.slice(at + 1).find((m) => m.conversation_id === conversationId && m.role === 'assistant');
      if (reply) return reply;
    } catch {
      // still offline: try again
    }
  }
  return null;
}

function fromPast(m: PastMessage): Utterance {
  return { id: m.id, role: m.role === 'assistant' ? 'orion' : 'user', text: m.text,
           ts: Date.parse(m.created_at) || 0, createdAt: m.created_at,
           ...(m.photos?.length ? { photos: m.photos } : {}),
           ...(m.links?.length ? { links: m.links } : {}),
           ...(viaOf(m.source) ? { via: viaOf(m.source) } : {}) };
}

export interface TaskRecord {
  id: string;
  name: string;
  type: string;
  status: string;
  priority: string;
  progress: number;
  current_step: string;
  eta?: string | null;
  error?: string | null;
  created_at: string;
  result?: unknown;
}

export interface NotificationRecord {
  id: string;
  title: string;
  body: string;
  priority: string;
  ts: string;
  read: boolean;
  source: string;
  /** What sort it is (source + title shape), for what was learned about "these". */
  kind?: string;
  /** Set when what ORION learned changed the priority: the one the sender asked for. */
  asked_priority?: string;
}

export interface ConfirmationRecord {
  id: string;
  tool: string;
  summary: string;
  risk: string;
  detail: Record<string, any>;
}

export interface Metrics {
  cpu?: number;
  mem?: number;
  disk?: number;
  gpu?: number | null;
  gpu_temp?: number | null;
  battery?: number | null;
  net_up?: number;
  net_down?: number;
  uptime_seconds?: number;
  mem_used_gb?: number;
  mem_total_gb?: number;
  disk_free_gb?: number;
  disk_total_gb?: number;
  processes?: number;
  // 3.0, for the PC stats panel
  gpu_mem?: number | null;
  gpu_mem_used_gb?: number | null;
  gpu_mem_total_gb?: number | null;
  gpu_name?: string | null;
  temps?: Record<string, number>;
  power_plugged?: boolean | null;
}

/** 2.2 camera mode: what was looked up about the thing in front of the camera. */
export interface CameraInfo {
  thing: string;
  pages: { title: string; url: string; snippet: string }[];
  videos: { id: string; title: string; url: string; thumb: string }[];
}

export interface BootStep {
  key: string;
  label: string;
  status: string;
  detail: string;
}

export type Panel =
  | null | 'tasks' | 'settings' | 'history' | 'automations'
  | 'system' | 'memory' | 'calendar' | 'integrations' | 'activity' | 'notifications'
  | 'goals' | 'agents' | 'research' | 'developer' | 'selfedit' | 'voice'
  | 'images' | 'away' | 'skills' | 'plugins' | 'documents' | 'email' | 'countdowns' | 'everyday' | 'reminders'
  | 'discord' | 'checklists' | 'assist' | 'brain' | 'remote' | 'devices' | 'apps' | 'you'
  | 'command' | 'security' | 'models' | 'mypages' | 'self' | 'models3d'
  // Not a side panel: the full-screen Directions view (components/Navigation.tsx),
  // named here only so the menu can list it. It opens by event, never by setPanel.
  | 'directions'
  // The diagram of how ORION works (components/HowItWorks.tsx): over the whole screen, so setPanel opens that instead.
  | 'howitworks'
  // What's new, one thing at a time (components/WhatsNew.tsx): a card over the screen, not a panel.
  | 'whatsnew'
  | 'setupcheck';

interface Store {
  // -- presence ------------------------------------------------------------
  state: FieldState;
  sleeping: boolean;
  connected: boolean;
  booted: boolean;
  /** The start-up screen has gone (the core assembles itself after it). */
  bootOver: boolean;
  bootSteps: BootStep[];
  mode: string;
  amplitude: number;
  /** 2.2 camera mode: the feed fills the screen; the particles sit in a corner. */
  cameraOn: boolean;
  /** What camera mode looked up about the thing in front of it (shown beside the feed). */
  cameraInfo: CameraInfo | null;
  /** 3.0 the virtual desk: watching for a closed hand on this screen (a PC's; remembered here). */
  deskOn: boolean;
  /** 3.0: the hand is the PC's real mouse, in every app (services/desk.py; never on after a restart). */
  deskEverywhere: boolean;
  /** Its circle menu (null until it's been asked for). */
  deskMenu: DeskItem[] | null;
  /** 3.0 ORION online: a public link to the connector door is on (the top bar shows a sign). */
  onlineLink: boolean;
  /** 3.0 ordering: orders waiting out their undo window (the top bar counts down, with Cancel). */
  heldOrders: HeldOrder[];
  wakeMessage: string;

  // -- conversation --------------------------------------------------------
  utterances: Utterance[];
  /** Whether there are earlier messages still to load when scrolling back. */
  historyMore: boolean;
  /** Earlier messages fetched at start-up but not shown: the screen opens
   *  clean, ORION still remembers, and "earlier messages" brings them back. */
  pastHidden: Utterance[];
  /** Whether the server has more beyond those. */
  serverMore: boolean;
  /** Load the page of messages before the earliest on screen. */
  loadEarlier: () => Promise<number>;
  conversationId: string | null;
  busy: boolean;

  // -- data ----------------------------------------------------------------
  tasks: TaskRecord[];
  notifications: NotificationRecord[];
  confirmations: ConfirmationRecord[];
  metrics: Metrics;
  /**
   * Recent readings, oldest first, for the sidebar's trend lines.
   *
   * Seeded from the backend's stored history so a freshly opened page shows
   * the last half hour rather than a flat line that fills in over the next
   * few minutes, then extended by the live stream.
   */
  metricHistory: Metrics[];
  activity: { ts: string; level: string; source: string; message: string }[];
  health: Record<string, { status: string; detail: string }>;
  overall: string;
  /** What ORION can currently see the user doing. */
  focus: { active_app?: string; window_title?: string; category?: string } | null;
  /** Contextual mode driving the shape of the particle field. */
  fieldContext: FieldContext;
  /** How certain ORION is right now — tightens or disperses the field. */
  confidence: number;
  /** Running agents, each a particle sub-cluster. */
  agents: { id: string; label: string; colour: string; activity: number }[];
  /** Skills in use right now; the screen fades to the shown one's colour. */
  activeSkills: ActiveSkill[];
  /** Bumped whenever a checklist changes anywhere, so the panel reloads. */
  checklistsVersion: number;
  /** The checklist ORION was asked to show ("what's on my grocery list?"). */
  checklistFocus: { id: string | null; at: number } | null;
  /** Bumped whenever one of Your pages changes anywhere, so the panel reloads. */
  customPagesVersion: number;
  /** Bumped when ORION changes what Spotify is doing, so a Now playing widget asks again. */
  musicVersion: number;
  /** Bumped whenever an update of ORION itself moves on; the ORION itself panel reloads. */
  selfReleaseVersion: number;
  /** What ORION said about publishing (e.g. that it wasn't, and why). */
  selfReleaseSaid: string;
  /** Bumped when what ORION does on "I'm leaving" changes (the While away panel reloads it). */
  leavingVersion: number;
  /** Bumped whenever a 3D model is made, changed or deleted, so the 3D models panel reloads. */
  models3dVersion: number;
  /** Goes up when what you've told ORION, or your teams, change (also by talking to it). */
  aboutVersion: number;
  sportsVersion: number;
  /** Bumped when ORION writes or changes a document, so the Documents screen reloads. */
  documentsVersion: number;
  /** The 3D model ORION was asked to show ("make me a 3D model of a rocket"). */
  models3dFocus: { id: string | null; at: number } | null;
  /** The page ORION was asked to show ("what's on my water page?"). */
  customPageFocus: { id: string | null; at: number } | null;
  /** Screen watching is on: shown in the status rail. */
  screenWatch: boolean;

  // -- the stage (the UI pass after 2.2) ----------------------------------
  /** Jobs on the stage, a card each: from the task and research events (lib/stage.ts). */
  works: WorkItem[];
  /** Cards shrunk to a chip in the corner (by id): the core goes back to the middle. */
  chipped: string[];
  /** The results board on screen, or none. */
  board: Board | null;
  /** TIDY was pressed: the board's panels sit square in a grid. */
  boardTidy: boolean;
  /** The time-of-day mood by the PC's clock (null when the owner turned it off). */
  mood: Mood | null;
  /** Whether the PC has said what the mood is yet (until then the screen doesn't start fading anywhere). */
  moodKnown: boolean;
  loadStage: () => Promise<void>;
  loadMood: () => Promise<void>;
  /** CLEAR VIEW: the board fades out, cards shrink to chips, the core goes back to the middle. */
  clearView: () => Promise<void>;
  tidyBoard: () => void;
  chipWork: (id: string, small: boolean) => void;
  pruneWorks: () => void;

  // -- ui ------------------------------------------------------------------
  panel: Panel;
  /** The diagram of how ORION works is on the screen (2.5). */
  howItWorks: boolean;
  /** The what's-new tour is on the screen (2.5). */
  tour: boolean;
  toast: string | null;
  /** 3.0 (84): the PC's screen is being recorded ("record my screen"), shown on every screen while it is. */
  recordingScreen: boolean;
  /** A panel a toast leads to, opened by tapping it. Tied to its own
   *  message, so a later toast set directly cannot inherit the link. */
  toastLink: { message: string; panel: Panel } | null;
  // First-run setup, or reopened from Settings to change the AI.
  setupOpen: boolean;
  setSetupOpen: (open: boolean) => void;
  /** This page loaded against an older run of the backend. */
  stale: boolean;
  /**
   * The backend refused this browser, so a password is needed.
   *
   * Only ever true when ORION is reached from a different machine: on the
   * machine it runs on, local mode issues a session transparently. Without
   * this flag a 401 was indistinguishable from the backend being down, and
   * reported as "is it running on port 8000?" -- which sent you looking in
   * entirely the wrong place.
   */
  authRequired: boolean;
  settings: Record<string, any>;
  /**
   * What the wake-word loop is actually doing. Without this the feature is
   * unfalsifiable from the outside: you cannot tell "listening and hearing
   * nothing" apart from "never started".
   */
  wakeStatus: WakeStatus;
  /**
   * The local keyword spotter's own report. Null until first fetched, so
   * "unknown" and "not running" stay distinguishable.
   */
  hotword: HotwordStatus | null;

  // -- actions -------------------------------------------------------------
  init: () => Promise<void>;
  /** Called by the login screen once the backend has set the session cookie. */
  signedIn: () => Promise<void>;
  send: (text: string, source?: string) => Promise<void>;
  /** A photo from the owner, with what they want to know about it. */
  sendPhoto: (file: File, question?: string) => Promise<void>;
  setState: (state: FieldState) => void;
  setAmplitude: (value: number) => void;
  setPanel: (panel: Panel) => void;
  notify: (message: string | null, panel?: Panel) => void;
  setWakeStatus: (patch: Partial<WakeStatus>) => void;
  refreshHotword: () => Promise<HotwordStatus | null>;
  startHotword: (options?: { device?: number; threshold?: number }) => Promise<void>;
  stopHotword: () => Promise<void>;
  sleep: () => Promise<void>;
  wake: () => Promise<void>;
  resolveConfirmation: (id: string, approved: boolean) => Promise<void>;
  refreshTasks: () => Promise<void>;
  refreshNotifications: () => Promise<void>;
  stopAll: () => Promise<void>;
  /** 3.0: stop whatever ORION is thinking about or doing, now (the Stop button, Esc). */
  stopNow: () => Promise<void>;
  loadSettings: () => Promise<void>;
  updateSetting: (key: string, value: any) => Promise<void>;
  clearConversation: () => void;
}

/** Readings kept for the trend lines. At one every three seconds this is
 *  about twelve minutes, which is as much as a sparkline can usefully say. */
const METRIC_HISTORY = 240;

// Enough to scroll back a good way; older pages are fetched again on demand.
const MAX_UTTERANCES = 500;

/**
 * Whether the event-bus subscription has been made. Module scope, not store
 * state: it must survive the store being read before it is fully built, and
 * it is not something the UI renders.
 */
let subscribed = false;

/**
 * Conversations this tab is streaming itself.
 *
 * The backend publishes every message to the event bus, including ones this
 * tab asked for. Without this the locally streamed reply and the broadcast
 * copy would both be rendered.
 */
const ownConversations = new Set<string>();

/** How recent a local turn has to be to count as the same one echoed back. */
const ECHO_WINDOW_MS = 20_000;

/**
 * Whether this exact turn was just rendered locally.
 *
 * Only the last few are checked: asking the same question twice on purpose
 * is ordinary, and should show twice.
 */
function justSaid(utterances: Utterance[], role: string, text: string): boolean {
  const now = Date.now();
  return utterances.slice(-4).some(
    (u) => u.role === role && u.text.trim() === text && now - u.ts < ECHO_WINDOW_MS);
}

/**
 * Which run of the backend this page loaded against.
 *
 * A page left open across a restart is running older code than the server.
 * That is not theoretical here: stale tabs kept submitting spoken commands
 * after the backend took that job over, so one sentence produced five
 * conversations and five concurrent calls to a model that serves them one at
 * a time. The page cannot safely reload itself -- there may be a half-typed
 * message in the box -- so it says so instead.
 */
let backendInstance: string | null = null;
let staleNoticeShown = false;

/** How the first load went: 'failed' is tried again as soon as ORION answers. */
let loading: 'busy' | 'done' | 'failed' = 'busy';

async function checkBackendInstance(set: (patch: Partial<Store>) => void) {
  try {
    const status = await api.get<any>('/status');
    const instance: string | null = status.instance_id ?? null;
    // It answers again, so "offline" is over, also when nothing else happens for a while.
    if (useStore.getState().state === 'offline') {
      const sleeping = !!status.presence?.sleeping;
      set({ sleeping, state: sleeping ? 'sleep' : (status.state ?? 'idle') });
    }
    if (!instance) return;
    if (backendInstance === null) {
      backendInstance = instance;
      return;
    }
    if (instance !== backendInstance && !staleNoticeShown) {
      staleNoticeShown = true;
      // Not a toast. A toast disappears after six seconds; this condition
      // does not, and a page running older code than the backend is worth
      // more than a notice the user has to be looking at to catch.
      set({ stale: true });
    }
  } catch {
    // Unreachable is already reported by the connection indicator.
  }
}

export const useStore = create<Store>((set, get) => ({
  state: 'offline',
  sleeping: false,
  connected: false,
  booted: false,
  bootOver: false,
  bootSteps: [],
  mode: 'normal',
  amplitude: 0,
  cameraOn: false,
  cameraInfo: null,
  deskOn: deskWanted(),
  deskEverywhere: false,
  deskMenu: null,
  onlineLink: false,
  heldOrders: [],
  wakeMessage: '',

  utterances: [],
  historyMore: false,
  pastHidden: [],
  serverMore: false,
  conversationId: null,
  busy: false,

  tasks: [],
  notifications: [],
  confirmations: [],
  metrics: {},
  metricHistory: [],
  activity: [],
  health: {},
  overall: 'unknown',
  focus: null,
  fieldContext: 'neutral' as FieldContext,
  confidence: 0.8,
  agents: [],
  activeSkills: [],
  checklistsVersion: 0,
  checklistFocus: null,
  customPagesVersion: 0,
  musicVersion: 0,
  selfReleaseVersion: 0,
  selfReleaseSaid: '',
  leavingVersion: 0,
  models3dVersion: 0,
  aboutVersion: 0,
  sportsVersion: 0,
  documentsVersion: 0,
  models3dFocus: null,
  customPageFocus: null,
  screenWatch: false,
  works: [],
  chipped: [],
  board: null,
  boardTidy: false,
  mood: null,
  moodKnown: false,

  async loadStage() {
    try {
      const now = await api.get<{ board: Board | null; mood: { mood: string | null } }>('/stage');
      const mood = isMood(now.mood?.mood) ? now.mood.mood : null;
      voice.setMood(mood);
      set({ board: now.board && now.board.panels?.length ? now.board : null, mood, moodKnown: true });
    } catch { /* an older backend, or offline: the stage just stays idle */ }
  },

  async loadMood() {
    try {
      const now = await api.get<{ mood: string | null }>('/mood');
      const mood = isMood(now.mood) ? now.mood : null;
      voice.setMood(mood);
      if (mood !== get().mood || !get().moodKnown) set({ mood, moodKnown: true });
    } catch { /* keep the last one */ }
  },

  async clearView() {
    const board = get().board;
    set((s) => ({ board: null, boardTidy: false,
                  chipped: [...new Set([...s.chipped, ...s.works.map((w) => w.id)])] }));
    if (board) {
      try { await api.post('/stage/board/clear', { id: board.id }); } catch { /* it's off this screen anyway */ }
    }
  },

  tidyBoard() {
    if (get().board) set({ boardTidy: true });
  },

  chipWork(id, small) {
    set((s) => ({ chipped: small ? [...new Set([...s.chipped, id])] : s.chipped.filter((c) => c !== id) }));
  },

  pruneWorks() {
    const now = Date.now();
    set((s) => {
      const works = prune(s.works, now);
      if (works.length === s.works.length) return {};
      const ids = new Set(works.map((w) => w.id));
      return { works, chipped: s.chipped.filter((c) => ids.has(c)) };
    });
  },

  panel: null,
  howItWorks: false,
  tour: false,
  toast: null,
  toastLink: null,
  recordingScreen: false,
  setupOpen: false,
  setSetupOpen: (setupOpen) => set({ setupOpen }),
  stale: false,
  authRequired: false,
  settings: {},
  wakeStatus: { phase: 'off', detail: '', heard: '', lastTrigger: null,
                engine: 'none', device: '', level: 0, score: 0 },
  hotword: null,

  // ======================================================================
  async init() {
    // Subscribe exactly once.
    //
    // React runs effects twice in development, so `init` is called twice, and
    // a fresh arrow function each time is a *different* listener -- the Set
    // cannot dedupe it. The result was every event on the bus being handled
    // twice: two toasts per notification, agent pips counted double, and a
    // wake-word detection dispatched twice. One socket, two listeners.
    if (!subscribed) {
      subscribed = true;
      eventStream.onStatus((connected) => {
        set({ connected });
        if (!connected && !useStore.getState().sleeping) set({ state: 'offline' });
        if (!connected) return;
        // The page was there before ORION (left open, or ORION still starting): everything it couldn't load, now.
        if (loading === 'failed') void useStore.getState().init();
        // Reconnecting is the moment a restart becomes visible.
        else void checkBackendInstance(set);
      });
      eventStream.subscribe((event) => handleEvent(event, set, useStore.getState));
      // The time-of-day mood moves with the PC's clock: looked at once a minute (and when the setting changes).
      window.setInterval(() => { if (!document.hidden) void useStore.getState().loadMood(); }, 60_000);
    }
    eventStream.connect();
    loading = 'busy';

    try {
      const boot = await api.get<{ steps: BootStep[]; online: boolean }>('/boot');
      set({ bootSteps: boot.steps, booted: boot.online });

      const status = await api.get<any>('/status');
      if (backendInstance === null) backendInstance = status.instance_id ?? null;
      set({
        state: status.presence?.sleeping ? 'sleep' : (status.state ?? 'idle'),
        sleeping: !!status.presence?.sleeping,
        mode: status.presence?.mode ?? 'normal',
        health: status.health?.checks ?? {},
        overall: status.health?.overall ?? 'unknown',
      });

      await Promise.all([
        get().refreshTasks(),
        get().loadStage(),
        get().refreshNotifications(),
        get().loadSettings(),
        api.get<{ screen_watch?: { on: boolean } }>('/assist/status')
          .then((r) => set({ screenWatch: !!r.screen_watch?.on }))
          .catch(() => undefined),
        api.get<{ active: ActiveSkill[] }>('/skills/active')
          .then((r) => set({ activeSkills: r.active ?? [] }))
          .catch(() => undefined),
        // What was said before this screen opened, to scroll back through,
        // and the conversation still going, so it carries on here.
        api.get<{ messages: PastMessage[]; more: boolean; current?: string | null }>('/ai/timeline?limit=30')
          .then((page) => set((s) => {
            // Remembered, not shown: the screen opens clean and the
            // conversation carries on.
            const past = (page.messages ?? []).map(fromPast);
            return { pastHidden: past, serverMore: !!page.more, historyMore: past.length > 0,
                     conversationId: s.conversationId ?? page.current ?? null };
          }))
          .catch(() => undefined),
      ]);

      const [metrics, activity, confirmations, history] = await Promise.all([
        api.get<{ latest: Metrics }>('/system/metrics'),
        api.get<{ activity: any[] }>('/activity?limit=40'),
        api.get<{ pending: ConfirmationRecord[] }>('/confirmations'),
        // Non-fatal: the trend lines are a nicety, the live numbers are not.
        api.get<{ history: Metrics[] }>('/system/metrics/history?minutes=30')
          .catch(() => ({ history: [] as Metrics[] })),
      ]);
      set({
        metrics: metrics.latest ?? {},
        metricHistory: (history.history ?? []).slice(-METRIC_HISTORY),
        activity: activity.activity ?? [],
        confirmations: confirmations.pending ?? [],
      });
      loading = 'done';
    } catch (error) {
      loading = 'failed';
      console.error('[store] init failed', error);
      // A 401 is not an unreachable backend -- it is a reachable one asking
      // who you are. Saying "is it running on port 8000?" to someone whose
      // only problem is that they have not typed a password wastes their
      // time on the wrong question.
      if (error instanceof ApiError && error.status === 401) {
        set({ authRequired: true, toast: null });
        return;
      }
      set({ toast: 'Could not reach the ORION backend. Is it running on port 8000?' });
    }
  },

  // ======================================================================
  async signedIn() {
    // The session is an httpOnly cookie the browser now holds, so there is
    // nothing to store -- just start over with it attached.
    set({ authRequired: false, toast: null });
    await get().init();
  },

  // ======================================================================
  async send(text, source = 'text') {
    const trimmed = text.trim();
    if (!trimmed || get().busy) return;

    const userId = `u_${Date.now()}`;
    const replyId = `j_${Date.now()}`;
    const more = source === 'more';
    const pending: Utterance[] = [
      { id: userId, role: 'user', text: trimmed, ts: Date.now(), ...(more ? { more: true } : {}) },
      { id: replyId, role: 'orion', text: '', ts: Date.now(), streaming: true, tools: [],
        ...(more ? { more: true, quiet: true } : {}) },
    ];
    set((s) => ({
      busy: true,
      state: 'thinking' as FieldState,
      utterances: [...s.utterances, ...pending].slice(-MAX_UTTERANCES),
    }));

    const patch = (updater: (u: Utterance) => Utterance) =>
      set((s) => ({
        utterances: s.utterances.map((u) => (u.id === replyId ? updater(u) : u)),
      }));

    // The connection dropped after ORION had started (a phone locking its
    // screen, switching apps): the server finishes the answer and keeps it,
    // so wait for that one -- in the background, so typing isn't blocked.
    let startedIn: string | null = null;
    let finished = false;
    const recover = async (conversationId: string) => {
      patch((u) => ({ ...u, streaming: true, error: false,
                      text: (u.text ? `${u.text}\n\n` : '') + '(The connection dropped. ORION is still finishing this answer.)' }));
      const answer = await savedReply(conversationId, trimmed);
      if (answer) {
        patch((u) => ({ ...u, text: answer.text, streaming: false, error: false,
                        ...(answer.photos?.length ? { photos: answer.photos } : {}),
                        ...(answer.links?.length ? { links: answer.links } : {}) }));
      } else {
        patch((u) => ({ ...u, streaming: false, error: true,
                        text: "The connection dropped and the answer hasn't come back here yet. When ORION finishes, " +
                              "it's kept in this conversation and shown in your notifications." }));
      }
    };

    try {
      await streamChat(trimmed, get().conversationId, (event) => {
        switch (event.type) {
          case 'start':
            startedIn = event.conversation_id ?? null;
            set({ conversationId: event.conversation_id ?? null });
            if (event.conversation_id) ownConversations.add(event.conversation_id);
            break;
          case 'delta':
            patch((u) => ({ ...u, text: u.text + (event.text ?? '') }));
            break;
          case 'tool_start':
            set({ state: 'working' });
            patch((u) => ({ ...u, tools: [...(u.tools ?? []),
              { name: event.tool ?? '', input: event.input }] }));
            break;
          case 'tool_end':
            patch((u) => {
              const tools = [...(u.tools ?? [])];
              for (let i = tools.length - 1; i >= 0; i -= 1) {
                if (tools[i].name === event.tool && tools[i].ok === undefined) {
                  tools[i] = { ...tools[i], ok: event.ok, summary: event.summary,
                              flagged: event.flagged, flagLevel: event.flag_level,
                              redacted: event.redacted, durationMs: event.duration_ms,
                              sources: event.sources };
                  break;
                }
              }
              const photos = (event.photos ?? []) as { id: string; caption?: string }[];
              const links = event.links ?? [];
              return { ...u, tools, ...(photos.length ? { photos: [...(u.photos ?? []), ...photos] } : {}),
                       ...(links.length ? { links: [...(u.links ?? []), ...links].slice(0, 3) } : {}) };
            });
            set({ state: 'thinking' });
            break;
          case 'final':
            finished = true;
            patch((u) => ({ ...u, text: event.text || u.text, streaming: false,
                            telemetry: event.telemetry ?? u.telemetry,
                            ...(event.quiet ? { quiet: true } : {}),
                            ...(event.photos?.length ? { photos: [...(u.photos ?? []), ...event.photos] } : {}),
                            ...(event.links?.length ? { links: event.links } : {}) }));
            set({ conversationId: event.conversation_id ?? get().conversationId });
            // 2.2: something got done -- the small "done" animation (DoneBurst, ParticleStage).
            if (event.done) window.dispatchEvent(new CustomEvent('orion:done'));
            break;
          case 'error':
            finished = true;
            patch((u) => ({ ...u, text: event.error ?? 'Something went wrong.', streaming: false, error: true,
                            ...(event.fix ? { fix: event.fix } : {}) }));
            set({ state: 'error' });
            window.setTimeout(() => set({ state: 'idle' }), 2600);
            break;
        }
      }, undefined, source);
      if (startedIn && !finished) void recover(startedIn);
    } catch (error) {
      if (startedIn && !finished) {
        void recover(startedIn);
      } else {
        patch((u) => ({
          ...u,
          text: `I couldn't reach the backend: ${(error as Error).message}`,
          streaming: false,
          error: true,
        }));
        set({ state: 'error' });
      }
    } finally {
      set({ busy: false });
      if (get().state !== 'error') set({ state: 'idle' });
    }
  },

  setState: (state) => set({ state }),
  setAmplitude: (amplitude) => set({ amplitude }),
  setPanel: (panel) => set((s) => (panel === 'howitworks' ? { howItWorks: true } : panel === 'whatsnew' ? { tour: true, panel: null } : { panel: s.panel === panel ? null : panel })),
  notify: (toast, panel = null) => set({
    toast, toastLink: toast && panel ? { message: toast, panel } : null }),

  setWakeStatus: (patch) => set((s) => ({ wakeStatus: { ...s.wakeStatus, ...patch } })),

  /** Pull the spotter's status and mirror the parts the UI shows. */
  refreshHotword: async () => {
    try {
      const status = await api.get<HotwordStatus>('/voice/hotword');
      set((s) => ({
        hotword: status,
        wakeStatus: status.running
          ? {
              ...s.wakeStatus,
              engine: 'local',
              // 'listening' is this store's 'armed'; 'silent' is its own
              // phase because an open-but-deaf microphone is the failure
              // that used to be impossible to see.
              phase: status.phase === 'listening' ? 'armed'
                   : status.phase === 'silent' ? 'silent'
                   : status.phase === 'failed' ? 'failed' : 'starting',
              detail: status.detail,
              device: status.device?.name ?? '',
              level: status.level,
              score: status.score,
            }
          : status.held ? { ...s.wakeStatus, phase: 'off', detail: status.detail, level: 0, score: 0 }
          : s.wakeStatus,
      }));
      return status;
    } catch {
      // The backend being unreachable is already surfaced elsewhere; this
      // must not overwrite a real wake-word failure with a network one.
      set({ hotword: null });
      return null;
    }
  },

  startHotword: async (options = {}) => {
    try {
      const status = await api.post<HotwordStatus>('/voice/hotword/start', options);
      set((s) => ({ hotword: { ...status, here: status.here ?? s.hotword?.here } }));
      await get().refreshHotword();
    } catch (error) {
      set((s) => ({
        wakeStatus: { ...s.wakeStatus, phase: 'failed', detail: (error as Error).message },
      }));
      get().notify(`Wake word could not start — ${(error as Error).message}`);
    }
  },

  stopHotword: async () => {
    try {
      const status = await api.post<HotwordStatus>('/voice/hotword/stop', {});
      set((s) => ({ hotword: { ...status, here: status.here ?? s.hotword?.here } }));
    } catch { /* stopping something already stopped is not worth a toast */ }
    set((s) => ({
      wakeStatus: { ...s.wakeStatus, phase: 'off', engine: 'none', level: 0, score: 0,
                    detail: 'Wake word is off.' },
    }));
  },
  async sendPhoto(file, question = '') {
    const asked = question.trim() || 'What’s in this photo?';
    const local = URL.createObjectURL(file);
    const stamp = Date.now();
    set((s) => ({
      state: 'thinking' as FieldState,
      utterances: [...s.utterances,
        { id: `u_photo_${stamp}`, role: 'user' as const, text: `📷 ${asked}`, ts: stamp,
          photos: [{ id: '', caption: file.name, src: local }] },
        { id: `j_photo_${stamp}`, role: 'orion' as const, text: '', ts: stamp, streaming: true },
      ].slice(-MAX_UTTERANCES),
    }));
    const settle = (text: string, error = false) => set((s) => ({
      state: 'idle' as FieldState,
      utterances: s.utterances.map((u) => (u.id === `j_photo_${stamp}` ? { ...u, text, streaming: false, error } : u)),
    }));
    try {
      const conversationId = get().conversationId;
      const response = await api.raw('/assist/photos', {
        method: 'POST',
        headers: {
          'Content-Type': file.type || 'application/octet-stream',
          'X-Filename': encodeURIComponent(file.name || 'photo'),
          'X-Question': encodeURIComponent(question.trim()),
          ...(conversationId ? { 'X-Conversation': conversationId } : {}),
        },
        body: file,
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail || 'The photo didn’t arrive.');
      if (body.conversation_id) {
        ownConversations.add(body.conversation_id);
        set({ conversationId: body.conversation_id });
      }
      settle(body.answer || 'I couldn’t look at that one.', !body.ok);
      // Spoken back if the question was spoken.
      window.dispatchEvent(new CustomEvent('orion:spoke', { detail: body.answer || '' }));
    } catch (error) {
      settle(`That photo didn’t go through: ${(error as Error).message}`, true);
    }
  },

  clearConversation: () => set({ utterances: [], conversationId: null, historyMore: false,
                                 pastHidden: [], serverMore: false }),

  loadEarlier: async () => {
    // First, the ones fetched at start-up and kept out of sight.
    const hidden = get().pastHidden;
    if (hidden.length) {
      const known = new Set(get().utterances.map((u) => u.id));
      const earlier = hidden.filter((u) => !known.has(u.id));
      set((s) => ({ utterances: [...earlier, ...s.utterances], pastHidden: [], historyMore: s.serverMore }));
      return earlier.length;
    }
    const oldest = get().utterances.find((u) => u.createdAt);
    if (!oldest?.createdAt || !get().historyMore) return 0;
    const page = await api.get<{ messages: PastMessage[]; more: boolean }>(
      `/ai/timeline?limit=30&before=${encodeURIComponent(oldest.createdAt)}`);
    const known = new Set(get().utterances.map((u) => u.id));
    const earlier = (page.messages ?? []).filter((m) => !known.has(m.id)).map(fromPast);
    set((s) => ({ utterances: [...earlier, ...s.utterances], historyMore: !!page.more, serverMore: !!page.more }));
    return earlier.length;
  },

  // ======================================================================
  async sleep() {
    try {
      const result = await api.post<any>('/presence/sleep', { reason: 'user' });
      set({ sleeping: true, state: 'sleep', panel: null });
      return result;
    } catch (error) {
      set({ toast: `Couldn't enter sleep mode: ${(error as Error).message}` });
    }
  },

  async wake() {
    try {
      const result = await api.post<any>('/presence/wake', { reason: 'user' });
      set({ sleeping: false, state: 'idle', wakeMessage: result?.message ?? '' });
      await Promise.all([get().refreshTasks(), get().refreshNotifications()]);
      window.setTimeout(() => set({ wakeMessage: '' }), 12000);
    } catch (error) {
      set({ toast: `Couldn't wake: ${(error as Error).message}` });
    }
  },

  // ======================================================================
  async resolveConfirmation(id, approved) {
    try {
      await api.post(`/confirmations/${id}`, { approved });
    } catch (error) {
      set({ toast: `Confirmation failed: ${(error as Error).message}` });
    }
    set((s) => ({ confirmations: s.confirmations.filter((c) => c.id !== id) }));
  },

  async refreshTasks() {
    try {
      const result = await api.get<{ tasks: TaskRecord[] }>('/tasks?limit=60');
      // Jobs already running when this page opened get their card too. Not in show mode: those were the owner's own.
      if (showing(get().settings) && !get().tasks.length) for (const task of result.tasks) keptOff.add(task.id);
      set((s) => ({ tasks: result.tasks, works: visibleWorks(seedFromTasks(s.works, result.tasks, Date.now())) }));
    } catch { /* transient */ }
  },

  async refreshNotifications() {
    try {
      const result = await api.get<{ notifications: NotificationRecord[] }>('/notifications?limit=50');
      set({ notifications: result.notifications });
    } catch { /* transient */ }
  },

  async stopAll() {
    try {
      const result = await api.post<{ count: number }>('/tasks/control/stop-all');
      set({ toast: `Stopped ${result.count} task${result.count === 1 ? '' : 's'}.` });
      await get().refreshTasks();
    } catch (error) {
      set({ toast: `Stop failed: ${(error as Error).message}` });
    }
  },

  async stopNow() {
    voice.stopSpeaking();
    try {
      const result = await api.post<{ said: string }>('/ai/stop');
      set({ toast: result.said });
    } catch (error) {
      set({ toast: `Couldn't stop: ${(error as Error).message}` });
    }
    await get().refreshTasks();
  },

  async loadSettings() {
    try {
      const result = await api.get<{ settings: Record<string, any> }>('/settings');
      const known = Object.keys(get().settings).length > 0;
      const before = showing(get().settings);
      const now = showing(result.settings);
      set({ settings: result.settings });
      rememberShowing(now);
      if (before !== now && (known || before)) showingChanged(result.settings.show_mode, set, get);
    } catch { /* transient */ }
  },

  async updateSetting(key, value) {
    set((s) => ({ settings: { ...s.settings, [key]: value } }));
    try {
      await api.put(`/settings/${key}`, { value });
    } catch (error) {
      set({ toast: `Couldn't save ${key}: ${(error as Error).message}` });
      await get().loadSettings();
    }
  },
}));

// ===========================================================================
/** Jobs that were going before show mode began: their cards stay off the screen until it ends (lib/showing.ts). */
const keptOff = new Set<string>();
const visibleWorks = (works: WorkItem[]) => (keptOff.size ? works.filter((w) => !keptOff.has(w.id)) : works);

/** Show mode came on or went: what was on the screen goes, or comes back. The PC has already switched conversation. */
function showingChanged(mode: ShowMode | undefined, set: any, get: () => Store) {
  const on = mode?.on === true;
  if (on) for (const job of [...get().works, ...get().tasks]) keptOff.add(job.id);
  else keptOff.clear();
  set((s: Store) => ({
    utterances: lastExchange(s.utterances, Date.now()), pastHidden: [], serverMore: false, historyMore: false,
    conversationId: (on ? mode?.conversation : mode?.before) ?? null, wakeMessage: '', ...(on ? { toast: null, toastLink: null } : {}),
    works: visibleWorks(s.works), board: null, boardTidy: false, activity: on ? [] : s.activity,
  }));
  void get().loadStage();
  if (on) return;
  void get().refreshTasks();
  void get().refreshNotifications();
  void api.get<{ messages: PastMessage[]; more: boolean }>('/ai/timeline?limit=30').then((page) => {
    const past = (page.messages ?? []).map(fromPast);
    set({ pastHidden: past, serverMore: !!page.more, historyMore: past.length > 0 });
  }).catch(() => undefined);
}

const STAGE_EVENTS = new Set(['task.created', 'task.started', 'task.resumed', 'task.progress', 'task.paused',
  'task.completed', 'task.failed', 'task.cancelled', 'research.progress', 'research.completed', 'research.failed',
  'chain.started', 'chain.progress', 'chain.finished']);

function handleEvent(event: BusEvent, set: any, get: () => Store) {
  // The stage's cards follow the same events (lib/stage.ts); the cases below still do their own work.
  if (STAGE_EVENTS.has(event.type)) {
    const now = Date.now();
    set((s: Store) => ({ works: visibleWorks(prune(reduceWork(s.works, event as any, now), now)) }));
    if (['task.completed', 'task.failed', 'task.cancelled', 'research.completed', 'research.failed', 'chain.finished']
      .includes(event.type)) {
      window.setTimeout(() => get().pruneWorks(), 3000);     // the DONE card goes after its moment
    }
  }
  switch (event.type) {
    case 'stage.board':
      if (event.data?.panels?.length) set({ board: event.data as Board, boardTidy: false });
      break;

    case 'stage.board.cleared':
      if (!event.data?.id || get().board?.id === event.data.id) set({ board: null, boardTidy: false });
      break;

    // "Clear the view" and "tidy the board", said: the same as the top bar's buttons, on every screen.
    case 'stage.clear':
      set((s: Store) => ({ board: null, boardTidy: false,
                           chipped: [...new Set([...s.chipped, ...s.works.map((w) => w.id)])] }));
      break;

    case 'stage.tidy':
      get().tidyBoard();
      break;

    case 'orion.state':
      if (!get().sleeping) set({ state: event.data.state as FieldState });
      break;

    case 'translate.open':
      // 3.0: the two-way translator (components/TranslateCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:translate', { detail: event.data ?? {} }));
      break;

    case 'translate.line':
      window.dispatchEvent(new CustomEvent('orion:translate-line', { detail: event.data ?? {} }));
      break;

    case 'wake_tune.open':
      // 3.0: tune the wake word, test the mic (components/WakeTuneCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:wake-tune'));
      break;

    case 'history.open':
      // 3.0: command history (components/HistoryCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:history', { detail: event.data ?? {} }));
      break;

    case 'offline.changed':
      // 3.0: offline mode (components/OfflinePill.tsx).
      window.dispatchEvent(new CustomEvent('orion:offline', { detail: event.data ?? {} }));
      break;

    case 'drop.open':
      // 3.0: the phone drop (components/DropCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:drop'));
      break;

    case 'drop.changed':
      window.dispatchEvent(new CustomEvent('orion:drop-changed', { detail: event.data ?? {} }));
      break;

    case 'voicenotes.open':
      // 3.0: voice notes (components/VoiceNotesCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:voicenotes', { detail: event.data ?? {} }));
      break;

    case 'tv.open':
      // 3.0: live TV (components/TvCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:tv', { detail: event.data ?? {} }));
      break;

    case 'taskboard.open':
      window.dispatchEvent(new CustomEvent('orion:taskboard'));     // 3.0 (63)
      break;

    case 'outing.open':                                               // 3.0 (68): the outing planner
      window.dispatchEvent(new CustomEvent('orion:outing', { detail: event.data ?? {} }));
      break;

    case 'video.open':                                                // 3.0 (70): video breakdown
      window.dispatchEvent(new CustomEvent('orion:video', { detail: event.data ?? {} }));
      break;

    case 'video.breakdown':
      window.dispatchEvent(new CustomEvent('orion:video-breakdown', { detail: event.data ?? {} }));
      break;

    case 'video.progress':
      window.dispatchEvent(new CustomEvent('orion:video-progress', { detail: event.data ?? {} }));
      break;

    case 'dictation.state':                                           // 3.0 (71): typing what's said
      window.dispatchEvent(new CustomEvent('orion:dictation', { detail: event.data ?? {} }));
      break;

    case 'wake.ring':                                                 // 3.0 (74): the wake-up alarm
      window.dispatchEvent(new CustomEvent('orion:wake', { detail: event.data ?? {} }));
      break;

    case 'wake.stop':
      window.dispatchEvent(new CustomEvent('orion:wake-stop', { detail: event.data ?? {} }));
      break;

    case 'weekly.report':                                             // 3.0 (80): the weekly report card
      window.dispatchEvent(new CustomEvent('orion:weekly', { detail: event.data ?? {} }));
      break;

    case 'holiday.theme':                                             // 3.0 (78): a preview or a change
      void get().loadSettings();
      break;

    case 'explain.selection':                                         // 3.0 (72): "explain this", highlighted
      window.dispatchEvent(new CustomEvent('orion:explain', { detail: event.data ?? {} }));
      break;

    case 'room.found':                                                // 3.0 (81): "where are my keys?"
      window.dispatchEvent(new CustomEvent('orion:room', { detail: event.data ?? {} }));
      break;

    case 'song.found':                                                // 3.0 (69): the song finder
      window.dispatchEvent(new CustomEvent('orion:song', { detail: event.data ?? {} }));
      break;

    case 'outing.more':
      window.dispatchEvent(new CustomEvent('orion:outing-more'));
      break;

    case 'addon.progress':                                            // 3.0 (67): the add-on builder's window
      window.dispatchEvent(new CustomEvent('orion:addon', { detail: event.data ?? {} }));
      break;

    case 'team.open':
      window.dispatchEvent(new CustomEvent('orion:team'));          // 3.0 (64)
      break;

    case 'brainview.open':
      // 3.0: the brain view (components/BrainView.tsx), and what lights its "Remembering".
      window.dispatchEvent(new CustomEvent('orion:brainview', { detail: event.data ?? {} }));
      break;

    case 'brain.recalled':
      window.dispatchEvent(new CustomEvent('orion:brain-recalled', { detail: event.data ?? {} }));
      break;

    case 'globe.open':
      // 3.0: God's eye view (components/GodsEye.tsx), on the screen that asked.
      if (forThisScreen(event.data?.screen)) {
        window.dispatchEvent(new CustomEvent('orion:globe', { detail: event.data ?? {} }));
      }
      break;
    case 'recording.state':                                           // 3.0 (84): the screen recorder
      set({ recordingScreen: !!event.data?.on });
      if (event.data?.ended) get().notify('The screen recording stopped by itself. Say “stop recording” to save it.');
      break;
    case 'read.aloud':                                                // 3.0 (85): "read it to me", here only
      if (forThisScreen(event.data?.screen)) {
        window.dispatchEvent(new CustomEvent('orion:read-aloud', { detail: event.data ?? {} }));
      }
      break;
    case 'globe.close':                                               // "close the globe"
      window.dispatchEvent(new CustomEvent('orion:globe-close'));
      break;

    case 'tv.changed':
      window.dispatchEvent(new CustomEvent('orion:tv-changed', { detail: event.data ?? {} }));
      break;

    case 'voicenotes.changed':
      window.dispatchEvent(new CustomEvent('orion:voicenotes-changed', { detail: event.data ?? {} }));
      break;

    case 'clipboard.show':
      // 3.0: clipboard history (components/ClipboardCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:clipboard', { detail: event.data ?? {} }));
      break;

    case 'clipboard.changed':
      window.dispatchEvent(new CustomEvent('orion:clipboard-changed', { detail: event.data ?? {} }));
      break;

    case 'focus.changed':
    case 'focus.nudge':
    case 'focus.done':
      // 3.0: focus mode (components/FocusPill.tsx) -- the time left, a nudge back, the wrap-up.
      window.dispatchEvent(new CustomEvent('orion:focus', { detail: { type: event.type, ...(event.data ?? {}) } }));
      break;

    case 'drafts.changed':
      // 3.0: drafts you approve (components/DraftsCard.tsx) -- refreshed, and shown when one is new or asked for.
      window.dispatchEvent(new CustomEvent('orion:drafts', { detail: event.data ?? {} }));
      break;

    case 'files.found':
      // 3.0: the file finder's results, on a card with Open and Show in folder (components/FilesCard.tsx).
      window.dispatchEvent(new CustomEvent('orion:files', { detail: event.data ?? {} }));
      break;

    case 'system.metrics':
      set((s: Store) => ({
        metrics: event.data as Metrics,
        // Capped: this is a trend line a couple of hundred pixels wide, and
        // an unbounded array behind it would be a leak that grows all day.
        metricHistory: [...s.metricHistory, event.data as Metrics].slice(-METRIC_HISTORY),
      }));
      break;

    // Which skills are in use: the screen fades to the shown one's colour.
    case 'skills.active':
      set({ activeSkills: (event.data.active ?? []) as ActiveSkill[] });
      break;

    case 'checklists.changed':
      set({ checklistsVersion: get().checklistsVersion + 1 });
      break;

    case 'checklists.show':
      // A fresh object each time: "show me my checklists" again goes back to the menu.
      set({ checklistFocus: { id: (event.data.id as string) || null, at: Date.now() } });
      break;

    case 'custom_pages.changed':
      set({ customPagesVersion: get().customPagesVersion + 1 });
      break;

    case 'music.changed':
      set({ musicVersion: get().musicVersion + 1 });
      break;

    // "My city is Chicago": a weather widget for home looks again.
    case 'weather.place':
      window.dispatchEvent(new Event('orion:weather-place'));
      break;

    // Widgets and the running timers have a store of their own (state/widgets.ts).
    case 'widgets.changed':
    case 'widgets.edit':
    case 'timers.changed':
      window.dispatchEvent(new CustomEvent('orion:widgets', { detail: { type: event.type, data: event.data } }));
      break;

    // A download ORION is doing (the coding model): how far it is.
    case 'models.pull':
      window.dispatchEvent(new CustomEvent('orion:models-pull', { detail: event.data }));
      break;

    case 'self_release.changed':
    case 'self_release.progress':
      set({ selfReleaseVersion: get().selfReleaseVersion + 1 });
      break;

    case 'leaving.changed':
      set({ leavingVersion: get().leavingVersion + 1 });
      break;

    case 'documents.made':
      set({ documentsVersion: get().documentsVersion + 1 });
      break;

    case 'about_you.changed':
      set({ aboutVersion: get().aboutVersion + 1 });
      break;

    case 'smartplugs.changed':                                        // Integrations → Smart plugs looks again
      window.dispatchEvent(new Event('orion:smart-plugs'));
      break;
    case 'sports.changed':
      set({ sportsVersion: get().sportsVersion + 1 });
      window.dispatchEvent(new Event('orion:sports'));              // 3.0 (90): the scores widget looks again
      break;

    case 'models3d.changed':
      set({ models3dVersion: get().models3dVersion + 1 });
      break;

    case 'models3d.show':
      set({ models3dFocus: { id: (event.data.id as string) || null, at: Date.now() } });
      break;

    case 'self_release.said':
      set({ selfReleaseSaid: (event.data.text as string) || '', selfReleaseVersion: get().selfReleaseVersion + 1 });
      break;

    case 'custom_pages.show':
      set({ customPageFocus: { id: (event.data.id as string) || null, at: Date.now() } });
      break;

    case 'task.created':
    case 'task.started':
    case 'task.completed':
    case 'task.failed':
    case 'task.cancelled':
    case 'task.paused':
    case 'task.resumed':
      get().refreshTasks();
      if (['task.completed', 'task.failed', 'task.cancelled'].includes(event.type)) {
        // Work that ended takes its colour with it, even if its own
        // goodbye was missed while the screen was reconnecting.
        set((s: Store) => ({
          activeSkills: s.activeSkills.filter((a) => a.id !== event.data.id),
        }));
      }
      if (event.type === 'task.completed') {
        set({ toast: `Task finished: ${event.data.name}` });
        window.dispatchEvent(new CustomEvent('orion:done'));
      } else if (event.type === 'task.failed') {
        set({ toast: `Task failed: ${event.data.name}` });
        moment('failed');
      }
      break;

    case 'task.progress':
      set((s: Store) => ({
        tasks: s.tasks.map((t) =>
          t.id === event.data.id
            ? { ...t, progress: event.data.progress ?? t.progress,
                current_step: event.data.current_step ?? t.current_step,
                eta: event.data.eta ?? t.eta }
            : t,
        ),
      }));
      break;

    // One of this computer's own notifications, read from the Action
    // Center. The content is not put in the store: it lives in the backend's
    // memory for as long as it is current, and the panel fetches it. This
    // only tells the panel to look again.
    case 'notification.desktop':
      window.dispatchEvent(new CustomEvent('orion:desktop-notification'));
      break;

    // 3.0 (87): a notification from the owner's phone (through Phone Link), shown for a few seconds on the PC's
    // ORION screens and gone -- not in the store, not saved. Not inside the iPhone app: it's already on the phone.
    case 'phone.alert': {
      if ((window as any).OrionNative) break;
      const title = String(event.data.title ?? '').trim();
      const body = String(event.data.body ?? '').trim();
      if (title || body) get().notify(`📱 ${title}${title && body ? ': ' : ''}${body}`.slice(0, 240));
      break;
    }

    // Pack rendering. Minutes of work, so the request that starts it returns
    // at once and the progress comes this way -- which also means a phone
    // that locked its screen mid-build reconnects and picks it straight back
    // up, rather than holding a dead request with nothing to show.
    // An unattended run, reported live rather than polled. The point of
    // leaving it working is watching from somewhere else.
    case 'autonomy.progress':
      window.dispatchEvent(new CustomEvent('orion:autonomy',
                                           { detail: event.data }));
      break;

    // A setting changed by asking ("switch to the Ember theme").
    case 'settings.changed':
      void get().loadSettings();
      if (event.data?.key === 'mood') void get().loadMood();
      break;

    // "Open my reminders": the backend says which, this opens it.
    case 'ui.open_panel':
      if (event.data.panel === 'directions') {
        // "Go to directions": a full-screen view of its own, not a panel.
        window.dispatchEvent(new CustomEvent('orion:directions', { detail: {} }));
        break;
      }
      if (event.data.panel === 'howitworks') {
        set({ howItWorks: true });
        break;
      }
      if (event.data.panel === 'whatsnew') {
        set({ tour: true });
        break;
      }
      if (event.data.panel === 'pcstats') {
        // 3.0: the PC stats sit on the side of the screen, beside whatever else is open.
        window.dispatchEvent(new CustomEvent('orion:pcstats', { detail: { on: event.data.on !== false } }));
        break;
      }
      // "Close that" closes the diagram too, and another screen takes its place. The tour stays beside a screen.
      set((s: Store) => ({ panel: (event.data.panel ?? null) as Panel, howItWorks: false, tour: s.tour && !!event.data.panel }));
      break;

    // "Directions to X": the route, or "from here" for this device's GPS. The
    // Directions view decides whether this screen is the one that asked.
    case 'directions.open':
      window.dispatchEvent(new CustomEvent('orion:directions', { detail: event.data ?? {} }));
      break;

    case 'directions.stop':
      window.dispatchEvent(new CustomEvent('orion:directions', { detail: { stop: true } }));
      break;

    case 'schedule.changed':
      window.dispatchEvent(new CustomEvent('orion:reminders'));
      break;

    case 'countdowns.changed':
      window.dispatchEvent(new CustomEvent('orion:countdowns'));
      break;

    case 'calendar.changed':
      window.dispatchEvent(new CustomEvent('orion:calendar'));
      break;

    case 'models.changed':
      window.dispatchEvent(new CustomEvent('orion:models'));
      break;

    case 'images.made':
      window.dispatchEvent(new CustomEvent('orion:images', { detail: event.data }));
      break;

    case 'goal.completed':
      window.dispatchEvent(new CustomEvent('orion:done'));
      break;

    case 'goal.failed':
      moment('failed');
      break;

    // "Wake up, Orion" while it's open already: the screen opens up again, on the PC itself.
    case 'screen.open':
      if (['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)) window.dispatchEvent(new CustomEvent('orion:show'));
      break;

    // A message went out, or something was remembered: the PC says so only once it has (ai/tools/registry.py).
    case 'screen.moment':
      if (event.data.kind === 'sent' || event.data.kind === 'remembered') moment(event.data.kind);
      break;

    case 'notification.new':
      // Inside the ORION iPhone app, the important ones also show as an iOS banner.
      if (event.data.priority === 'critical' || event.data.priority === 'high') {
        void (window as any).OrionNative?.notify?.(String(event.data.title ?? 'ORION'),
                                                    String(event.data.message ?? event.data.body ?? ''))
          ?.catch?.(() => undefined);
      }
      set((s: Store) => ({
        notifications: [event.data as NotificationRecord, ...s.notifications].slice(0, 60),
        toast: event.data.priority === 'critical' || event.data.priority === 'high'
          ? `${event.data.title}` : s.toast,
      }));
      break;

    // "Continue on my computer": this screen takes the conversation over,
    // shows its last few messages, and listens.
    case 'conversation.handoff': {
      const conversationId = (event.data?.conversation_id as string) || null;
      if (!conversationId) break;
      set({ conversationId });
      void api.get<{ messages: PastMessage[] }>(`/ai/conversations/${conversationId}`)
        .then((page) => set({ utterances: (page.messages ?? []).filter((m) => m.text?.trim())
                                .slice(-6).map(fromPast) }))
        .catch(() => undefined)
        .finally(() => window.dispatchEvent(new CustomEvent('orion:handoff',
                                                            { detail: event.data?.say ?? '' })));
      break;
    }

    case 'screen_watch.changed':
      set({ screenWatch: !!event.data?.on });
      break;

    // Read, dismissed or cleared on another device: this screen's list follows.
    case 'notifications.changed':
      void get().refreshNotifications();
      break;

    // Notifications that waited while the owner was busy, now delivered.
    case 'notifications.caught_up':
      set({ toast: `While you were ${event.data?.because ?? 'busy'}: ${event.data?.count} `
                   + `notification${event.data?.count === 1 ? '' : 's'}: ${event.data?.titles ?? ''}` });
      break;

    case 'confirmation.requested':
      set((s: Store) => ({
        confirmations: [...s.confirmations, event.data as ConfirmationRecord],
      }));
      break;

    case 'confirmation.resolved':
      set((s: Store) => ({
        confirmations: s.confirmations.filter((c) => c.id !== event.data.id),
      }));
      break;

    case 'activity.new':
      set((s: Store) => ({
        activity: [{ ts: event.ts, ...event.data } as any, ...s.activity].slice(0, 200),
      }));
      break;

    case 'system.health':
      set({ health: event.data.checks ?? {}, overall: event.data.overall ?? 'unknown' });
      break;

    case 'awareness.focus':
    case 'awareness.title':
      set({
        focus: {
          active_app: event.data.app,
          window_title: event.data.title,
          category: event.data.category,
        },
      });
      break;

    case 'awareness.idle':
      set({ focus: null });
      break;

    // -- Field Dynamics: context follows the work actually happening -------
    case 'research.started':
      set({ fieldContext: 'research' as FieldContext });
      break;

    case 'research.completed':
      set({ fieldContext: 'neutral' as FieldContext });
      break;

    case 'agent.started':
    case 'agent.progress':
    case 'agent.finished': {
      // Agent colour and activity come straight from the backend's registry,
      // so a cluster's tint always matches the agent it represents.
      const current = get().agents.filter((a) => a.id !== event.data.id);
      if (event.type !== 'agent.finished') {
        current.push({
          id: event.data.id,
          label: event.data.label ?? event.data.agent,
          colour: event.data.colour ?? '#ff605a',
          activity: event.type === 'agent.progress'
            ? Math.max(0.35, event.data.progress ?? 0.5) : 0.8,
        });
      }
      set({ agents: current.slice(0, 6) });
      // A coding or research agent reshapes the whole field.
      if (event.type === 'agent.started') {
        const shape: Record<string, FieldContext> = {
          researcher: 'research', coder: 'coding', meeting: 'meeting',
        };
        const next = shape[event.data.agent];
        if (next) set({ fieldContext: next });
      } else if (event.type === 'agent.finished' && current.length === 0) {
        set({ fieldContext: 'neutral' as FieldContext });
      }
      break;
    }

    case 'mode.changed': {
      const modeShape: Record<string, FieldContext> = {
        focus: 'focus', meeting: 'meeting', developer: 'coding', study: 'research',
      };
      set({ mode: event.data.mode,
            fieldContext: modeShape[event.data.mode] ?? ('neutral' as FieldContext) });
      break;
    }

    case 'goal.needs_input':
      // Waiting on the user is genuine uncertainty; show it.
      set({ confidence: 0.3 });
      break;

    case 'goal.planned':
      set({ confidence: 0.85 });
      break;

    case 'system.alert':
      set({ toast: event.data.message });
      break;

    // Asleep by voice, chat, an automation or the button: the screen does exactly what the button does.
    case 'orion.sleep':
      set({ sleeping: true, state: 'sleep', cameraOn: false, panel: null });
      break;

    // 3.0: camera mode is the screen's that asked. Every other screen stays as it is -- and one that had it
    // gives it up when another screen takes it ("activate camera mode" said there).
    case 'camera.mode': {
      const on = !!event.data.on && forThisScreen(event.data.screen);
      set({ cameraOn: on, ...(on ? {} : { cameraInfo: null }) });
      break;
    }

    case 'camera.info':
      set({ cameraInfo: event.data as CameraInfo });
      break;

    // 3.0 the virtual desk: only a PC screen opens its camera for it; it remembers, so a reload comes back on.
    case 'desk.mode':
      if (deskCan()) {
        rememberDesk(!!event.data.on);
        set({ deskOn: !!event.data.on });
      }
      break;

    case 'desk.mouse':
      set({ deskEverywhere: !!event.data.everywhere && forThisScreen(event.data?.screen) });
      break;

    case 'desk.menu':
      set({ deskMenu: (event.data.menu ?? []) as DeskItem[] });
      break;

    // 3.0 ORION online: the public link went on or off (from any screen, by voice, or a lockdown).
    case 'online.changed':
      set({ onlineLink: !!event.data?.link });
      break;

    // 3.0 ordering: an order is waiting out its undo window; then it went, or was cancelled.
    case 'shopping.held':
      set({ heldOrders: [event.data as unknown as HeldOrder, ...get().heldOrders.filter((o) => o.id !== event.data.id)] });
      break;
    case 'shopping.done':
      set({ heldOrders: get().heldOrders.filter((o) => o.id !== event.data.id) });
      break;

    // 2.2: an outline round something on the camera feed (CameraMode draws it).
    case 'camera.highlight':
      window.dispatchEvent(new CustomEvent('orion:camera-highlight', { detail: event.data }));
      break;

    // 3.0: a question about what's in view wants a fresh, sharper still; "tell me when it stops" watches the video.
    case 'camera.snap':
      if (forThisScreen(event.data.screen)) window.dispatchEvent(new CustomEvent('orion:camera-snap'));
      break;

    case 'camera.watch':
      if (forThisScreen(event.data.screen)) window.dispatchEvent(new CustomEvent('orion:camera-watch', { detail: event.data }));
      break;

    case 'camera.watch_end':
      window.dispatchEvent(new CustomEvent('orion:camera-watch-end', { detail: event.data }));
      break;

    case 'orion.wake':
      set({ sleeping: false, state: 'idle', wakeMessage: event.data.message ?? '' });
      window.setTimeout(() => set({ wakeMessage: '' }), 12000);
      break;

    // The local spotter heard the wake word. The page opens a command
    // session in response -- the backend never listens *for a command*, only
    // for the word, so nothing is recorded until the user is addressing it.
    case 'orion.wakeword.detected':
      set((s: Store) => ({
        wakeStatus: {
          ...s.wakeStatus,
          phase: 'triggered',
          engine: 'local',
          lastTrigger: Date.now(),
          score: event.data.score ?? 0,
          device: event.data.device ?? s.wakeStatus.device,
          detail: '',
        },
      }));
      window.dispatchEvent(new CustomEvent('orion:wakeword', { detail: event.data }));
      break;

    // The backend captured and transcribed the command itself. It heard the
    // wake word on a device it knows carries audio, so it keeps the sentence
    // after it on the same device rather than handing it to the browser's
    // default input -- which may be a different, silent one.
    case 'orion.wakeword.command':
      window.dispatchEvent(new CustomEvent('orion:wakecommand', { detail: event.data }));
      break;

    // A conversation the backend is driving, rather than this tab. Spoken
    // commands run there so that one sentence produces one answer no matter
    // how many tabs are open -- which also means the page has to render an
    // exchange it did not start.
    case 'conversation.message': {
      const conversationId = event.data.conversation_id as string;
      // Show mode: something said in another conversation (Discord, say) isn't for whoever is looking.
      if (showing(get().settings) && conversationId !== get().settings.show_mode?.conversation) break;
      // What this screen sent itself already renders from its own stream; rendering the broadcast too would
      // double every message. Only that: the owner, 2026-12-24, "sometimes again, when i do the voice thing it
      // doesnt show up below the last messages" -- this used to skip everything in a conversation this screen had
      // typed in, so a spoken command (or the phone) in that conversation never showed here. The PC says which
      // screen sent each message ("" when none did: the wake word, Siri, a schedule).
      // A report that finished long after the reply (research) is not a
      // duplicate of anything streamed here, so it always shows.
      const sentHere = typeof event.data.screen === 'string'
        ? event.data.screen === SCREEN_ID
        : ownConversations.has(conversationId);   // a PC from before 3.0 doesn't say
      if (sentHere && !event.data.late) break;
      const text = (event.data.text ?? '').trim();
      if (!text) break;

      // ...and the id check alone is not enough on a *new* conversation.
      //
      // The id only becomes ours when the stream's `start` event arrives,
      // and the backend persists and broadcasts the user's turn before
      // that. Lose the race and the first message of every new thread
      // renders twice — visibly, with the reply sandwiched between the two
      // copies. Matching on content as well closes it whichever order the
      // two arrive in.
      if (justSaid(get().utterances, event.data.role as string, text)) break;

      const via = viaOf(event.data.source as string | undefined);
      // "Tell me more" pressed on another screen: the long answer is shown here too, never spoken.
      const more = event.data.source === 'more';
      if (event.data.role === 'user') {
        set((s: Store) => ({
          conversationId,
          state: 'thinking' as FieldState,
          utterances: [...s.utterances, {
            id: `u_remote_${conversationId}_${s.utterances.length}`,
            role: 'user' as const, text, ts: Date.now(), ...(via ? { via } : {}), ...(more ? { more: true } : {}),
          }].slice(-MAX_UTTERANCES),
        }));
      } else {
        set((s: Store) => ({
          state: 'idle' as FieldState,
          utterances: [...s.utterances, {
            id: `j_remote_${conversationId}_${s.utterances.length}`,
            role: 'orion' as const, text, ts: Date.now(), ...(via ? { via } : {}),
            ...(more ? { more: true, quiet: true } : {}),
          }].slice(-MAX_UTTERANCES),
        }));
        // Spoken to, so answer aloud. Guarded inside the voice controller
        // against repeating itself. Never a reply that went to Discord: the
        // owner is on their phone there, not at this PC.
        // Camera mode's questions are always said out loud: asking is the point (2.2).
        // 3.0: "Is that a mug in the middle? If so, I can look it up." wants an answer: the screen listens after it.
        if (event.data.speak && event.data.answer && !via && !more) {
          window.dispatchEvent(new CustomEvent('orion:answer-wanted', { detail: text }));
        }
        if (event.data.speak && !via && !more) window.dispatchEvent(new CustomEvent('orion:speak', { detail: text }));
        else if (!via && !more) window.dispatchEvent(new CustomEvent('orion:spoke', { detail: text }));
      }
      break;
    }

    case 'orion.wakeword.state':
      set((s: Store) => ({
        wakeStatus: {
          ...s.wakeStatus,
          phase: event.data.phase ?? s.wakeStatus.phase,
          detail: event.data.detail ?? '',
        },
      }));
      break;

    case 'boot.step':
      set((s: Store) => ({ bootSteps: [...s.bootSteps, event.data as BootStep] }));
      break;

    case 'boot.complete':
      set({ booted: true });
      break;

    // The wake word was heard over the top of a reply. Stop talking.
    case 'orion.speaking.stop':
      window.dispatchEvent(new CustomEvent('orion:silence'));
      break;

    // 3.0 one voice: another screen, or the PC's speakers, started a new line -- this page stops, if it's the one.
    case 'orion.voice.hush':
      voice.hush(String(event.data?.speaker ?? ''));
      break;

    // ORION speaking up by itself (an important email, a meeting about to start): the PC's speakers
    // said it if the owner is there; otherwise the page that holds this device's speaker does.
    case 'orion.announce':
      if (event.data?.text) {
        window.dispatchEvent(new CustomEvent('orion:announce', {
          detail: { text: String(event.data.text), pcToo: !!event.data.pc_too } }));
      }
      break;

    case 'orion.speaking.start':
      // Automations and schedules can ask ORION to speak; the browser does it.
      //
      // Only act on an actual *request*. The browser also reports its own
      // speaking state through this same event, and treating that report as a
      // request makes every spoken reply trigger itself: speak -> report ->
      // broadcast -> speak. That is an infinite loop, and it is audible.
      if (event.data.text && event.data.source !== 'browser') {
        window.dispatchEvent(new CustomEvent('orion:speak', { detail: event.data.text }));
      }
      break;
  }
}
