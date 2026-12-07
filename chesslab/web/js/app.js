// ChessLab web client: a small single-page app on top of the ChessLab protocol.
import { api, Socket } from './net.js';
import { BoardView } from './board.js';
import {
  h, fill, add, toast, formatClock, formatScore, winPercent, PERF_NAMES, resultText, userLink, playerLabel,
  timeAgo, modal, TIME_CONTROLS,
} from './ui.js';

const START_FEN = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
const PERF_ORDER = ['bullet', 'blitz', 'rapid', 'classical', 'correspondence', 'puzzle'];
const main = document.getElementById('main');
const state = { me: null, engine: '', challengesIn: new Map(), ongoing: new Map() };
const ws = new Socket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');

// ---------------------------------------------------------------- page scope

class Scope {
  constructor() { this.fns = []; this.alive = true; }
  add(fn) { this.fns.push(fn); }
  on(type, fn) { this.add(ws.on(type, fn)); }
  onOpen(fn) { this.add(ws.onOpen(fn)); }
  every(ms, fn) { const id = setInterval(fn, ms); this.add(() => clearInterval(id)); }
  dispose() {
    this.alive = false;
    for (const fn of this.fns) { try { fn(); } catch (e) { console.error(e); } }
  }
}

// ---------------------------------------------------------------- global events

ws.on('welcome', (msg) => {
  state.me = msg.user;
  state.engine = msg.engine;
  renderAccount();
});
ws.on('open', () => document.getElementById('conn-status').classList.add('hidden'));
ws.on('close', () => document.getElementById('conn-status').classList.remove('hidden'));
ws.on('challenges', (msg) => {
  state.challengesIn.clear();
  for (const ch of msg.in) showChallenge(ch);
});
ws.on('challenge', (msg) => showChallenge(msg.challenge));
ws.on('challengeCanceled', (msg) => {
  const entry = state.challengesIn.get(msg.id);
  if (entry) { entry.toast.remove(); state.challengesIn.delete(msg.id); }
});
ws.on('challengeDeclined', (msg) => {
  if (state.me && msg.by !== state.me.name) toast(`${msg.by} отклонил вызов`, { kind: 'warn' });
});
ws.on('ongoing', (msg) => {
  state.ongoing.clear();
  for (const g of msg.games) state.ongoing.set(g.id, g);
});
ws.on('gameStart', (msg) => {
  const g = msg.game;
  if (!state.me || (g.white.id !== state.me.id && g.black.id !== state.me.id)) return;
  state.ongoing.set(g.id, g);
  for (const [id, entry] of state.challengesIn) {
    if (id === msg.challenge) { entry.toast.remove(); state.challengesIn.delete(id); }
  }
  if (location.hash !== `#/game/${g.id}`) location.hash = `#/game/${g.id}`;
});
ws.on('gameEnd', (msg) => state.ongoing.delete(msg.game));
ws.on('chat', (msg) => {
  if (!msg.room.startsWith('dm:') || !state.me || msg.user === state.me.name) return;
  if (location.hash === `#/messages/${encodeURIComponent(msg.room.slice(3))}`) return;
  toast(`${msg.user}: ${msg.text}`, {
    actions: [['Ответить', () => { location.hash = `#/messages/${encodeURIComponent(msg.user)}`; }]],
  });
});
ws.on('error', (msg) => { if (msg.re === undefined) toast(msg.message, { kind: 'error' }); });

function showChallenge(ch) {
  if (!state.me || ch.dest.id !== state.me.id || state.challengesIn.has(ch.id)) return;
  const tc = ch.tc ? ch.tc.name : 'без часов';
  const text = `${ch.challenger.name} (${ch.challenger.rating || '?'}) вызывает вас: ${tc}, ` +
    `${ch.rated ? 'рейтинговая' : 'товарищеская'}${ch.rematchOf ? ' (реванш)' : ''}`;
  const t = toast(text, {
    timeout: 0,
    actions: [
      ['Принять', () => ws.send({ t: 'acceptChallenge', challenge: ch.id }), 'primary'],
      ['Отклонить', () => ws.send({ t: 'declineChallenge', challenge: ch.id })],
    ],
  });
  state.challengesIn.set(ch.id, { ch, toast: t });
}

function renderAccount() {
  const box = document.getElementById('account');
  fill(box);
  if (state.me) {
    add(box, 
      h('a', { href: '#/messages', title: 'Сообщения' }, '✉'),
      h('a', { href: `#/@/${encodeURIComponent(state.me.name)}`, class: 'me' }, state.me.name),
      h('a', { href: '#/settings', title: 'Настройки' }, '⚙'),
      h('a', { href: '#/', onclick: logout }, 'Выйти'),
    );
  } else {
    add(box, h('a', { href: '#/login' }, 'Вход'), h('a', { href: '#/register', class: 'btn-link' }, 'Регистрация'));
  }
}

async function logout(e) {
  e.preventDefault();
  await api('POST', '/api/logout', {});
  state.me = null;
  renderAccount();
  ws.reconnect();
  location.hash = '#/';
  route();
}

// ---------------------------------------------------------------- shared widgets

function chatWidget(scope, room, title = 'Чат') {
  const log = h('div', { class: 'chat-log' });
  const input = h('input', {
    class: 'chat-input', maxlength: 400,
    placeholder: state.me ? 'Сообщение… (Enter)' : 'Войдите, чтобы писать',
  });
  input.disabled = !state.me;
  const add = (m) => {
    const time = new Date(m.ts).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    log.appendChild(h('div', { class: 'chat-line' },
      h('span', { class: 'chat-time' }, time), ' ', h('span', { class: 'chat-user' }, m.user), ' ',
      h('span', { class: 'chat-text' }, m.text)));
    log.scrollTop = log.scrollHeight;
  };
  scope.on('chat', (m) => { if (m.room === room) add(m); });
  scope.onOpen(async () => {
    try {
      const r = await ws.request({ t: 'chatHistory', room });
      fill(log);
      r.messages.forEach(add);
    } catch { /* room may not exist yet */ }
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && input.value.trim()) {
      ws.send({ t: 'chat', room, text: input.value });
      input.value = '';
    }
  });
  return h('div', { class: 'panel chat' }, h('div', { class: 'panel-title' }, title), log, input);
}

function challengeDialog(name) {
  if (!state.me) { location.hash = '#/login'; return; }
  const tcSel = h('select', {}, TIME_CONTROLS.map((tc) => h('option', { value: tc }, tc)),
    h('option', { value: '-' }, 'Без часов'));
  tcSel.value = '5+3';
  const colorSel = h('select', {},
    h('option', { value: 'random' }, 'Случайный цвет'),
    h('option', { value: 'white' }, 'Белые'),
    h('option', { value: 'black' }, 'Чёрные'));
  const rated = h('input', { type: 'checkbox' });
  const fen = h('input', { placeholder: 'FEN начальной позиции (необязательно)' });
  const body = h('div', { class: 'form' },
    h('label', {}, 'Контроль времени', tcSel),
    h('label', {}, 'Ваш цвет', colorSel),
    h('label', { class: 'check' }, rated, ' Рейтинговая партия'),
    h('label', {}, 'Своя позиция', fen));
  modal(`Вызов: ${name}`, body, [
    ['Вызвать', () => {
      ws.request({
        t: 'challenge', to: name, tc: tcSel.value, color: colorSel.value,
        rated: rated.checked, fen: fen.value.trim() || null,
      }).then(() => toast(`Вызов отправлен: ${name}`))
        .catch((e) => toast(e.message, { kind: 'error' }));
    }, 'primary'],
    ['Отмена', () => {}],
  ]);
}

