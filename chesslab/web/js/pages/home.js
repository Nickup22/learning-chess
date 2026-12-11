// Home: quick pairing, bots, friends, puzzles and your current games.

import { myGames } from '../app.js';
import { miniBoard } from '../board.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import {
  h, fill, sheet, segmented, toast, toggle, avatar, playerName, TIME_CONTROLS, empty, tcLabel, tcDays, deadlineText,
  CORRESPONDENCE_DAYS,
} from '../ui.js';
import { localeTag, tr } from '../i18n.js';
import { cancelLink, createLink, describeLink, openLinks, shareLink, untilText } from '../invites.js';

let lastTc = localStorage.getItem('chesslab.tc') || '5+0';
let lastLobby = null;            // the newest lobby snapshot: open seeks, people online
const LONELY_AFTER = 25;         // seconds of searching before the "not enough players" hint
// Quick play offers one correspondence control, so the few people looking for one find each other.
const QUICK_DAILY = '3d';

export async function render(main, params, ctx) {
  ctx.title(tr('Играть'));
  let rated = localStorage.getItem('chesslab.rated') !== '0';
  const tcGrid = h('div', { class: 'tc-grid' });
  const tcButton = (tc, label, kind, cls = '') => h('button', { class: `tc-btn ${cls} ${tc === lastTc ? 'on' : ''}`, type: 'button',
    onclick: () => { lastTc = tc; localStorage.setItem('chesslab.tc', tc); renderTc(); } },
  label, h('small', {}, kind));
  const renderTc = () => fill(tcGrid, TIME_CONTROLS.map(([tc, kind]) => tcButton(tc, tc, kind)),
    tcButton(QUICK_DAILY, tcLabel({ name: QUICK_DAILY }), tr('Заочная: ход когда удобно'), 'tc-daily'));
  renderTc();

  const onlineLine = h('div', { class: 'muted', style: { fontSize: '.85rem', marginTop: '-4px', marginBottom: '6px' } });
  const playCard = h('section', { class: 'play-card' },
    h('h2', {}, icon('bolt'), tr('Быстрая игра')),
    onlineLine,
    tcGrid,
    h('div', { style: { marginTop: '10px' } },
      toggle(tr('Рейтинговая'), rated, (v) => { rated = v; localStorage.setItem('chesslab.rated', v ? '1' : '0'); })),
    h('button', { class: 'btn btn-primary btn-big btn-block', style: { marginTop: '8px' }, onclick: () => seek(ctx, lastTc, rated) },
      icon('tab-play'), tr('Играть')));

  const quick = h('div', { class: 'quick-cards' },
    quickCard('qc-blue', 'bot', tr('С ботом'), tr('Уровни от новичка до Stockfish'), () => { location.hash = '#/bots'; }),
    quickCard('qc-gold', 'tab-puzzle', tr('Задачи'), tr('Тактика каждый день'), () => { location.hash = '#/puzzles'; }),
    quickCard('qc-green', 'users', tr('С другом'), tr('Вызов по имени или ссылкой'), () => friendDialog()),
    quickCard('qc-red', 'tab-analysis', tr('Разбор'), tr('Анализ партий и PGN'), () => { location.hash = '#/analysis'; }));

  const gamesBox = h('div');
  const seeksBox = h('div');
  const liveBox = h('div');
  main.append(banNotice() || '', h('div', { class: 'hero' }, playCard, quick), gamesBox, seeksBox, liveBox);

  const renderGames = () => {
    const colorOf = (g) => (g.white.id === app.me.id ? 'white' : 'black');
    // Games waiting for my move first, the most urgent correspondence deadline first among them.
    const games = myGames().filter((g) => g.status === 'started').sort((a, b) =>
      (b.turn === colorOf(b)) - (a.turn === colorOf(a)) || (a.deadline || 0) - (b.deadline || 0));
    if (!games.length) { gamesBox.replaceChildren(); return; }
    const waiting = games.filter((g) => g.turn === colorOf(g)).length;
    fill(gamesBox, h('div', { class: 'section-title' }, tr('Ваши партии'),
      waiting && games.length > 1 ? h('span', { class: 'chip chip-accent', style: { marginLeft: '8px' } }, tr('ждут вашего хода: {n}', { n: waiting })) : null),
    h('div', { class: 'card list' }, games.map((g) => {
      const color = colorOf(g);
      const opp = color === 'white' ? g.black : g.white;
      const mine = g.turn === color;
      const daily = tcDays(g.tc) > 0;
      const sub = daily && g.deadline ? `${tcLabel(g.tc)} · ${deadlineText(g.deadline)}` : tcLabel(g.tc);
      return h('a', { class: 'list-item', href: `#/game/${g.id}` },
        h('div', { style: { width: '54px' } }, miniBoard(g.fen, { orientation: color })),
        h('div', { class: 'grow' }, h('div', { class: 'title' }, daily ? [icon('mail'), ' '] : null, playerName(opp, { link: false })),
          h('div', { class: 'sub' }, sub)),
        mine ? h('span', { class: 'chip chip-accent' }, tr('Ваш ход')) : h('span', { class: 'chip' }, tr('Ход соперника')));
    })));
  };

  const renderLobby = (lobby) => {
    lastLobby = lobby;
    onlineLine.textContent = typeof lobby.people === 'number' ? tr('Игроков в сети: {n}', { n: lobby.people }) : '';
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
  ctx.on('gameEnd', () => setTimeout(renderGames, 0));
  const refresh = setInterval(renderGames, 60000);   // time left of correspondence games
  ctx.on('lobby', renderLobby);
  ctx.onOpen(() => app.socket.send({ t: 'subscribe', room: 'lobby' }));
  renderGames();
  return () => { clearInterval(refresh); app.socket.send({ t: 'unsubscribe', room: 'lobby' }); };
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
    const timerTick = setInterval(() => {
      const s = Math.floor((Date.now() - started) / 1000);
      timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    }, 1000);
    let close = null;
    let paired = false;
    const hint = h('div', { class: 'stack', style: { gap: '8px', marginTop: '12px', textAlign: 'left' } });
    const lonely = () => {
      const s = (Date.now() - started) / 1000;
      const others = lastLobby && typeof lastLobby.people === 'number' ? lastLobby.people - 1 : null;
      return s >= LONELY_AFTER || others === 0;
    };
    const renderHint = () => {
      if (!lonely() || hint.childElementCount) return;
      const others = lastLobby && typeof lastLobby.people === 'number' ? Math.max(0, lastLobby.people - 1) : null;
      fill(hint,
        h('div', { class: 'muted' }, others === 0
          ? tr('Сейчас на сайте больше никого нет, поэтому соперник может долго не найтись.')
          : tr('Соперник пока не нашёлся: сейчас в сети мало игроков.')),
        h('div', { class: 'muted' }, tr('Позовите друга: кто откроет вашу ссылку, сразу сыграет с вами. Поиск при этом продолжается.')),
        h('div', { class: 'row-wrap' },
          h('button', { class: 'btn btn-primary btn-small', type: 'button', onclick: () => invite() }, icon('users'), tr('Пригласить друга')),
          h('button', { class: 'btn btn-secondary btn-small', type: 'button', onclick: () => { if (close) close(); location.hash = '#/bots'; } }, icon('bot'), tr('Играть с ботом'))));
    };
    // One link per search, with the search's settings; the search goes on until someone comes.
    // When the search ends (a game, or cancelled), an unused link goes too: no surprise game later.
    let link = null;
    const invite = async () => {
      try {
        if (!link) link = await createLink({ tc, rated, color: 'random' });
        await shareLink(link);
      } catch (err) {
        toast(err.message, { kind: 'error' });
      }
    };
    const tick = setInterval(renderHint, 1000);
    const offStart = app.socket.on('gameStart', () => { paired = true; if (close) close(); });
    const offLobby = app.socket.on('lobby', () => renderHint());
    close = sheet(null, h('div', { class: 'searching' },
      h('div', { class: 'pulse' }, icon('search')),
      h('h3', {}, tr('Ищем соперника')),
      h('div', { class: 'muted' }, `${tcLabel({ name: tc })} · ${rated ? tr('рейтинговая') : tr('товарищеская')}`), timer,
      tcDays({ name: tc }) ? h('div', { class: 'muted', style: { marginTop: '8px' } },
        tr('Заочная партия: на каждый ход несколько дней, можно уходить с сайта и играть несколько партий сразу.')) : null,
      hint),
    [[tr('Отменить'), () => {}, 'secondary']], {
      // closing the search in any way (button, cross, tap outside) withdraws the seek
      onclose: () => {
        clearInterval(tick); clearInterval(timerTick); offStart(); offLobby();
        if (!paired) app.socket.send({ t: 'cancelSeek', seek: res.seek.id });
        if (link) cancelLink(link).catch(() => {});
      },
    });
    renderHint();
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
  let tc = '10+0', days = 3, kind = 'live', color = 'random', rated = false;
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
  // Live: a clock; correspondence: days per move, the game can wait while you are away.
  const tcRow = h('div');
  const renderTcRow = () => fill(tcRow, kind === 'live'
    ? h('label', { class: 'field' }, tr('Контроль времени'),
      segmented([['3+2', '3+2'], ['5+3', '5+3'], ['10+0', '10+0'], ['15+10', '15+10'], ['-', '∞']], tc, (v) => { tc = v; }))
    : h('label', { class: 'field' }, tr('Дней на ход'),
      segmented(CORRESPONDENCE_DAYS.map((d) => [d, tr('{n} дн.', { n: d })]), days, (v) => { days = v; }),
      h('small', { class: 'muted' }, tr('Ходите когда удобно: сайт можно закрыть, партия подождёт. Не успели к сроку — поражение.'))));
  renderTcRow();
  // Your open challenge links: send again or cancel.
  const linksBox = h('div', { class: 'stack', style: { gap: '6px' } });
  const renderLinks = async () => {
    const links = await openLinks().catch(() => []);
    fill(linksBox, links.length ? [h('div', { class: 'muted' }, tr('Открытые ссылки')),
      h('div', { class: 'list' }, links.map((link) => h('div', { class: 'list-item' },
        h('div', { class: 'grow' }, h('div', { class: 'title' }, describeLink(link)),
          h('div', { class: 'sub' }, tr('до {time}', { time: untilText(link) }))),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': tr('Отправить ссылку'), title: tr('Отправить ссылку'),
          onclick: () => shareLink(link) }, icon('send')),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': tr('Отменить ссылку'), title: tr('Отменить ссылку'),
          onclick: async () => {
            try { await cancelLink(link); } catch (err) { toast(err.message, { kind: 'error' }); }
            renderLinks();
          } }, icon('trash')))))] : null);
  };
  renderLinks();
  sheet(tr('Вызов на партию'), h('div', { class: 'form' },
    input, suggestions,
    h('label', { class: 'field' }, tr('Вид партии'),
      segmented([['live', tr('С часами')], ['daily', tr('Заочная')]], kind, (v) => { kind = v; renderTcRow(); })),
    tcRow,
    h('label', { class: 'field' }, tr('Мой цвет'),
      segmented([['white', tr('Белые')], ['random', tr('Любой')], ['black', tr('Чёрные')]], color, (v) => { color = v; })),
    toggle(tr('Рейтинговая'), rated, (v) => { rated = v; }),
    h('p', { class: 'faint', style: { fontSize: '.85rem', margin: '0' } },
      tr('Или создайте ссылку: кто её откроет, сразу начнёт с вами партию с этими настройками. Ссылка действует сутки.')),
    linksBox),
  [[tr('Создать ссылку'), async () => {
    try {
      const link = await createLink({ tc: kind === 'daily' ? { days } : tc, rated, color });
      await shareLink(link);
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
    renderLinks();
    return false;
  }, 'secondary'], [tr('Вызвать'), async () => {
    const to = input.value.trim();
    if (!to) { toast(tr('Введите имя игрока или создайте ссылку')); return false; }
    try {
      const value = kind === 'daily' ? { days } : (tc === '-' ? null : tc);
      await app.socket.request({ t: 'challenge', to, tc: value, color, rated });
      toast(tr('Вызов отправлен: {to}', { to }), { kind: 'success' });
      return true;
    } catch (err) {
      toast(err.message, { kind: 'error' });
      return false;
    }
  }, 'primary']]);
}

export { empty };
