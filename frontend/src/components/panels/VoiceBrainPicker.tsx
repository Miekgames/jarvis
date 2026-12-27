import { useEffect, useState } from 'react';

import { voice } from '../../lib/voice';
import { useSwitcher } from '../ModelSwitch';
import { SwitchModels } from './ModelsPanel';

/** 3.0 (the owner's list 62): pick ORION's voice and its brain in Settings.
 *  The voice list is the server voice's English voices (Microsoft's neural voices, the ones edge-tts speaks), or
 *  this browser's own English voices when the browser speaks. "Hear it" says one line in that voice; nothing
 *  changes until a voice is picked. The brain is the model switcher (installed models only, nothing downloads). */

export const SERVER_VOICES: { name: string; label: string }[] = [
  { name: 'en-US-ChristopherNeural', label: 'Christopher · American, the usual ORION' },
  { name: 'en-GB-RyanNeural', label: 'Ryan · British (JARVIS’s old voice)' },
  { name: 'en-GB-ThomasNeural', label: 'Thomas · British' },
  { name: 'en-GB-SoniaNeural', label: 'Sonia · British' },
  { name: 'en-GB-LibbyNeural', label: 'Libby · British' },
  { name: 'en-US-GuyNeural', label: 'Guy · American' },
  { name: 'en-US-AndrewNeural', label: 'Andrew · American' },
  { name: 'en-US-BrianNeural', label: 'Brian · American' },
  { name: 'en-US-EricNeural', label: 'Eric · American' },
  { name: 'en-US-JennyNeural', label: 'Jenny · American' },
  { name: 'en-US-AriaNeural', label: 'Aria · American' },
  { name: 'en-AU-WilliamNeural', label: 'William · Australian' },
  { name: 'en-AU-NatashaNeural', label: 'Natasha · Australian' },
  { name: 'en-IE-ConnorNeural', label: 'Connor · Irish' },
  { name: 'en-CA-LiamNeural', label: 'Liam · Canadian' },
  { name: 'en-IN-PrabhatNeural', label: 'Prabhat · Indian' },
];
const SAMPLE = 'Good evening. This is how I would sound.';

export function VoicePicker({ engine, current, onPick }: {
  engine: string; current: string; onPick: (name: string) => void;
}) {
  const [browserVoices, setBrowserVoices] = useState<string[]>([]);
  const [choice, setChoice] = useState(current);
  const [hearing, setHearing] = useState(false);
  useEffect(() => setChoice(current), [current]);

  useEffect(() => {
    if (engine !== 'browser' || typeof window.speechSynthesis === 'undefined') return undefined;
    const read = () => setBrowserVoices(window.speechSynthesis.getVoices()
      .filter((v) => v.lang.toLowerCase().startsWith('en')).map((v) => v.name));
    read();
    window.speechSynthesis.addEventListener('voiceschanged', read);
    return () => window.speechSynthesis.removeEventListener('voiceschanged', read);
  }, [engine]);

  const options = engine === 'browser'
    ? browserVoices.map((name) => ({ name, label: name }))
    : SERVER_VOICES;
  const known = options.some((o) => o.name === choice);

  const hear = async () => {
    setHearing(true);
    try {
      await voice.speak(SAMPLE, { engine: engine === 'browser' ? 'browser' : 'edge', voice: choice });
    } finally {
      setHearing(false);
    }
  };

  return (
    <div className="control">
      <div>
        <div className="control__label">Voice</div>
        <div className="control__help">
          {engine === 'browser'
            ? (options.length ? "This browser's English voices" : "This browser hasn't listed its voices yet")
            : 'English voices the server voice can speak in'}
        </div>
      </div>
      <div className="voice-pick">
        <select className="select" value={known ? choice : ''} aria-label="Voice"
                onChange={(e) => { setChoice(e.target.value); onPick(e.target.value); }}>
          {!known && <option value="">{choice ? `${choice} (yours)` : 'Pick a voice'}</option>}
          {options.map((o) => <option key={o.name} value={o.name}>{o.label}</option>)}
        </select>
        <button type="button" className="mini-action" disabled={!choice || hearing} onClick={() => void hear()}>
          {hearing ? 'Speaking…' : 'Hear it'}
        </button>
      </div>
    </div>
  );
}

/** The brain: which installed model talks and which writes code. */
export function BrainPicker() {
  const { view, error } = useSwitcher();
  if (error && !view) return <div className="control__help control__help--bad">{error}</div>;
  if (!view) return <div className="control__help">Reading the models…</div>;
  if (!view.ollama || !view.running) {
    return <div className="control__help">The brain picker shows here once Ollama is running on this PC.</div>;
  }
  return <SwitchModels />;
}
