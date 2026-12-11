// ChessLab web client: app shell, router and global notifications.

import { icon } from './icons.js';
import { api, Socket } from './net.js';
import { sound, unlockAudio } from './sound.js';
import { app } from './state.js';
import { avatar, closeAllSheets, fill, goBack, h, languageSheet, sheet, tcDays, tcLabel, toast } from './ui.js';
import { applyDocumentLanguage, lang, tr } from './i18n.js';
import { showPending } from './announce.js';
import { disablePush, initPush } from './push.js';

const TABS = [
  ['#/', 'tab-play', tr('Играть'), /^#\/($|bots|game|c\/)/],
  ['#/puzzles', 'tab-puzzle', tr('Задачи'), /^#\/puzzles/],
  ['#/analysis', 'tab-analysis', tr('Разбор'), /^#\/analysis/],
  ['#/arena', 'tab-arena', tr('Арена'), /^#\/arena/],
  ['#/more', 'tab-more', tr('Ещё'), /^#\/(more|@|settings|admin|tv|top|messages|chat|login|register|developers|support|forgot|reset)/],
];

const ROUTES = [
  [/^#\/?$/, () => import('./pages/home.js')],
  [/^#\/bots$/, () => import('./pages/bots.js')],
  [/^#\/game\/([\w-]+)$/, () => import('./pages/game.js')],
  [/^#\/analysis(?:\/([\w-]+))?$/, () => import('./pages/analysis.js')],
  [/^#\/puzzles(?:\/(mistakes))?$/, () => import('./pages/puzzles.js')],
  [/^#\/arena(?:\/([\w-]+))?$/, () => import('./pages/arena.js')],
  [/^#\/more$/, () => import('./pages/more.js')],
  [/^#\/@\/([^/]+)$/, () => import('./pages/profile.js')],
  [/^#\/settings$/, () => import('./pages/settings.js')],
  [/^#\/admin$/, () => import('./pages/admin.js')],
  [/^#\/admin\/(live|feed|messages|audit|announce)$/, () => import('./pages/admin-feed.js')],
  [/^#\/admin\/(people|address)(?:\/([^/]+))?$/, () => import('./pages/admin-people.js')],
  [/^#\/admin\/(fairplay|inbox)(?:\/(\d+))?$/, () => import('./pages/admin-support.js')],
  [/^#\/support(?:\/(\d+))?$/, () => import('./pages/support.js')],
  [/^#\/(forgot|reset)(?:\/([\w-]+))?$/, () => import('./pages/recover.js')],
  [/^#\/tv$/, () => import('./pages/tv.js')],
  [/^#\/top$/, () => import('./pages/top.js')],
  [/^#\/messages(?:\/([^/]+))?$/, () => import('./pages/messages.js')],
  [/^#\/chat$/, () => import('./pages/chat.js')],
  [/^#\/(login|register)$/, () => import('./pages/auth.js')],
  [/^#\/developers$/, () => import('./pages/developers.js')],
  [/^#\/c\/([\w-]+)$/, () => import('./pages/invite.js')],
];

let els = {};
let current = null;          // {cleanup, offs}
let ongoing = new Map();     // game id -> game json (my live games)

function buildShell() {
  const root = document.getElementById('app');
  const brand = () => h('a', { class: 'brand', href: '#/' },
    h('span', { class: 'brand-mark' }, h('img', { src: '/static/icons/knight.svg', alt: '' })), 'ChessLab');
  els.sidebarNav = h('div', { class: 'stack', style: { gap: '4px' } });
  els.meBox = h('a', { class: 'me-box', href: '#/login' });
  els.sidebar = h('nav', { class: 'sidebar' }, brand(), els.sidebarNav, h('div', { class: 'grow' }), els.meBox);
  els.title = h('div', { class: 'page-title' });
  els.back = h('button', { class: 'icon-btn hidden', 'aria-label': tr('Назад'), onclick: goBack }, icon('back'));
  els.topAccount = h('a', { class: 'icon-btn', href: '#/login', 'aria-label': tr('Профиль') }, icon('user'));
  els.langBtn = h('button', { class: 'lang-btn', 'aria-label': tr('Язык'), title: tr('Язык'), onclick: languageSheet }, lang().toUpperCase());
  els.topbar = h('header', { class: 'topbar' }, els.back, brand(), els.title, els.langBtn, els.topAccount);
  els.main = h('main', { class: 'main', id: 'main' });
  els.tabbar = h('nav', { class: 'tabbar' });
  root.append(els.sidebar, h('div', { class: 'content' }, els.topbar, els.main), els.tabbar);
  renderNav();
}

function renderNav() {
  const hash = location.hash || '#/';
  const myTurn = [...ongoing.values()].some((g) => g.status === 'started' && isMyTurn(g));
  fill(els.tabbar, TABS.map(([href, ic, label, re]) =>
    h('a', { href, class: re.test(hash) ? 'active' : '' }, icon(ic), label,
      ic === 'tab-play' && myTurn ? h('span', { class: 'tab-dot' }) : null)));
  const side = [
    ...TABS.slice(0, 4).map(([href, ic, label, re]) => [href, ic, label, re]),
    ['#/tv', 'tv', tr('Смотреть'), /^#\/tv/],
    ['#/top', 'crown', tr('Рейтинг'), /^#\/top/],
    ['#/messages', 'mail', tr('Сообщения'), /^#\/messages/],
    ['#/settings', 'settings', tr('Настройки'), /^#\/settings/],
  ];
  if (app.me && app.me.admin) side.push(['#/admin', 'shield', tr('Сервер'), /^#\/admin/]);
  fill(els.sidebarNav, side.map(([href, ic, label, re]) =>
    h('a', { class: 'nav ' + (re.test(hash) ? 'active' : ''), href }, icon(ic), label)));
  if (app.me) {
    els.meBox.href = `#/@/${encodeURIComponent(app.me.name)}`;
    fill(els.meBox, avatar(app.me.name, { bot: app.me.bot, size: 'small' }), h('b', {}, app.me.name));
    els.topAccount.href = `#/@/${encodeURIComponent(app.me.name)}`;
    fill(els.topAccount, avatar(app.me.name, { bot: app.me.bot, size: 'small' }));
  } else {
    els.meBox.href = '#/login';
    fill(els.meBox, icon('user'), h('b', {}, tr('Войти')));
    els.topAccount.href = '#/login';
    fill(els.topAccount, icon('user'));
  }
}

function isMyTurn(game) {
  if (!app.me) return false;
  const color = game.white.id === app.me.id ? 'white' : game.black.id === app.me.id ? 'black' : null;
  return color !== null && game.turn === color;
}

export function myGames() {
  return [...ongoing.values()];
}

// -- routing

// The page module failed to load: most likely the site was updated under an open page and the
// old and new files don't fit together. Reload once (not in a loop if it keeps failing).
function reloadOnce() {
  const last = Number(sessionStorage.getItem('chesslab-reloaded') || 0);
  if (Date.now() - last < 60000) return false;
  sessionStorage.setItem('chesslab-reloaded', String(Date.now()));
  location.reload();
  return true;
}

async function route() {
  // The server was updated while this page stayed open: take the new version now, between pages,
  // rather than in the middle of a game.
  if (app.stale) { location.reload(); return; }
  const hash = location.hash || '#/';
  // Depth of this entry in the app's own history: 0 for the page the tab opened on.
  const st = history.state;
  if (st && typeof st.depth === 'number') app.navDepth = st.depth;
  else {
    app.navDepth = app.navDepth === null ? 0 : app.navDepth + 1;
    history.replaceState({ depth: app.navDepth }, '');
  }
  if (current) {
    for (const off of current.offs) off();
    if (current.cleanup) try { current.cleanup(); } catch (e) { console.error(e); }
    current = null;
  }
  closeAllSheets();
  document.body.classList.remove('immersive');
  els.back.classList.add('hidden');
  renderNav();
  const match = ROUTES.map(([re, load]) => [hash.match(re), load]).find(([m]) => m);
  const offs = [];
  const ctx = {
    title(text, { back = false } = {}) {
      els.title.textContent = text;
      document.title = text ? `${text} · ChessLab` : 'ChessLab';
      els.back.classList.toggle('hidden', !back);
    },
    immersive(on = true) { document.body.classList.toggle('immersive', on); },
    on(type, fn) { offs.push(app.socket.on(type, fn)); },
    onOpen(fn) { offs.push(app.socket.onOpen(fn)); },
    refreshNav: renderNav,
  };
  const token = {};
  current = { offs, cleanup: null, token };
  els.main.replaceChildren();
  window.scrollTo(0, 0);
  if (!match) {
    ctx.title(tr('Не найдено'));
    els.main.append(h('div', { class: 'empty' }, h('h3', {}, tr('Такой страницы нет')), h('a', { class: 'btn btn-primary', href: '#/' }, tr('На главную'))));
    return;
  }
  try {
    let mod;
    try {
      mod = await match[1]();
    } catch (err) {
      if (reloadOnce()) return;
      throw err;
    }
    if (current.token !== token) return;
    const cleanup = await mod.render(els.main, match[0].slice(1), ctx);
    showPending();
    if (current && current.token === token) current.cleanup = cleanup || null;
    else if (cleanup) cleanup();
  } catch (err) {
    console.error(err);
    ctx.immersive(false);
    els.main.replaceChildren(h('div', { class: 'empty' }, h('h3', {}, tr('Не получилось открыть страницу')),
      h('p', { class: 'muted' }, String(err.message || err))));
  }
}

// -- session

export async function refreshMe() {
  try {
    const data = await api('GET', '/api/me');
    app.me = data.user;
  } catch {
    app.me = null;
  }
  renderNav();
  return app.me;
}

export async function signedIn(user) {
  app.me = user;
  ongoing = new Map();
  app.socket.reconnect();
  renderNav();
}

export async function logout() {
  await disablePush().catch(() => {});   // this device stops getting the account's notifications
  await api('POST', '/api/logout');
  app.me = null;
  ongoing = new Map();
  app.socket.reconnect();
  location.hash = '#/';
  renderNav();
}

// -- global socket events

function describeChallenge(ch) {
  return `${ch.rated ? tr('рейтинговая') : tr('товарищеская')}, ${tcLabel(ch.tc)}`;
}

function showChallenge(ch) {
  sound.notify();
  toast(tr('{name} ({rating}) вызывает вас: {what}', { name: ch.challenger.name, rating: ch.challenger.rating || '?', what: describeChallenge(ch) }), {
    timeout: 30000, iconName: 'swords',
    actions: [
      [tr('Отклонить'), () => app.socket.send({ t: 'declineChallenge', challenge: ch.id }), 'btn-secondary'],
      [tr('Принять'), () => app.socket.send({ t: 'acceptChallenge', challenge: ch.id }), 'btn-primary'],
    ],
  });
}

function bindSocket() {
  const s = app.socket;
  const status = document.getElementById('conn-status');
  let downTimer = null;
  s.on('close', () => { downTimer = setTimeout(() => status.classList.remove('hidden'), 1500); });
  s.on('open', () => { clearTimeout(downTimer); status.classList.add('hidden'); });
  s.on('welcome', (msg) => {
    app.engine = msg.engine;
    if (msg.user) app.me = msg.user;
    app.announcements = msg.announcements || [];
    if (msg.client) {
      if (app.clientVersion === null) app.clientVersion = msg.client;
      else if (msg.client !== app.clientVersion) app.stale = true;
    }
    renderNav();
    showPending();
  });
  s.on('matchmakingBan', (msg) => {
    if (!app.me) return;
    app.me.matchmakingBan = msg.ban;
    if (msg.ban) toast(tr('Поиск соперника временно закрыт для вашего аккаунта'), { kind: 'error', timeout: 8000 });
    else toast(tr('Поиск соперника снова открыт'), { kind: 'success' });
  });
  s.on('gameVoided', () => {
    toast(tr('Рейтинг за одну из ваших партий возвращён после проверки честной игры'), { timeout: 8000 });
  });
  s.on('supportReply', (msg) => {
    if (location.hash === `#/support/${msg.ticket}`) return;
    sound.notify();
    toast(tr('Администрация ответила: {text}', { text: msg.text }), {
      iconName: 'mail', timeout: 10000,
      actions: [[tr('Открыть'), () => { location.hash = `#/support/${msg.ticket}`; }, 'btn-primary']],
    });
  });
  s.on('announcements', (msg) => { app.announcements = msg.items || []; showPending(); });
  s.on('ongoing', (msg) => {
    ongoing = new Map(msg.games.map((g) => [g.id, g]));
    renderNav();
  });
  s.on('challenges', (msg) => { for (const ch of msg.in || []) showChallenge(ch); });
  s.on('challenge', (msg) => {
    if (app.me && msg.challenge.dest.id === app.me.id) showChallenge(msg.challenge);
  });
  s.on('challengeDeclined', (msg) => {
    if (app.me && msg.by !== app.me.name) toast(tr('{by} отклонил вызов', { by: msg.by }), { kind: 'error' });
  });
  s.on('gameStart', (msg) => {
    const game = msg.game;
    if (!app.me || (game.white.id !== app.me.id && game.black.id !== app.me.id)) return;
    ongoing.set(game.id, game);
    renderNav();
    if (app.me.bot) return;
    if (location.hash === `#/game/${game.id}`) return;
    // A correspondence game may start while a live one is being played: don't pull the player out of it.
    if (tcDays(game.tc) && location.hash.startsWith('#/game/')) {
      const opp = game.white.id === app.me.id ? game.black : game.white;
      toast(tr('Заочная партия с {name} началась', { name: opp.name }), {
        iconName: 'mail', timeout: 8000,
        actions: [[tr('Открыть'), () => { location.hash = `#/game/${game.id}`; }, 'btn-primary']],
      });
      return;
    }
    location.hash = `#/game/${game.id}`;
  });
  s.on('gameMove', (msg) => {
    const g = ongoing.get(msg.game);
    if (g) {
      Object.assign(g, { turn: msg.turn, fen: msg.fen, deadline: msg.deadline ?? null });
      if (msg.uci) g.lastMove = msg.uci;
      renderNav();
    }
  });
  s.on('takeback', (msg) => { if (ongoing.has(msg.game)) { ongoing.set(msg.game, msg.state); renderNav(); } });
  s.on('gameEnd', (msg) => {
    if (ongoing.delete(msg.game)) renderNav();
  });
  s.on('chat', (msg) => {
    if (msg.room.startsWith('dm:') && app.me && msg.user !== app.me.name && !location.hash.startsWith('#/messages/')) {
      toast(`${msg.user}: ${msg.text}`, {
        iconName: 'mail', timeout: 6000,
        actions: [[tr('Ответить'), () => { location.hash = `#/messages/${encodeURIComponent(msg.user)}`; }, 'btn-primary']],
      });
    }
  });
}

function setupPWA() {
  if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost')) {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* not critical */ });
  }
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    app.installPrompt = e;
  });
}

export function installHelp() {
  if (app.installPrompt) {
    app.installPrompt.prompt();
    app.installPrompt.userChoice.finally(() => { app.installPrompt = null; });
    return;
  }
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  sheet(tr('Установить как приложение'), h('div', { class: 'stack' },
    h('p', {}, tr('ChessLab откроется с главного экрана на весь экран, без адресной строки — как обычное приложение.')),
    ios
      ? h('p', { class: 'muted' }, tr('В Safari нажмите «Поделиться», затем «На экран «Домой»».'))
      : h('p', { class: 'muted' }, tr('В Chrome откройте меню (⋮) и выберите «Установить приложение» или «Добавить на главный экран».')),
    location.protocol !== 'https:' && location.hostname !== 'localhost'
      ? h('p', { class: 'faint' }, tr('Браузеры разрешают установку только по HTTPS.')) : null));
}

// Texts that index.html holds in Russian: the description and the notice about a lost connection.
function translateStaticText() {
  document.querySelector('meta[name="description"]').content = tr('ChessLab — шахматы с людьми и ботами, разбор партий, задачи и турниры движков');
  document.getElementById('conn-status').textContent = tr('Нет связи с сервером…');
}

async function boot() {
  applyDocumentLanguage();
  translateStaticText();
  buildShell();
  unlockAudio();
  setupPWA();
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  app.socket = new Socket(`${proto}://${location.host}/ws`);
  bindSocket();
  await refreshMe();
  initPush(app.socket);
  window.addEventListener('hashchange', route);
  route();
}

boot();
