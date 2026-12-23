import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { onFrame } from '../../lib/frames';
import { fitDistance, lookAt, Mesh, multiply, orbitEye, perspective, readGlb, readModelFile } from '../../lib/mesh3d';
import { useStore } from '../../state/store';

/**
 * 3D models (2.0.2): models JARVIS builds from a sentence: toys, words in real letters, things with parts that
 * move once they're printed (a fidget board), and designs of its own.
 *
 * The viewer draws the model's own GLB file with WebGL (no 3D library is downloaded): drag to
 * turn it, pinch or scroll to zoom, double-click to start over. The downloads are the real files
 * the server writes -- STL for 3D printing (millimetres), OBJ and GLB for games and Blender.
 */

interface Summary {
  id: string; title: string; parts: number; asked: string; updated: string;
  size_cm: [number, number, number]; versions: number; floating: string[];
}
interface Part { name: string; shape: string; color: string; size: number[] }
interface Moving { thing: string; gap: number; bearing?: boolean }
interface Model extends Summary {
  spec: { title: string; parts: Part[]; words?: object; flat?: boolean; works?: Moving };
  triangles: number; printing?: string; can_change?: string; undone?: string; note?: string;
  printed?: number; palette?: string[]; fits?: 'straight' | 'corner' | 'no'; fit_cm?: number; message?: string;
}
interface Spool { colour: string; material: string; low: boolean }
interface Works { gap_mm: number; printer?: { name?: string; bed_mm?: number[] }; filaments?: Spool[]; room: number; animals: string[]; fidgets: { id: string; does: string; room: number }[] }

const THINGS = [['fidget board', 'Fidget board'], ['flexi', 'Wiggly animal'], ['fidget spinner', 'Fidget spinner'],
  ['gyro', 'Gyro keychain'], ['fit test', 'Fit test (print this first)'], ['phone stand', 'Phone or tablet stand'],
  ['cable clip', 'Cable clip'], ['nut and bolt', 'Nut and bolt'], ['box', 'Box with a sliding lid']];
const HOW_IT_PRINTS: Record<string, string> = {
  'phone stand': 'One piece, printed standing as it is used. The phone leans back on it, and the charging cable goes down a slot in the front.',
  'cable clip': 'One piece. Cables click in from the front; stick the flat back to a desk or a wall with double-sided tape.',
  'nut and bolt': 'Two pieces, printed side by side: a real thread with your printer’s gap, so the nut screws on.',
  box: 'Two pieces, printed side by side: the lid slides into grooves near the top and sits flush.',
};
const CABLES = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => [`${n}`, `${n} cable${n === 1 ? '' : 's'}`]);
const THICK = [['3.5', 'thin (3.5 mm)'], ['5', '5 mm: phone, USB'], ['6.5', '6.5 mm'], ['8', 'thick (8 mm): laptop'], ['10', '10 mm']];

const KINDS = [['standing', 'Standing word'], ['plate', 'Name plate'], ['keychain', 'Keychain']];
const TAGS = [['', 'Plain tag'], ['heart', 'Heart'], ['star', 'Star'], ['circle', 'Circle']];
const LETTERS = [['bold', 'Bold'], ['block', 'Block'], ['round', 'Rounded'], ['fun', 'Fun'], ['serif', 'Classic'],
  ['script', 'Handwriting'], ['typewriter', 'Typewriter']];
const named = (name: string) => name[0].toUpperCase() + name.slice(1);
const COLOURS = ['red', 'orange', 'yellow', 'green', 'teal', 'blue', 'purple', 'pink', 'gold', 'silver', 'white', 'black'];

const FORMATS: { fmt: string; label: string; what: string }[] = [
  { fmt: 'stl', label: 'STL', what: '3D printing (mm)' },
  { fmt: '3mf', label: '3MF', what: '3D printing, keeps colours' },
  { fmt: 'obj', label: 'OBJ', what: 'Blender, games (with colours)' },
  { fmt: 'glb', label: 'GLB', what: 'games, Blender, viewers' },
];

const size = (cm: number[]) => cm.map((n) => `${n}`).join(' × ') + ' cm';

const PRINTED: [string, string][] = [['good', 'came out well'], ['stuck', 'stuck'], ['loose', 'loose'], ['failed', 'failed']];
const MEDIA: Record<string, string> = { stl: 'model/stl', '3mf': 'model/3mf', obj: 'model/obj', glb: 'model/gltf-binary' };

/** Can this browser hand a file to another app (the phone's printer app)? Only over https, mostly on phones. */
const canShareFiles = (() => {
  try {
    return typeof navigator !== 'undefined' && typeof navigator.canShare === 'function'
      && navigator.canShare({ files: [new File(['x'], 'model.stl', { type: 'model/stl' })] });
  } catch {
    return false;
  }
})();