function gameRow(g) {
  const result = g.result === '1-0' ? '1–0' : g.result === '0-1' ? '0–1' : g.result === '1/2-1/2' ? '½–½' : '*';
  const href = g.status === 'started' ? `#/game/${g.id}` : `#/analysis/${g.id}`;
  return h('tr', { class: 'clickable', onclick: () => { location.hash = href; } },
    h('td', {}, timeAgo(g.createdAt)),
    h('td', {}, g.white, g.whiteRating ? h('span', { class: 'rating' }, ` ${g.whiteRating}`) : null),
    h('td', {}, g.black, g.blackRating ? h('span', { class: 'rating' }, ` ${g.blackRating}`) : null),
    h('td', { class: 'result' }, result),
    h('td', {}, g.source === 'import' ? 'импорт' : `${g.tc || '∞'} ${PERF_NAMES[g.perf] || ''}${g.rated ? ' ★' : ''}`),
    h('td', {}, Math.ceil(g.plies / 2)));
}

// ---------------------------------------------------------------- lobby

function lobbyPage(scope) {
  const rated = h('input', { type: 'checkbox' });
  rated.checked = !!state.me;
  const searching = h('div', { class: 'searching hidden' });
  const seeksBody = h('tbody');
  const liveBox = h('div', { class: 'live-list' });
  const onlineBox = h('div', { class: 'muted' });
  const ongoingBox = h('div');

  const grid = h('div', { class: 'tc-grid' }, TIME_CONTROLS.map((tc) => {
    const [m, inc] = tc.split('+').map(Number);
    const est = m * 60 + 40 * inc;
    const perf = est < 180 ? 'bullet' : est < 480 ? 'blitz' : est < 1500 ? 'rapid' : 'classical';
    return h('button', { class: 'tc-btn', onclick: () => seek(tc) },
      h('div', { class: 'tc-name' }, tc), h('div', { class: 'tc-perf' }, PERF_NAMES[perf]));
  }));

  async function seek(tc) {
    if (!state.me) { location.hash = '#/login'; return; }
    try {
      await ws.request({ t: 'seek', tc, rated: rated.checked });
      searching.classList.remove('hidden');
      fill(searching, 
        h('span', { class: 'spinner' }), ` Ищем соперника: ${tc} ${rated.checked ? '(рейтинговая)' : ''} `,
        h('button', { onclick: () => { ws.send({ t: 'cancelSeek' }); searching.classList.add('hidden'); } }, 'Отмена'));
    } catch (e) { toast(e.message, { kind: 'error' }); }
  }

  function renderLobby(msg) {
    onlineBox.textContent = `Онлайн: ${msg.online} · Партий идёт: ${msg.games}`;
    fill(seeksBody);
    let mine = false;
    for (const s of msg.seeks) {
      const own = state.me && s.user.id === state.me.id;
      mine = mine || own;
      seeksBody.appendChild(h('tr', {},
        h('td', {}, userLink(s.user.name)),
        h('td', {}, `${s.user.rating}${s.user.provisional ? '?' : ''}`),
        h('td', {}, s.tc ? s.tc.name : '∞'),
        h('td', {}, s.rated ? 'рейтинг' : 'товарищ.'),
        h('td', {}, own
          ? h('button', { onclick: () => ws.send({ t: 'cancelSeek', seek: s.id }) }, 'Снять')
          : h('button', { class: 'primary', onclick: () => {
            if (!state.me) { location.hash = '#/login'; return; }
            ws.send({ t: 'acceptSeek', seek: s.id });
          } }, 'Играть'))));
    }
    if (!msg.seeks.length) seeksBody.appendChild(h('tr', {}, h('td', { colspan: 5, class: 'muted' }, 'Заявок пока нет')));
    if (!mine) searching.classList.add('hidden');
    fill(liveBox, ...msg.live.map((g) => h('a', { class: 'live-item', href: `#/game/${g.id}` },
      h('span', {}, `${g.white.name} – ${g.black.name}`),
      h('span', { class: 'muted' }, ` ${g.tc ? g.tc.name : '∞'} · ход ${Math.floor(g.ply / 2) + 1}`))));
    if (!msg.live.length) liveBox.appendChild(h('div', { class: 'muted' }, 'Сейчас никто не играет'));
    fill(ongoingBox);
    if (state.ongoing.size) {
      add(ongoingBox, h('div', { class: 'panel-title' }, 'Ваши партии'),
        ...[...state.ongoing.values()].map((g) => h('a', { class: 'live-item', href: `#/game/${g.id}` },
          `${g.white.name} – ${g.black.name}`)));
    }
  }

  scope.on('lobby', renderLobby);
  scope.onOpen(() => ws.send({ t: 'subscribe', room: 'lobby' }));
  scope.add(() => ws.send({ t: 'unsubscribe', room: 'lobby' }));

  add(main, h('div', { class: 'lobby' },
    h('section', { class: 'panel' },
      h('div', { class: 'panel-title' }, 'Быстрая игра'),
      grid,
      h('label', { class: 'check' }, rated, ' Рейтинговая'),
      searching,
      h('div', { class: 'row gap' },
        h('a', { class: 'button', href: '#/bots' }, '🤖 Играть с ботом'),
        h('a', { class: 'button', href: '#/analysis' }, '🔍 Доска анализа'),
        h('a', { class: 'button', href: '#/training' }, '🧩 Задачи')),
      ongoingBox),
    h('section', { class: 'panel' },
      h('div', { class: 'panel-title' }, 'Открытые заявки'),
      h('table', { class: 'table' },
        h('thead', {}, h('tr', {}, h('th', {}, 'Игрок'), h('th', {}, 'Рейтинг'), h('th', {}, 'Время'),
          h('th', {}, 'Тип'), h('th', {}))), seeksBody),
      h('div', { class: 'panel-title' }, 'Сейчас играют'),
      liveBox,
      onlineBox),
    chatWidget(scope, 'lobby', 'Общий чат')));
  return scope;
}

// ---------------------------------------------------------------- auth

function authPage(scope, mode) {
  const username = h('input', { autocomplete: 'username', placeholder: 'Имя', maxlength: 20 });
  const password = h('input', {
    type: 'password', placeholder: 'Пароль',
    autocomplete: mode === 'login' ? 'current-password' : 'new-password',
  });
  const error = h('div', { class: 'error' });
  const submit = async (e) => {
    e.preventDefault();
    error.textContent = '';
    try {
      const r = await api('POST', mode === 'login' ? '/api/login' : '/api/register',
        { username: username.value.trim(), password: password.value });
      state.me = r.user;
      renderAccount();
      ws.reconnect();
      location.hash = '#/';
    } catch (err) { error.textContent = err.message; }
  };
  add(main, h('form', { class: 'panel auth', onsubmit: submit },
    h('h2', {}, mode === 'login' ? 'Вход' : 'Регистрация'),
    username, password, error,
    h('button', { class: 'primary', type: 'submit' }, mode === 'login' ? 'Войти' : 'Создать аккаунт'),
    mode === 'login'
      ? h('p', { class: 'muted' }, 'Нет аккаунта? ', h('a', { href: '#/register' }, 'Регистрация'))
      : h('p', { class: 'muted' }, 'Уже есть аккаунт? ', h('a', { href: '#/login' }, 'Вход'))));
  username.focus();
  return scope;
}

