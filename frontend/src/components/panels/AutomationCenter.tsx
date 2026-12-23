// Automations (2.0 stage 9): what's running (and stopping it), routines JARVIS offers to
// automate, the automations themselves (on/off, test, run, history, export), a step-list
// builder (When / Only if / Do, with If-otherwise branches, "ask me first" and waits),
// templates, and importing a shared file (checked, shown in full, saved switched off).
import { useCallback, useEffect, useRef, useState } from 'react';

import { api, eventStream } from '../../lib/api';

type Step = Record<string, any>;
type Condition = Record<string, any>;

interface Automation {
  id: string;
  name: string;
  description: string;
  enabled: boolean;
  trigger: Record<string, any>;
  conditions: Condition[];
  actions: Step[];
  cooldown: number;
  fire_count: number;
  last_fired?: string;
  preview?: { summary: string; when: string };
}

interface Draft {
  id?: string;
  name: string;
  description: string;
  trigger: Record<string, any>;
  conditions: Condition[];
  actions: Step[];
  cooldown: number;
  enabled: boolean;
}

interface Running { run_id: string; automation_id: string; name: string; step: string; started: string }
interface Result { status: string; kind: string; says?: string; message?: string; branch?: string; results?: Result[] }
interface Run { id: number; ts: string; status: string; detail: { results?: Result[]; reason?: string; trigger?: string; times?: number; since?: string } }
interface TestReport { when: string; conditions_met: boolean; conditions: { says: string; met: boolean }[]; results: Result[] }

const MODES = ['normal', 'focus', 'work', 'gaming', 'study', 'meeting', 'away', 'developer', 'privacy', 'sleep'];
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];            // 0 = Monday (conditions)
const CRON_DAY = [1, 2, 3, 4, 5, 6, 0];                                    // the same days in cron (0 = Sunday)

const EVENTS: { value: string; label: string; app?: boolean }[] = [
  { value: 'app.launched', label: 'An app opens', app: true },
  { value: 'app.closed', label: 'An app closes', app: true },
  { value: 'awareness.idle', label: 'I step away' },
  { value: 'awareness.active', label: 'I come back' },
  { value: 'awareness.first_today', label: 'I first use the PC each day' },
  { value: 'gaming.started', label: 'I start a game' },
  { value: 'gaming.ended', label: 'I stop playing' },
  { value: 'network.offline', label: 'The internet drops' },
  { value: 'network.online', label: 'The internet comes back' },
  { value: 'task.completed', label: 'A background task finishes' },
  { value: 'task.failed', label: 'A background task fails' },
];

const STEP_KINDS: { kind: string; label: string; make: () => Step }[] = [
  { kind: 'notify', label: 'Tell me', make: () => ({ kind: 'notify', title: 'Automation', body: '', priority: 'normal', desktop: true }) },
  { kind: 'speak', label: 'Say out loud', make: () => ({ kind: 'speak', text: '' }) },
  { kind: 'command', label: 'Do something (as if I said it)', make: () => ({ kind: 'command', text: '' }) },
  { kind: 'launch_app', label: 'Open an app', make: () => ({ kind: 'launch_app', name: '' }) },
  { kind: 'set_mode', label: 'Switch mode', make: () => ({ kind: 'set_mode', mode: 'focus' }) },
  { kind: 'brain', label: 'A briefing', make: () => ({ kind: 'brain', which: 'morning' }) },
  { kind: 'approve', label: 'Ask me first', make: () => ({ kind: 'approve', question: 'Carry on?', minutes: 30 }) },
  { kind: 'wait', label: 'Wait', make: () => ({ kind: 'wait', seconds: 300 }) },
  { kind: 'if', label: 'If… otherwise…', make: () => ({ kind: 'if', match: 'all', conditions: [{ kind: 'not_sleeping' }], then: [], else: [] }) },
  { kind: 'run_tool', label: 'Run a tool (advanced)', make: () => ({ kind: 'run_tool', tool: '', arguments: {} }) },
  { kind: 'webhook', label: 'Web request (advanced)', make: () => ({ kind: 'webhook', url: 'https://', method: 'POST' }) },
];
const STEP_LABEL: Record<string, string> = Object.fromEntries(STEP_KINDS.map((s) => [s.kind, s.label]));

const CONDITION_KINDS: { kind: string; label: string; make: () => Condition }[] = [
  { kind: 'time_between', label: 'Between times', make: () => ({ kind: 'time_between', start: '09:00', end: '17:00' }) },
  { kind: 'day_of_week', label: 'On days', make: () => ({ kind: 'day_of_week', days: [0, 1, 2, 3, 4] }) },
  { kind: 'mode_is', label: 'In a mode', make: () => ({ kind: 'mode_is', modes: ['work'] }) },
  { kind: 'not_sleeping', label: 'JARVIS is awake', make: () => ({ kind: 'not_sleeping' }) },
  { kind: 'metric_above', label: 'CPU/memory above', make: () => ({ kind: 'metric_above', metric: 'cpu', value: 80 }) },
];