export function Models3DPanel() {
  const version = useStore((s) => s.models3dVersion);
  const focus = useStore((s) => s.models3dFocus);
  const [models, setModels] = useState<Summary[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [model, setModel] = useState<Model | null>(null);
  const [wanted, setWanted] = useState('');
  const [word, setWord] = useState({ text: '', kind: 'standing', shape: '', font: 'bold', color: '' });
  const [works, setWorks] = useState<Works | null>(null);
  const [moving, setMoving] = useState({
    thing: 'fidget board', items: ['gears', 'sliders', 'joystick', 'buttons'], words: '', animal: 'dragon', arms: '3', color: '',
    size: 'phone', cables: '3', thick: '5',
  });
  const [gap, setGap] = useState('');
  const [change, setChange] = useState('');
  const [height, setHeight] = useState('');
  const [busy, setBusy] = useState<'' | 'make' | 'word' | 'works' | 'gap' | 'change' | 'undo' | 'save' | 'resize' | 'copy' | 'printed' | 'colours' | 'share'>('');
  const [problem, setProblem] = useState('');
  const [tried, setTried] = useState<typeof busy>('');       // so a problem shows by the form it's about
  const [said, setSaid] = useState('');

  const fail = (error: unknown) => setProblem(error instanceof ApiError ? error.message : (error as Error).message);

  const top = useRef<HTMLDivElement>(null);
  const open = (id: string | null) => {
    setSaid('');
    setProblem('');
    setOpenId(id);
  };

  useEffect(() => {
    if (focus) open(focus.id);
  }, [focus]);
  const shown = openId ? model?.id : '';
  useEffect(() => {              // from far down the list, a model would open half way down its own page
    if (shown) top.current?.closest('.panel__body')?.scrollTo(0, 0);
  }, [shown]);

  const loadModels = useCallback(async () => {
    try {
      const found = await api.get<{ models: Summary[]; works?: Works }>('/models3d');
      setModels(found.models);
      setWorks(found.works ?? null);
    } catch (error) {
      fail(error);
    }
  }, []);

  const loadModel = useCallback(async (id: string) => {
    try {
      setModel(await api.get<Model>(`/models3d/${id}`));
    } catch {
      setOpenId(null);            // deleted elsewhere: back to the list
      setModel(null);
    }
  }, []);

  useEffect(() => { void loadModels(); }, [loadModels, version]);
  useEffect(() => {
    if (openId) void loadModel(openId);
    else setModel(null);
  }, [openId, loadModel]);
  useEffect(() => {
    if (openId) void loadModel(openId);
  }, [version]);   // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (what: typeof busy, work: () => Promise<void>) => {
    if (busy) return;
    setProblem('');
    setSaid('');
    setTried(what);
    setBusy(what);
    try {
      await work();
    } catch (error) {
      fail(error);
    } finally {
      setBusy('');
    }
  };

  const make = () => run('make', async () => {
    const made = await api.post<Model>('/models3d', { description: wanted.trim() });
    setWanted('');
    setOpenId(made.id);
    setModel(made);
    setSaid(made.note ?? '');
  });

  const makeWord = () => run('word', async () => {
    const made = await api.post<Model>('/models3d/words', { ...word, text: word.text.trim() });
    setWord({ ...word, text: '' });
    setOpenId(made.id);
    setModel(made);
    setSaid(made.note ?? '');
  });

  const room = moving.items.reduce((sum, id) => sum + (works?.fidgets.find((f) => f.id === id)?.room ?? 1), 0);
  const more = (id: string, by: number) => setMoving((now) => {
    const items = [...now.items];
    if (by > 0) items.push(id);
    else items.splice(items.lastIndexOf(id), 1);
    return { ...now, items };
  });
  const worksOk = moving.thing !== 'fidget board' || moving.items.length > 0;
  const makeWorks = () => run('works', async () => {
    const made = await api.post<Model>('/models3d/works', {
      thing: moving.thing, color: moving.color,
      ...(moving.thing === 'fidget board' ? { items: moving.items, words: moving.words.trim() } : {}),
      ...(moving.thing === 'flexi' ? { animal: moving.animal } : {}),
      ...(moving.thing === 'fidget spinner' ? { arms: parseInt(moving.arms, 10), bearing: moving.arms.endsWith('b') } : {}),
      ...(moving.thing === 'phone stand' ? { tablet: moving.size === 'tablet' } : {}),
      ...(moving.thing === 'cable clip' ? { cables: parseInt(moving.cables, 10), thick: parseFloat(moving.thick) } : {}),
    });
    setOpenId(made.id);
    setModel(made);
  });

  const gapMm = Number(gap.replace(',', '.'));
  const gapOk = Number.isFinite(gapMm) && gapMm >= 0.15 && gapMm <= 0.6;
  const saveGap = () => run('gap', async () => {
    const kept = await api.post<{ gap_mm: number }>('/models3d/printer', { gap_mm: gapMm });
    setGap('');
    setWorks((now) => (now ? { ...now, gap_mm: kept.gap_mm } : now));
    setSaid(`Moving parts get a ${kept.gap_mm} mm gap from now on.`);
  });

  const choose = (key: 'thing' | 'animal' | 'arms' | 'color' | 'size' | 'cables' | 'thick', label: string, options: string[][]) => (
    <select className="text-input" aria-label={label} value={moving[key]} disabled={!!busy}
            onChange={(event) => setMoving({ ...moving, [key]: event.target.value })}>
      {options.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
    </select>
  );

  const pick = (key: 'kind' | 'shape' | 'font' | 'color', label: string, options: string[][]) => (
    <select className="text-input" aria-label={label} value={word[key]} disabled={!!busy}
            onChange={(event) => setWord({ ...word, [key]: event.target.value })}>
      {options.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
    </select>
  );

  const reshape = (how = change.trim()) => run('change', async () => {
    if (!model) return;
    const changed = await api.post<Model>(`/models3d/${model.id}/change`, { change: how });
    setChange('');
    setModel(changed);
    setSaid(`Changed. ${changed.note ? `${changed.note} ` : ''}“Undo” goes back.`);
  });

  const tallCm = Number(height.replace(',', '.'));
  const resizeOk = Number.isFinite(tallCm) && tallCm > 0 && tallCm <= 50000;
  const resize = () => run('resize', async () => {
    if (!model || !resizeOk) return;
    const sized = await api.post<Model>(`/models3d/${model.id}/resize`, { cm: tallCm, measure: model.spec.works ? 'longest' : 'height' });
    setHeight('');
    setModel(sized);
    setSaid(model.spec.works ? `Now ${tallCm} cm along its longest side, with the same gaps so it still moves. “Undo” goes back.`
      : `Now ${tallCm} cm tall, everything scaled evenly. “Undo” goes back.`);
  });

  const scale = (factor: number) => run('resize', async () => {
    if (!model) return;
    const sized = await api.post<Model>(`/models3d/${model.id}/resize`, { factor });
    setModel(sized);
    setSaid(`${factor > 1 ? 'Twice' : 'Half'} the size: now ${sized.size_cm.join(' × ')} cm (wide × tall × deep). `
      + '“Undo” goes back.');
  });

  const fitPrinter = () => run('resize', async () => {
    if (!model?.fit_cm) return;
    const sized = await api.post<Model>(`/models3d/${model.id}/resize`, { cm: model.fit_cm, measure: 'longest' });
    setModel(sized);
    setSaid(`Now ${model.fit_cm} cm along its longest side, so it fits your printer. “Undo” goes back.`);
  });

  const logPrint = (how: string) => run('printed', async () => {
    if (!model) return;
    const logged = await api.post<Model>(`/models3d/${model.id}/printed`, { how });
    setModel(logged);
    setSaid(logged.message ?? 'Logged.');
  });

  const paint = (colours: string[]) => run('colours', async () => {
    if (!model) return;
    const painted = await api.post<Model>(`/models3d/${model.id}/palette`, { colours });
    setModel(painted);
    setSaid(painted.palette?.length ? 'Now in only your colours: the view and the files. “all its colours again” goes back.'
      : 'All its own colours again.');
  });

  const share = (fmt: string) => run('share', async () => {
    if (!model) return;
    const response = await api.raw(`/models3d/${model.id}/file.${fmt}`);
    if (!response.ok) throw new Error(`The file didn't come (${response.status}).`);
    const name = `${model.title.replace(/[^\w -]+/g, '').trim() || 'model'}.${fmt}`;
    const file = new File([await response.blob()], name, { type: MEDIA[fmt] });
    try {
      await navigator.share({ files: [file], title: model.title });
    } catch (error) {
      if ((error as Error).name !== 'AbortError') throw error;        // they closed the share sheet
    }
  });

  const duplicate = () => run('copy', async () => {
    if (!model) return;
    const made = await api.post<Model>(`/models3d/${model.id}/copy`, { title: '' });
    setOpenId(made.id);
    setModel(made);
    setSaid(`This is a copy. “${model.title}” stays as it was.`);
  });

  const rename = () => run('change', async () => {
    if (!model) return;
    const title = window.prompt('New name for this model', model.title)?.trim();
    if (!title || title === model.title) return;
    const named = await api.post<Model>(`/models3d/${model.id}/rename`, { title });
    setModel(named);
    void loadModels();
  });

  const undo = () => run('undo', async () => {
    if (!model) return;
    const back = await api.post<Model>(`/models3d/${model.id}/undo`);
    setModel(back);
    setSaid(back.undone ? `Undid “${back.undone}”.` : 'Went back a version.');
  });

  const save = () => run('save', async () => {
    if (!model) return;
    const saved = await api.post<{ folder: string; files: string[] }>(`/models3d/${model.id}/save`, {});
    setSaid(`Saved on the PC in ${saved.folder}.`);
  });

  const remove = async () => {
    if (!model || !window.confirm(`Delete the 3D model “${model.title}” and its earlier versions?`)) return;
    try {
      await api.del(`/models3d/${model.id}`);
      setOpenId(null);
      void loadModels();
    } catch (error) {
      fail(error);
    }
  };

  const problemAt = (...forms: (typeof busy)[]) => problem && forms.includes(tried)
    && <div className="control__help control__help--warn" role="alert">{problem}</div>;

  // -- one model ------------------------------------------------------------------------------
  if (openId && model) {
    return (
      <>
        <div className="panel__section" ref={top}>
          <button className="mini-action" onClick={() => open(null)}>‹ all models</button>
          <div className="checklist__head">
            <span className="checklist__title">{model.title}</span>
            <span className="checklist__count">{model.parts} parts</span>
          </div>
          <Viewer id={model.id} updated={model.updated} title={model.title}
                  look={model.spec.works ? 'down' : model.spec.words || model.spec.flat ? 'front' : 'round'} />
          <div className="control__help">
            {size(model.size_cm)} (wide × tall × deep) · {model.triangles.toLocaleString()} triangles.
            Drag to turn it, pinch or scroll to zoom.
          </div>
          {model.floating.length > 0 && (
            <div className="control__help control__help--warn">
              {model.floating.slice(0, 4).join(', ')} {model.floating.length === 1 ? 'doesn’t' : 'don’t'} touch the
              rest: a 3D printer would print {model.floating.length === 1 ? 'it' : 'them'} loose. Say what to fix below.
            </div>
          )}
        </div>
        <div className="panel__section">
          <div className="control__help">
            {model.can_change ? `You can change ${model.can_change}.`
              : 'Change it in words, e.g. “make the fins red” or “make it twice as tall”.'}
          </div>
          <div className="checklist__add">
            <input className="text-input" placeholder="What to change" value={change} aria-label="What to change"
                   disabled={!!busy} onChange={(event) => setChange(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter' && change.trim()) void reshape(); }} />
            <button className="btn" disabled={!change.trim() || !!busy} onClick={() => void reshape()}>
              {busy === 'change' ? 'Changing…' : 'Change'}
            </button>
          </div>
          <div className="checklist__add">
            <input className="text-input" inputMode="decimal" value={height} disabled={!!busy}
                   placeholder={model.spec.works ? `Longest side in cm (now ${Math.max(...model.size_cm)})` : `Height in cm (now ${model.size_cm[1]})`}
                   aria-label={`Exact ${model.spec.works ? 'length of the longest side' : 'height'} in centimetres, for printing`}
                   onChange={(event) => setHeight(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter' && resizeOk) void resize(); }} />
            <button className="btn" disabled={!resizeOk || !!busy} onClick={() => void resize()}>
              {busy === 'resize' ? 'Sizing…' : model.spec.works ? 'Set size' : 'Set height'}
            </button>
          </div>
          <div className="checklist__actions">
            <button className="mini-action" disabled={!model.versions || !!busy} onClick={() => void undo()}>
              {busy === 'undo' ? 'Undoing…' : 'undo last change'}
            </button>
            {model.spec.works ? (
              <>
                <button className="mini-action" disabled={!!busy} onClick={() => void reshape('looser')}>looser</button>
                <button className="mini-action" disabled={!!busy} onClick={() => void reshape('tighter')}>tighter</button>
              </>
            ) : (
              <>
                <button className="mini-action" disabled={!!busy} onClick={() => void scale(2)}>twice as big</button>
                <button className="mini-action" disabled={!!busy} onClick={() => void scale(0.5)}>half the size</button>
              </>
            )}
            <button className="mini-action" disabled={!!busy} onClick={() => void duplicate()}>
              {busy === 'copy' ? 'Copying…' : 'make a copy'}
            </button>
            <button className="mini-action" disabled={!!busy} onClick={() => void rename()}>rename</button>
          </div>
          {said && <div className="control__help" role="status">{said}</div>}
          {problem && <div className="control__help control__help--warn" role="alert">{problem}</div>}
        </div>
        <div className="panel__section">
          <div className="control__help">Download</div>
          <div className="model3d__files">
            {FORMATS.map((f) => (
              <a key={f.fmt} className="btn model3d__file" href={`/api/models3d/${model.id}/file.${f.fmt}`} download>
                <span>{f.label}</span><span className="model3d__what">{f.what}</span>
              </a>
            ))}
          </div>
          <div className="checklist__actions">
            <button className="mini-action" disabled={!!busy} onClick={() => void save()}>
              {busy === 'save' ? 'Saving…' : 'save them all in Documents on the PC'}
            </button>
            {canShareFiles && ['3mf', 'stl'].map((fmt) => (
              <button key={fmt} className="mini-action" disabled={!!busy} onClick={() => void share(fmt)}>
                {busy === 'share' ? 'Getting it…' : `share the ${fmt.toUpperCase()} to an app`}
              </button>
            ))}
          </div>
        </div>
        {model.printing && (
          <div className="panel__section">
            <div className="panel__section-title">Printing it</div>
            <div className="control__help">{model.printing}</div>
            <div className="checklist__actions">
              {model.fits === 'no' && model.fit_cm && (
                <button className="mini-action" disabled={!!busy} onClick={() => void fitPrinter()}>
                  make it fit my printer ({model.fit_cm} cm)
                </button>
              )}
              {model.fits === 'no' && !model.spec.works && (
                <a className="mini-action" href={`/api/models3d/${model.id}/file.3mf?split=true`} download>
                  or download it in pieces that fit (3MF)
                </a>
              )}
              {model.palette?.length ? (
                <button className="mini-action" disabled={!!busy} onClick={() => void paint(['all'])}>all its colours again</button>
              ) : works?.filaments?.length ? (
                <button className="mini-action" disabled={!!busy} onClick={() => void paint([])}>
                  {busy === 'colours' ? 'Painting…' : 'in my colours'}
                </button>
              ) : null}
            </div>
            <div className="control__help">
              {model.printed ? `Printed ${model.printed} time${model.printed === 1 ? '' : 's'}. ` : ''}I printed it, and it…
            </div>
            <div className="checklist__actions">
              {PRINTED.map(([how, label]) => (
                <button key={how} className="mini-action" disabled={!!busy} onClick={() => void logPrint(how)}>{label}</button>
              ))}
            </div>
          </div>
        )}
        <details className="panel__section">
          <summary className="control__help">What it’s made of</summary>
          {model.spec.parts.map((part, index) => (
            <div className="model3d__part" key={index}>
              <span className="model3d__swatch" style={{ background: part.color }} aria-hidden="true" />
              <span>{part.name}</span>
              <span className="checklist__count">{part.shape}</span>
            </div>
          ))}
        </details>
        <div className="panel__section checklist__actions">
          <button className="mini-action" onClick={() => void remove()}>delete model</button>
        </div>
      </>
    );
  }

  // -- the list -------------------------------------------------------------------------------
  return (
    <>
      <FileOnThisPc />
      <div className="panel__section">
        <div className="control__help">
          Ask for a toy, a word or a thing and JARVIS builds it, ready to 3D print. Toys look like toys, not like
          the real animal or person, and are one solid piece; the ones under “Make something that moves” really move.
        </div>
        <div className="checklist__add">
          <input className="text-input" placeholder="e.g. a blue dragon" value={wanted}
                 aria-label="What to make in 3D" disabled={!!busy}
                 onChange={(event) => setWanted(event.target.value)}
                 onKeyDown={(event) => { if (event.key === 'Enter' && wanted.trim()) void make(); }} />
          <button className="btn" disabled={!wanted.trim() || !!busy} onClick={() => void make()}>
            {busy === 'make' ? 'Designing…' : 'Make'}
          </button>
        </div>
        {busy === 'make' && <div className="control__help" role="status">Toys take a few seconds; something
          new to JARVIS can take up to a minute.</div>}
        {problemAt('make')}
      </div>
      {works && (
        <div className="panel__section">
          <div className="panel__section-title">Make something that works</div>
          <div className="control__help">
            {HOW_IT_PRINTS[moving.thing] ?? 'It prints in one go with the moving parts already in place: nothing to put together.'}
          </div>
          <div className="model3d__choices">
            {choose('thing', 'What to make', THINGS)}
            {moving.thing === 'flexi' && choose('animal', 'Which animal', works.animals.map((name) => [name, named(name)]))}
            {moving.thing === 'fidget spinner' && choose('arms', 'Arms', [['2', '2 arms'], ['3', '3 arms'], ['4', '4 arms'],
              ['5', '5 arms'], ['6', '6 arms'], ['3b', '3 arms, for a 608 bearing']])}
            {moving.thing === 'phone stand' && choose('size', 'For', [['phone', 'for a phone'], ['tablet', 'for a tablet']])}
            {moving.thing === 'cable clip' && choose('cables', 'How many cables', CABLES)}
            {moving.thing === 'cable clip' && choose('thick', 'How thick the cables are', THICK)}
            {choose('color', 'Colour', [['', 'Usual colour'], ...COLOURS.map((name) => [name, named(name)])])}
          </div>
          {moving.thing === 'fidget board' && (
            <>
              <div className="model3d__fidgets">
                {works.fidgets.map((f) => {
                  const count = moving.items.filter((id) => id === f.id).length;
                  return (
                    <div key={f.id} className={`model3d__fidget${count ? ' model3d__fidget--on' : ''}`}>
                      <span>{named(f.does)}</span>
                      <button className="btn" aria-label={`One less: ${f.does}`} disabled={!count || !!busy}
                              onClick={() => more(f.id, -1)}>−</button>
                      <span className="model3d__count" aria-label={`${count} on the board`}>{count}</span>
                      <button className="btn" aria-label={`One more: ${f.does}`} disabled={room + f.room > works.room || !!busy}
                              onClick={() => more(f.id, 1)}>+</button>
                    </div>
                  );
                })}
              </div>
              <div className="control__help">{room} of {works.room} squares used. A square left over gets bumps or a groove.</div>
              <input className="text-input model3d__name" placeholder="A name on it (optional)" value={moving.words} maxLength={20}
                     aria-label="A name on the board" disabled={!!busy}
                     onChange={(event) => setMoving({ ...moving, words: event.target.value })} />
            </>
          )}
          <button className="btn model3d__go" disabled={!worksOk || !!busy} onClick={() => void makeWorks()}>
            {busy === 'works' ? 'Making…' : 'Make it'}
          </button>
          {problemAt('works', 'gap')}
          <details>
            <summary className="control__help">Your printer’s gap: {works.gap_mm} mm</summary>
            <div className="control__help">
              {works.printer?.bed_mm
                ? `Your printer: ${works.printer.name || 'a'} ${works.printer.bed_mm.filter((n) => n).join(' × ')} mm bed. Every model says whether it fits.`
                : 'Tell JARVIS your printer (“my printer is a Bambu A1 mini” or “my print bed is 220 by 220”) and every model says whether it fits.'}
            </div>
            <div className="control__help">
              The space left around moving parts. Print the fit test, find the smallest number that turns freely, and put it here.
            </div>
            <div className="checklist__add">
              <input className="text-input" inputMode="decimal" placeholder="e.g. 0.3" value={gap} disabled={!!busy}
                     aria-label="Your printer's gap in millimetres" onChange={(event) => setGap(event.target.value)} />
              <button className="btn" disabled={!gapOk || !!busy} onClick={() => void saveGap()}>
                {busy === 'gap' ? 'Saving…' : 'Use it'}
              </button>
            </div>
            {said && <div className="control__help" role="status">{said}</div>}
          </details>
        </div>
      )}
      <div className="panel__section">
        <div className="panel__section-title">Make a word</div>
        <div className="checklist__add">
          <input className="text-input" placeholder="A name or a word" value={word.text} maxLength={60}
                 aria-label="The word to make in 3D" disabled={!!busy}
                 onChange={(event) => setWord({ ...word, text: event.target.value })}
                 onKeyDown={(event) => { if (event.key === 'Enter' && word.text.trim()) void makeWord(); }} />
          <button className="btn" disabled={!word.text.trim() || !!busy} onClick={() => void makeWord()}>
            {busy === 'word' ? 'Making…' : 'Make'}
          </button>
        </div>
        <div className="model3d__choices">
          {pick('kind', 'What kind', KINDS)}
          {word.kind === 'keychain' && pick('shape', 'Keychain shape', TAGS)}
          {pick('font', 'Letters', LETTERS)}
          {pick('color', 'Colour', [['', 'Usual colour'], ['rainbow', 'Rainbow'],
            ...COLOURS.map((name) => [name, named(name)])])}
        </div>
        {problemAt('word')}
      </div>
      <div className="panel__section">
        {!['make', 'works', 'gap', 'word'].includes(tried) && problemAt(tried)}
        {models === null && !problem && <div className="control__help">Loading…</div>}
        {models?.length === 0 && <div className="control__help">No 3D models yet.</div>}
        <div className="model3d__grid">
          {models?.map((m) => (
            <button key={m.id} className="model3d__card" onClick={() => open(m.id)}>
              <img src={`/api/models3d/${m.id}/picture.png?v=${encodeURIComponent(m.updated)}`} alt="" loading="lazy" />
              <span className="checklist__title">{m.title}</span>
              <span className="checklist__count">{size(m.size_cm)}</span>
            </button>
          ))}
        </div>
      </div>
    </>
  );
}

// -- the viewer -----------------------------------------------------------------------------------

const VERTEX = `
attribute vec3 aPos;
attribute vec3 aNormal;
uniform mat4 uMatrix;
varying vec3 vNormal;
void main() {
  vNormal = aNormal;
  gl_Position = uMatrix * vec4(aPos, 1.0);
}`;

const FRAGMENT = `
precision mediump float;
uniform vec3 uColour;
uniform vec3 uLight;
uniform float uFlat;
varying vec3 vNormal;
void main() {
  vec3 n = normalize(vNormal);
  float key = max(dot(n, uLight), 0.0);
  float fill = max(dot(n, -uLight), 0.0) * 0.18;
  float light = mix(0.38 + 0.62 * key + fill, 1.0, uFlat);
  gl_FragColor = vec4(uColour * light, 1.0);
}`;

const FOV = 0.75;

type Look = 'round' | 'front' | 'down';

function Viewer({ id, updated, title, look, source }: {
  id: string; updated: string; title: string; look: Look;
  /** 3.0 (66): a file from this PC, read in the browser, instead of one of JARVIS's own models. */
  source?: () => Promise<Mesh>;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [trouble, setTrouble] = useState('');

  useEffect(() => {
    const element = canvas.current;
    if (!element) return undefined;
    setTrouble('');
    const gl = element.getContext('webgl', { antialias: true });
    if (!gl) {
      setTrouble('This browser can’t show 3D here, so this is a picture of it.');
      return undefined;
    }
    let mesh: Mesh | null = null;
    let gone = false;
    let stopFrames: (() => void) | null = null;
    const buffers: WebGLBuffer[] = [];
    const drawn: { colour: [number, number, number]; position: WebGLBuffer; normal: WebGLBuffer; count: number }[] = [];
    let grid: { buffer: WebGLBuffer; count: number } | null = null;

    // -- the program ------------------------------------------------------------------------------
    const shader = (type: number, source: string) => {
      const made = gl.createShader(type)!;
      gl.shaderSource(made, source);
      gl.compileShader(made);
      return made;
    };
    const program = gl.createProgram()!;
    gl.attachShader(program, shader(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      setTrouble('This browser can’t show 3D here, so this is a picture of it.');
      return undefined;
    }
    const aPos = gl.getAttribLocation(program, 'aPos');
    const aNormal = gl.getAttribLocation(program, 'aNormal');
    const uMatrix = gl.getUniformLocation(program, 'uMatrix');
    const uColour = gl.getUniformLocation(program, 'uColour');
    const uLight = gl.getUniformLocation(program, 'uLight');
    const uFlat = gl.getUniformLocation(program, 'uFlat');
    const upload = (data: Float32Array) => {
      const buffer = gl.createBuffer()!;
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      buffers.push(buffer);
      return buffer;
    };

    // -- the camera -------------------------------------------------------------------------------
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
    // A toy turns all the way round; a word or a plate sways, so it can be read (it has no back worth seeing), and
    // so does a fidget board, seen from above.
    const sways = look !== 'round';
    const start = { yaw: sways ? 0.35 : 0.6, pitch: look === 'down' ? 0.95 : look === 'front' ? 0.16 : 0.38, zoom: 1, spinning: !still, spun: 0 };
    const view = { ...start };
    const pointers = new Map<number, { x: number; y: number }>();
    let pinch = 0;
    let last = performance.now();

    const draw = () => {
      if (!mesh || gone) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = Math.max(1, Math.round(element.clientWidth * dpr));
      const height = Math.max(1, Math.round(element.clientHeight * dpr));
      if (element.width !== width || element.height !== height) {
        element.width = width;
        element.height = height;
      }
      gl.viewport(0, 0, width, height);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      const aspect = width / height;
      const middle = [0, 1, 2].map((k) => (mesh!.min[k] + mesh!.max[k]) / 2);
      const distance = fitDistance(mesh.min, mesh.max, FOV, aspect) * view.zoom;
      const eye = orbitEye(middle, distance, view.yaw, view.pitch);
      const matrix = multiply(perspective(FOV, aspect, distance / 100, distance * 10), lookAt(eye, middle));
      // The light comes from over the viewer's shoulder, wherever they turn it.
      const toEye = [eye[0] - middle[0], eye[1] - middle[1], eye[2] - middle[2]];
      const length = Math.hypot(toEye[0], toEye[1] + distance * 0.8, toEye[2]) || 1;
      gl.useProgram(program);
      gl.uniformMatrix4fv(uMatrix, false, matrix);
      gl.uniform3f(uLight, toEye[0] / length, (toEye[1] + distance * 0.8) / length, toEye[2] / length);
      gl.uniform1f(uFlat, 0);
      for (const part of drawn) {
        gl.uniform3f(uColour, part.colour[0], part.colour[1], part.colour[2]);
        gl.bindBuffer(gl.ARRAY_BUFFER, part.position);
        gl.enableVertexAttribArray(aPos);
        gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, part.normal);
        gl.enableVertexAttribArray(aNormal);
        gl.vertexAttribPointer(aNormal, 3, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.TRIANGLES, 0, part.count);
      }
      if (grid) {
        gl.uniform1f(uFlat, 1);
        gl.uniform3f(uColour, 0.32, 0.45, 0.55);
        gl.disableVertexAttribArray(aNormal);
        gl.vertexAttrib3f(aNormal, 0, 1, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, grid.buffer);
        gl.enableVertexAttribArray(aPos);
        gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.LINES, 0, grid.count);
      }
    };

    // Frames only while it spins or something changed (browsers pause them in hidden tabs).
    const halt = () => { stopFrames?.(); stopFrames = null; };
    const tick = (now: number) => {
      if (gone) return;
      if (view.spinning) {
        view.spun += Math.max(0, Math.min(now - last, 100)) * 0.00035;
        view.yaw = sways ? start.yaw * Math.cos(view.spun * 2) : start.yaw + view.spun;
      }
      last = now;
      draw();
      if (!view.spinning) halt();
    };
    const redraw = () => {
      if (stopFrames) return;
      last = performance.now();
      stopFrames = onFrame(tick);
    };

    const down = (event: PointerEvent) => {
      view.spinning = false;
      element.setPointerCapture(event.pointerId);
      pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = Math.hypot(a.x - b.x, a.y - b.y);
      }
    };
    const move = (event: PointerEvent) => {
      const before = pointers.get(event.pointerId);
      if (!before) return;
      const now = { x: event.clientX, y: event.clientY };
      pointers.set(event.pointerId, now);
      if (pointers.size === 1) {
        view.yaw -= (now.x - before.x) * 0.01;
        view.pitch = Math.min(1.5, Math.max(-0.6, view.pitch + (now.y - before.y) * 0.01));
      } else if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const apart = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch > 0 && apart > 0) view.zoom = Math.min(4, Math.max(0.25, view.zoom * (pinch / apart)));
        pinch = apart;
      }
      redraw();
    };
    const up = (event: PointerEvent) => {
      pointers.delete(event.pointerId);
      pinch = 0;
    };
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      view.spinning = false;
      view.zoom = Math.min(4, Math.max(0.25, view.zoom * Math.exp(event.deltaY * 0.0012)));
      redraw();
    };
    const reset = () => {
      Object.assign(view, start);
      redraw();
    };
    const lost = (event: Event) => {
      event.preventDefault();
      gone = true;
      setTrouble('The 3D view stopped (the graphics card was reset), so this is a picture of it.');
    };
    element.addEventListener('pointerdown', down);
    element.addEventListener('pointermove', move);
    element.addEventListener('pointerup', up);
    element.addEventListener('pointercancel', up);
    element.addEventListener('wheel', wheel, { passive: false });
    element.addEventListener('dblclick', reset);
    element.addEventListener('webglcontextlost', lost);
    const resized = new ResizeObserver(() => redraw());
    resized.observe(element);

    // -- the model's own GLB ----------------------------------------------------------------------
    void (async () => {
      try {
        let loaded: Mesh;
        if (source) {
          loaded = await source();
        } else {
          const response = await api.raw(`/models3d/${id}/file.glb?inline=true`);
          if (!response.ok) throw new Error(`The model file didn’t come (${response.status}).`);
          loaded = readGlb(await response.arrayBuffer());
        }
        if (gone) return;
        for (const part of loaded.parts) {
          drawn.push({ colour: part.colour, position: upload(part.positions), normal: upload(part.normals),
                       count: part.positions.length / 3 });
        }
        // A ground grid, one line every 10 cm (or 1 m for big things), under the model.
        const span = Math.max(loaded.max[0] - loaded.min[0], loaded.max[2] - loaded.min[2]);
        const step = span > 4 ? 1 : span > 0.8 ? 0.1 : 0.05;
        const reach = Math.ceil((span * 0.75) / step) * step;
        const lines: number[] = [];
        const cx = (loaded.min[0] + loaded.max[0]) / 2, cz = (loaded.min[2] + loaded.max[2]) / 2, y = loaded.min[1];
        for (let d = -reach; d <= reach + 1e-9; d += step) {
          lines.push(cx + d, y, cz - reach, cx + d, y, cz + reach, cx - reach, y, cz + d, cx + reach, y, cz + d);
        }
        grid = { buffer: upload(new Float32Array(lines)), count: lines.length / 3 };
        mesh = loaded;
        redraw();
      } catch (error) {
        if (!gone) setTrouble(source ? (error as Error).message : `${(error as Error).message} Here's a picture of it instead.`);
      }
    })();

    return () => {
      gone = true;
      halt();
      resized.disconnect();
      element.removeEventListener('pointerdown', down);
      element.removeEventListener('pointermove', move);
      element.removeEventListener('pointerup', up);
      element.removeEventListener('pointercancel', up);
      element.removeEventListener('wheel', wheel);
      element.removeEventListener('dblclick', reset);
      element.removeEventListener('webglcontextlost', lost);
      for (const buffer of buffers) gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    };
  }, [id, updated, look]);

  if (trouble && source) return <div className="control__help control__help--bad" role="status">{trouble}</div>;
  if (trouble) {
    return (
      <>
        <img className="model3d__view" src={`/api/models3d/${id}/picture.png?v=${encodeURIComponent(updated)}`}
             alt={`A picture of the 3D model ${title}`} />
        <div className="control__help">{trouble}</div>
      </>
    );
  }
  return <canvas ref={canvas} className="model3d__view" role="img"
                 aria-label={`The 3D model ${title}: drag to turn it, pinch or scroll to zoom`} />;
}

// -- 3.0 (the owner's list 66): any 3D file from this PC ------------------------------------------------------------

/** Pick or drop an STL, OBJ or GLB file and turn it round in the same viewer. The file is read here in the
 *  browser: it isn't sent to JARVIS or anywhere else, and nothing is saved. */
function FileOnThisPc() {
  const [file, setFile] = useState<File | null>(null);
  const [facts, setFacts] = useState('');
  const [over, setOver] = useState(false);
  const pick = (chosen: File | undefined | null) => {
    if (!chosen) return;
    setFacts('');
    setFile(chosen);
  };
  const source = useCallback(async () => {
    if (!file) throw new Error('No file.');
    const mesh = readModelFile(file.name, await file.arrayBuffer());
    const mm = (k: number) => Math.round((mesh.max[k] - mesh.min[k]) * 1000);
    const stl = file.name.toLowerCase().endsWith('.stl');
    setFacts(`${mesh.triangles.toLocaleString()} triangles` + (stl
      ? ` · ${mm(0)} × ${mm(1)} × ${mm(2)} mm (wide × tall × deep, taking the file as millimetres)`
      : ` · ${(mesh.max[0] - mesh.min[0]).toPrecision(3)} × ${(mesh.max[1] - mesh.min[1]).toPrecision(3)} × `
        + `${(mesh.max[2] - mesh.min[2]).toPrecision(3)} in the file’s own units`));
    return mesh;
  }, [file]);
  return (
    <div className={`panel__section model3d__drop${over ? ' is-over' : ''}`}
         onDragOver={(event) => { event.preventDefault(); setOver(true); }}
         onDragLeave={() => setOver(false)}
         onDrop={(event) => { event.preventDefault(); setOver(false); pick(event.dataTransfer.files?.[0]); }}>
      <div className="panel__section-title">Look at a 3D file</div>
      <div className="control__help">
        Drop an STL, OBJ or GLB file here, or pick one. It&rsquo;s read here on this screen and isn&rsquo;t sent anywhere.
      </div>
      <label className="mini-action model3d__pick">
        Pick a file…
        <input type="file" accept=".stl,.obj,.glb" hidden onChange={(event) => pick(event.target.files?.[0])} />
      </label>
      {file && (
        <>
          <div className="checklist__head"><span className="checklist__title">{file.name}</span></div>
          <Viewer id={`file:${file.name}:${file.size}:${file.lastModified}`} updated={String(file.lastModified)}
                  title={file.name} look="round" source={source} />
          {facts && <div className="control__help">{facts}. Drag to turn it, pinch or scroll to zoom.</div>}
        </>
      )}
    </div>
  );
}
