// Notifications on this device (Web Push): the switch in Settings, the subscription the server keeps,
// and telling the server when the page is hidden, so that challenges and moves in slow games reach
// people whose site is closed or in the background. Permission is asked only when they switch it on.

import { api } from './net.js';
import { app } from './state.js';
import { lang } from './i18n.js';

const READY_TIMEOUT = 8000;

export const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const standalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

// 'ok', 'insecure' (no HTTPS), 'ios' (Safari before the site is on the home screen) or 'unsupported'.
export function pushSupport() {
  if (!window.isSecureContext) return 'insecure';
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    return isIOS() && !standalone() ? 'ios' : 'unsupported';
  }
  return 'ok';
}

function registration() {
  return Promise.race([navigator.serviceWorker.ready,
    new Promise((_, reject) => setTimeout(() => reject(new Error('service worker')), READY_TIMEOUT))]);
}

function keyBytes(b64) {
  const raw = atob(b64.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (b64.length % 4)) % 4));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

function sameKey(sub, key) {
  const have = sub.options && sub.options.applicationServerKey;
  if (!have) return true;   // the browser does not say: trust it
  const bytes = new Uint8Array(have);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

async function subscription(create) {
  const reg = await registration();
  let sub = await reg.pushManager.getSubscription();
  if (!create && !sub) return null;
  const { publicKey } = await api('GET', '/api/push/key');
  const key = keyBytes(publicKey);
  if (sub && !sameKey(sub, key)) {   // the server has a new key (say, a fresh database)
    await sub.unsubscribe();
    sub = null;
  }
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await api('POST', '/api/push/subscription', { endpoint: sub.endpoint, lang: lang() });
  return sub;
}

// 'on', 'off', 'blocked', or what pushSupport() says.
export async function pushState() {
  const support = pushSupport();
  if (support !== 'ok') return support;
  if (Notification.permission === 'denied') return 'blocked';
  if (Notification.permission !== 'granted') return 'off';
  const reg = await registration();
  return (await reg.pushManager.getSubscription()) ? 'on' : 'off';
}

// Call from a tap: browsers allow the permission question only then.
export async function enablePush() {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') return permission === 'denied' ? 'blocked' : 'off';
  await subscription(true);
  return 'on';
}

export async function disablePush() {
  if (pushSupport() !== 'ok') return;
  const reg = await registration();
  const sub = await reg.pushManager.getSubscription();
  if (!sub) return;
  await api('DELETE', '/api/push/subscription', { endpoint: sub.endpoint }).catch(() => {});
  await sub.unsubscribe().catch(() => {});
}

export const testPush = () => api('POST', '/api/push/test', {});

function closeNotifications() {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.getRegistration()
    .then((reg) => (reg && reg.getNotifications ? reg.getNotifications() : []))
    .then((list) => list.forEach((n) => n.close()))
    .catch(() => {});
}

// On start: tell the server whether the page is visible, open what a tapped notification points to,
// and renew the server's copy of the subscription (it may have lost it, or the language changed).
export function initPush(socket) {
  const report = () => socket.send({ t: 'visibility', hidden: document.visibilityState === 'hidden' });
  socket.onOpen(() => { if (document.visibilityState === 'hidden') report(); });
  document.addEventListener('visibilitychange', () => {
    if (socket.open) report();
    if (document.visibilityState === 'visible') closeNotifications();
  });
  closeNotifications();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.addEventListener('message', (event) => {
      const msg = event.data;
      if (msg && msg.t === 'open' && typeof msg.url === 'string' && msg.url.startsWith('/#/')) location.hash = msg.url.slice(1);
    });
  }
  if (app.me && pushSupport() === 'ok' && Notification.permission === 'granted') subscription(false).catch(() => {});
}
