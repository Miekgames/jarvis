import { useCallback, useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../../lib/api';
import { fitDistance, lookAt, Mesh, multiply, orbitEye, perspective, readGlb } from '../../lib/mesh3d';
import { useStore } from '../../state/store';

/**
 * 3D models (2.0.2): simple models JARVIS designs from a sentence, built from shapes.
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
interface Model extends Summary { spec: { title: string; parts: Part[] }; triangles: number; undone?: string }

const FORMATS: { fmt: string; label: string; what: string }[] = [
  { fmt: 'stl', label: 'STL', what: '3D printing (mm)' },
  { fmt: 'obj', label: 'OBJ', what: 'Blender, games (with colours)' },
  { fmt: 'glb', label: 'GLB', what: 'games, Blender, viewers' },
];

const size = (cm: number[]) => cm.map((n) => `${n}`).join(' × ') + ' cm';

export function Models3DPanel() {
  const version = useStore((s) => s.models3dVersion);
  const focus = useStore((s) => s.models3dFocus);
  const [models, setModels] = useState<Summary[] | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [model, setModel] = useState<Model | null>(null);
  const [wanted, setWanted] = useState('');
  const [change, setChange] = useState('');
  const [height, setHeight] = useState('');
  const [busy, setBusy] = useState<'' | 'make' | 'change' | 'undo' | 'save' | 'resize' | 'copy'>('');
  const [problem, setProblem] = useState('');
  const [said, setSaid] = useState('');

  const fail = (error: unknown) => setProblem(error instanceof ApiError ? error.message : (error as Error).message);

  useEffect(() => {
    if (focus) setOpenId(focus.id);
  }, [focus]);

  const loadModels = useCallback(async () => {
    try {
      setModels((await api.get<{ models: Summary[] }>('/models3d')).models);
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
    setSaid('');
    setProblem('');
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
  });

  const reshape = () => run('change', async () => {
    if (!model) return;
    const changed = await api.post<Model>(`/models3d/${model.id}/change`, { change: change.trim() });
    setChange('');
    setModel(changed);
    setSaid('Changed. “Undo” goes back.');
  });

  const tallCm = Number(height.replace(',', '.'));
  const resizeOk = Number.isFinite(tallCm) && tallCm > 0 && tallCm <= 50000;
  const resize = () => run('resize', async () => {
    if (!model || !resizeOk) return;
    const sized = await api.post<Model>(`/models3d/${model.id}/resize`, { cm: tallCm, measure: 'height' });
    setHeight('');
    setModel(sized);
    setSaid(`Now ${tallCm} cm tall, everything scaled evenly. “Undo” goes back.`);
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

  const problemLine = problem && (
    <div className="panel__section"><div className="control__help control__help--warn">{problem}</div></div>
  );

  // -- one model ------------------------------------------------------------------------------
  if (openId && model) {
    return (
      <>
        <div className="panel__section">
          <button className="mini-action" onClick={() => setOpenId(null)}>‹ all models</button>
          <div className="checklist__head">
            <span className="checklist__title">{model.title}</span>
            <span className="checklist__count">{model.parts} parts</span>
          </div>
          <Viewer id={model.id} updated={model.updated} title={model.title} />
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
          <div className="control__help">Change it in words, e.g. “make the fins red” or “make it twice as tall”.</div>
          <div className="checklist__add">
            <input className="text-input" placeholder="What to change" value={change} aria-label="What to change"
                   disabled={!!busy} onChange={(event) => setChange(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter' && change.trim()) void reshape(); }} />
            <button className="btn" disabled={!change.trim() || !!busy} onClick={() => void reshape()}>
              {busy === 'change' ? 'Changing…' : 'Change'}
            </button>
          </div>
          <div className="checklist__add">
            <input className="text-input" inputMode="decimal" placeholder={`Height in cm (now ${model.size_cm[1]})`}
                   value={height} aria-label="Exact height in centimetres, for printing" disabled={!!busy}
                   onChange={(event) => setHeight(event.target.value)}
                   onKeyDown={(event) => { if (event.key === 'Enter' && resizeOk) void resize(); }} />
            <button className="btn" disabled={!resizeOk || !!busy} onClick={() => void resize()}>
              {busy === 'resize' ? 'Sizing…' : 'Set height'}
            </button>
          </div>
          <div className="checklist__actions">
            <button className="mini-action" disabled={!model.versions || !!busy} onClick={() => void undo()}>
              {busy === 'undo' ? 'Undoing…' : 'undo last change'}
            </button>
            <button className="mini-action" disabled={!!busy} onClick={() => void duplicate()}>
              {busy === 'copy' ? 'Copying…' : 'make a copy'}
            </button>
            <button className="mini-action" disabled={!!busy} onClick={() => void rename()}>rename</button>
          </div>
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
              {busy === 'save' ? 'Saving…' : 'save all three in Documents on the PC'}
            </button>
          </div>
          {said && <div className="control__help" role="status">{said}</div>}
        </div>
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
        {problemLine}
      </>
    );
  }

  // -- the list -------------------------------------------------------------------------------
  return (
    <>
      <div className="panel__section">
        <div className="control__help">
          Say what to make and JARVIS builds it from simple shapes: good for props, toys and printable things;
          not realistic faces or animals.
        </div>
        <div className="checklist__add">
          <input className="text-input" placeholder="What to make, e.g. a rocket" value={wanted}
                 aria-label="What to make in 3D" disabled={!!busy}
                 onChange={(event) => setWanted(event.target.value)}
                 onKeyDown={(event) => { if (event.key === 'Enter' && wanted.trim()) void make(); }} />
          <button className="btn" disabled={!wanted.trim() || !!busy} onClick={() => void make()}>
            {busy === 'make' ? 'Designing…' : 'Make'}
          </button>
        </div>
        {busy === 'make' && <div className="control__help" role="status">JARVIS’s AI is designing it; this
          usually takes 10 to 60 seconds.</div>}
      </div>
      <div className="panel__section">
        {models === null && !problem && <div className="control__help">Loading…</div>}
        {models?.length === 0 && <div className="control__help">No 3D models yet.</div>}
        <div className="model3d__grid">
          {models?.map((m) => (
            <button key={m.id} className="model3d__card" onClick={() => setOpenId(m.id)}>
              <img src={`/api/models3d/${m.id}/picture.png?v=${encodeURIComponent(m.updated)}`} alt="" loading="lazy" />
              <span className="checklist__title">{m.title}</span>
              <span className="checklist__count">{size(m.size_cm)}</span>
            </button>
          ))}
        </div>
      </div>
      {problemLine}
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

function Viewer({ id, updated, title }: { id: string; updated: string; title: string }) {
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
    let frame = 0;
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
    const view = { yaw: 0.6, pitch: 0.38, zoom: 1, spinning: !still };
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
    const tick = (now: number) => {
      frame = 0;
      if (gone) return;
      if (view.spinning) view.yaw += Math.min(now - last, 100) * 0.00035;
      last = now;
      draw();
      if (view.spinning) frame = requestAnimationFrame(tick);
    };
    const redraw = () => {
      if (!frame) frame = requestAnimationFrame((now) => { last = now; tick(now); });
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
      Object.assign(view, { yaw: 0.6, pitch: 0.38, zoom: 1, spinning: !still });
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
        const response = await api.raw(`/models3d/${id}/file.glb?inline=true`);
        if (!response.ok) throw new Error(`The model file didn’t come (${response.status}).`);
        const loaded = readGlb(await response.arrayBuffer());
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
        if (!gone) setTrouble(`${(error as Error).message} Here's a picture of it instead.`);
      }
    })();

    return () => {
      gone = true;
      if (frame) cancelAnimationFrame(frame);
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
  }, [id, updated]);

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
