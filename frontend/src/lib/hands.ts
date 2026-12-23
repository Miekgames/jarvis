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
  detectForVideo(video: HTMLVideoElement, now: number): { landmarks?: Landmark[][] };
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

export async function handTracker(): Promise<Hands> {
  keepLocal();
  const vision = await import('@mediapipe/tasks-vision');
  const files = { wasmLoaderPath, wasmBinaryPath };
  const options = (delegate: 'GPU' | 'CPU') => ({
    baseOptions: { modelAssetPath: modelPath, delegate },
    runningMode: 'VIDEO' as const,
    numHands: 1,
    minHandDetectionConfidence: 0.6,
    minHandPresenceConfidence: 0.6,
    minTrackingConfidence: 0.5,
  });
  try {
    return await vision.HandLandmarker.createFromOptions(files, options('GPU'));
  } catch {
    return await vision.HandLandmarker.createFromOptions(files, options('CPU'));   // no usable graphics card
  }
}

