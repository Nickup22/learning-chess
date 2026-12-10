// Announcements: one full screen, once, for people whose account is older than the announcement.

import { icon } from './icons.js';
import { lang, tr } from './i18n.js';
import { api } from './net.js';
import { app } from './state.js';
import { h } from './ui.js';

let shown = null;   // {id, el}

function textOf(item) {
  const t = item.texts || {};
  return t[lang()] || t.en || t.sr || t.ru || '';
}

// Called when the list changes and after every page change. Does nothing while a game fills the screen.
export function showPending() {
  const list = (app.announcements || []).filter((a) => !a.expiresAt || a.expiresAt > Date.now());
  if (shown && !list.some((a) => a.id === shown.id)) { shown.el.remove(); shown = null; }
  if (shown || !app.me || document.body.classList.contains('immersive')) return;
  const item = list[0];
  if (!item) return;
  const warn = item.level === 'warning';
  const done = () => {
    app.announcements = (app.announcements || []).filter((a) => a.id !== item.id);
    el.remove();
    shown = null;
    api('POST', `/api/announcements/${item.id}/seen`, {}).catch(() => {});
    showPending();
  };
  const el = h('div', { class: 'announce-overlay', role: 'dialog', 'aria-modal': 'true' },
    h('div', { class: 'announce-card' },
      h('div', { class: 'announce-icon ' + (warn ? 'warn' : '') }, icon(warn ? 'alert' : 'info')),
      h('h2', {}, warn ? tr('Важно') : tr('Объявление')),
      h('p', { class: 'announce-text' }, textOf(item)),
      h('button', { class: 'btn btn-primary btn-big btn-block', type: 'button', onclick: done }, tr('Понятно'))));
  document.body.appendChild(el);
  shown = { id: item.id, el };
}
