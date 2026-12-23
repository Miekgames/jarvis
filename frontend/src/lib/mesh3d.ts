/**
 * The maths behind the 3D model viewer, kept pure so node can check it (mesh3d.test.cjs):
 * reading the GLB files JARVIS writes (services/models3d.py), and an orbit camera.
 *
 * Only what JARVIS's own GLB holds is read -- one mesh, one triangle-list primitive per
 * colour, float positions and normals -- and anything else is refused, not guessed at.
 */

export interface MeshPart {
  /** sRGB, 0..1 (the file stores linear colour; it's converted back here). */
  colour: [number, number, number];
  positions: Float32Array;
  normals: Float32Array;
}

export interface Mesh {
  parts: MeshPart[];
  min: [number, number, number];
  max: [number, number, number];
  triangles: number;
}

const GLTF = 0x46546c67;
const JSON_CHUNK = 0x4e4f534a;
const BIN_CHUNK = 0x004e4942;
const FLOAT = 5126;

interface Accessor { bufferView: number; byteOffset?: number; componentType: number; count: number; type: string }
interface View { byteOffset?: number; byteLength: number }
interface Primitive { attributes: Record<string, number>; material?: number; mode?: number; indices?: number }
interface Gltf {
  accessors: Accessor[];
  bufferViews: View[];
  meshes: { primitives: Primitive[] }[];
  materials?: { pbrMetallicRoughness?: { baseColorFactor?: number[] } }[];
}

function toSrgb(linear: number): number {
  const c = Math.min(Math.max(linear, 0), 1);
  return c <= 0.0031308 ? c * 12.92 : 1.055 * Math.pow(c, 1 / 2.4) - 0.055;
}

/** The mesh in a GLB file, or an Error saying why it can't be shown. */
export function readGlb(buffer: ArrayBuffer): Mesh {
  const head = new DataView(buffer);
  if (buffer.byteLength < 20 || head.getUint32(0, true) !== GLTF || head.getUint32(4, true) !== 2) {
    throw new Error('That isn’t a glTF 2 binary file.');
  }
  const jsonLength = head.getUint32(12, true);
  if (head.getUint32(16, true) !== JSON_CHUNK || 20 + jsonLength + 8 > buffer.byteLength) {
    throw new Error('The model file is cut short.');
  }
  const doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, jsonLength))) as Gltf;
  const binStart = 20 + jsonLength;
  const binLength = head.getUint32(binStart, true);
  if (head.getUint32(binStart + 4, true) !== BIN_CHUNK || binStart + 8 + binLength > buffer.byteLength) {
    throw new Error('The model file has no geometry.');
  }
  const bin = binStart + 8;

  const floats = (index: number, size: number): Float32Array => {
    const accessor = doc.accessors[index];
    if (!accessor || accessor.componentType !== FLOAT || accessor.type !== `VEC${size}`) {
      throw new Error('The model file stores its shape in a way this viewer doesn’t read.');
    }
    const view = doc.bufferViews[accessor.bufferView];
    const start = bin + (view.byteOffset ?? 0) + (accessor.byteOffset ?? 0);
    const length = accessor.count * size * 4;
    if (start + length > bin + binLength) throw new Error('The model file is cut short.');
    return new Float32Array(buffer.slice(start, start + length));
  };

  const min: [number, number, number] = [Infinity, Infinity, Infinity];
  const max: [number, number, number] = [-Infinity, -Infinity, -Infinity];
  const parts: MeshPart[] = [];
  let triangles = 0;
  for (const primitive of doc.meshes?.[0]?.primitives ?? []) {
    if ((primitive.mode ?? 4) !== 4 || primitive.indices !== undefined) {
      throw new Error('The model file stores its shape in a way this viewer doesn’t read.');
    }
    const positions = floats(primitive.attributes.POSITION, 3);
    const normals = floats(primitive.attributes.NORMAL, 3);
    if (normals.length !== positions.length) throw new Error('The model file doesn’t add up.');
    for (let i = 0; i < positions.length; i += 3) {
      for (let k = 0; k < 3; k += 1) {
        min[k] = Math.min(min[k], positions[i + k]);
        max[k] = Math.max(max[k], positions[i + k]);
      }
    }
    const factor = doc.materials?.[primitive.material ?? -1]?.pbrMetallicRoughness?.baseColorFactor ?? [0.6, 0.6, 0.6];
    parts.push({ colour: [toSrgb(factor[0]), toSrgb(factor[1]), toSrgb(factor[2])], positions, normals });
    triangles += positions.length / 9;
  }
  if (!parts.length) throw new Error('The model file is empty.');
  return { parts, min, max, triangles };
}

