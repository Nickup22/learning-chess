// Home: quick pairing, bots, friends, puzzles and your current games.

import { myGames } from '../app.js';
import { miniBoard } from '../board.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { h, fill, sheet, segmented, toast, toggle, avatar, playerName, TIME_CONTROLS, empty, tcLabel } from '../ui.js';
import { localeTag, tr } from '../i18n.js';

let lastTc = localStorage.getItem('chesslab.tc') || '5+0';

export async function render(main, params, ctx) {
  ctx.title(tr('Играть'));
  let rated = localStorage.getItem('chesslab.rated') !== '0';
  const tcGrid = h('div', { class: 'tc-grid' });
  const renderTc = () => fill(tcGrid, TIME_CONTROLS.map(([tc, kind]) =>
    h('button', { class: 'tc-btn ' + (tc === lastTc ? 'on' : ''), type: 'button',
      onclick: () => { lastTc = tc; localStorage.setItem('chesslab.tc', tc); renderTc(); } },
    tc, h('small', {}, kind))));
  renderTc();

  const playCard = h('section', { class: 'play-card' },
    h('h2', {}, icon('bolt'), tr('Быстрая игра')),
    tcGrid,
    h('div', { style: { marginTop: '10px' } },
      toggle(tr('Рейтинговая'), rated, (v) => { rated = v; localStorage.setItem('chesslab.rated', v ? '1' : '0'); })),
    h('button', { class: 'btn btn-primary btn-big btn-block', style: { marginTop: '8px' }, onclick: () => seek(ctx, lastTc, rated) },
      icon('tab-play'), tr('Играть')));

  const quick = h('div', { class: 'quick-cards' },
    quickCard('qc-blue', 'bot', tr('С ботом'), tr('Уровни от новичка до Stockfish'), () => { location.hash = '#/bots'; }),
    quickCard('qc-gold', 'tab-puzzle', tr('Задачи'), tr('Тактика каждый день'), () => { location.hash = '#/puzzles'; }),
    quickCard('qc-green', 'users', tr('С другом'), tr('Вызов по имени'), () => friendDialog()),
    quickCard('qc-red', 'tab-analysis', tr('Разбор'), tr('Анализ партий и PGN'), () => { location.hash = '#/analysis'; }));

  const gamesBox = h('div');
  const seeksBox = h('div');
  const liveBox = h('div');
  main.append(banNotice() || '', h('div', { class: 'hero' }, playCard, quick), gamesBox, seeksBox, liveBox);

  const renderGames = () => {
    const games = myGames().filter((g) => g.status === 'started');
    if (!games.length) { gamesBox.replaceChildren(); return; }
    fill(gamesBox, h('div', { class: 'section-title' }, tr('Ваши партии')),
      h('div', { class: 'card list' }, games.map((g) => {
        const color = g.white.id === app.me.id ? 'white' : 'black';
        const opp = color === 'white' ? g.black : g.white;
        const mine = g.turn === color;
        return h('a', { class: 'list-item', href: `#/game/${g.id}` },
          h('div', { style: { width: '54px' } }, miniBoard(g.fen, { orientation: color })),
          h('div', { class: 'grow' }, h('div', { class: 'title' }, playerName(opp, { link: false })),
            h('div', { class: 'sub' }, tcLabel(g.tc))),
          mine ? h('span', { class: 'chip chip-accent' }, tr('Ваш ход')) : h('span', { class: 'chip' }, tr('Ход соперника')));
      })));
  };

  const renderLobby = (lobby) => {
    const seeks = (lobby.seeks || []).filter((s) => !app.me || s.user.id !== app.me.id);
    fill(seeksBox, seeks.length ? [h('div', { class: 'section-title' }, tr('Открытые заявки')),
      h('div', { class: 'card list' }, seeks.map((s) => h('div', { class: 'list-item clickable',
        onclick: () => acceptSeek(s) },
      avatar(s.user.name, { size: 'small' }),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, `${s.user.name} (${s.user.rating}${s.user.provisional ? '?' : ''})`),
        h('div', { class: 'sub' }, `${tcLabel(s.tc)} · ${s.rated ? tr('рейтинговая') : tr('товарищеская')}`)),
      h('button', { class: 'btn btn-small btn-primary' }, tr('Принять')))))] : null);
    const live = lobby.live || [];
    fill(liveBox, live.length ? [h('div', { class: 'row between' }, h('div', { class: 'section-title' }, tr('Сейчас играют')),
      h('a', { class: 'btn btn-ghost btn-small', href: '#/tv' }, tr('Все'))),
    h('div', { class: 'tv-grid' }, live.slice(0, 4).map((g) => h('a', { class: 'tv-item', href: `#/game/${g.id}` },
      h('div', { class: 'names' }, h('span', {}, g.black.name), h('span', {}, g.black.rating || '')),
      miniBoard(g.fen, { lastMove: g.lastMove }),
      h('div', { class: 'names' }, h('span', {}, g.white.name), h('span', {}, g.white.rating || '')))))] : null);
  };

  ctx.on('ongoing', renderGames);
  ctx.on('gameMove', renderGames);
  ctx.on('lobby', renderLobby);
  ctx.onOpen(() => app.socket.send({ t: 'subscribe', room: 'lobby' }));
  renderGames();
  return () => app.socket.send({ t: 'unsubscribe', room: 'lobby' });
}