const BLANK: Draft = {
  name: '', description: '', trigger: { kind: 'manual' }, conditions: [],
  actions: [STEP_KINDS[0].make()], cooldown: 60, enabled: true,
};

function problem(error: unknown): string {
  return (error as Error)?.message || 'That didn’t work.';
}

function when(iso?: string): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

const MARK: Record<string, string> = { ok: '✓', error: '✗', stopped: '■', dry: '·' };
const STATUS_WORDS: Record<string, string> = {
  fired: 'ran', partial: 'ran, some steps failed', failed: 'failed', stopped: 'was stopped',
  not_approved: 'not approved', skipped: 'skipped (conditions not met)',
};

// ---------------------------------------------------------------------------
function Trace({ results, depth = 0 }: { results: Result[]; depth?: number }) {
  return (
    <ul className="auto-trace" style={{ paddingLeft: depth ? '1rem' : 0 }}>
      {results.map((result, index) => (
        <li key={index} className={`auto-trace__item auto-trace__item--${result.status}`}>
          <span aria-hidden="true">{MARK[result.status] ?? '?'}</span>{' '}
          {result.says ?? result.kind}
          {result.kind === 'if' && result.branch && <em> → went the “{result.branch === 'then' ? 'if' : 'otherwise'}” way</em>}
          {result.status === 'dry' && <em> (test: not done)</em>}
          {(result.status === 'error' || result.status === 'stopped') && result.message && (
            <div className="auto-trace__why">{result.message}</div>
          )}
          {result.results && result.results.length > 0 && <Trace results={result.results} depth={depth + 1} />}
        </li>
      ))}
    </ul>
  );
}

