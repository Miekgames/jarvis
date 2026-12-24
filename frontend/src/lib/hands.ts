import wasmLoaderPath from '@mediapipe/tasks-vision/wasm/vision_wasm_internal.js?url';
import wasmBinaryPath from '@mediapipe/tasks-vision/wasm/vision_wasm_internal.wasm?url';
import modelPath from '../assets/models/hand_landmarker.task?url';

import type { Landmark } from './desk';

/**
 * 3.0: hand tracking for the virtual desk and camera mode's gestures -- MediaPipe Hands, run here in the browser from
 * JARVIS's own copy of its code and model. No picture or hand position leaves this screen, and MediaPipe's usage
 * reports to Google are switched off (vite.config.ts, and keepLocal below).
 */
export interface Hands {
  /** `landmarks`: 0..1 of the picture; `worldLandmarks`: the same points as a real-size 3D hand, for its shape. */
  detectForVideo(video: HTMLVideoElement | HTMLCanvasElement, now: number):
    { landmarks?: Landmark[][]; worldLandmarks?: Landmark[][] };
  close(): void;
}

/** MediaPipe's usage reports never leave the PC, even if a new MediaPipe moves the address the build takes out. */
export function keepLocal() {
  const page = window as any;
  if (page.__jarvisDeskLocal) return;
  page.__jarvisDeskLocal = true;
  const real = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (/^https?:\/\/(?:[a-z0-9-]+\.)*(?:odml\.pa\.googleapis\.com)(?:[/:?#]|$)/i.test(url)) {
      return Promise.reject(new TypeError('JARVIS keeps the virtual desk on this PC.'));
    }
    return real(input, init);
  };
}

/** How sure the tracker must be. 3.0 (the owner, 2026-12-23: "the hand tracking didnt really detect my hand that
 *  well"): lower than MediaPipe's own 0.5, so a hand in a dim room, further off or side on is still found and kept.
 *  A wrong find does no harm: a gesture, or a closed hand on the desk, has to be held before anything happens. */
export const FIND = 0.4;           // a new hand in the picture
export const KEEP = 0.4;           // still a hand
export const FOLLOW = 0.4;         // follow it on from the last look, rather than searching the whole picture again

export async function handTracker(most = 1): Promise<Hands> {
  keepLocal();
  const vision = await import('@mediapipe/tasks-vision');
  const files = { wasmLoaderPath, wasmBinaryPath };
  const options = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: { modelAssetPath: modelPath, delegate },
    runningMode: 'VIDEO' as const,
    numHands: most,
    minHandDetectionConfidence: FIND,
    minHandPresenceConfidence: KEEP,
    minTrackingConfidence: FOLLOW,
  });
  try {
    return await vision.HandLandmarker.createFromOptions(files, options('GPU'));
  } catch {
    return await vision.HandLandmarker.createFromOptions(files, options('CPU'));   // no usable graphics card
  }
}