function quickCard(cls, ic, title, text, onclick) {
  return h('button', { class: 'quick-card ' + cls, type: 'button', onclick },
    h('span', { class: 'qc-icon' }, icon(ic)), h('b', {}, title), h('span', {}, text));
}

function needLogin() {
  if (app.me) return false;
  toast(tr('Сначала войдите или зарегистрируйтесь'), {
    actions: [[tr('Войти'), () => { location.hash = '#/login'; }, 'btn-primary']],
  });
  return true;
}

const BAN_REASONS = {
  engine: () => tr('ходы в нескольких партиях слишком похожи на ходы движка'),
  same_device: () => tr('рейтинговые партии между аккаунтами с одного устройства'),
  admin: () => tr('решение администратора'),
};

// While matchmaking is closed for this account: until when, why, and what still works.
function banNotice() {
  const ban = app.me && app.me.matchmakingBan;
  if (!ban || ban.until <= Date.now()) return null;
  const until = new Date(ban.until).toLocaleString(localeTag(), { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
  const why = BAN_REASONS[ban.reason] ? BAN_REASONS[ban.reason]() : ban.reason;
  return h('div', { class: 'card stack', style: { borderLeft: '4px solid var(--danger)', marginBottom: '12px' } },
    h('b', {}, tr('Поиск соперника закрыт до {time}', { time: until })),
    h('div', { class: 'muted' }, tr('Причина: {why}.', { why })),
    h('div', { class: 'muted' }, tr('Пока можно играть с ботами, решать задачи и играть с друзьями без рейтинга. Если это ошибка, напишите администратору.')));
}

async function seek(ctx, tc, rated) {
  if (needLogin()) return;
  if (app.me.bot) { toast(tr('Бот-аккаунты играют в арене, а не в общем лобби')); return; }
  try {
    const res = await app.socket.request({ t: 'seek', tc, rated });
    const started = Date.now();
    const timer = h('div', { class: 'muted' }, '0:00');
    const tick = setInterval(() => {
      const s = Math.floor((Date.now() - started) / 1000);
      timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    }, 1000);
    let close = null;
    const off = app.socket.on('gameStart', () => { if (close) close(); });
    close = sheet(null, h('div', { class: 'searching' },
      h('div', { class: 'pulse' }, icon('search')),
      h('h3', {}, tr('Ищем соперника')),
      h('div', { class: 'muted' }, `${tc} · ${rated ? tr('рейтинговая') : tr('товарищеская')}`), timer),
    [[tr('Отменить'), () => app.socket.send({ t: 'cancelSeek', seek: res.seek.id }), 'secondary']], {
      onclose: () => { clearInterval(tick); off(); },
    });
  } catch (err) {
    toast(err.message, { kind: 'error' });
  }
}

async function acceptSeek(s) {
  if (needLogin()) return;
  try { await app.socket.request({ t: 'acceptSeek', seek: s.id }); } catch (err) { toast(err.message, { kind: 'error' }); }
}

export function friendDialog(name = '') {
  if (needLogin()) return;
  let tc = '10+0', color = 'random', rated = false;
  const input = h('input', { type: 'search', placeholder: tr('Имя игрока'), value: name, autocomplete: 'off' });
  const suggestions = h('div', { class: 'list' });
  input.addEventListener('input', async () => {
    const q = input.value.trim();
    if (!q) { suggestions.replaceChildren(); return; }
    const users = await api('GET', `/api/users?q=${encodeURIComponent(q)}`).catch(() => []);
    fill(suggestions, users.filter((u) => !app.me || u.id !== app.me.id).slice(0, 5).map((u) =>
      h('div', { class: 'list-item clickable', onclick: () => { input.value = u.name; suggestions.replaceChildren(); } },
        avatar(u.name, { bot: u.bot, size: 'small' }), h('div', { class: 'grow title' }, u.name),
        u.online ? h('span', { class: 'online-dot' }) : null)));
  });
  sheet(tr('Вызов на партию'), h('div', { class: 'form' },
    input, suggestions,
    h('label', { class: 'field' }, tr('Контроль времени'),
      segmented([['3+2', '3+2'], ['5+3', '5+3'], ['10+0', '10+0'], ['15+10', '15+10'], ['-', '∞']], tc, (v) => { tc = v; })),
    h('label', { class: 'field' }, tr('Мой цвет'),
      segmented([['white', tr('Белые')], ['random', tr('Любой')], ['black', tr('Чёрные')]], color, (v) => { color = v; })),
    toggle(tr('Рейтинговая'), rated, (v) => { rated = v; })),
  [[tr('Вызвать'), async () => {
    const to = input.value.trim();
    if (!to) return false;
    try {
      await app.socket.request({ t: 'challenge', to, tc: tc === '-' ? null : tc, color, rated });
      toast(tr('Вызов отправлен: {to}', { to }), { kind: 'success' });
      return true;
    } catch (err) {
      toast(err.message, { kind: 'error' });
      return false;
    }
  }, 'primary']]);
}

export { empty };