// -- an orbit camera --------------------------------------------------------------------------

export type Mat4 = Float32Array;

export function perspective(fovY: number, aspect: number, near: number, far: number): Mat4 {
  const f = 1 / Math.tan(fovY / 2);
  const out = new Float32Array(16);
  out[0] = f / aspect;
  out[5] = f;
  out[10] = (far + near) / (near - far);
  out[11] = -1;
  out[14] = (2 * far * near) / (near - far);
  return out;
}

/** Where the camera is: `distance` from `target`, turned `yaw` about up and raised `pitch`. */
export function orbitEye(target: number[], distance: number, yaw: number, pitch: number): [number, number, number] {
  return [
    target[0] + distance * Math.cos(pitch) * Math.sin(yaw),
    target[1] + distance * Math.sin(pitch),
    target[2] + distance * Math.cos(pitch) * Math.cos(yaw),
  ];
}

export function lookAt(eye: number[], target: number[]): Mat4 {
  let zx = eye[0] - target[0], zy = eye[1] - target[1], zz = eye[2] - target[2];
  let length = Math.hypot(zx, zy, zz) || 1;
  zx /= length; zy /= length; zz /= length;
  // x = up × z, with up = +y
  let xx = zz, xy = 0, xz = -zx;
  length = Math.hypot(xx, xy, xz) || 1;
  xx /= length; xy /= length; xz /= length;
  const yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
  const out = new Float32Array(16);
  out[0] = xx; out[4] = xy; out[8] = xz;
  out[1] = yx; out[5] = yy; out[9] = yz;
  out[2] = zx; out[6] = zy; out[10] = zz;
  out[12] = -(xx * eye[0] + xy * eye[1] + xz * eye[2]);
  out[13] = -(yx * eye[0] + yy * eye[1] + yz * eye[2]);
  out[14] = -(zx * eye[0] + zy * eye[1] + zz * eye[2]);
  out[15] = 1;
  return out;
}

/** a × b, column-major (WebGL's order). */
export function multiply(a: Mat4, b: Mat4): Mat4 {
  const out = new Float32Array(16);
  for (let col = 0; col < 4; col += 1) {
    for (let row = 0; row < 4; row += 1) {
      let sum = 0;
      for (let k = 0; k < 4; k += 1) sum += a[k * 4 + row] * b[col * 4 + k];
      out[col * 4 + row] = sum;
    }
  }
  return out;
}

/** A point through a matrix, divided by w: where it lands on screen, -1..1. */
export function project(m: Mat4, p: number[]): [number, number, number] {
  const x = m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12];
  const y = m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13];
  const z = m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14];
  const w = m[3] * p[0] + m[7] * p[1] + m[11] * p[2] + m[15];
  return [x / w, y / w, z / w];
}

/** How far back the camera stands for the whole model to fit, with a margin. */
export function fitDistance(min: number[], max: number[], fovY: number, aspect: number): number {
  const radius = Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) / 2 || 1;
  const fov = Math.min(fovY, 2 * Math.atan(Math.tan(fovY / 2) * aspect));
  return (radius / Math.sin(fov / 2)) * 1.08;
}

// -- 3.0 (the owner's list 66): any STL, OBJ or GLB from the PC, read here in the browser ------------------------

/** The colour a file with no colours of its own is drawn in. */
export const FILE_COLOUR: [number, number, number] = [0.62, 0.8, 0.93];
/** Files bigger than this aren't opened: the browser would run out of room drawing them. */
export const MOST_BYTES = 150 * 1024 * 1024;

function bounds(positions: Float32Array): { min: [number, number, number]; max: [number, number, number] } {
  const min: [number, number, number] = [Infinity, Infinity, Infinity];
  const max: [number, number, number] = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < positions.length; i += 3) {
    for (let k = 0; k < 3; k += 1) {
      if (positions[i + k] < min[k]) min[k] = positions[i + k];
      if (positions[i + k] > max[k]) max[k] = positions[i + k];
    }
  }
  return { min, max };
}

