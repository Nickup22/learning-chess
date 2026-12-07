// DOM helpers and small widgets. All text goes through textContent: user content is never parsed as HTML.

import { icon } from './icons.js';
import { app } from './state.js';

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else if (key === 'style' && typeof value === 'object') Object.assign(el.style, value);
    else if (key === 'value') el.value = value;
    else if (key === 'checked') el.checked = !!value;
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

export function fill(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

export function add(el, ...children) {
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) append(el, child);
    else if (child instanceof Node) el.appendChild(child);
    else el.appendChild(document.createTextNode(String(child)));
  }
}

// A button with an optional icon. kind: primary | secondary | ghost | danger
export function button(label, onclick, { kind = 'secondary', iconName = null, cls = '', title = null, disabled = false } = {}) {
  return h('button', { class: `btn btn-${kind} ${cls}`, onclick, title, disabled, type: 'button' },
    iconName ? icon(iconName) : null, label ? h('span', {}, label) : null);
}

export function toast(text, { kind = 'info', timeout = 3500, actions = [], iconName = null } = {}) {
  const box = document.getElementById('toasts');
  const el = h('div', { class: 'toast ' + kind, role: 'status' },
    iconName ? icon(iconName) : null,
    h('div', { class: 'toast-text' }, text));
  if (actions.length) {
    el.appendChild(h('div', { class: 'toast-actions' }, actions.map(([label, fn, cls]) =>
      h('button', { class: 'btn btn-small ' + (cls || 'btn-secondary'), onclick: (e) => { e.stopPropagation(); el.remove(); fn(); } }, label))));
  }
  el.addEventListener('click', () => el.remove());
  box.appendChild(el);
  if (timeout) setTimeout(() => el.remove(), timeout);
  return el;
}

const openSheets = new Set();

// Close every open sheet (on navigation: a sheet belongs to the page that opened it).
export function closeAllSheets() {
  for (const close of [...openSheets]) close();
}

// Bottom sheet on phones, centered dialog on wide screens. Returns close().
export function sheet(title, body, buttons = [], { onclose = null, cls = '' } = {}) {
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    openSheets.delete(close);
    overlay.classList.add('closing');
    setTimeout(() => overlay.remove(), 160);
    if (onclose) onclose();
  };
  const overlay = h('div', { class: 'sheet-overlay' },
    h('div', { class: 'sheet ' + cls, role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'sheet-grip' }),
      title ? h('div', { class: 'sheet-head' }, h('h3', {}, title),
        h('button', { class: 'icon-btn', onclick: close, 'aria-label': 'Закрыть' }, icon('close'))) : null,
      h('div', { class: 'sheet-body' }, body),
      buttons.length ? h('div', { class: 'sheet-buttons' }, buttons.map(([label, fn, kind]) =>
        h('button', { class: `btn btn-${kind || 'secondary'}`, type: 'button',
          onclick: async () => { if ((await fn()) !== false) close(); } }, label))) : null));
  overlay.addEventListener('pointerdown', (e) => { if (e.target === overlay) close(); });
  document.body.appendChild(overlay);
  openSheets.add(close);
  return close;
}

export function confirmSheet(title, text, okLabel, kind = 'danger') {
  return new Promise((resolve) => {
    let answered = false;
    sheet(title, h('p', { class: 'muted' }, text), [
      ['Отмена', () => { answered = true; resolve(false); }, 'secondary'],
      [okLabel, () => { answered = true; resolve(true); }, kind],
    ], { onclose: () => { if (!answered) resolve(false); } });
  });
}

export function segmented(options, value, onchange, { cls = '' } = {}) {
  const el = h('div', { class: 'segmented ' + cls, role: 'radiogroup' });
  const render = () => fill(el, options.map(([val, label]) =>
    h('button', { type: 'button', class: val === value ? 'on' : '', role: 'radio', 'aria-checked': String(val === value),
      onclick: () => { value = val; render(); onchange(val); } }, label)));
  render();
  return el;
}

export function toggle(label, checked, onchange, hint = null) {
  const input = h('input', { type: 'checkbox', checked, onchange: () => onchange(input.checked) });
  return h('label', { class: 'toggle' }, h('span', { class: 'toggle-text' }, label, hint ? h('small', {}, hint) : null),
    input, h('span', { class: 'toggle-track' }, h('span', { class: 'toggle-thumb' })));
}

export function formatClock(ms) {
  if (ms === null || ms === undefined) return '∞';
  ms = Math.max(0, ms);
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60), s = total % 60;
  if (ms < 10000) return `${m}:${String(s).padStart(2, '0')}.${Math.floor((ms % 1000) / 100)}`;
  if (m >= 60) return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function formatScore(score) {
  if (!score) return '0.0';
  if (score.mate !== undefined && score.mate !== null) {
    if (score.mate === 0) return '#';
    return (score.mate > 0 ? 'M' : '-M') + Math.abs(score.mate);
  }
  const v = (score.cp || 0) / 100;
  return (v > 0 ? '+' : '') + v.toFixed(1);
}

// White's winning chances (0..100) for an eval from White's point of view.
export function winPercent(score) {
  if (!score) return 50;
  let cp;
  if (score.mate !== undefined && score.mate !== null) {
    if (score.mate === 0) cp = score.winner === 'black' ? -1000 : 1000;
    else cp = score.mate > 0 ? 1000 : -1000;
  } else cp = Math.max(-1000, Math.min(1000, score.cp || 0));
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1);
}

