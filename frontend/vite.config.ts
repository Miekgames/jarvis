import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const BACKEND = process.env.JARVIS_BACKEND ?? 'http://127.0.0.1:8000';

/**
 * 3.0: MediaPipe (the virtual desk's hand tracking) reports how it's used to Google once a minute. JARVIS's camera
 * stays on the PC, so that address is taken out of it as it's built: there is nowhere for a report to go.
 * (components/VirtualDesk.tsx also refuses the request, in case a new MediaPipe moves it.)
 */
const MEDIAPIPE_LOG = 'https://odml.pa.googleapis.com/v1/log';
const noMediapipeReports = {
  name: 'jarvis-no-mediapipe-reports',
  enforce: 'pre' as const,
  transform(code: string, id: string) {
    if (!id.includes('@mediapipe') || !code.includes(MEDIAPIPE_LOG)) return null;
    return { code: code.split(MEDIAPIPE_LOG).join('data:,'), map: null };
  },
};

export default defineConfig({
  plugins: [react(), noMediapipeReports],
  // Served through the plugins above when developing too (a pre-bundled copy would skip them).
  optimizeDeps: { exclude: ['@mediapipe/tasks-vision'] },
  server: {
    port: 3000,
    strictPort: true,
    host: '127.0.0.1',
    proxy: {
      // Same-origin in dev, so cookies and the websocket behave exactly as
      // they will in a built single-process deployment.
      '/api': { target: BACKEND, changeOrigin: true, ws: true },
    },
  },
  preview: { port: 3000, strictPort: true },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
});