// ---------------------------------------------------------------- bots

async function botsPage(scope) {
  const box = h('div', { class: 'bot-grid' });
  add(main, h('div', { class: 'panel' },
    h('h2', {}, 'Боты'),
    h('p', { class: 'muted' }, 'Встроенные боты работают через UCI — тот же протокол, что и любой внешний движок. ',
      'Свой движок можно подключить как бота через ', h('a', { href: '#/settings' }, 'API-токен'), ' и `python -m chesslab bridge`.'),
    box));
  const bots = await api('GET', '/api/bots');
  if (!scope.alive) return scope;
  for (const bot of bots) {
    const blitz = bot.ratings && (bot.ratings.blitz || bot.ratings.rapid || bot.ratings.bullet);
    box.appendChild(h('div', { class: 'bot-card' },
      h('div', { class: 'bot-name' }, '🤖 ', userLink(bot.name), bot.online ? h('span', { class: 'online-dot', title: 'онлайн' }) : null),
      h('div', { class: 'bot-desc' }, bot.bio || 'Пользовательский бот'),
      h('div', { class: 'muted' }, blitz ? `Рейтинг: ${blitz.rating}${blitz.provisional ? '?' : ''}` : (bot.ratingHint ? `~${bot.ratingHint}` : '')),
      h('div', { class: 'row gap' },
        h('button', { class: 'primary', onclick: () => quickBot(bot.name) }, 'Играть 5+3'),
        h('button', { onclick: () => challengeDialog(bot.name) }, 'Настроить…'))));
  }
  return scope;
}

function quickBot(name) {
  if (!state.me) { location.hash = '#/login'; return; }
  ws.request({ t: 'challenge', to: name, tc: '5+3', color: 'random', rated: false })
    .catch((e) => toast(e.message, { kind: 'error' }));
}

// ---------------------------------------------------------------- game