export const PERF_NAMES = {
  bullet: 'Пуля', blitz: 'Блиц', rapid: 'Рапид', classical: 'Классика', correspondence: 'Без часов', puzzle: 'Задачи',
};
export const PERF_ICONS = {
  bullet: 'bullet', blitz: 'bolt', rapid: 'clock', classical: 'hourglass', correspondence: 'infinity', puzzle: 'puzzle',
};

export const STATUS_TEXT = {
  started: 'Партия идёт', aborted: 'Партия прервана', mate: 'Мат', resign: 'Сдача', stalemate: 'Пат',
  timeout: 'Время вышло', draw: 'Ничья по соглашению', repetition: 'Троекратное повторение',
  fifty: 'Правило 50 ходов', insufficient: 'Недостаточно материала', imported: 'Импортированная партия',
};

export function resultText(game) {
  if (game.status === 'aborted') return 'Партия прервана';
  const what = STATUS_TEXT[game.status] || game.status;
  if (game.winner === 'white') return `${what} · победили белые`;
  if (game.winner === 'black') return `${what} · победили чёрные`;
  if (game.result === '1/2-1/2') return `${what} · ничья`;
  return what;
}

export function userLink(name, extra = {}) {
  return h('a', { class: 'user-link', href: `#/@/${encodeURIComponent(name)}`, ...extra }, name);
}

export function avatar(name, { bot = false, size = '' } = {}) {
  const letter = (name || '?').slice(0, 1).toUpperCase();
  let hash = 0;
  for (const ch of name || '') hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const hue = hash % 360;
  return h('span', { class: `avatar ${size} ${bot ? 'bot' : ''}`, style: { '--hue': hue }, 'aria-hidden': 'true' },
    bot ? icon('bot') : letter);
}

export function profileChip(profile) {
  return profile ? h('span', { class: 'chip chip-profile' }, profile.name) : null;
}

export function playerName(p, { link = true } = {}) {
  if (!p) return h('span', {}, '?');
  return h('span', { class: 'player-name' },
    p.title ? h('span', { class: 'title-badge' }, p.title) : null,
    link && p.id ? userLink(p.name) : h('span', {}, p.name),
    p.rating ? h('span', { class: 'rating' }, `${p.rating}${p.provisional ? '?' : ''}`) : null,
    profileChip(p.profile));
}

export function timeAgo(ms) {
  const s = Math.floor((Date.now() - ms) / 1000);
  if (s < 60) return 'только что';
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`;
  if (s < 86400 * 7) return `${Math.floor(s / 86400)} дн назад`;
  return new Date(ms).toLocaleDateString('ru-RU');
}

export function tcLabel(tc) {
  return tc ? tc.name : 'без часов';
}

export function empty(iconName, title, text, action = null) {
  return h('div', { class: 'empty' }, h('div', { class: 'empty-icon' }, icon(iconName)), h('h3', {}, title),
    text ? h('p', { class: 'muted' }, text) : null, action);
}

export function spinner(text = '') {
  return h('div', { class: 'loading' }, h('span', { class: 'spinner' }), text ? h('span', {}, text) : null);
}

export const TIME_CONTROLS = [
  ['1+0', 'Пуля'], ['2+1', 'Пуля'], ['3+0', 'Блиц'], ['3+2', 'Блиц'], ['5+0', 'Блиц'], ['5+3', 'Блиц'],
  ['10+0', 'Рапид'], ['15+10', 'Рапид'], ['30+0', 'Классика'],
];

export function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 10 || m100 >= 20)) return few;
  return many;
}

// Main sections, for the menu of full-screen pages.
export function navSheet() {
  const links = [
    ['#/', 'tab-play', 'Играть'], ['#/bots', 'bot', 'Игра с ботом'], ['#/puzzles', 'tab-puzzle', 'Задачи'],
    ['#/analysis', 'tab-analysis', 'Разбор и анализ'], ['#/arena', 'tab-arena', 'Арена движков'], ['#/tv', 'tv', 'Смотреть'],
    ['#/top', 'crown', 'Рейтинг'], ['#/messages', 'mail', 'Сообщения'],
    app.me ? [`#/@/${encodeURIComponent(app.me.name)}`, 'user', 'Мой профиль'] : ['#/login', 'user', 'Войти'],
    ['#/settings', 'settings', 'Настройки'],
  ];
  if (app.me && app.me.admin) links.push(['#/admin', 'shield', 'Сервер']);
  let close = null;
  close = sheet('Меню', h('div', { class: 'menu-grid' }, links.map(([href, ic, label]) =>
    h('a', { class: 'menu-tile', href, onclick: () => close() }, icon(ic), h('span', {}, label)))));
}

export function goBack() {
  // Only step back inside the app; a page opened directly goes home instead of leaving the site.
  if (app.navDepth > 0) history.back();
  else location.hash = '#/';
}

// Top bar of full-screen pages (game, review, puzzles): back, title, extra buttons, home and menu.
export function pageTop(title, extra = []) {
  const titleEl = h('div', { class: 'page-title' }, title);
  const el = h('div', { class: 'game-top' },
    h('button', { class: 'icon-btn', 'aria-label': 'Назад', onclick: goBack }, icon('back')),
    titleEl, extra,
    h('a', { class: 'icon-btn', href: '#/', 'aria-label': 'Домой' }, icon('home')),
    h('button', { class: 'icon-btn', 'aria-label': 'Меню', onclick: navSheet }, icon('menu')));
  el.setTitle = (text) => { titleEl.textContent = text; };
  return el;
}
