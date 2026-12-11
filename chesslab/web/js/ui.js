// DOM helpers and small widgets. All text goes through textContent: user content is never parsed as HTML.

import { icon } from './icons.js';
import { app } from './state.js';
import { LANGUAGES, lang, localeTag, setLanguage, tr } from './i18n.js';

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
        h('button', { class: 'icon-btn', onclick: close, 'aria-label': tr('Закрыть') }, icon('close'))) : null,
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
      [tr('Отмена'), () => { answered = true; resolve(false); }, 'secondary'],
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
  bullet: tr('Пуля'), blitz: tr('Блиц'), rapid: tr('Рапид'), classical: tr('Классика'), correspondence: tr('Заочные'), puzzle: tr('Задачи'),
};
export const PERF_ICONS = {
  bullet: 'bullet', blitz: 'bolt', rapid: 'clock', classical: 'hourglass', correspondence: 'mail', puzzle: 'puzzle',
};

export const STATUS_TEXT = {
  started: tr('Партия идёт'), aborted: tr('Партия прервана'), mate: tr('Мат'), resign: tr('Сдача'), stalemate: tr('Пат'),
  timeout: tr('Время вышло'), draw: tr('Ничья по соглашению'), repetition: tr('Троекратное повторение'),
  fifty: tr('Правило 50 ходов'), insufficient: tr('Недостаточно материала'), imported: tr('Импортированная партия'),
};

export function resultText(game) {
  if (game.status === 'aborted') return tr('Партия прервана');
  const what = STATUS_TEXT[game.status] || game.status;
  if (game.winner === 'white') return tr('{what} · победили белые', { what });
  if (game.winner === 'black') return tr('{what} · победили чёрные', { what });
  if (game.result === '1/2-1/2') return tr('{what} · ничья', { what });
  return what;
}

export function userLink(name, extra = {}) {
  return h('a', { class: 'user-link', href: `#/@/${encodeURIComponent(name)}`, ...extra }, name);
}

// Pictures people changed in this tab: the new version goes into the address so the browser does not
// show the old one from its cache.
const avatarVersions = new Map();
export function avatarChanged(name, version) { avatarVersions.set(name, version || Date.now()); }

// The letter on a colour from the name, with the person's picture over it when they uploaded one
// (the server answers a transparent dot otherwise, so the letter stays visible).
export function avatar(name, { bot = false, size = '' } = {}) {
  const letter = (name || '?').slice(0, 1).toUpperCase();
  let hash = 0;
  for (const ch of name || '') hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const hue = hash % 360;
  const el = h('span', { class: `avatar ${size} ${bot ? 'bot' : ''}`, style: { '--hue': hue }, 'aria-hidden': 'true' },
    bot ? icon('bot') : letter);
  if (name) {
    const v = avatarVersions.get(name);
    const img = h('img', { src: `/api/users/${encodeURIComponent(name)}/avatar${v ? `?v=${v}` : ''}`, alt: '', loading: 'lazy', decoding: 'async' });
    img.addEventListener('error', () => img.remove());
    el.append(img);
  }
  return el;
}

export function profileChip(profile) {
  return profile ? h('span', { class: 'chip chip-profile' }, tr(profile.name)) : null;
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
  if (s < 60) return tr('только что');
  if (s < 3600) return tr('{n} мин назад', { n: Math.floor(s / 60) });
  if (s < 86400) return tr('{n} ч назад', { n: Math.floor(s / 3600) });
  if (s < 86400 * 7) return tr('{n} дн назад', { n: Math.floor(s / 86400) });
  return new Date(ms).toLocaleDateString(localeTag());
}

// Correspondence (заочные) games: days per move. The server names them '3d'; lists of finished
// games only carry that name.
export const CORRESPONDENCE_DAYS = [1, 3, 7, 14];

export function tcDays(tc) {
  if (!tc) return 0;
  if (tc.days) return tc.days;
  const m = /^(\d+)d$/.exec(tc.name || '');
  return m ? Number(m[1]) : 0;
}

