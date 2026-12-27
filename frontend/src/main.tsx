import './lib/rebrand';            // first: a screen used as JARVIS keeps its saved choices (3.0)
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import App from './App';
import { ErrorBoundary } from './components/ErrorBoundary';
import { openFromNotifications } from './lib/notificationOpen';
import { registerServiceWorker } from './lib/push';
import './styles/global.css';
import './styles/widgets.css';

const container = document.getElementById('root');
if (!container) throw new Error('Root element missing from index.html');

createRoot(container).render(
  <StrictMode>
    <ErrorBoundary where="ORION">
      <App />
    </ErrorBoundary>
  </StrictMode>,
);

// Notifications on the phone and a quick start, where the browser allows a
// service worker (https or this PC).
void registerServiceWorker();
// A tap on a phone notification opens what it's about (3.0).
openFromNotifications();