function TestView({ report }: { report: TestReport }) {
  return (
    <div className="auto-box">
      <div className="auto-box__title">Test run — nothing was done or asked</div>
      <div className="row__sub">{report.when}.</div>
      {report.conditions.length > 0 && (
        <div className="row__sub">
          {report.conditions_met ? 'Its conditions are met right now: ' : 'Its conditions are NOT met right now, so it wouldn’t run: '}
          {report.conditions.map((c) => `${c.says} (${c.met ? 'yes' : 'no'})`).join('; ')}
        </div>
      )}
      <Trace results={report.results} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// conditions
function ConditionEditor({ value, onChange }: { value: Condition; onChange: (c: Condition) => void }) {
  const set = (patch: Condition) => onChange({ ...value, ...patch });
  switch (value.kind) {
    case 'time_between':
      return (
        <span className="auto-inline">
          between <input className="text-input auto-time" type="time" value={value.start ?? '09:00'}
                         onChange={(e) => set({ start: e.target.value })} aria-label="From" />
          and <input className="text-input auto-time" type="time" value={value.end ?? '17:00'}
                     onChange={(e) => set({ end: e.target.value })} aria-label="Until" />
        </span>
      );
    case 'day_of_week':
      return (
        <span className="auto-inline">
          {DAYS.map((day, index) => {
            const on = (value.days ?? []).map(Number).includes(index);
            return (
              <button key={day} type="button" className={`btn btn--small ${on ? 'btn--primary' : ''}`} aria-pressed={on}
                      onClick={() => set({ days: on ? value.days.filter((d: number) => Number(d) !== index)
                                                    : [...(value.days ?? []), index].sort() })}>
                {day}
              </button>
            );
          })}
        </span>
      );
    case 'mode_is':
      return (
        <span className="auto-inline">
          the mode is{' '}
          <select className="select" value={(value.modes ?? [])[0] ?? 'work'} onChange={(e) => set({ modes: [e.target.value] })}>
            {MODES.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </span>
      );
    case 'metric_above':
    case 'metric_below':
      return (
        <span className="auto-inline">
          <select className="select" value={value.metric ?? 'cpu'} onChange={(e) => set({ metric: e.target.value })}>
            <option value="cpu">CPU</option><option value="mem">memory</option><option value="disk">disk</option>
          </select>
          <select className="select" value={value.kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="metric_above">above</option><option value="metric_below">below</option>
          </select>
          <input className="text-input auto-num" type="number" min={0} max={100} value={value.value ?? 80}
                 onChange={(e) => set({ value: Number(e.target.value) })} aria-label="Percent" />%
        </span>
      );
    case 'not_sleeping':
      return <span className="auto-inline">JARVIS is awake</span>;
    case 'field':
      return (
        <span className="auto-inline">
          <input className="text-input" value={value.field ?? ''} onChange={(e) => set({ field: e.target.value })} aria-label="Field" />
          <select className="select" value={value.op ?? 'eq'} onChange={(e) => set({ op: e.target.value })}>
            <option value="eq">is</option><option value="ne">isn’t</option><option value="contains">contains</option>
            <option value="gt">more than</option><option value="lt">less than</option>
          </select>
          <input className="text-input" value={value.value ?? ''} onChange={(e) => set({ value: e.target.value })} aria-label="Value" />
        </span>
      );
    default:
      return <span className="auto-inline">{value.kind}</span>;
  }
}

function ConditionList({ items, onChange }: { items: Condition[]; onChange: (c: Condition[]) => void }) {
  return (
    <div className="auto-conds">
      {items.map((condition, index) => (
        <div className="auto-cond" key={index}>
          <label className="auto-inline">
            <input type="checkbox" checked={!!condition.negate}
                   onChange={(e) => onChange(items.map((c, i) => (i === index ? { ...c, negate: e.target.checked } : c)))} />
            not
          </label>
          <ConditionEditor value={condition}
                           onChange={(next) => onChange(items.map((c, i) => (i === index ? next : c)))} />
          <button type="button" className="mini-action mini-action--danger" aria-label="Remove this condition"
                  onClick={() => onChange(items.filter((_, i) => i !== index))}>✕</button>
        </div>
      ))}
      <select className="select" value="" aria-label="Add a condition"
              onChange={(e) => {
                const found = CONDITION_KINDS.find((c) => c.kind === e.target.value);
                if (found) onChange([...items, found.make()]);
              }}>
        <option value="">+ add a condition…</option>
        {CONDITION_KINDS.map((c) => <option key={c.kind} value={c.kind}>{c.label}</option>)}
      </select>
    </div>
  );
}

// ---------------------------------------------------------------------------
// steps
function StepFields({ step, onChange }: { step: Step; onChange: (s: Step) => void }) {
  const set = (patch: Step) => onChange({ ...step, ...patch });
  const [args, setArgs] = useState(() => JSON.stringify(step.arguments ?? {}, null, 0));
  switch (step.kind) {
    case 'notify':
      return (
        <>
          <input className="text-input" placeholder="Title" value={step.title ?? ''} onChange={(e) => set({ title: e.target.value })} />
          <input className="text-input" placeholder="What it says" value={step.body ?? ''} onChange={(e) => set({ body: e.target.value })} />
          <label className="auto-inline">
            <input type="checkbox" checked={!!step.desktop} onChange={(e) => set({ desktop: e.target.checked })} />
            also a Windows notification
          </label>
        </>
      );
    case 'speak':
      return <input className="text-input" placeholder="What to say" value={step.text ?? ''} onChange={(e) => set({ text: e.target.value })} />;
    case 'command':
      return <input className="text-input" placeholder="Anything you’d say to JARVIS, e.g. “what’s the weather?”"
                    value={step.text ?? ''} onChange={(e) => set({ text: e.target.value })} />;
    case 'launch_app':
      return <input className="text-input" placeholder="App name, e.g. Spotify" value={step.name ?? ''} onChange={(e) => set({ name: e.target.value })} />;
    case 'set_mode':
      return (
        <select className="select" value={step.mode ?? 'focus'} onChange={(e) => set({ mode: e.target.value })}>
          {MODES.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
      );
    case 'brain':
      return (
        <select className="select" value={step.which ?? 'morning'} onChange={(e) => set({ which: e.target.value })}>
          <option value="morning">the morning brief</option>
          <option value="evening">the evening wrap-up</option>
          <option value="weekly">the weekly review</option>
        </select>
      );
    case 'approve':
      return (
        <>
          <input className="text-input" placeholder="The question" value={step.question ?? ''} onChange={(e) => set({ question: e.target.value })} />
          <span className="auto-inline">
            Asks on Discord and on screen; no answer in
            <input className="text-input auto-num" type="number" min={1} max={240} value={step.minutes ?? 30}
                   onChange={(e) => set({ minutes: Number(e.target.value) })} aria-label="Minutes to wait" />
            minutes counts as no.
          </span>
        </>
      );
    case 'wait':
      return (
        <span className="auto-inline">
          <input className="text-input auto-num" type="number" min={0} max={60} step={0.5}
                 value={Math.round(((step.seconds ?? 0) / 60) * 10) / 10}
                 onChange={(e) => set({ seconds: Math.round(Number(e.target.value) * 60) })} aria-label="Minutes" />
          minutes (up to an hour)
        </span>
      );
    case 'run_tool':
      return (
        <>
          <input className="text-input" placeholder="Tool name, e.g. volume_control" value={step.tool ?? ''}
                 onChange={(e) => set({ tool: e.target.value })} />
          <input className="text-input" placeholder='Arguments as JSON, e.g. {"action": "mute"}' value={args}
                 onChange={(e) => {
                   setArgs(e.target.value);
                   try { set({ arguments: JSON.parse(e.target.value || '{}') }); } catch { /* finish typing first */ }
                 }} />
        </>
      );
    case 'webhook':
      return (
        <span className="auto-inline">
          <select className="select" value={step.method ?? 'POST'} onChange={(e) => set({ method: e.target.value })}>
            <option>POST</option><option>GET</option><option>PUT</option>
          </select>
          <input className="text-input" placeholder="https://…" value={step.url ?? ''} onChange={(e) => set({ url: e.target.value })} />
        </span>
      );
    case 'if':
      return (
        <>
          <span className="auto-inline">
            If{' '}
            <select className="select" value={step.match ?? 'all'} onChange={(e) => set({ match: e.target.value })}>
              <option value="all">all</option><option value="any">any</option>
            </select>{' '}
            of these:
          </span>
          <ConditionList items={step.conditions ?? []} onChange={(conditions) => set({ conditions })} />
          <div className="auto-branch">
            <div className="auto-branch__label">then</div>
            <StepList steps={step.then ?? []} onChange={(then) => set({ then })} />
          </div>
          <div className="auto-branch">
            <div className="auto-branch__label">otherwise</div>
            <StepList steps={step.else ?? []} onChange={(otherwise) => set({ else: otherwise })} />
          </div>
        </>
      );
    default:
      return <span className="row__sub">{step.kind} (kept as it is)</span>;
  }
}

function StepList({ steps, onChange }: { steps: Step[]; onChange: (s: Step[]) => void }) {
  const move = (from: number, to: number) => {
    if (to < 0 || to >= steps.length) return;
    const next = [...steps];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    onChange(next);
  };
  return (
    <div className="auto-steps">
      {steps.map((step, index) => (
        <div className={`auto-step auto-step--${step.kind}`} key={index}>
          <div className="auto-step__head">
            <span className="auto-step__n">{index + 1}</span>
            <span className="auto-step__label">{STEP_LABEL[step.kind] ?? step.kind}</span>
            <span className="auto-step__tools">
              <button type="button" className="mini-action" aria-label="Move up" disabled={index === 0}
                      onClick={() => move(index, index - 1)}>↑</button>
              <button type="button" className="mini-action" aria-label="Move down" disabled={index === steps.length - 1}
                      onClick={() => move(index, index + 1)}>↓</button>
              <button type="button" className="mini-action mini-action--danger" aria-label="Remove this step"
                      onClick={() => onChange(steps.filter((_, i) => i !== index))}>✕</button>
            </span>
          </div>
          <div className="auto-step__body">
            <StepFields step={step} onChange={(next) => onChange(steps.map((s, i) => (i === index ? next : s)))} />
          </div>
        </div>
      ))}
      <select className="select" value="" aria-label="Add a step"
              onChange={(e) => {
                const found = STEP_KINDS.find((s) => s.kind === e.target.value);
                if (found) onChange([...steps, found.make()]);
              }}>
        <option value="">+ add a step…</option>
        {STEP_KINDS.map((s) => <option key={s.kind} value={s.kind}>{s.label}</option>)}
      </select>
    </div>
  );
}

// ---------------------------------------------------------------------------
// When
function cronParts(cron: string): { time: string; days: number[] } | null {
  const parts = (cron || '').split(' ');
  if (parts.length !== 5 || !/^\d+$/.test(parts[0]) || !/^\d+$/.test(parts[1]) || parts[2] !== '*' || parts[3] !== '*') return null;
  let days: number[];
  if (parts[4] === '*') days = [0, 1, 2, 3, 4, 5, 6];
  else if (parts[4] === '1-5') days = [0, 1, 2, 3, 4];
  else if (/^[0-6](,[0-6])*$/.test(parts[4])) days = parts[4].split(',').map((d) => CRON_DAY.indexOf(Number(d)));
  else return null;
  return { time: `${parts[1].padStart(2, '0')}:${parts[0].padStart(2, '0')}`, days };
}

function cronFrom(time: string, days: number[]): string {
  const [hour, minute] = (time || '08:00').split(':').map(Number);
  const set = [...days].sort();
  const dayField = set.length === 7 || set.length === 0 ? '*'
    : set.join(',') === '0,1,2,3,4' ? '1-5' : set.map((d) => CRON_DAY[d]).join(',');
  return `${minute || 0} ${hour || 0} * * ${dayField}`;
}

function WhenEditor({ draft, onChange }: { draft: Draft; onChange: (d: Draft) => void }) {
  const trigger = draft.trigger;
  const appCondition = draft.conditions.findIndex((c) => c.kind === 'field' && c.field === 'app');
  const choice = trigger.kind === 'event' ? `event:${trigger.event}` : trigger.kind;
  const event = EVENTS.find((e) => `event:${e.value}` === choice);
  const known = ['manual', 'phrase', 'schedule', 'metric', 'calendar_before', 'mode_change'].includes(choice) || !!event;
  const parts = trigger.kind === 'schedule' ? cronParts(trigger.cron) : null;

  const pick = (value: string) => {
    const conditions = draft.conditions.filter((c) => !(c.kind === 'field' && c.field === 'app'));
    if (value.startsWith('event:')) onChange({ ...draft, trigger: { kind: 'event', event: value.slice(6) }, conditions });
    else if (value === 'schedule') onChange({ ...draft, trigger: { kind: 'schedule', cron: '0 8 * * 1-5' }, conditions });
    else if (value === 'metric') onChange({ ...draft, trigger: { kind: 'metric', metric: 'cpu', op: 'above', value: 90 }, conditions, cooldown: Math.max(draft.cooldown, 900) });
    else if (value === 'calendar_before') onChange({ ...draft, trigger: { kind: 'calendar_before', minutes: 15 }, conditions });
    else if (value === 'phrase') onChange({ ...draft, trigger: { kind: 'phrase', phrases: [] }, conditions });
    else if (value === 'other') onChange({ ...draft, trigger: { kind: 'event', event: '' }, conditions });
    else onChange({ ...draft, trigger: { kind: value }, conditions });
  };

  return (
    <div className="auto-when">
      <select className="select" value={known ? choice : 'other'} onChange={(e) => pick(e.target.value)} aria-label="When">
        <option value="manual">Only when I run it</option>
        <option value="phrase">When I say…</option>
        <option value="schedule">At a time</option>
        {EVENTS.map((e) => <option key={e.value} value={`event:${e.value}`}>{e.label}</option>)}
        <option value="metric">The PC is working hard</option>
        <option value="calendar_before">Before a calendar event</option>
        <option value="mode_change">The mode changes</option>
        <option value="other">Another event (advanced)</option>
      </select>

      {trigger.kind === 'schedule' && (parts ? (
        <span className="auto-inline">
          at <input className="text-input auto-time" type="time" value={parts.time} aria-label="Time"
                    onChange={(e) => onChange({ ...draft, trigger: { kind: 'schedule', cron: cronFrom(e.target.value, parts.days) } })} />
          {DAYS.map((day, index) => {
            const on = parts.days.includes(index);
            return (
              <button key={day} type="button" className={`btn btn--small ${on ? 'btn--primary' : ''}`} aria-pressed={on}
                      onClick={() => {
                        const days = on ? parts.days.filter((d) => d !== index) : [...parts.days, index];
                        if (days.length) onChange({ ...draft, trigger: { kind: 'schedule', cron: cronFrom(parts.time, days) } });
                      }}>
                {day}
              </button>
            );
          })}
        </span>
      ) : (
        <input className="text-input" value={trigger.cron ?? ''} aria-label="Cron (minute hour day month weekday)"
               onChange={(e) => onChange({ ...draft, trigger: { kind: 'schedule', cron: e.target.value } })} />
      ))}

      {event?.app && (
        <input className="text-input" placeholder="Which app (empty: any)" aria-label="Which app"
               value={appCondition >= 0 ? draft.conditions[appCondition].value : ''}
               onChange={(e) => {
                 const rest = draft.conditions.filter((c) => !(c.kind === 'field' && c.field === 'app'));
                 const name = e.target.value.replace(/\s+/g, '');
                 onChange({ ...draft, conditions: name ? [{ kind: 'field', field: 'app', op: 'contains', value: name }, ...rest] : rest });
               }} />
      )}

      {trigger.kind === 'metric' && (
        <span className="auto-inline">
          <select className="select" value={trigger.metric ?? 'cpu'}
                  onChange={(e) => onChange({ ...draft, trigger: { ...trigger, metric: e.target.value } })}>
            <option value="cpu">CPU</option><option value="mem">memory</option><option value="disk">disk</option>
          </select>
          goes over
          <input className="text-input auto-num" type="number" min={1} max={100} value={trigger.value ?? 90}
                 onChange={(e) => onChange({ ...draft, trigger: { ...trigger, value: Number(e.target.value) } })} aria-label="Percent" />%
        </span>
      )}

      {trigger.kind === 'phrase' && (
        <input className="text-input" placeholder="What you'll say, e.g. set up for homework" aria-label="What you'll say"
               value={(trigger.phrases ?? []).join('/')} title="More than one way to say it: separate them with /"
               onChange={(e) => onChange({ ...draft, trigger: { kind: 'phrase', phrases: e.target.value.split('/') } })} />
      )}

      {trigger.kind === 'calendar_before' && (
        <span className="auto-inline">
          <input className="text-input auto-num" type="number" min={1} max={240} value={trigger.minutes ?? 15}
                 onChange={(e) => onChange({ ...draft, trigger: { ...trigger, minutes: Number(e.target.value) } })} aria-label="Minutes before" />
          minutes before
        </span>
      )}

      {trigger.kind === 'event' && !event && (
        <input className="text-input" placeholder="Event name, e.g. notification.new" value={trigger.event ?? ''}
               onChange={(e) => onChange({ ...draft, trigger: { kind: 'event', event: e.target.value.trim() } })} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
function Builder({ start, onDone }: { start: Draft; onDone: (saved: boolean) => void }) {
  const [draft, setDraft] = useState<Draft>(start);
  const [summary, setSummary] = useState('');
  const [report, setReport] = useState<TestReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const onlyIf = draft.conditions.filter((c) => !(c.kind === 'field' && c.field === 'app'));
  const appFilter = draft.conditions.filter((c) => c.kind === 'field' && c.field === 'app');

  useEffect(() => {
    const timer = window.setTimeout(() => {
      api.post<{ summary: string }>('/automations/preview', { ...draft, name: draft.name || 'Automation' })
        .then((preview) => setSummary(preview.summary)).catch(() => setSummary(''));
    }, 300);
    return () => window.clearTimeout(timer);
  }, [draft]);

  const body = () => ({ ...draft, name: draft.name.trim() || summary.slice(0, 80) || 'Automation' });

  const save = async () => {
    setBusy(true); setError('');
    try {
      if (draft.id) await api.patch(`/automations/${draft.id}`, body());
      else await api.post('/automations', body());
      onDone(true);
    } catch (failure) { setError(problem(failure)); } finally { setBusy(false); }
  };

  const test = async () => {
    setBusy(true); setError(''); setReport(null);
    try { setReport(await api.post<TestReport>('/automations-test', body())); }
    catch (failure) { setError(problem(failure)); } finally { setBusy(false); }
  };

  return (
    <div className="auto-builder">
      <input className="text-input auto-name" placeholder="Name (optional)" value={draft.name}
             onChange={(e) => setDraft({ ...draft, name: e.target.value })} aria-label="Name" />

      <div className="auto-card">
        <div className="auto-card__title">When</div>
        <WhenEditor draft={draft} onChange={setDraft} />
      </div>

      <div className="auto-card">
        <div className="auto-card__title">Only if <span className="row__meta">(all of these; leave empty for always)</span></div>
        <ConditionList items={onlyIf} onChange={(conditions) => setDraft({ ...draft, conditions: [...appFilter, ...conditions] })} />
      </div>

      <div className="auto-card">
        <div className="auto-card__title">Do</div>
        <StepList steps={draft.actions} onChange={(actions) => setDraft({ ...draft, actions })} />
      </div>

      <label className="auto-inline">
        Not again within
        <input className="text-input auto-num" type="number" min={0} max={1440}
               value={Math.round((draft.cooldown || 0) / 60)} aria-label="Minutes between runs"
               onChange={(e) => setDraft({ ...draft, cooldown: Math.max(0, Number(e.target.value)) * 60 })} />
        minutes of the last run
      </label>

      {summary && <p className="auto-summary"><strong>In words:</strong> {summary}</p>}
      {error && <p className="auto-error" role="alert">{error}</p>}
      {report && <TestView report={report} />}

      <div className="row__actions">
        <button className="btn btn--primary" disabled={busy || !draft.actions.length} onClick={() => void save()}>
          {draft.id ? 'Save changes' : 'Save'}
        </button>
        <button className="btn" disabled={busy || !draft.actions.length} onClick={() => void test()}>Test it (does nothing)</button>
        <button className="btn" disabled={busy} onClick={() => onDone(false)}>Cancel</button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
function Importer({ onDone }: { onDone: (saved: boolean) => void }) {
  const [file, setFile] = useState<Record<string, any> | null>(null);
  const [size, setSize] = useState(0);
  const [verdict, setVerdict] = useState<any>(null);
  const [error, setError] = useState('');

  const read = async (picked?: File) => {
    setError(''); setVerdict(null); setFile(null);
    if (!picked) return;
    if (picked.size > 64_000) { setError('That file is too big to be an automation.'); return; }
    try {
      const parsed = JSON.parse(await picked.text());
      setFile(parsed); setSize(picked.size);
      setVerdict(await api.post('/automations-import/check', { file: parsed, size: picked.size }));
    } catch (failure) {
      setError(failure instanceof SyntaxError ? 'That isn’t an automation file (it isn’t JSON).' : problem(failure));
    }
  };

  const save = async () => {
    try { await api.post('/automations-import', { file, size }); onDone(true); }
    catch (failure) { setError(problem(failure)); }
  };

  return (
    <div className="auto-box">
      <div className="auto-box__title">Import an automation file</div>
      <input type="file" accept=".json,application/json" onChange={(e) => void read(e.target.files?.[0])} aria-label="Automation file" />
      {error && <p className="auto-error" role="alert">{error}</p>}
      {verdict && !verdict.ok && <p className="auto-error" role="alert">{verdict.errors.join(' ')}</p>}
      {verdict?.ok && (
        <>
          <p><strong>{verdict.automation.name}</strong>{verdict.automation.description && ` — ${verdict.automation.description}`}</p>
          <ol className="auto-list">{verdict.steps.map((s: string, i: number) => <li key={i}>{s}</li>)}</ol>
          {verdict.warnings.length > 0 && (
            <ul className="auto-warn">{verdict.warnings.map((w: string, i: number) => <li key={i}>⚠ {w}</li>)}</ul>
          )}
          <p className="row__sub">It’s saved switched off, so you can look at it and test it before it runs.</p>
          <div className="row__actions">
            <button className="btn btn--primary" onClick={() => void save()}>Save it (switched off)</button>
            <button className="btn" onClick={() => onDone(false)}>Cancel</button>
          </div>
        </>
      )}
      {!verdict?.ok && <div className="row__actions"><button className="btn" onClick={() => onDone(false)}>Close</button></div>}
    </div>
  );
}

// ---------------------------------------------------------------------------
export function AutomationCenter() {
  const [automations, setAutomations] = useState<Automation[]>([]);
  const [running, setRunning] = useState<Running[]>([]);
  const [suggestions, setSuggestions] = useState<any[]>([]);
  const [templates, setTemplates] = useState<any[]>([]);
  const [mode, setMode] = useState<'list' | 'build' | 'templates' | 'import'>('list');
  const [draft, setDraft] = useState<Draft>(BLANK);
  const [open, setOpen] = useState<{ id: string; what: 'history' | 'test' } | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [report, setReport] = useState<TestReport | null>(null);
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const openRef = useRef(open);
  openRef.current = open;

  const load = useCallback(async () => {
    try {
      const [list, live, offered] = await Promise.all([
        api.get<{ automations: Automation[] }>('/automations'),
        api.get<{ running: Running[] }>('/automations-live'),
        api.get<{ suggestions: any[] }>('/automations-suggestions'),
      ]);
      setAutomations(list.automations);
      setRunning(live.running);
      setSuggestions(offered.suggestions);
    } catch (failure) { setError(problem(failure)); }
  }, []);

  const loadRuns = useCallback(async (id: string) => {
    try { setRuns((await api.get<{ runs: Run[] }>(`/automations/${id}/runs`)).runs.slice(0, 10)); }
    catch (failure) { setError(problem(failure)); }
  }, []);

  useEffect(() => {
    void load();
    return eventStream.subscribe((event) => {
      if (event.type === 'automation.step') {
        const data = event.data as any;
        setRunning((current) => {
          const others = current.filter((r) => r.run_id !== data.run_id);
          const known = current.find((r) => r.run_id === data.run_id);
          return [...others, { ...(known ?? { started: new Date().toISOString() }), run_id: data.run_id,
                               automation_id: data.automation_id, name: data.name,
                               step: data.status === 'running' ? data.step : (known?.step ?? data.step) }];
        });
      } else if (event.type === 'automation.finished') {
        const data = event.data as any;
        setRunning((current) => current.filter((r) => r.run_id !== data.run_id));
        void load();
        if (openRef.current?.what === 'history' && openRef.current.id === data.automation_id) void loadRuns(data.automation_id);
      } else if (event.type === 'suggestion.offered' || event.type === 'suggestion.resolved') {
        void load();
      }
    });
  }, [load, loadRuns]);

  const act = async (work: () => Promise<unknown>, done = '') => {
    setError(''); setNote('');
    try { await work(); if (done) setNote(done); } catch (failure) { setError(problem(failure)); }
    await load();
  };

  const edit = (automation?: Automation, from?: any) => {
    const base = automation ?? from;
    setDraft(base ? {
      id: automation?.id, name: base.name ?? '', description: base.description ?? '',
      trigger: base.trigger ?? { kind: 'manual' }, conditions: base.conditions ?? [],
      actions: base.actions ?? [], cooldown: base.cooldown ?? 60, enabled: automation ? automation.enabled : true,
    } : BLANK);
    setMode('build');
  };

  const exportFile = async (automation: Automation) => {
    await act(async () => {
      const { file, removed } = await api.get<{ file: any; removed: string[] }>(`/automations/${automation.id}/export`);
      const blob = new Blob([JSON.stringify(file, null, 2)], { type: 'application/json' });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = `${automation.name.replace(/[^\w -]+/g, '').trim().slice(0, 60) || 'automation'}.jarvis-automation.json`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      setNote(removed.length ? `Exported. Taken out of the file: ${removed.join('; ')}.` : 'Exported.');
    });
  };

  const showTemplates = async () => {
    try {
      setTemplates((await api.get<{ templates: any[] }>('/automations-templates')).templates);
      setMode('templates');
    } catch (failure) { setError(problem(failure)); }
  };

  if (mode === 'build') {
    return <Builder start={draft} onDone={(saved) => { setMode('list'); if (saved) setNote('Saved.'); void load(); }} />;
  }

  return (
    <div className="auto-center">
      <div className="row__actions">
        <button className="btn btn--primary" onClick={() => edit()}>New automation</button>
        <button className="btn" onClick={() => void showTemplates()}>From a template</button>
        <button className="btn" onClick={() => setMode(mode === 'import' ? 'list' : 'import')}>Import a file</button>
      </div>
      {note && <p className="auto-note" role="status">{note}</p>}
      {error && <p className="auto-error" role="alert">{error}</p>}

      {mode === 'import' && <Importer onDone={(saved) => { setMode('list'); if (saved) setNote('Imported, switched off. Test it, then switch it on.'); void load(); }} />}

      {mode === 'templates' && (
        <div className="panel__section">
          <div className="panel__section-title">Templates <button className="mini-action" onClick={() => setMode('list')}>close</button></div>
          {templates.map((item) => (
            <div className="row" key={item.key}>
              <div className="row__head"><span className="row__title">{item.name}</span></div>
              <div className="row__sub">{item.description}</div>
              <ol className="auto-list">{item.steps.map((s: string, i: number) => <li key={i}>{s}</li>)}</ol>
              <div className="row__actions">
                <button className="mini-action" onClick={() => edit(undefined, item)}>Use this</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {running.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">Running now</div>
          {running.map((run) => (
            <div className="row auto-running" key={run.run_id}>
              <div className="row__head">
                <span className="row__title">{run.name}</span>
                <button className="mini-action mini-action--danger"
                        onClick={() => void act(() => api.post(`/automations-live/${run.run_id}/stop`), `Stopped “${run.name}”.`)}>
                  Stop
                </button>
              </div>
              <div className="row__sub">{run.step ? `Now: ${run.step}` : 'Starting…'}</div>
            </div>
          ))}
        </div>
      )}

      {suggestions.length > 0 && (
        <div className="panel__section">
          <div className="panel__section-title">You do these by hand</div>
          {suggestions.map((s) => (
            <div className="row" key={s.id}>
              <div className="row__head"><span className="row__title">{s.title}</span></div>
              <div className="row__sub">{s.body}</div>
              <div className="row__actions">
                <button className="mini-action" onClick={() => void act(() => api.post(`/suggestions/${s.id}`, { accepted: true }), 'Made it. It’s in the list below.')}>
                  Make it automatic
                </button>
                <button className="mini-action" onClick={() => void act(() => api.post(`/suggestions/${s.id}`, { accepted: false }), 'OK, I won’t suggest that again.')}>
                  No thanks
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="panel__section">
        <div className="panel__section-title">{automations.length} automation{automations.length === 1 ? '' : 's'}</div>
        {automations.length === 0 && (
          <p className="empty">
            None yet. Press New automation, start from a template, or tell JARVIS something like
            “every Sunday at 6pm, ask me first, then check for software updates”.
          </p>
        )}
        {automations.map((automation) => (
          <div className="row" key={automation.id}>
            <div className="row__head">
              <span className="row__title">{automation.name}</span>
              <button className={`switch ${automation.enabled ? 'switch--on' : ''}`}
                      onClick={() => void act(() => api.patch(`/automations/${automation.id}`, { enabled: !automation.enabled }))}
                      aria-label={`${automation.enabled ? 'Switch off' : 'Switch on'} ${automation.name}`} />
            </div>
            <div className="row__sub">{automation.preview?.summary}</div>
            <div className="row__actions">
              <span className="row__meta">
                ran {automation.fire_count}×{automation.last_fired ? ` · last ${when(automation.last_fired)}` : ''}
              </span>
              <button className="mini-action" onClick={() => edit(automation)}>Edit</button>
              <button className="mini-action" onClick={() => void act(async () => {
                setOpen({ id: automation.id, what: 'test' });
                setReport(await api.post<TestReport>(`/automations/${automation.id}/test`));
              })}>Test</button>
              <button className="mini-action" onClick={() => void act(() => api.post(`/automations/${automation.id}/run`), `Started “${automation.name}”.`)}>
                Run now
              </button>
              <button className="mini-action" onClick={() => {
                if (open?.id === automation.id && open.what === 'history') { setOpen(null); return; }
                setOpen({ id: automation.id, what: 'history' }); void loadRuns(automation.id);
              }}>History</button>
              <button className="mini-action" onClick={() => void exportFile(automation)}>Export</button>
              <button className="mini-action mini-action--danger" onClick={() => {
                if (window.confirm(`Delete “${automation.name}”? This can’t be undone.`)) {
                  void act(() => api.del(`/automations/${automation.id}`), 'Deleted.');
                }
              }}>Delete</button>
            </div>
            {open?.id === automation.id && open.what === 'test' && report && <TestView report={report} />}
            {open?.id === automation.id && open.what === 'history' && (
              <div className="auto-box">
                <div className="auto-box__title">Last runs</div>
                {runs.length === 0 && <p className="row__sub">It hasn’t run yet.</p>}
                {runs.map((run) => (
                  <details key={run.id} className="auto-run">
                    <summary>
                      {when(run.ts)} · {STATUS_WORDS[run.status] ?? run.status}
                      {run.detail?.reason ? ` — ${run.detail.reason}` : ''}
                      {(run.detail?.times ?? 1) > 1 ? ` · ${run.detail.times!.toLocaleString()} times since ${when(run.detail.since ?? run.ts)}` : ''}
                    </summary>
                    {run.detail?.results?.length ? <Trace results={run.detail.results} /> : <p className="row__sub">No steps ran.</p>}
                  </details>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
