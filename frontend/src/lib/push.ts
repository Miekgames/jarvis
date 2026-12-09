/**
 * Notifications on this device (web push) and the service worker behind them.
 *
 * The browser only allows these on a secure address: https (Tailscale's, from
 * "set up https for my phone") or this PC itself. On an iPhone, JARVIS also
 * has to be added to the home screen and opened from there. When it can't
 * work, the reason is said rather than a button that does nothing.
 */
import { api } from './api';

export interface PushState {
  supported: boolean;
  reason: string;
  subscribed: boolean;
}

function standalone(): boolean {
  return window.matchMedia('(display-mode: standalone)').matches
    || (navigator as unknown as { standalone?: boolean }).standalone === true;
}

const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent);

/** Registered once at start-up, where the browser allows it. */
export async function registerServiceWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return null;
  try {
    return await navigator.serviceWorker.register('/sw.js');
  } catch {
    return null;
  }
}

async function registration(): Promise<ServiceWorkerRegistration | null> {
  return (await navigator.serviceWorker.getRegistration()) ?? (await registerServiceWorker());
}

export async function pushState(): Promise<PushState> {
  const off = (reason: string): PushState => ({ supported: false, reason, subscribed: false });
  if ((window as any).JarvisNative) {
    return off('In the JARVIS iPhone app, important notifications show as banners while the app is open. '
      + 'Notifications while it\'s closed need Apple\'s push service, which needs a paid Apple developer account.');
  }
  if (!window.isSecureContext) {
    return off('This page is on a plain http address, so the browser won\'t allow notifications. Ask JARVIS to '
      + '“set up https for my phone” and open the address it gives.');
  }
  if (isIOS() && !standalone()) {
    return off('On an iPhone, add JARVIS to your home screen first (Share → Add to Home Screen), then open it '
      + 'from there and turn notifications on.');
  }
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    return off('This browser doesn\'t support notifications from web apps.');
  }
  if (Notification.permission === 'denied') {
    return off('Notifications are blocked for JARVIS in this browser\'s settings. Allow them there first.');
  }
  const reg = await registration();
  if (!reg) return off('The browser wouldn\'t start JARVIS\'s background worker, so notifications can\'t arrive.');
  return { supported: true, reason: '', subscribed: !!(await reg.pushManager.getSubscription()) };
}

function keyBytes(base64url: string): ArrayBuffer {
  const padded = (base64url + '='.repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(padded);
  const bytes = new Uint8Array(new ArrayBuffer(binary.length));
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

function deviceLabel(): string {
  const ua = navigator.userAgent;
  if (/iphone/i.test(ua)) return 'iPhone';
  if (/ipad/i.test(ua)) return 'iPad';
  if (/android/i.test(ua)) return 'Android phone';
  if (/windows/i.test(ua)) return 'Windows PC';
  if (/mac os/i.test(ua)) return 'Mac';
  return 'a browser';
}

/** Ask, subscribe, and tell JARVIS. Returns '' when it worked, else why not. */
export async function turnOn(): Promise<string> {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    return permission === 'denied' ? 'Notifications are blocked for JARVIS in this browser\'s settings.'
      : 'Notifications weren\'t allowed.';
  }
  const reg = await registration();
  if (!reg) return 'The browser wouldn\'t start JARVIS\'s background worker.';
  const { key } = await api.get<{ key: string }>('/push/key');
  const subscription = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  await api.post('/push/subscribe', { subscription: subscription.toJSON(), label: deviceLabel() });
  return '';
}

export async function turnOff(): Promise<void> {
  const reg = await registration();
  const subscription = reg ? await reg.pushManager.getSubscription() : null;
  if (!subscription) return;
  await api.post('/push/unsubscribe', { endpoint: subscription.endpoint });
  await subscription.unsubscribe();
}

export async function sendTest(): Promise<{ ok: boolean; sent: number }> {
  return api.post<{ ok: boolean; sent: number }>('/push/test');
}
