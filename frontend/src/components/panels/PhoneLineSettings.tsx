import { useCallback, useEffect, useState } from 'react';

import { api, ApiError } from '../../lib/api';

/**
 * 3.0 calls and texts (idea 18), in Settings: the owner's own phone provider (Bland), off until they add their key
 * here at the PC. Everything shown comes from the backend; the key never comes back, and numbers show their last
 * 4 digits only.
 */
interface LiveCall { id: string; to: string; started: string }
interface Status {
  on: boolean; provider: string; providers: { name: string; label: string }[]; key: 'saved' | 'none';
  agent_number: string; owner_number: string; replies_from: string[]; missing: string[]; live_calls: LiveCall[];
  limits: { texts_per_hour: number; calls_per_day: number; call_minutes: number }; at_pc: boolean;
}

export function PhoneLineSettings() {
  const [shown, setShown] = useState<Status | null>(null);
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');
  const [key, setKey] = useState('');
  const [agent, setAgent] = useState('');
  const [mine, setMine] = useState('');
  const [reply, setReply] = useState('');

  const load = useCallback(() => {
    api.get<Status>('/phone/line')
      .then((found) => { setShown(found); setProblem(''); })
      .catch((error) => setProblem(error instanceof ApiError ? error.message : 'Calls and texts didn’t load.'));
  }, []);
  useEffect(() => { load(); }, [load]);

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
  const change = (body: Record<string, unknown>, after?: () => void) => run('/phone/line', body, after);

  if (!shown) {
    return (
      <div className="panel__section">
        <div className="panel__section-title">Calls and texts</div>
        {problem ? <p className="desk-settings__problem">{problem}</p> : <div className="control__help">Loading…</div>}
      </div>
    );
  }
  const label = shown.providers.find((p) => p.name === shown.provider)?.label || shown.provider;
  return (
    <div className="panel__section phone-line">
      <div className="panel__section-title">Calls and texts</div>
      <p style={{ fontSize: '0.76rem', color: 'var(--ink-ghost)', marginBottom: '0.9rem' }}>
        Optional, and off until you add your own {label} account here. JARVIS doesn’t sign up, buy a number or pay
        for anything: calls and texts cost money on your {label} account. Calls only go out, and JARVIS says it’s an
        AI assistant calling for you. You can text JARVIS from your own number and it texts back. Texts to other
        people only go out, signed as from JARVIS, unless you let someone reply below. Every call and text asks you
        first, and they’re all in the audit log.
      </p>

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">{shown.on ? 'On' : 'Off'}</div>
        <div className="control__help">
          {shown.on
            ? `Up to ${shown.limits.texts_per_hour} texts an hour and ${shown.limits.calls_per_day} calls a day; a call hangs up after ${shown.limits.call_minutes} minutes. New texts are checked every minute.`
            : shown.missing.length ? `To turn it on, add ${shown.missing.join(', ')}.` : 'Ready to turn on.'}
        </div>
        <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
          {shown.on
            ? <button className="btn btn--small" onClick={() => void change({ on: false })}>Turn off</button>
            : <button className="btn btn--small" disabled={shown.missing.length > 0 || !shown.at_pc}
                      onClick={() => void change({ on: true })}>Turn on</button>}
        </div>
      </div>

      {!shown.at_pc && (
        <div className="control__help">Adding a key or numbers, and turning this on, is done at the PC itself.</div>
      )}
      {shown.at_pc && (
        <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
          <div className="control__label">Your {label} account</div>
          <div className="control__help">
            Your API key from {label}’s dashboard, kept sealed on this PC and never shown again. JARVIS’s number is
            one in your {label} account (texts need a {label} plan with texting and a number registered for it).
          </div>
          <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            <input className="text-input" type="password" autoComplete="off" value={key} aria-label="API key"
                   placeholder={shown.key === 'saved' ? 'A key is saved' : 'API key'}
                   onChange={(e) => setKey(e.target.value)} />
            <button className="btn btn--small" disabled={!key.trim()}
                    onClick={() => void change({ key }, () => setKey(''))}>Save the key</button>
            {shown.key === 'saved' && (
              <button className="btn btn--small" onClick={() => void change({ key: '' })}>Forget the key</button>
            )}
          </div>
          <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            <input className="text-input" inputMode="tel" autoComplete="off" value={agent} aria-label="JARVIS's number"
                   placeholder={shown.agent_number ? `JARVIS’s number: ${shown.agent_number}` : 'JARVIS’s number (+1 …)'}
                   onChange={(e) => setAgent(e.target.value)} />
            <button className="btn btn--small" disabled={!agent.trim()}
                    onClick={() => void change({ agent_number: agent }, () => setAgent(''))}>Save</button>
          </div>
          <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            <input className="text-input" inputMode="tel" autoComplete="off" value={mine} aria-label="Your number"
                   placeholder={shown.owner_number ? `Your number: ${shown.owner_number}` : 'Your number (+1 …)'}
                   onChange={(e) => setMine(e.target.value)} />
            <button className="btn btn--small" disabled={!mine.trim()}
                    onClick={() => void change({ owner_number: mine }, () => setMine(''))}>Save</button>
          </div>
        </div>
      )}

      <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
        <div className="control__label">Who can text back</div>
        <div className="control__help">
          Replies from anyone else are dropped. A reply that’s let through is shown to you; JARVIS never takes
          orders from it.
        </div>
        {shown.replies_from.map((number) => (
          <div key={number} className="control__help" style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.3rem' }}>
            <span style={{ flex: 1 }}>{number}</span>
            <button className="btn btn--small" onClick={() => void change({ stop_reply: number })}>Stop their replies</button>
          </div>
        ))}
        {shown.at_pc && (
          <div style={{ display: 'flex', gap: '0.4rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
            <input className="text-input" inputMode="tel" autoComplete="off" value={reply} aria-label="Let this number reply"
                   placeholder="Their number (+1 …)" onChange={(e) => setReply(e.target.value)} />
            <button className="btn btn--small" disabled={!reply.trim()}
                    onClick={() => void change({ allow_reply: reply }, () => setReply(''))}>Let them reply</button>
          </div>
        )}
      </div>

      {shown.live_calls.length > 0 && (
        <div className="control" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
          <div className="control__label">On a call</div>
          {shown.live_calls.map((call) => (
            <div key={call.id} className="control__help">{call.to}, since {new Date(call.started).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</div>
          ))}
          <div style={{ marginTop: '0.4rem' }}>
            <button className="btn btn--small" onClick={() => void run('/phone/line/hang-up', {})}>End the call</button>
          </div>
        </div>
      )}
      {said && <div className="control__help" role="status" style={{ marginTop: '0.3rem' }}>{said}</div>}
      {problem && <p className="desk-settings__problem">{problem}</p>}
    </div>
  );
}
