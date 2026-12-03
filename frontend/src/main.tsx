import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import App from './App';
import { registerServiceWorker } from './lib/push';
import './styles/global.css';

const container = document.getElementById('root');
if (!container) throw new Error('Root element missing from index.html');

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// Notifications on the phone and a quick start, where the browser allows a
// service worker (https or this PC).
void registerServiceWorker();
