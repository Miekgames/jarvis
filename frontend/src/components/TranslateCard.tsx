import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { canRecord, listenOnce, secureOrWhy } from '../lib/talk';
import { voice } from '../lib/voice';

/** 3.0 (the owner's list 25): the two-way translator. "Me" -- the owner talks (or types) in English and the other
 *  person sees it in their language, spoken in a voice of that language; "Them" -- the other person talks and the
 *  owner reads it in English. The words are written down by Whisper on the PC and translated by the local AI. */

interface Language { name: string; code: string; voice: string }
interface Status { languages: Language[]; hearing: { ready: boolean; cached: boolean; note: string }; mine: string }
interface Line { who: 'me' | 'them'; text: string; translated: string; lang: string }

const STORE = 'jarvis.translate.language';

export function TranslateCard() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<Status | null>(null);
  const [lang, setLang] = useState<string>(() => localStorage.getItem(STORE) || 'Spanish');
  const [lines, setLines] = useState<Line[]>([]);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState<'' | 'me' | 'them' | 'typing' | 'getting'>('');
  const [listening, setListening] = useState<'' | 'me' | 'them'>('');
  const [speakMine, setSpeakMine] = useState(true);
  const [readTheirs, setReadTheirs] = useState(false);
  const [problem, setProblem] = useState('');
  const finish = useRef(false);
  const endRef = useRef<HTMLDivElement | null>(null);

  const refresh = useCallback(async () => {
    try { setStatus(await api.get<Status>('/translate/status')); } catch { /* starting */ }
  }, []);

  useEffect(() => {
    const opened = (event: Event) => {
      const detail = (event as CustomEvent<{ open?: boolean; language?: string }>).detail ?? {};
      if (detail.open === false) { setOpen(false); return; }
      if (detail.language) { setLang(detail.language); localStorage.setItem(STORE, detail.language); }
      setOpen(true);
      setProblem('');
      void refresh();
    };
    const line = (event: Event) => {
      const d = (event as CustomEvent<{ who?: 'me' | 'them'; text: string; translated: string; to: string }>).detail;
      if (d?.translated) setLines((all) => [...all, { who: d.who ?? 'me', text: d.text, translated: d.translated, lang: d.to }].slice(-30));
    };
    window.addEventListener('jarvis:translate', opened);
    window.addEventListener('jarvis:translate-line', line);
    return () => { window.removeEventListener('jarvis:translate', opened); window.removeEventListener('jarvis:translate-line', line); };
  }, [refresh]);

  useEffect(() => { endRef.current?.scrollIntoView?.({ block: 'nearest' }); }, [lines]);

  if (!open) return null;

  const theirVoice = status?.languages.find((l) => l.name === lang)?.voice ?? '';
  const say = (text: string, who: 'me' | 'them') => {
    if (who === 'me' && speakMine) void voice.speak(text, { engine: 'edge', voice: theirVoice || undefined }).catch(() => undefined);
    if (who === 'them' && readTheirs) void voice.speak(text).catch(() => undefined);
  };

  const translateText = async (text: string, who: 'me' | 'them') => {
    const to = who === 'me' ? lang : 'English';
    const from = who === 'me' ? 'English' : lang;
    const result = await api.post<{ translated: string }>('/translate', { text, to, source: from });
    setLines((all) => [...all, { who, text, translated: result.translated, lang: to }].slice(-30));
    say(result.translated, who);
  };

  const typedGo = async (who: 'me' | 'them') => {
    const text = typed.trim();
    if (!text) return;
    setBusy('typing');
    setProblem('');
    try { await translateText(text, who); setTyped(''); }
    catch (error) { setProblem((error as Error).message); }
    finally { setBusy(''); }
  };

  const talk = async (who: 'me' | 'them') => {
    if (listening) { finish.current = true; return; }             // second press: they've finished
    const why = secureOrWhy();
    if (why) { setProblem(why); return; }
    if (who === 'them' && !status?.hearing.cached) { setProblem(status?.hearing.note ?? ''); return; }
    setProblem('');
    finish.current = false;
    setListening(who);
    try {
      const audio = await listenOnce({ waitMs: 12000, silenceMs: 1400, maxMs: 45000, finished: () => finish.current });
      setListening('');
      if (!audio) return;
      setBusy(who);
      const spoken = who === 'me' ? 'English' : lang;
      const extension = audio.type.includes('mp4') ? 'mp4' : audio.type.includes('ogg') ? 'ogg' : 'webm';
      const response = await api.raw(`/translate/hear?lang=${encodeURIComponent(spoken)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': `speech.${extension}` },
        body: audio,
      });
      if (!response.ok) throw new Error((await response.text()).replace(/^\{"detail":"|"\}$/g, '').slice(0, 220));
      const heard = String((await response.json()).text ?? '').trim();
      if (!heard) { setProblem("I didn't catch anything. Press and try again."); return; }
      await translateText(heard, who);
    } catch (error) {
      setProblem((error as Error).message || "That didn't work.");
    } finally {
      setListening('');
      setBusy('');
    }
  };

  const getHearing = async () => {
    setBusy('getting');
    setProblem('');
    try { await api.post('/translate/get-hearing', {}); await refresh(); }
    catch (error) { setProblem((error as Error).message); }
    finally { setBusy(''); }
  };

  const recordable = canRecord();
  return (
    <section className="translate-card" aria-label="Translator">
      <div className="translate-card__head">
        <span className="translate-card__title">
          English ⇄{' '}
          <select className="translate-card__lang" value={lang} aria-label="Their language"
                  onChange={(e) => { setLang(e.target.value); localStorage.setItem(STORE, e.target.value); }}>
            {(status?.languages ?? [{ name: lang, code: '', voice: '' }]).filter((l) => l.name !== 'English')
              .map((l) => <option key={l.name} value={l.name}>{l.name}</option>)}
          </select>
        </span>
        <button className="translate-card__close" onClick={() => setOpen(false)} aria-label="Close">×</button>
      </div>

      <div className="translate-card__lines">
        {lines.length === 0 && <p className="translate-card__hint">Press <b>Me</b> and talk, or <b>Them</b> for their answer — or type below.</p>}
        {lines.map((line, i) => (
          <div className={`translate-card__line translate-card__line--${line.who}`} key={i}>
            <div className="translate-card__said">{line.who === 'me' ? 'You' : 'Them'}: {line.text}</div>
            <div className="translate-card__translated" lang={status?.languages.find((l) => l.name === line.lang)?.code}>{line.translated}</div>
            <button className="mini-action" aria-label="Say it again"
                    onClick={() => void voice.speak(line.translated, line.who === 'me' ? { engine: 'edge', voice: theirVoice || undefined } : {}).catch(() => undefined)}>🔊</button>
          </div>
        ))}
        <div ref={endRef} />
      </div>

      {recordable && (
        <div className="translate-card__talk">
          <button className={`translate-card__mic${listening === 'me' ? ' is-on' : ''}`} disabled={!!busy || listening === 'them'}
                  onClick={() => void talk('me')}>{listening === 'me' ? 'Done' : busy === 'me' ? '…' : '🎤 Me'}</button>
          <button className={`translate-card__mic${listening === 'them' ? ' is-on' : ''}`} disabled={!!busy || listening === 'me'}
                  onClick={() => void talk('them')}>{listening === 'them' ? 'Done' : busy === 'them' ? '…' : `🎤 Them (${lang})`}</button>
        </div>
      )}
      {status && !status.hearing.cached && (
        <div className="translate-card__note">
          {status.hearing.note}{' '}
          <button className="mini-action" disabled={!!busy} onClick={() => void getHearing()}>{busy === 'getting' ? 'Getting it…' : 'Get it'}</button>
        </div>
      )}

      <textarea className="translate-card__type" rows={2} placeholder="Or type here" value={typed}
                onChange={(e) => setTyped(e.target.value)} aria-label="Text to translate" />
      <div className="translate-card__buttons">
        <button className="mini-action" disabled={!!busy || !typed.trim()} onClick={() => void typedGo('me')}>Mine → {lang}</button>
        <button className="mini-action" disabled={!!busy || !typed.trim()} onClick={() => void typedGo('them')}>Theirs → English</button>
        <label className="translate-card__check"><input type="checkbox" checked={speakMine} onChange={(e) => setSpeakMine(e.target.checked)} /> Say mine aloud</label>
        <label className="translate-card__check"><input type="checkbox" checked={readTheirs} onChange={(e) => setReadTheirs(e.target.checked)} /> Read theirs</label>
      </div>
      {problem && <p className="translate-card__problem">{problem}</p>}
    </section>
  );
}
