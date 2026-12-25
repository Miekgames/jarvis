import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { useStore } from '../../state/store';

/**
 * 3.0 AI apps, in Settings: JARVIS as a connector for AI apps (like Claude), and an optional cloud brain. The key is
 * sent once, sealed on the PC at once, and never shown again: the screen only learns that one is saved.
 */
interface Client { id: string; name: string; since: string; last_used: string; calls: number }
interface Choice { id: string; label: string; model: string; login?: boolean }
interface Shown {
  allowed: boolean; link: boolean; address: string; direct_tools: boolean; clients: Client[];
  brain: { elsewhere?: boolean; provider: string; model: string; has_key: boolean; choices: Choice[] };
}

const when = (iso: string) => (iso ? new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'never');

export function AiAppsSettings() {
  const onlineLink = useStore((s) => s.onlineLink);
  const [shown, setShown] = useState<Shown | null>(null);
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');
  const [provider, setProvider] = useState('');
  const [model, setModel] = useState('');
  const [key, setKey] = useState('');

  const load = useCallback(() => {
    api.get<Shown>('/ai-apps')
      .then((found) => {
        setShown(found);
        setProvider(found.brain.provider);
        setModel(found.brain.model);
        setProblem('');
      })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'AI apps didn’t load.'));
  }, []);
  useEffect(() => { load(); }, [load, onlineLink]);

  const run = async (path: string, body: Record<string, unknown>, after?: () => void) => {
    try {
      const done = await api.post<{ message?: string }>(path, body);
      if (done.message) setSaid(done.message);
      setProblem('');
      after?.();
    } catch (error) {
      setProblem(error instanceof ApiError ? error.message : 'That didn’t work.');
    } finally {
      load();
    }
  };

  if (!shown) {
    return (
      <div className="panel__section">
        <div className="panel__section-title">AI apps</div>
        {problem ? <p className="desk-settings__problem">{problem}</p> : <div className="control__help">Loading…</div>}
      </div>
    );
  }
  const chosen = shown.brain.choices.find((c) => c.id === provider);
  return (
    <div className="panel__section">
      <div className="panel__section-title">AI apps</div>
      <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.9rem' }}>
        AI apps that take a custom connector can talk to JARVIS: Claude does, and Claude Duet uses the same
        connectors, so it can check in with JARVIS too. Each one asks you here first, and it gets the limits of a
        device away from the PC: anything risky still asks you.
      </p>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Connector</div>
        <div className="control__help">
          {!shown.allowed
            ? 'Off: the “AI app connector” permission is off (Permissions).'
            : !shown.link
              ? 'Turn on the public link (Online, above) first: AI apps reach JARVIS through it.'
              : <>Add this address as a custom connector in Claude (Settings, Connectors) or another AI app: <code>{shown.address}</code>. Claude Duet uses Claude’s connectors. JARVIS shows a card here when it asks to connect.</>}
        </div>
        <label className="control__help" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.4rem' }}>
          <input type="checkbox" checked={shown.direct_tools}
                 onChange={() => void run('/ai-apps/direct-tools', { on: !shown.direct_tools })} />
          Let AI apps use JARVIS’s low-risk tools directly (otherwise they ask JARVIS in words)
        </label>
      </div>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Connected</div>
        {shown.clients.length === 0 && <div className="control__help">No AI apps are connected.</div>}
        {shown.clients.map((client) => (
          <div key={client.id} className="control__help" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' }}>
            <span style={{ flex: 1 }}>
              {client.name}: connected {when(client.since)}, last used {when(client.last_used)}, {client.calls}{' '}
              {client.calls === 1 ? 'call' : 'calls'}
            </span>
            <button className="btn btn--small" onClick={() => void run('/ai-apps/disconnect', { id: client.id })}>Disconnect</button>
          </div>
        ))}
      </div>

      {shown.brain.elsewhere ? (
        <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
          <div className="control__label">Think with a cloud AI</div>
          <div className="control__help">
            This copy picks its AI in Setup (AI provider), with your own key. Right now:{' '}
            {shown.brain.provider && shown.brain.provider !== 'ollama' ? shown.brain.provider : 'the local model'}.
          </div>
        </div>
      ) : (
      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Think with a cloud AI</div>
        <div className="control__help">
          Optional. With your own API key, JARVIS thinks with Claude instead of the local model (never in
          privacy mode or with Cloud AI off; the local model steps in when it can’t). What you say goes to that
          company, and it costs money per use, counted against your monthly AI limit.
        </div>
        {chosen?.login && (
          // The private copy (the owner, 2026-12-24: "use my login for stuff instead of api stuff").
          <div className="control__help" style={{ marginTop: '0.3rem' }}>
            No key: JARVIS uses your own Claude Code on this PC, signed in with your Claude plan, and it counts against
            that plan’s limits. Sign in to Claude Code once yourself if you haven’t: type <code>claude</code> in a
            command window. JARVIS never sees the sign-in.
          </div>
        )}
        <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
          <select className="text-input" value={provider} aria-label="Cloud AI" style={{ width: '14rem' }}
                  onChange={(e) => { setProvider(e.target.value); setModel(''); }}>
            <option value="">Local only</option>
            {shown.brain.choices.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
          </select>
          {provider && (
            <input className="text-input" value={model} placeholder={chosen?.model || 'Model (its first if empty)'}
                   aria-label="Model" style={{ width: '12rem' }} onChange={(e) => setModel(e.target.value)} />
          )}
          {provider && !chosen?.login && (
            <input className="text-input" type="password" autoComplete="off" value={key} aria-label="API key"
                   placeholder={shown.brain.has_key && provider === shown.brain.provider ? 'A key is saved' : 'API key'}
                   style={{ width: '12rem' }} onChange={(e) => setKey(e.target.value)} />
          )}
          <button className="btn btn--small"
                  onClick={() => void run('/ai-apps/brain', { provider, model, ...(key && !chosen?.login ? { key } : {}) }, () => setKey(''))}>
            Save
          </button>
          {shown.brain.has_key && (
            <button className="btn btn--small" onClick={() => void run('/ai-apps/brain', { provider: '', model: '', key: '' })}>
              Forget the key
            </button>
          )}
        </div>
      </div>
      )}
      {said && <div className="control__help" role="status" style={{ marginTop: '0.3rem' }}>{said}</div>}
      {problem && <p className="desk-settings__problem">{problem}</p>}
    </div>
  );
}
