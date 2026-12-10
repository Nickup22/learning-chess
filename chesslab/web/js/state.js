import { tr } from './i18n.js';
// Shared client state: the signed-in user, the socket and the user's settings.

const DEFAULTS = {
  sound: true,
  theme: 'forest',          // board colors
  pieces: 'soft',           // piece set (pieces.js)
  coords: true,
  legalDots: true,
  animation: 200,           // ms; 0 = off
  autoQueen: false,
  confirmResign: true,
  premoves: true,           // choose a move while the opponent thinks; it plays when the turn comes
  assistEval: false,        // eval bar in games against bots
  assistReview: true,       // classify my moves right after I play them (games against bots)
};

const KEY = 'chesslab.settings';
let values = { ...DEFAULTS };
try {
  values = { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') };
} catch { /* private mode */ }
const listeners = new Set();

export const settings = {
  get: (key) => values[key],
  set(key, value) {
    values[key] = value;
    try { localStorage.setItem(KEY, JSON.stringify(values)); } catch { /* ignore */ }
    for (const fn of listeners) fn(key, value);
  },
  on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
};

export const BOARD_THEMES = {
  forest: { name: tr('Лес'), light: '#ebe7d0', dark: '#78985a' },
  wood: { name: tr('Дерево'), light: '#efd9b5', dark: '#b58863' },
  sea: { name: tr('Море'), light: '#dfe8ee', dark: '#7c9db5' },
  dusk: { name: tr('Сумерки'), light: '#d9d2e9', dark: '#8a79b0' },
  stone: { name: tr('Камень'), light: '#d6d4cf', dark: '#8c8a85' },
};

export const app = {
  me: null,          // the signed-in user (from /api/me and welcome)
  socket: null,
  engine: null,      // the server's analysis engine name
  installPrompt: null,
  navDepth: null,    // depth of the current page in this tab's history (0 = where the tab started)
  clientVersion: null, // fingerprint of the site's files when this page loaded (from welcome)
  announcements: [], // notices the person has not seen yet (announce.js)
  stale: false,      // the server has newer files: reload at the next page change
};
