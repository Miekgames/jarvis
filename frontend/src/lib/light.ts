/**
 * 3.0 (the owner, 2026-12-23: "the hand tracking didnt really detect my hand that well"): a dim room makes a hand
 * hard to find. About once a second this checks how bright the camera's picture is; when it's dark, the hand tracker
 * is given a brightened copy instead. The picture on the screen isn't changed, and nothing leaves this screen.
 */
export const DIM = 80;            // the picture's average brightness (0..255) below which the tracker's copy is lifted
export const AIM = 120;           // lifted towards this
export const MOST = 2.4;          // never more than this many times brighter (past it, the camera's noise takes over)
const CHECK_MS = 1000;

/** How much brighter the tracker's copy should be, for a picture this bright on average. 1 = left as it is. */
export function gainFor(mean: number): number {
  if (!(mean >= 0) || mean >= DIM) return 1;
  return Math.round(Math.min(MOST, AIM / Math.max(mean, 8)) * 100) / 100;
}

/** For one camera loop: give it the video and the time, and it hands back what the tracker should look at. */
export function lightUp(): (video: HTMLVideoElement, now: number) => HTMLVideoElement | HTMLCanvasElement {
  const probe = document.createElement('canvas');
  probe.width = 32;
  probe.height = 18;
  const copy = document.createElement('canvas');
  let gain = 1;
  let checked = -Infinity;
  return (video, now) => {
    const w = video.videoWidth;
    const h = video.videoHeight;
    if (!w || !h) return video;
    if (now - checked >= CHECK_MS) {
      checked = now;
      try {
        const ctx = probe.getContext('2d', { willReadFrequently: true });
        if (ctx) {
          ctx.drawImage(video, 0, 0, probe.width, probe.height);
          const px = ctx.getImageData(0, 0, probe.width, probe.height).data;
          let sum = 0;
          for (let i = 0; i < px.length; i += 4) sum += 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
          gain = gainFor(sum / (px.length / 4));
        }
      } catch {
        gain = 1;
      }
    }
    if (gain <= 1) return video;
    if (copy.width !== w || copy.height !== h) {
      copy.width = w;
      copy.height = h;
    }
    const ctx = copy.getContext('2d');
    if (!ctx) return video;
    ctx.filter = `brightness(${gain}) contrast(1.15)`;
    ctx.drawImage(video, 0, 0, w, h);
    return copy;
  };
}