/** Flat normals from the triangles themselves (files' own normals are often missing or wrong). */
function faceNormals(positions: Float32Array): Float32Array {
  const normals = new Float32Array(positions.length);
  for (let i = 0; i < positions.length; i += 9) {
    const ax = positions[i + 3] - positions[i], ay = positions[i + 4] - positions[i + 1], az = positions[i + 5] - positions[i + 2];
    const bx = positions[i + 6] - positions[i], by = positions[i + 7] - positions[i + 1], bz = positions[i + 8] - positions[i + 2];
    let nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
    const length = Math.hypot(nx, ny, nz) || 1;
    nx /= length; ny /= length; nz /= length;
    for (let v = 0; v < 3; v += 1) normals.set([nx, ny, nz], i + v * 3);
  }
  return normals;
}

function asMesh(positions: Float32Array): Mesh {
  if (!positions.length) throw new Error('That file has no triangles in it.');
  const { min, max } = bounds(positions);
  return { parts: [{ colour: FILE_COLOUR, positions, normals: faceNormals(positions) }], min, max,
           triangles: positions.length / 9 };
}

/** An STL file, binary or text. STL stands Z up in millimetres; this turns it Y up, in metres like the viewer. */
export function readStl(buffer: ArrayBuffer): Mesh {
  const view = new DataView(buffer);
  const count = buffer.byteLength >= 84 ? view.getUint32(80, true) : -1;
  const binary = count >= 0 && 84 + count * 50 === buffer.byteLength;
  const out: number[] = [];
  const put = (x: number, y: number, z: number) => out.push(x / 1000, z / 1000, -y / 1000);
  if (binary) {
    for (let t = 0; t < count; t += 1) {
      const at = 84 + t * 50 + 12;
      for (let v = 0; v < 3; v += 1) {
        put(view.getFloat32(at + v * 12, true), view.getFloat32(at + v * 12 + 4, true), view.getFloat32(at + v * 12 + 8, true));
      }
    }
  } else {
    const text = new TextDecoder().decode(new Uint8Array(buffer));
    if (!/^\s*solid\b/i.test(text) || !/\bvertex\b/i.test(text)) throw new Error('That isn’t an STL file JARVIS can read.');
    const vertex = /vertex\s+(\S+)\s+(\S+)\s+(\S+)/gi;
    let found: RegExpExecArray | null;
    while ((found = vertex.exec(text))) put(Number(found[1]), Number(found[2]), Number(found[3]));
    if (out.some((n) => !Number.isFinite(n))) throw new Error('That STL file has numbers JARVIS can’t read.');
    out.length -= out.length % 9;
  }
  return asMesh(new Float32Array(out));
}

/** An OBJ file's faces (any size of polygon, cut into triangles), as written: OBJ is usually Y up already. */
export function readObj(text: string): Mesh {
  const points: number[][] = [];
  const out: number[] = [];
  for (const line of text.split(/\r?\n/)) {
    const words = line.trim().split(/\s+/);
    if (words[0] === 'v' && words.length >= 4) {
      points.push([Number(words[1]), Number(words[2]), Number(words[3])]);
    } else if (words[0] === 'f' && words.length >= 4) {
      const corners = words.slice(1).map((w) => {
        const index = parseInt(w.split('/')[0], 10);
        return points[index < 0 ? points.length + index : index - 1];
      });
      if (corners.some((c) => !c)) throw new Error('That OBJ file points at corners it doesn’t have.');
      for (let k = 1; k + 1 < corners.length; k += 1) out.push(...corners[0], ...corners[k], ...corners[k + 1]);
    }
  }
  if (out.some((n) => !Number.isFinite(n))) throw new Error('That OBJ file has numbers JARVIS can’t read.');
  return asMesh(new Float32Array(out));
}

/** A 3D file by its name: .stl, .obj or .glb. */
export function readModelFile(name: string, buffer: ArrayBuffer): Mesh {
  if (buffer.byteLength > MOST_BYTES) throw new Error('That file is too big to show here (over 150 MB).');
  const kind = name.toLowerCase().split('.').pop();
  if (kind === 'stl') return readStl(buffer);
  if (kind === 'obj') return readObj(new TextDecoder().decode(new Uint8Array(buffer)));
  if (kind === 'glb') return readGlb(buffer);
  throw new Error('JARVIS can show STL, OBJ and GLB files.');
}
