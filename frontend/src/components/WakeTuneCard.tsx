import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

/** 3.0 (the owner's list 39 and 52): tune the wake word to the owner's voice, with the mic room test on the way.
 *  At the PC only. The microphone opens when Start is pressed and goes back to how it was at the end; no audio is
 *  kept, only each moment's loudness and wake-word score. Nothing changes until "Use it". Opened by "tune the wake
 *  word", "test my mic", or Tune in the Voice settings. */

type Phase = 'intro' | 'quiet' | 'voice' | 'wake' | 'talk' | 'result' | 'done';

interface Result { threshold: number | null; current: number; said: string }

const pause = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

async function step<T>(name: string, body?: unknown): Promise<T> {
  return api.post<T>(`/wake-tune/${name}`, body);
}

export function WakeTuneCard() {
  const [open, setOpen] = useState(false);
  const [phase, setPhase] = useState<Phase>('intro');
  const [lines, setLines] = useState({ voice: '', talk: '' });
  const [tries, setTries] = useState<boolean[]>([]);
  const [room, setRoom] = useState({ said: '', advice: '' });
  const [result, setResult] = useState<Result | null>(null);
  const [said, setSaid] = useState('');
  const [busy, setBusy] = useState(false);
  const stopped = useRef(false);

  useEffect(() => {
    const opened = () => {
      setOpen(true); setPhase('intro'); setTries([]); setRoom({ said: '', advice: '' }); setResult(null); setSaid('');
    };
    window.addEventListener('jarvis:wake-tune', opened);
    return () => window.removeEventListener('jarvis:wake-tune', opened);
  }, []);

  const why = (error: unknown) => (error instanceof Error ? error.message : 'That didn’t work.');

  const start = async () => {
    stopped.current = false;
    setBusy(true);
    setSaid('');
    try {
      const begun = await step<{ voice_line: string; talk_line: string; tries: number }>('begin');
      setLines({ voice: begun.voice_line, talk: begun.talk_line });
      setPhase('quiet');
      await step('quiet');
      if (stopped.current) return;
      setPhase('voice');
      await pause(1200);
      const voice = await step<{ said: string; advice: string }>('voice');
      setRoom({ said: voice.said, advice: voice.advice });
      if (stopped.current) return;
      setPhase('wake');
      const heard: boolean[] = [];
      for (let i = 0; i < begun.tries; i += 1) {
        await pause(700);
        if (stopped.current) return;
        const one = await step<{ heard: boolean }>('wake');
        heard.push(one.heard);
        setTries([...heard]);
      }
      if (stopped.current) return;
      setPhase('talk');
      await pause(1200);
      await step('talk');
      if (stopped.current) return;
      setResult(await step<Result>('result'));
      setPhase('result');
    } catch (error) {
      setSaid(why(error));
      setPhase('intro');
      void step('finish', { use: false }).catch(() => undefined);
    } finally {
      setBusy(false);
    }
  };

  const finish = async (use: boolean) => {
    stopped.current = true;
    setBusy(true);
    try {
      const done = await step<{ used?: boolean; threshold: number | null }>('finish', { use });
      setSaid(done.used && done.threshold != null
        ? `Done: the wake word now wakes at ${done.threshold.toFixed(2)}. The microphone is back to how it was.`
        : 'Nothing was changed. The microphone is back to how it was.');
      setPhase('done');
    } catch (error) {
      setSaid(why(error));
    } finally {
      setBusy(false);
    }
  };

  const toDefault = async () => {
    setBusy(true);
    try {
      await step('default');
      setSaid('Back to the default setting (0.50).');
    } catch (error) {
      setSaid(why(error));
    } finally {
      setBusy(false);
    }
  };

  if (!open) return null;
  const running = busy && phase !== 'intro' && phase !== 'result' && phase !== 'done';
  return (
    <section className="tune-card" aria-label="Tune the wake word">
      <div className="tune-card__head">
        <span className="tune-card__title">Tune the wake word</span>
        <button type="button" className="tune-card__close" aria-label="Close" onClick={() => {
          if (running || phase === 'result') void finish(false);
          setOpen(false);
        }}>×</button>
      </div>

      {phase === 'intro' && (
        <>
          <p className="tune-card__text">
            About 40 seconds at the PC. I check how loud the room and your voice are, then you say “Hey Jarvis”
            five times and read one sentence, and I work out how easily it should wake for you. The microphone is
            on only while this runs, and no recording is kept. Nothing changes until you press “Use it”.
          </p>
          <div className="tune-card__buttons">
            <button type="button" className="mini-action" disabled={busy} onClick={() => void start()}>Start</button>
            <button type="button" className="mini-action" disabled={busy} onClick={() => void toDefault()}>
              Put the default back
            </button>
          </div>
        </>
      )}
      {phase === 'quiet' && <p className="tune-card__now">Stay quiet for a few seconds…</p>}
      {phase === 'voice' && (
        <>
          <p className="tune-card__now">Read this out loud, as you’d normally talk:</p>
          <p className="tune-card__line">{lines.voice}</p>
        </>
      )}
      {(phase === 'wake' || phase === 'talk' || phase === 'result') && room.said && (
        <p className="tune-card__room">{room.said}{room.advice ? ` ${room.advice}` : ''}</p>
      )}
      {phase === 'wake' && (
        <>
          <p className="tune-card__now">Say “Hey Jarvis” — {Math.min(tries.length + 1, 5)} of 5</p>
          <div className="tune-card__tries" aria-label="Heard so far">
            {[0, 1, 2, 3, 4].map((i) => (
              <span key={i} className={`tune-card__try${i < tries.length ? (tries[i] ? ' is-heard' : ' is-missed') : ''}`}>
                {i < tries.length ? (tries[i] ? '✓' : '✗') : i + 1}
              </span>
            ))}
          </div>
        </>
      )}
      {phase === 'talk' && (
        <>
          <p className="tune-card__now">Now read this, without saying my name:</p>
          <p className="tune-card__line">{lines.talk}</p>
        </>
      )}
      {phase === 'result' && result && (
        <>
          <p className="tune-card__text">{result.said}</p>
          <div className="tune-card__buttons">
            {result.threshold != null && (
              <button type="button" className="mini-action" disabled={busy} onClick={() => void finish(true)}>Use it</button>
            )}
            <button type="button" className="mini-action" disabled={busy} onClick={() => void finish(false)}>
              {result.threshold != null ? 'Keep the old setting' : 'Close'}
            </button>
          </div>
        </>
      )}
      {running && (
        <button type="button" className="mini-action tune-card__stop" onClick={() => void finish(false)}>Stop</button>
      )}
      {said && <p className="tune-card__said">{said}</p>}
    </section>
  );
}