export function tcLabel(tc) {
  if (!tc) return tr('без часов');
  const days = tcDays(tc);
  return days ? tr('{n} дн./ход', { n: days }) : tc.name;
}

// Time left until a correspondence deadline, short: "2 дн 4 ч", "5 ч 10 мин", "12 мин".
export function timeLeft(ms) {
  const min = Math.floor(Math.max(0, ms) / 60000);
  const hours = Math.floor(min / 60), days = Math.floor(hours / 24);
  if (days >= 1) return tr('{d} дн {h} ч', { d: days, h: hours % 24 });
  if (hours >= 1) return tr('{h} ч {m} мин', { h: hours, m: min % 60 });
  if (min >= 1) return tr('{m} мин', { m: min });
  return tr('меньше минуты');
}

// "ход до 14 дек., 18:00 · осталось 2 дн 4 ч" for a deadline in ms since the epoch.
export function deadlineText(deadline, { left = true } = {}) {
  const when = new Date(deadline).toLocaleString(localeTag(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const text = tr('ход до {time}', { time: when });
  return left ? `${text} · ${tr('осталось {left}', { left: timeLeft(deadline - Date.now()) })}` : text;
}

export function empty(iconName, title, text, action = null) {
  return h('div', { class: 'empty' }, h('div', { class: 'empty-icon' }, icon(iconName)), h('h3', {}, title),
    text ? h('p', { class: 'muted' }, text) : null, action);
}

export function spinner(text = '') {
  return h('div', { class: 'loading' }, h('span', { class: 'spinner' }), text ? h('span', {}, text) : null);
}

export const TIME_CONTROLS = [
  ['1+0', tr('Пуля')], ['2+1', tr('Пуля')], ['3+0', tr('Блиц')], ['3+2', tr('Блиц')], ['5+0', tr('Блиц')], ['5+3', tr('Блиц')],
  ['10+0', tr('Рапид')], ['15+10', tr('Рапид')], ['30+0', tr('Классика')],
];

// The language as a sheet: picking one reloads the page in that language.
export function languageSheet() {
  sheet(tr('Язык'), null, LANGUAGES.map(([code, name]) =>
    [name, () => setLanguage(code), code === lang() ? 'primary' : 'secondary']));
}

// The language as a row of three choices, for menus and settings.
export function languageChoice() {
  return segmented(LANGUAGES, lang(), (code) => setLanguage(code));
}

// Main sections, for the menu of full-screen pages.
export function navSheet() {
  const links = [
    ['#/', 'tab-play', tr('Играть')], ['#/bots', 'bot', tr('Игра с ботом')], ['#/puzzles', 'tab-puzzle', tr('Задачи')],
    ['#/analysis', 'tab-analysis', tr('Разбор и анализ')], ['#/arena', 'tab-arena', tr('Арена движков')], ['#/tv', 'tv', tr('Смотреть')],
    ['#/top', 'crown', tr('Рейтинг')], ['#/messages', 'mail', tr('Сообщения')],
    app.me ? [`#/@/${encodeURIComponent(app.me.name)}`, 'user', tr('Мой профиль')] : ['#/login', 'user', tr('Войти')],
    ['#/settings', 'settings', tr('Настройки')],
  ];
  if (app.me && app.me.admin) links.push(['#/admin', 'shield', tr('Сервер')]);
  let close = null;
  close = sheet(tr('Меню'), h('div', { class: 'stack' }, h('div', { class: 'menu-grid' }, links.map(([href, ic, label]) =>
    h('a', { class: 'menu-tile', href, onclick: () => close() }, icon(ic), h('span', {}, label)))), languageChoice()));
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
    h('button', { class: 'icon-btn', 'aria-label': tr('Назад'), onclick: goBack }, icon('back')),
    titleEl, extra,
    h('a', { class: 'icon-btn', href: '#/', 'aria-label': tr('Домой') }, icon('home')),
    h('button', { class: 'icon-btn', 'aria-label': tr('Меню'), onclick: navSheet }, icon('menu')));
  el.setTitle = (text) => { titleEl.textContent = text; };
  return el;
}