function gamePage(scope, id) {
  let game = null;
  let viewPly = null;
  let clockAt = 0;
  let myColor = null;
  let oriented = false;

  const boardBox = h('div', { class: 'game-board' });
  const board = new BoardView(boardBox, { onMove: (uci) => ws.send({ t: 'move', game: id, move: uci }) });
  const top = { box: h('div', { class: 'player-box' }), clock: h('div', { class: 'clock' }) };
  const bottom = { box: h('div', { class: 'player-box' }), clock: h('div', { class: 'clock' }) };
  const moveList = h('div', { class: 'move-list' });
  const controls = h('div', { class: 'controls' });
  const status = h('div', { class: 'game-status hidden' });
  const nav = h('div', { class: 'nav-buttons' },
    h('button', { title: 'В начало', onclick: () => setView(0) }, '⏮'),
    h('button', { title: 'Назад', onclick: () => step(-1) }, '◀'),
    h('button', { title: 'Вперёд', onclick: () => step(1) }, '▶'),
    h('button', { title: 'К последнему ходу', onclick: () => setView(null) }, '⏭'),
    h('button', { title: 'Развернуть доску', onclick: () => { board.flip(); renderPlayers(); } }, '⇅'));

  add(main, h('div', { class: 'game-layout' },
    boardBox,
    h('div', { class: 'game-side' },
      h('div', { class: 'player-row' }, top.box, top.clock),
      h('div', { class: 'panel moves-panel' }, moveList, nav, status, controls),
      h('div', { class: 'player-row' }, bottom.box, bottom.clock)),
    h('div', { class: 'game-chat' }, chatWidget(scope, `game:${id}`, 'Чат партии'))));

  const plies = () => (game ? game.moves.length : 0);
  const live = () => viewPly === null || viewPly === plies();

  function setView(p) {
    viewPly = p === null || p >= plies() ? null : Math.max(0, p);
    renderBoard();
    renderMoves();
  }
  function step(d) { setView((viewPly === null ? plies() : viewPly) + d); }

  function applyFull(g) {
    game = g;
    clockAt = performance.now();
    myColor = state.me ? (g.white.id === state.me.id ? 'white' : g.black.id === state.me.id ? 'black' : null) : null;
    if (!oriented) { board.setOrientation(myColor || 'white'); oriented = true; }
    renderAll();
  }

  function renderAll() { renderBoard(); renderMoves(); renderPlayers(); renderControls(); renderClocks(); }

  function renderBoard() {
    if (!game) return;
    const ply = viewPly === null ? plies() : viewPly;
    const san = game.san[ply - 1] || '';
    board.setPosition(game.fens[ply], {
      lastMove: game.moves[ply - 1] || null,
      check: live() ? game.check : /[+#]$/.test(san),
    });
    if (live() && game.status === 'started' && myColor && game.turn === myColor) board.setLegal(game.legal, myColor);
    else board.setLegal([], null);
  }

  function renderMoves() {
    if (!game) return;
    fill(moveList);
    const current = viewPly === null ? plies() : viewPly;
    const startBlack = game.fens[0].split(' ')[1] === 'b';
    const firstNo = +game.fens[0].split(' ')[5] || 1;
    let row = null;
    game.san.forEach((san, i) => {
      const idx = i + (startBlack ? 1 : 0);
      if (idx % 2 === 0 || row === null) {
        row = h('div', { class: 'move-row' }, h('span', { class: 'move-no' }, `${firstNo + Math.floor(idx / 2)}.`));
        if (idx % 2 === 1) row.appendChild(h('span', { class: 'move' }, '…'));
        moveList.appendChild(row);
      }
      row.appendChild(h('span', {
        class: 'move' + (i + 1 === current ? ' current' : ''),
        onclick: () => setView(i + 1),
      }, san));
    });
    if (live()) moveList.scrollTop = moveList.scrollHeight;
  }

  function renderPlayers() {
    if (!game) return;
    const bottomColor = board.orientation;
    const topColor = bottomColor === 'white' ? 'black' : 'white';
    for (const [slot, color] of [[top, topColor], [bottom, bottomColor]]) {
      const p = game[color];
      const diff = game.ratingDiff ? game.ratingDiff[color] : null;
      fill(slot.box, 
        h('span', { class: 'color-dot ' + color }),
        playerLabel(p),
        diff !== null && diff !== undefined
          ? h('span', { class: diff >= 0 ? 'diff up' : 'diff down' }, ` ${diff >= 0 ? '+' : ''}${diff}`) : null);
      slot.color = color;
    }
    renderClocks();
  }

  function renderClocks() {
    if (!game) return;
    for (const slot of [top, bottom]) {
      const color = slot.color;
      if (!color) continue;
      if (!game.clock) { slot.clock.textContent = '∞'; slot.clock.className = 'clock'; continue; }
      const running = game.status === 'started' && game.clock.running && game.turn === color;
      const ms = game.clock[color] - (running ? performance.now() - clockAt : 0);
      slot.clock.textContent = formatClock(ms);
      slot.clock.className = 'clock' + (running ? ' active' : '') + (ms < 20000 && game.status === 'started' ? ' low' : '');
    }
  }

  function renderControls() {
    if (!game) return;
    fill(controls);
    const started = game.status === 'started';
    if (started && myColor) {
      if (plies() < 2) {
        add(controls, h('button', { onclick: () => ws.send({ t: 'abort', game: id }) }, '✕ Прервать'));
      } else {
        if (game.drawOffer && game.drawOffer !== myColor) {
          add(controls, 
            h('button', { class: 'primary', onclick: () => ws.send({ t: 'draw', game: id, offer: true }) }, '½ Принять ничью'),
            h('button', { onclick: () => ws.send({ t: 'draw', game: id, offer: false }) }, 'Отклонить'));
        } else {
          add(controls, h('button', {
            disabled: game.drawOffer === myColor,
            onclick: () => ws.send({ t: 'draw', game: id, offer: true }),
          }, game.drawOffer === myColor ? 'Ничья предложена' : '½ Ничья'));
        }
        add(controls, h('button', {
          onclick: () => modal('Сдаться?', h('p', {}, 'Партия будет засчитана как поражение.'), [
            ['Сдаться', () => ws.send({ t: 'resign', game: id }), 'danger'], ['Играть дальше', () => {}]]),
        }, '⚑ Сдаться'));
      }
    }
    status.classList.toggle('hidden', started);
    if (!started) {
      fill(status, h('div', { class: 'result-big' }, game.result.replace('1/2', '½').replace('1/2', '½')),
        h('div', {}, resultText(game)));
      if (myColor && game.status !== 'aborted') {
        add(controls, h('button', { class: 'primary', onclick: () => ws.request({ t: 'rematch', game: id })
          .then(() => toast('Предложен реванш')).catch((e) => toast(e.message, { kind: 'error' })) }, '↻ Реванш'));
      }
      add(controls, h('a', { class: 'button', href: `#/analysis/${id}` }, '🔍 Анализ'));
    }
    add(controls, h('a', { class: 'button', href: `/api/games/${id}/pgn` }, '⤓ PGN'));
  }

  scope.on('gameFull', (m) => { if (m.game.id === id) applyFull(m.game); });
  scope.on('gameStart', (m) => { if (m.game.id === id) applyFull(m.game); });
  scope.on('gameMove', (m) => {
    if (!game || m.game !== id) return;
    if (m.ply !== game.moves.length + 1) { ws.send({ t: 'watch', game: id }); return; }
    game.moves.push(m.uci);
    game.san.push(m.san);
    game.fens.push(m.fen);
    Object.assign(game, { fen: m.fen, turn: m.turn, check: m.check, legal: m.legal, clock: m.clock, drawOffer: m.drawOffer });
    clockAt = performance.now();
    renderAll();
  });
  scope.on('gameEnd', (m) => {
    if (!game || m.game !== id) return;
    Object.assign(game, { status: m.status, result: m.result, winner: m.winner, ratingDiff: m.ratingDiff, legal: [], drawOffer: null });
    if (m.clock) { game.clock = m.clock; clockAt = performance.now(); }
    renderAll();
  });
  scope.on('drawOffer', (m) => {
    if (!game || m.game !== id) return;
    game.drawOffer = m.by;
    renderControls();
    if (myColor && m.by !== myColor) toast('Соперник предлагает ничью');
  });
  scope.on('drawDeclined', (m) => {
    if (!game || m.game !== id) return;
    game.drawOffer = null;
    renderControls();
    if (myColor && m.by !== myColor) toast('Ничья отклонена');
  });
  scope.on('error', (m) => { if (m.re === undefined && game) ws.send({ t: 'watch', game: id }); });
  scope.onOpen(() => ws.send({ t: 'watch', game: id }));
  scope.add(() => ws.send({ t: 'unwatch', game: id }));
  scope.every(100, renderClocks);
  const onKey = (e) => {
    if (e.target.tagName === 'INPUT') return;
    if (e.key === 'ArrowLeft') step(-1);
    else if (e.key === 'ArrowRight') step(1);
  };
  document.addEventListener('keydown', onKey);
  scope.add(() => document.removeEventListener('keydown', onKey));
  return scope;
}

// ---------------------------------------------------------------- analysis board

function evalGraph(evals, current, onPick) {
  const w = 600, hgt = 90;
  const n = evals.length;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', `0 0 ${w} ${hgt}`);
  svg.setAttribute('class', 'eval-graph');
  const x = (i) => (n <= 1 ? 0 : (i / (n - 1)) * w);
  const y = (e) => hgt - (winPercent(e) / 100) * hgt;
  let d = `M0 ${hgt} `;
  evals.forEach((e, i) => { d += `L${x(i).toFixed(1)} ${y(e).toFixed(1)} `; });
  d += `L${w} ${hgt} Z`;
  const mk = (tag, attrs) => {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    svg.appendChild(el);
    return el;
  };
  mk('rect', { x: 0, y: 0, width: w, height: hgt, class: 'eg-bg' });
  mk('path', { d, class: 'eg-area' });
  mk('line', { x1: 0, x2: w, y1: hgt / 2, y2: hgt / 2, class: 'eg-mid' });
  if (current !== null) mk('line', { x1: x(current), x2: x(current), y1: 0, y2: hgt, class: 'eg-cursor' });
  svg.addEventListener('click', (e) => {
    const rect = svg.getBoundingClientRect();
    onPick(Math.round(((e.clientX - rect.left) / rect.width) * (n - 1)));
  });
  return svg;
}

const THEME_NAMES = { blunder: 'зевок', mistake: 'ошибка', inaccuracy: 'неточность' };
const JUDGMENT_GLYPH = { inaccuracy: '?!', mistake: '?', blunder: '??' };
const JUDGMENT_NAME = { inaccuracy: 'Неточность', mistake: 'Ошибка', blunder: 'Зевок' };

function analysisPage(scope, gameId) {
  let initialFen = START_FEN;
  let line = { moves: [], san: [], fens: [START_FEN] };
  let ply = 0;
  let game = null;          // stored game being analysed
  let analysis = null;      // server analysis of that game
  let engineOn = false;
  let engineLines = new Map();
  let legalReq = 0;

  const boardBox = h('div', { class: 'game-board' });
  const evalBar = h('div', { class: 'eval-bar' }, h('div', { class: 'eval-fill' }), h('div', { class: 'eval-text' }));
  const board = new BoardView(boardBox, { onMove: playMove });
  const header = h('div', { class: 'analysis-header' });
  const moveList = h('div', { class: 'move-list' });
  const enginePanel = h('div', { class: 'engine-panel' });
  const engineToggle = h('input', { type: 'checkbox' });
  const graphBox = h('div', { class: 'graph-box' });
  const summaryBox = h('div', { class: 'summary-box' });
  const hint = h('div', { class: 'hint-box' });
  const fenInput = h('input', { class: 'fen-input', spellcheck: false });
  const pgnInput = h('textarea', { rows: 4, placeholder: 'Вставьте PGN…' });

  add(main, h('div', { class: 'game-layout analysis' },
    h('div', { class: 'board-with-bar' }, evalBar, boardBox),
    h('div', { class: 'game-side' },
      header,
      h('div', { class: 'panel' },
        h('label', { class: 'check engine-toggle' }, engineToggle, ` Движок (${state.engine || 'сервер'})`),
        enginePanel),
      h('div', { class: 'panel moves-panel' }, moveList,
        h('div', { class: 'nav-buttons' },
          h('button', { onclick: () => setPly(0) }, '⏮'),
          h('button', { onclick: () => setPly(ply - 1) }, '◀'),
          h('button', { onclick: () => setPly(ply + 1) }, '▶'),
          h('button', { onclick: () => setPly(line.moves.length) }, '⏭'),
          h('button', { title: 'Развернуть', onclick: () => board.flip() }, '⇅')),
        hint),
      graphBox, summaryBox,
      h('div', { class: 'panel' },
        h('label', {}, 'FEN', fenInput),
        h('div', { class: 'row gap' },
          h('button', { onclick: () => loadFen(fenInput.value) }, 'Открыть FEN'),
          h('button', { onclick: () => loadFen(START_FEN) }, 'Начальная позиция')),
        pgnInput,
        h('button', { onclick: loadPgn }, 'Загрузить PGN')))));

  engineToggle.addEventListener('change', () => {
    engineOn = engineToggle.checked;
    if (engineOn) startEngine(); else stopEngine();
  });

  function commonPrefix() {
    if (!game) return 0;
    let i = 0;
    while (i < line.moves.length && i < game.moves.length && line.moves[i] === game.moves[i]) i++;
    return i;
  }

  async function setLine(fen, moves) {
    const r = await ws.request({ t: 'position', fen, moves });
    initialFen = r.initialFen;
    line = { moves: r.moves, san: r.san, fens: r.fens };
    return r;
  }

  async function playMove(uci) {
    try {
      await setLine(initialFen, line.moves.slice(0, ply).concat([uci]));
      setPly(ply + 1);
    } catch (e) { toast(e.message, { kind: 'error' }); setPly(ply); }
  }

  async function loadFen(fen) {
    try {
      await setLine(fen.trim() || START_FEN, []);
      game = null; analysis = null;
      renderHeader();
      setPly(0);
    } catch (e) { toast(e.message, { kind: 'error' }); }
  }

  async function loadPgn() {
    try {
      const r = await api('POST', '/api/pgn/parse', { pgn: pgnInput.value });
      initialFen = r.initialFen;
      line = { moves: r.moves, san: r.san, fens: r.fens };
      game = null; analysis = null;
      fill(header, h('div', { class: 'panel-title' },
        `${r.headers.White || '?'} – ${r.headers.Black || '?'} ${r.headers.Result || ''}`));
      renderAnalysis();
      setPly(0);
    } catch (e) { toast(e.message, { kind: 'error' }); }
  }

  function setPly(p) {
    ply = Math.max(0, Math.min(line.moves.length, p));
    const fen = line.fens[ply];
    const san = line.san[ply - 1] || '';
    board.setPosition(fen, { lastMove: line.moves[ply - 1] || null, check: /[+#]$/.test(san) });
    fenInput.value = fen;
    const req = ++legalReq;
    ws.request({ t: 'position', fen }).then((r) => {
      if (req !== legalReq || !scope.alive) return;
      board.setLegal(r.legal, 'both');
    }).catch(() => {});
    renderMoves();
    renderHint();
    renderGraph();
    updateEvalBar();
    if (engineOn) startEngine();
  }

  function renderMoves() {
    fill(moveList);
    const prefix = commonPrefix();
    const startBlack = line.fens[0].split(' ')[1] === 'b';
    const firstNo = +line.fens[0].split(' ')[5] || 1;
    let row = null;
    line.san.forEach((san, i) => {
      const idx = i + (startBlack ? 1 : 0);
      if (idx % 2 === 0 || row === null) {
        row = h('div', { class: 'move-row' }, h('span', { class: 'move-no' }, `${firstNo + Math.floor(idx / 2)}.`));
        if (idx % 2 === 1) row.appendChild(h('span', { class: 'move' }, '…'));
        moveList.appendChild(row);
      }
      const judgment = analysis && i < prefix ? analysis.moves[i].judgment : null;
      row.appendChild(h('span', {
        class: 'move' + (i + 1 === ply ? ' current' : '') + (judgment ? ` j-${judgment}` : ''),
        onclick: () => setPly(i + 1),
      }, san + (judgment ? JUDGMENT_GLYPH[judgment] : '')));
    });
    const cur = moveList.querySelector('.current');
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }

  function renderHint() {
    fill(hint);
    if (!analysis || ply === 0 || ply > commonPrefix()) return;
    const info = analysis.moves[ply - 1];
    const before = analysis.evals[ply - 1];
    const after = analysis.evals[ply];
    add(hint, h('div', {}, `Оценка: ${formatScore(after)}`));
    if (info.judgment) {
      add(hint, h('div', { class: `j-${info.judgment}` },
        `${JUDGMENT_NAME[info.judgment]} (${line.san[ply - 1]}). `,
        before.bestSan ? `Лучше: ${before.bestSan}` : ''));
    }
  }

  function renderGraph() {
    fill(graphBox);
    if (!analysis) return;
    graphBox.appendChild(evalGraph(analysis.evals, Math.min(ply, analysis.evals.length - 1), (p) => {
      if (commonPrefix() >= p) setPly(p);
      else if (game) { setLine(game.initialFen, game.moves).then(() => setPly(p)); }
    }));
  }

  function renderAnalysis() {
    fill(summaryBox);
    if (!game) return;
    if (analysis) {
      const s = analysis.summary;
      const row = (label, key) => h('tr', {}, h('td', {}, label), h('td', {}, String(s.white[key] ?? '–')), h('td', {}, String(s.black[key] ?? '–')));
      add(summaryBox, h('div', { class: 'panel' },
        h('div', { class: 'panel-title' }, `Анализ: ${analysis.engine}, глубина ${analysis.depth}`),
        h('table', { class: 'table summary' },
          h('thead', {}, h('tr', {}, h('th', {}), h('th', {}, game.white.name), h('th', {}, game.black.name))),
          h('tbody', {},
            row('Точность, %', 'accuracy'), row('Ср. потеря (cp)', 'acpl'),
            row('Неточности ?!', 'inaccuracies'), row('Ошибки ?', 'mistakes'), row('Зевки ??', 'blunders')))));
    } else if (game.moves.length) {
      const btn = h('button', { class: 'primary' }, 'Запросить анализ сервера');
      const progress = h('div', { class: 'progress hidden' }, h('div', { class: 'progress-fill' }));
      btn.addEventListener('click', async () => {
        if (!state.me) { location.hash = '#/login'; return; }
        try {
          const r = await api('POST', `/api/games/${game.id}/analysis`, {});
          btn.disabled = true;
          progress.classList.remove('hidden');
          if (r.status === 'done') loadGame();
        } catch (e) { toast(e.message, { kind: 'error' }); }
      });
      scope.on('analysisProgress', (m) => {
        if (m.game !== game.id) return;
        progress.classList.remove('hidden');
        btn.disabled = true;
        progress.firstChild.style.width = `${(100 * m.done) / m.total}%`;
      });
      add(summaryBox, h('div', { class: 'panel' }, btn, progress,
        h('div', { class: 'muted' }, 'Сервер прогонит каждую позицию через движок, посчитает точность и создаст задачи из ваших ошибок.')));
    }
  }

  function renderHeader() {
    fill(header);
    if (!game) return;
    add(header, h('div', { class: 'panel' },
      h('div', { class: 'analysis-players' }, playerLabel(game.white), ' – ', playerLabel(game.black)),
      h('div', { class: 'muted' }, resultText(game), game.tc ? ` · ${game.tc.name}` : '',
        game.rated ? ' · рейтинговая' : ''),
      h('div', { class: 'row gap' },
        h('a', { class: 'button', href: `/api/games/${game.id}/pgn` }, '⤓ PGN'),
        game.source === 'live' ? h('a', { class: 'button', href: `#/game/${game.id}` }, 'Страница партии') : null)));
  }

  function updateEvalBar() {
    let score = null;
    if (engineOn && engineLines.has(1)) score = engineLines.get(1).score;
    else if (analysis && ply < analysis.evals.length && ply <= commonPrefix()) score = analysis.evals[ply];
    const fill = evalBar.querySelector('.eval-fill');
    const text = evalBar.querySelector('.eval-text');
    const pct = score ? winPercent(score) : 50;
    fill.style.height = `${pct}%`;
    text.textContent = score ? formatScore(score) : '';
  }

  function renderEngine() {
    fill(enginePanel);
    if (!engineOn) return;
    const lines = [...engineLines.values()].sort((a, b) => a.multipv - b.multipv);
    if (!lines.length) add(enginePanel, h('div', { class: 'muted' }, 'Думаю…'));
    for (const l of lines) {
      add(enginePanel, h('div', { class: 'engine-line' },
        h('span', { class: 'engine-score' }, formatScore(l.score)), ' ',
        h('span', { class: 'muted' }, `d${l.depth} `),
        l.pvSan.slice(0, 8).join(' ')));
    }
    updateEvalBar();
  }

  function startEngine() {
    engineLines = new Map();
    renderEngine();
    const fen = line.fens[ply];
    ws.send({ t: 'analyse', fen, movetime: 15000, multipv: 2 });
  }
  function stopEngine() {
    ws.send({ t: 'analyseStop' });
    engineLines = new Map();
    renderEngine();
  }
  const onEval = (m) => {
    if (!engineOn || m.fen !== line.fens[ply]) return;
    if (m.multipv !== undefined) engineLines.set(m.multipv || 1, m);
    renderEngine();
  };
  scope.on('eval', onEval);
  scope.on('evalDone', onEval);
  scope.add(() => { if (engineOn) ws.send({ t: 'analyseStop' }); });
  scope.on('analysis', (m) => {
    if (game && m.game === game.id) { analysis = m.analysis; renderAnalysis(); setPly(ply); }
  });
  scope.on('analysisError', (m) => { if (game && m.game === game.id) toast(`Анализ не удался: ${m.error}`, { kind: 'error' }); });

  const onKey = (e) => {
    if (['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (e.key === 'ArrowLeft') setPly(ply - 1);
    else if (e.key === 'ArrowRight') setPly(ply + 1);
  };
  document.addEventListener('keydown', onKey);
  scope.add(() => document.removeEventListener('keydown', onKey));

  async function loadGame() {
    try {
      game = await api('GET', `/api/games/${gameId}`);
      if (!scope.alive) return;
      analysis = game.analysis || null;
      if (!analysis) {
        const r = await api('GET', `/api/games/${gameId}/analysis`);
        if (r.status === 'done') analysis = r.analysis;
      }
      initialFen = game.initialFen;
      line = { moves: game.moves.slice(), san: game.san.slice(), fens: game.fens.slice() };
      if (state.me && game.black.id === state.me.id) board.setOrientation('black');
      renderHeader();
      renderAnalysis();
      setPly(game.status === 'started' ? line.moves.length : 0);
    } catch (e) { toast(e.message, { kind: 'error' }); }
  }

  scope.onOpen(() => {
    if (gameId) {
      ws.send({ t: 'watch', game: gameId });
      if (!game) loadGame();
    } else if (!line.moves.length && ply === 0) {
      setPly(0);
    }
  });
  if (gameId) scope.add(() => ws.send({ t: 'unwatch', game: gameId }));
  return scope;
}

// ---------------------------------------------------------------- profile

async function profilePage(scope, name) {
  let user;
  try { user = await api('GET', `/api/users/${encodeURIComponent(name)}`); } catch (e) {
    if (scope.alive) add(main, h('div', { class: 'panel' }, h('h2', {}, 'Пользователь не найден')));
    return scope;
  }
  if (!scope.alive) return scope;
  const isMe = state.me && state.me.id === user.id;
  const games = h('tbody');
  let offset = 0;
  const more = h('button', { onclick: loadMore }, 'Ещё');
  async function loadMore() {
    const rows = await api('GET', `/api/users/${encodeURIComponent(name)}/games?limit=30&offset=${offset}`);
    offset += rows.length;
    rows.forEach((g) => games.appendChild(gameRow(g)));
    more.classList.toggle('hidden', rows.length < 30);
  }
  const ratings = h('div', { class: 'rating-cards' });
  for (const perf of PERF_ORDER) {
    const r = user.ratings[perf];
    if (!r) continue;
    add(ratings, h('div', { class: 'rating-card' },
      h('div', { class: 'perf-name' }, PERF_NAMES[perf]),
      h('div', { class: 'perf-rating' }, `${r.rating}${r.provisional ? '?' : ''}`),
      h('div', { class: 'muted' }, `${r.games} игр · +${r.wins} =${r.draws} −${r.losses}`)));
  }
  if (!ratings.childNodes.length) add(ratings, h('div', { class: 'muted', style: { gridColumn: '1 / -1' } }, 'Пока нет рейтинговых партий'));
  add(main, h('div', { class: 'profile' },
    h('div', { class: 'panel' },
      h('h2', {}, user.title ? h('span', { class: 'title' }, user.title) : null, ' ', user.name,
        user.online ? h('span', { class: 'online-dot', title: 'онлайн' }) : null),
      user.bio ? h('p', {}, user.bio) : null,
      h('div', { class: 'muted' }, `На сайте с ${new Date(user.createdAt).toLocaleDateString('ru-RU')} · партий: ${user.gameCount}`),
      user.playing.length ? h('div', {}, 'Играет сейчас: ', user.playing.map((id) => h('a', { href: `#/game/${id}` }, id + ' '))) : null,
      h('div', { class: 'row gap' },
        !isMe ? h('button', { class: 'primary', onclick: () => challengeDialog(user.name) }, '⚔ Вызвать') : null,
        !isMe && state.me ? h('a', { class: 'button', href: `#/messages/${encodeURIComponent(user.name)}` }, '✉ Написать') : null,
        h('a', { class: 'button', href: `/api/users/${encodeURIComponent(user.name)}/games.pgn` }, '⤓ Все партии (PGN)'))),
    h('div', { class: 'panel' }, h('div', { class: 'panel-title' }, 'Рейтинги'), ratings),
    h('div', { class: 'panel' }, h('div', { class: 'panel-title' }, 'Партии'),
      h('table', { class: 'table' }, h('thead', {}, h('tr', {},
        h('th', {}, 'Когда'), h('th', {}, 'Белые'), h('th', {}, 'Чёрные'), h('th', {}, 'Итог'),
        h('th', {}, 'Тип'), h('th', {}, 'Ходов'))), games), more)));
  await loadMore();
  return scope;
}

// ---------------------------------------------------------------- import

function importPage(scope) {
  const text = h('textarea', { rows: 14, placeholder: '[Event "..."]\n\n1. e4 e5 2. Nf3 ...' });
  const file = h('input', { type: 'file', accept: '.pgn,text/plain' });
  const out = h('div');
  file.addEventListener('change', async () => {
    if (file.files[0]) text.value = await file.files[0].text();
  });
  const submit = async () => {
    if (!state.me) { location.hash = '#/login'; return; }
    try {
      const r = await api('POST', '/api/import', { pgn: text.value });
      fill(out, h('p', {}, `Импортировано партий: ${r.games.length}`),
        h('div', { class: 'row gap wrap' }, r.games.map((id, i) => h('a', { class: 'button', href: `#/analysis/${id}` }, `Партия ${i + 1}`))),
        r.errors.length ? h('div', { class: 'error' }, r.errors.map((e) => h('div', {}, e))) : null);
    } catch (e) { toast(e.message, { kind: 'error' }); }
  };
  add(main, h('div', { class: 'panel narrow' },
    h('h2', {}, 'Импорт PGN'),
    h('p', { class: 'muted' }, 'Партии сохраняются в вашем профиле, их можно анализировать движком. Экспорт — кнопка PGN у любой партии или в профиле.'),
    file, text, h('button', { class: 'primary', onclick: submit }, 'Импортировать'), out));
  return scope;
}

// ---------------------------------------------------------------- training

function trainingPage(scope, mode) {
  const mistakes = mode === 'mistakes';
  let puzzle = null;
  let played = [];
  let line = [];
  let finished = false;
  const boardBox = h('div', { class: 'game-board' });
  const board = new BoardView(boardBox, { onMove });
  const info = h('div', { class: 'panel puzzle-info' });
  const feedback = h('div', { class: 'feedback' });
  const buttons = h('div', { class: 'row gap' });
  add(main, h('div', { class: 'game-layout' }, boardBox, h('div', { class: 'game-side' },
    h('div', { class: 'tabs' },
      h('a', { href: '#/training', class: mistakes ? '' : 'active' }, 'Задачи'),
      h('a', { href: '#/training/mistakes', class: mistakes ? 'active' : '' }, 'Мои ошибки')),
    info, h('div', { class: 'panel' }, feedback, buttons))));

  async function show(moves, movable) {
    const r = await ws.request({ t: 'position', fen: puzzle.fen, moves });
    board.setPosition(r.fen, { lastMove: moves[moves.length - 1] || null, check: r.check });
    board.setLegal(movable ? r.legal : [], movable ? puzzle.color : null);
  }

  async function next() {
    fill(feedback);
    fill(buttons);
    finished = false;
    let r;
    try {
      r = await api('GET', '/api/puzzles/next' + (mistakes ? '?mode=mistakes' : ''));
    } catch (e) {
      fill(info, h('p', {}, e.status === 401 ? 'Войдите, чтобы тренировать свои ошибки.' : e.message));
      return;
    }
    if (!scope.alive) return;
    puzzle = r.puzzle;
    if (!puzzle) {
      fill(info, mistakes
        ? h('div', {}, h('h3', {}, 'Ошибок для разбора нет'),
          h('p', { class: 'muted' }, 'Сыграйте партию и запустите её анализ: позиции, где вы ошиблись, появятся здесь.'))
        : h('div', {}, h('h3', {}, 'Задач пока нет'),
          h('p', { class: 'muted' }, 'Загрузите базу задач lichess (CC0): скачайте lichess_db_puzzle.csv.zst с database.lichess.org, распакуйте и выполните:'),
          h('pre', {}, 'python -m chesslab import-puzzles lichess_db_puzzle.csv --limit 50000')));
      board.setPosition(START_FEN);
      board.setLegal([], null);
      return;
    }
    played = [];
    line = puzzle.setup ? [puzzle.setup] : [];
    board.setOrientation(puzzle.color);
    fill(info, 
      h('h3', {}, `Ваш ход: ${puzzle.color === 'white' ? 'белые' : 'чёрные'}`),
      h('div', { class: 'muted' }, mistakes ? `Из вашей партии ${puzzle.gameId}: найдите ход сильнее сыгранного.`
        : `Задача #${puzzle.id} · рейтинг ${puzzle.rating}${r.rating ? ` · ваш рейтинг ${r.rating}` : ''}`),
      puzzle.themes.length ? h('div', { class: 'muted small' }, puzzle.themes.map((t) => THEME_NAMES[t] || t).join(', ')) : null);
    await show([], false);
    if (puzzle.setup) setTimeout(() => { if (scope.alive) show(line, true); }, 600);
    else show(line, true);
  }

  async function onMove(uci) {
    if (!puzzle || finished) return;
    played.push(uci);
    let r;
    try {
      r = await api('POST', `/api/puzzles/${puzzle.id}/check`, { moves: played });
    } catch (e) { toast(e.message, { kind: 'error' }); return; }
    line.push(uci);
    if (r.status === 'continue') {
      fill(feedback, h('div', { class: 'good' }, '✓ Верно, продолжайте'));
      await show(line, false);
      line.push(r.reply);
      setTimeout(() => { if (scope.alive) show(line, true); }, 400);
      return;
    }
    finished = true;
    const diff = r.ratingDiff !== undefined ? ` (${r.ratingDiff >= 0 ? '+' : ''}${r.ratingDiff})` : '';
    if (r.status === 'win') {
      fill(feedback, h('div', { class: 'good big' }, `✓ Решено!${diff}`));
      await show(line, false);
    } else {
      fill(feedback, h('div', { class: 'bad big' }, `✗ Не то${diff}`));
      await show(line, false);
      add(buttons, h('button', { onclick: () => showSolution(r.solution) }, 'Показать решение'));
    }
    add(buttons, h('button', { class: 'primary', onclick: next }, 'Следующая →'));
  }

  async function showSolution(solution) {
    const base = puzzle.setup ? [puzzle.setup] : [];
    for (let i = 0; i <= solution.length; i++) {
      if (!scope.alive) return;
      await show(base.concat(solution.slice(0, i)), false);
      await new Promise((r) => setTimeout(r, 700));
    }
  }

  scope.onOpen(() => { if (!puzzle) next(); });
  return scope;
}

// ---------------------------------------------------------------- leaderboard, tv

async function topPage(scope) {
  const tabs = h('div', { class: 'tabs' });
  const body = h('tbody');
  add(main, h('div', { class: 'panel narrow' }, h('h2', {}, 'Рейтинг'), tabs, h('table', { class: 'table' },
    h('thead', {}, h('tr', {}, h('th', {}, '#'), h('th', {}, 'Игрок'), h('th', {}, 'Рейтинг'), h('th', {}, 'Партий'))), body)));
  async function load(perf) {
    fill(tabs, ...PERF_ORDER.map((p) => h('a', { href: '#/top', class: p === perf ? 'active' : '', onclick: (e) => { e.preventDefault(); load(p); } }, PERF_NAMES[p])));
    const rows = await api('GET', `/api/leaderboard/${perf}`);
    fill(body, ...rows.map((r, i) => h('tr', {},
      h('td', {}, i + 1), h('td', {}, r.title ? h('span', { class: 'title' }, r.title + ' ') : null, userLink(r.name)),
      h('td', {}, `${r.rating}${r.provisional ? '?' : ''}`), h('td', {}, r.games))));
    if (!rows.length) body.appendChild(h('tr', {}, h('td', { colspan: 4, class: 'muted' }, 'Пока пусто')));
  }
  await load('blitz');
  return scope;
}

function tvPage(scope) {
  const grid = h('div', { class: 'tv-grid' });
  add(main, h('div', { class: 'panel' }, h('h2', {}, 'Партии онлайн'), grid));
  async function refresh() {
    const games = await api('GET', '/api/live');
    if (!scope.alive) return;
    fill(grid);
    if (!games.length) add(grid, h('div', { class: 'muted' }, 'Сейчас партий нет. Сыграйте с ботом — и она появится здесь.'));
    for (const g of games) {
      const cell = h('a', { class: 'tv-cell', href: `#/game/${g.id}` });
      const b = new BoardView(cell, { interactive: false, coords: false, small: true });
      b.setPosition(g.fen, { lastMove: g.lastMove });
      add(cell, h('div', { class: 'tv-names' }, `${g.white.name} – ${g.black.name}`),
        h('div', { class: 'muted small' }, `${g.tc ? g.tc.name : '∞'} ${g.rated ? '★' : ''}`));
      add(grid, cell);
    }
  }
  refresh();
  scope.every(4000, refresh);
  return scope;
}

// ---------------------------------------------------------------- settings, messages

async function settingsPage(scope) {
  if (!state.me) { location.hash = '#/login'; return scope; }
  const tokens = h('tbody');
  const tokenName = h('input', { placeholder: 'Название токена (например, my-engine)' });
  const newToken = h('div');
  const bio = h('textarea', { rows: 3, maxlength: 400, value: state.me.bio || '' });
  async function loadTokens() {
    const rows = await api('GET', '/api/tokens');
    fill(tokens, ...rows.map((t) => h('tr', {},
      h('td', {}, t.name), h('td', {}, timeAgo(t.createdAt)), h('td', {}, t.lastUsed ? timeAgo(t.lastUsed) : '—'),
      h('td', {}, h('button', { onclick: async () => { await api('DELETE', `/api/tokens/${t.id}`); loadTokens(); } }, 'Удалить')))));
  }
  const origin = location.origin.replace(/^http/, 'ws');
  add(main, h('div', { class: 'settings' },
    h('div', { class: 'panel' }, h('h2', {}, 'Профиль'), bio,
      h('button', { onclick: async () => {
        const r = await api('POST', '/api/account/profile', { bio: bio.value });
        state.me = r.user; toast('Сохранено');
      } }, 'Сохранить')),
    h('div', { class: 'panel' }, h('h2', {}, 'API-токены'),
      h('p', { class: 'muted' }, 'Токен даёт доступ к аккаунту по протоколу ChessLab (WebSocket /ws, заголовок Authorization: Bearer …). Нужен для ботов и скриптов.'),
      h('table', { class: 'table' }, h('thead', {}, h('tr', {}, h('th', {}, 'Имя'), h('th', {}, 'Создан'), h('th', {}, 'Использован'), h('th', {}))), tokens),
      h('div', { class: 'row gap' }, tokenName, h('button', { class: 'primary', onclick: async () => {
        const r = await api('POST', '/api/tokens', { name: tokenName.value });
        fill(newToken, h('p', {}, 'Скопируйте токен — он больше не будет показан:'), h('pre', { class: 'token' }, r.token),
          h('p', { class: 'muted' }, 'Подключить движок как бота:'),
          h('pre', {}, `python -m chesslab bridge --url ${origin}/ws --token ${r.token} --engine stockfish`));
        loadTokens();
      } }, 'Создать')),
      newToken),
    h('div', { class: 'panel' }, h('h2', {}, 'Аккаунт бота'),
      h('p', { class: 'muted' }, 'Аккаунт-бот играет через движок: принимает вызовы и не участвует в общем пуле. Превратить можно только аккаунт без сыгранных партий; создайте отдельный аккаунт для движка.'),
      state.me.bot ? h('p', {}, '✓ Это аккаунт бота') : h('button', { onclick: async () => {
        try { await api('POST', '/api/account/bot', {}); toast('Теперь это аккаунт бота'); ws.reconnect(); } catch (e) { toast(e.message, { kind: 'error' }); }
      } }, 'Сделать аккаунтом бота'))));
  await loadTokens();
  return scope;
}

async function messagesPage(scope, name) {
  if (!state.me) { location.hash = '#/login'; return scope; }
  const list = h('div', { class: 'dm-list' });
  const to = h('input', { placeholder: 'Имя собеседника' });
  const chatBox = h('div', { class: 'dm-chat' });
  add(main, h('div', { class: 'messages' },
    h('div', { class: 'panel' }, h('div', { class: 'panel-title' }, 'Диалоги'), list,
      h('div', { class: 'row gap' }, to, h('button', { onclick: () => { if (to.value.trim()) location.hash = `#/messages/${encodeURIComponent(to.value.trim())}`; } }, 'Написать'))),
    chatBox));
  const partners = await api('GET', '/api/messages');
  if (!scope.alive) return scope;
  fill(list, ...partners.map((p) => h('a', { class: 'live-item' + (p.name === name ? ' active' : ''), href: `#/messages/${encodeURIComponent(p.name)}` },
    p.name, p.online ? h('span', { class: 'online-dot' }) : null)));
  if (!partners.length) add(list, h('div', { class: 'muted' }, 'Пока пусто'));
  if (name) add(chatBox, chatWidget(scope, `dm:${name}`, `Диалог с ${name}`));
  return scope;
}

// ---------------------------------------------------------------- router

const ROUTES = [
  [/^#?\/?$/, (scope) => lobbyPage(scope)],
  [/^#\/login$/, (scope) => authPage(scope, 'login')],
  [/^#\/register$/, (scope) => authPage(scope, 'register')],
  [/^#\/bots$/, (scope) => botsPage(scope)],
  [/^#\/game\/(\w+)$/, (scope, id) => gamePage(scope, id)],
  [/^#\/analysis(?:\/(\w+))?$/, (scope, id) => analysisPage(scope, id)],
  [/^#\/@\/([^/]+)$/, (scope, name) => profilePage(scope, decodeURIComponent(name))],
  [/^#\/import$/, (scope) => importPage(scope)],
  [/^#\/training(?:\/(mistakes))?$/, (scope, mode) => trainingPage(scope, mode)],
  [/^#\/top$/, (scope) => topPage(scope)],
  [/^#\/tv$/, (scope) => tvPage(scope)],
  [/^#\/settings$/, (scope) => settingsPage(scope)],
  [/^#\/messages(?:\/([^/]+))?$/, (scope, name) => messagesPage(scope, name ? decodeURIComponent(name) : null)],
];
let current = null;

async function route() {
  if (current) current.dispose();
  const scope = new Scope();
  current = scope;
  fill(main);
  const hash = location.hash || '#/';
  for (const a of document.querySelectorAll('.nav a')) {
    const target = a.getAttribute('href');
    a.classList.toggle('active', target === '#/' ? hash === '#/' : hash.startsWith(target));
  }
  for (const [re, page] of ROUTES) {
    const m = hash.match(re);
    if (m) {
      try {
        await page(scope, ...m.slice(1));
      } catch (e) {
        console.error(e);
        if (scope.alive) add(main, h('div', { class: 'panel' }, h('h2', {}, 'Ошибка'), h('p', {}, e.message)));
      }
      return;
    }
  }
  add(main, h('div', { class: 'panel' }, h('h2', {}, 'Страница не найдена')));
}

window.addEventListener('hashchange', route);
renderAccount();
api('GET', '/api/me').then((r) => { state.me = r.user; renderAccount(); }).finally(route);
