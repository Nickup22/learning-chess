// A live (or finished) game: board, clocks, moves, offers, assists against bots and the result.

import { Board } from '../board.js';
import { kingSquare, material, moveNumber, premoveDests, sanNode, START_FEN } from '../chess.js';
import { classBadge, CLASSES, explain } from '../classes.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { pieceURL } from '../pieces.js';
import { sound } from '../sound.js';
import { app, settings } from '../state.js';
import {
  avatar, confirmSheet, deadlineText, empty, fill, formatClock, formatScore, h, pageTop, playerName, resultText, sheet,
  spinner, STATUS_TEXT, tcDays, tcLabel, timeLeft, toast, winPercent,
} from '../ui.js';
import { tr } from '../i18n.js';
import { reportSheet } from '../report.js';

export async function render(main, [id], ctx) {
  ctx.immersive(true);
  ctx.title(tr('Партия'), { back: true });
  main.append(spinner(tr('Загружаем партию…')));


  let game = null;
  let myColor = null;
  let viewPly = null;           // null: follow the game; a number: browsing history
  let board = null;
  let clockSnap = null, clockAt = 0;
  let evalScore = null;
  let hintStage = { ply: -1, step: 0 };
  const reviews = new Map();    // ply -> review reply (assist)
  let offer = null;             // {kind: 'draw'|'takeback'}
  let premove = null;           // UCI chosen while the opponent thinks; played when our turn comes
  let resultShown = false;
  let wakeLock = null;
  let timer = null;
  let alive = true;               // false once the user has left the page

  // -- elements
  const root = h('div', { class: 'game' });
  const topBar = pageTop(tr('Партия'), [
    h('button', { class: 'icon-btn', 'aria-label': tr('Перевернуть доску'), onclick: () => flip() }, icon('flip'))]);
  const bars = { top: playerBarEl(), bottom: playerBarEl() };
  const evalBar = h('div', { class: 'eval-bar hidden' }, h('div', { class: 'white-part' }), h('div', { class: 'eval-text' }));
  const boardHolder = h('div', { class: 'board-holder' });
  const boardWrap = h('div', { class: 'game-board-wrap' }, evalBar, boardHolder);
  const statusLine = h('div', { class: 'status-line' });
  const coach = h('div', { class: 'coach hidden' });
  const offerBar = h('div', { class: 'hidden' });
  const moves = h('div', { class: 'moves-strip' });
  const actions = h('div', { class: 'action-bar' });
  const gameMain = h('div', { class: 'game-main' }, topBar, bars.top.el, boardWrap, bars.bottom.el);
  // The step buttons stay put: offers and coach text come and go below them.
  const side = h('div', { class: 'side-panel' }, statusLine, movesNav(), offerBar, coach, actions);
  root.append(gameMain, side);

  function movesNav() {
    return h('div', { class: 'row', style: { gap: '0', flexWrap: 'nowrap' } },
      h('button', { class: 'icon-btn', 'aria-label': tr('Предыдущий ход'), onclick: () => step(-1) }, icon('back')),
      h('div', { style: { flex: '1', minWidth: '0' } }, moves),
      h('button', { class: 'icon-btn', 'aria-label': tr('Следующий ход'), onclick: () => step(1) }, icon('next')));
  }

  function playerBarEl() {
    const el = h('div', { class: 'player-bar' });
    const av = h('span');
    const name = h('div');
    const captured = h('div', { class: 'captured' });
    const clock = h('div', { class: 'clock none' });
    el.append(av, h('div', { class: 'who' }, name, captured), clock);
    return { el, av, name, captured, clock };
  }

  // -- data

  async function load() {
    const res = await app.socket.request({ t: 'watch', game: id }).catch(() => null);
    if (res && res.game) return res.game;
    return api('GET', `/api/games/${id}`);
  }

  function colorOf(g) {
    if (!app.me) return null;
    if (g.white.id === app.me.id) return 'white';
    if (g.black.id === app.me.id) return 'black';
    return null;
  }

  const live = () => game && game.status === 'started';
  // Correspondence: days per move and a deadline instead of a ticking clock; leaving the page is fine.
  const daily = () => game && tcDays(game.tc) > 0;
  const opponentColor = () => (myColor === 'white' ? 'black' : 'white');
  const opponentIsBot = () => myColor && game[opponentColor()].bot;
  const assistsOn = () => live() && game.assists && myColor && opponentIsBot();
  const shownPly = () => (viewPly === null ? game.moves.length : viewPly);
  const canPremove = () => viewPly === null && live() && myColor && game.turn !== myColor && settings.get('premoves');

  function setGame(g) {
    game = g;
    myColor = colorOf(g);
    setClock(g.clock);
    const opp = myColor ? g[opponentColor()] : null;
    const what = opp ? `${opp.name}${opp.profile ? ' · ' + tr(opp.profile.name) : ''}` : `${g.white.name} — ${g.black.name}`;
    topBar.setTitle(`${what} · ${tcLabel(g.tc)}`);
    ctx.title(what, { back: true });
  }

  function setClock(clock) {
    clockSnap = clock ? { ...clock } : null;
    clockAt = performance.now();
  }

  // -- rendering

  function renderAll(animate = false) {
    renderBoard(animate);
    renderBars();
    renderMoves();
    renderStatus();
    renderActions();
    renderEval();
    playPremove();
  }

  function renderBoard(animate) {
    const ply = shownPly();
    const fen = game.fens[ply] || game.fen;
    const lastMove = ply > 0 ? game.moves[ply - 1] : null;
    const san = ply > 0 ? game.san[ply - 1] : '';
    const checkColor = fen.split(' ')[1] === 'w' ? 'white' : 'black';
    const check = /[+#]$/.test(san) ? kingSquare(fen, checkColor) : null;
    board.setPosition(fen, { lastMove, check, animate });
    const movable = viewPly === null && live() && myColor && game.turn === myColor;
    if (movable) board.setMovable(myColor, game.legal);
    else if (canPremove()) board.setMovable(myColor, premoveDests(fen, myColor), { premove: true });
    else board.setMovable(null, []);
    board.setPremove(viewPly === null ? premove : null);
    const review = ply > 0 ? reviews.get(ply - 1) : null;
    board.setBadge(review && review.class ? { square: review.move.slice(2, 4), cls: review.class } : null);
    board.setArrows([]);
    board.setMarks([]);
  }

  function renderBars() {
    const bottomColor = board.orientation;
    const topColor = bottomColor === 'white' ? 'black' : 'white';
    const fen = game.fens[shownPly()] || game.fen;
    const mat = material(fen, game.initialFen);
    for (const [pos, color] of [['top', topColor], ['bottom', bottomColor]]) {
      const bar = bars[pos];
      const p = game[color];
      fill(bar.av, avatar(p.name, { bot: p.bot }));
      fill(bar.name, playerName(p));
      const caps = mat.captured[color];
      const adv = color === 'white' ? mat.advantage : -mat.advantage;
      let prev = null;
      fill(bar.captured, caps.map((pc) => {
        const el = h('i', { class: prev && prev !== pc ? 'gap' : '', style: { backgroundImage: pieceURL(pc) } });
        prev = pc;
        return el;
      }), adv > 0 ? h('span', { class: 'adv' }, `+${adv}`) : null);
      bar.el.classList.toggle('to-move', live() && game.turn === color);
    }
    renderClocks();
  }

  function clockValue(color) {
    if (!clockSnap) return null;
    let v = clockSnap[color];
    if (clockSnap.running && live() && game.turn === color) v -= performance.now() - clockAt;
    return Math.max(0, v);
  }

  function renderClocks() {
    const bottomColor = board.orientation;
    const topColor = bottomColor === 'white' ? 'black' : 'white';
    for (const [pos, color] of [['top', topColor], ['bottom', bottomColor]]) {
      const el = bars[pos].clock;
      if (daily()) {
        // Time left for the side to move until the deadline; nothing for the other side.
        if (!live() || game.turn !== color || !game.deadline) { el.className = 'clock none'; continue; }
        const left = game.deadline - Date.now();
        el.className = 'clock daily running' + (left < 3 * 3600000 ? ' low' : '');
        el.textContent = timeLeft(left);
        el.title = deadlineText(game.deadline, { left: false });
        continue;
      }
      if (!clockSnap) { el.className = 'clock none'; continue; }
      const v = clockValue(color);
      const running = clockSnap.running && live() && game.turn === color;
      el.className = 'clock' + (running ? ' running' : '') + (v < 20000 ? ' low' : '');
      el.textContent = formatClock(v);
    }
  }

  function renderMoves() {
    const items = [];
    const initial = game.initialFen || START_FEN;
    game.san.forEach((san, i) => {
      const { number, black } = moveNumber(initial, i);
      if (!black || i === 0) items.push(h('span', { class: 'num' }, `${number}.${black ? '..' : ''}`));
      const review = reviews.get(i);
      const el = h('span', { class: 'mv' + (shownPly() === i + 1 ? ' current' : ''), onclick: () => goto(i + 1) },
        sanNode(san, black ? 'black' : 'white'), review && review.class && CLASSES[review.class] ? classBadge(review.class) : null);
      items.push(el);
    });
    if (!items.length) items.push(h('span', { class: 'faint', style: { padding: '4px 8px' } }, tr('Ходов пока нет')));
    fill(moves, items);
    const current = moves.querySelector('.mv.current');
    if (current) current.scrollIntoView({ block: 'nearest', inline: 'center' });
    else moves.scrollLeft = moves.scrollWidth;
  }

  function renderStatus() {
    statusLine.classList.remove('attention');
    if (!live()) {
      fill(statusLine, icon('flag'), resultText(game));
      return;
    }
    if (viewPly !== null) {
      fill(statusLine, h('button', { class: 'btn btn-small btn-secondary', onclick: () => goto(null) }, icon('last'), tr('К текущей позиции')));
      return;
    }
    if (!myColor) {
      fill(statusLine, icon('eye'), (game.turn === 'white' ? tr('Ход белых') : tr('Ход чёрных')));
      return;
    }
    const due = daily() && game.deadline ? ` · ${deadlineText(game.deadline, { left: false })}` : '';
    if (game.turn === myColor) {
      statusLine.classList.add('attention');
      fill(statusLine, game.moves.length < 2 && game.tc && !daily() ? tr('Ваш ход — на первый ход 30 секунд') : tr('Ваш ход') + due);
    } else if (daily()) {
      fill(statusLine, tr('Ход соперника') + due);
    } else {
      fill(statusLine, opponentIsBot() ? [h('span', { class: 'spinner', style: { width: '16px', height: '16px' } }), tr('Бот думает…')] : tr('Ход соперника'),
        premove ? h('button', { class: 'btn btn-small btn-secondary premove-chip', title: tr('Отменить премув'), onclick: () => setPremove(null) },
          tr('Премув {move}', { move: premoveText(premove) }), icon('close')) : null);
    }
  }

  function premoveText(uci) {
    const promo = { q: tr(' ферзь'), r: tr(' ладья'), b: tr(' слон'), n: tr(' конь') }[uci[4]] || '';
    return `${uci.slice(0, 2)}–${uci.slice(2, 4)}${promo}`;
  }

  function action(ic, label, onclick, { on = false, disabled = false, attention = false } = {}) {
    return h('button', { class: 'action' + (on ? ' on' : '') + (attention ? ' attention' : ''), type: 'button', onclick, disabled },
      icon(ic), label);
  }

  function renderActions() {
    const list = [];
    if (live() && myColor) {
      const myTurn = game.turn === myColor;
      if (assistsOn()) {
        list.push(action('bulb', tr('Подсказка'), hint, { disabled: !myTurn }));
        list.push(action('target', tr('Угроза'), threat, { disabled: !myTurn }));
        list.push(action('undo', tr('Назад'), takeback, { disabled: game.moves.length === 0 }));
        list.push(action('analysis', tr('Оценка'), () => { settings.set('assistEval', !settings.get('assistEval')); renderEval(true); renderActions(); },
          { on: settings.get('assistEval') }));
        list.push(action('more', tr('Ещё'), moreMenu));
      } else {
        list.push(action('draw', tr('Ничья'), offerDraw, { disabled: game.moves.length < 2 }));
        list.push(action('flag', game.moves.length < 2 ? tr('Прервать') : tr('Сдаться'), resign));
        if (!game.rated) list.push(action('undo', tr('Назад'), takeback, { disabled: game.moves.length === 0 }));
        list.push(action('chat', tr('Чат'), openChat));
        list.push(action('more', tr('Ещё'), moreMenu));
      }
    } else if (!live()) {
      if (game.status !== 'aborted' && game.moves.length) {
        list.push(action('analysis', tr('Разбор'), () => { location.hash = `#/analysis/${game.id}`; }, { attention: true }));
      }
      if (myColor && game.source === 'live') list.push(action('refresh', tr('Реванш'), rematch));
      list.push(action('plus', tr('Новая'), () => { location.hash = opponentIsBot() ? '#/bots' : '#/'; }));
      list.push(action('flip', tr('Повернуть'), flip));
    } else {
      list.push(action('flip', tr('Повернуть'), flip));
      list.push(action('chat', tr('Чат'), openChat));
    }
    fill(actions, list);
  }

  function renderEval(fetch = false) {
    const show = assistsOn() && settings.get('assistEval');
    evalBar.classList.toggle('hidden', !show);
    if (!show) return;
    evalBar.classList.toggle('flipped', board.orientation === 'black');
    const pct = winPercent(evalScore);
    evalBar.querySelector('.white-part').style.height = `${pct}%`;
    const text = evalBar.querySelector('.eval-text');
    text.textContent = evalScore ? formatScore(evalScore).replace('+', '') : '';
    text.style.top = pct > 50 ? 'auto' : '0';
    text.style.bottom = pct > 50 ? '0' : 'auto';
    text.style.color = pct > 50 ? '#1d1b18' : '#f1eee6';
    if (fetch) requestEval();
  }

  async function requestEval() {
    if (!assistsOn() || !settings.get('assistEval')) return;
    const ply = game.moves.length;
    try {
      const res = await app.socket.request({ t: 'assist', game: game.id, kind: 'eval' }, 30000);
      if (game.moves.length === ply) { evalScore = res.score; renderEval(); }
    } catch { /* ignore */ }
  }

  function renderCoach(review) {
    if (!review || !review.class) { coach.classList.add('hidden'); return; }
    coach.classList.remove('hidden');
    fill(coach, classBadge(review.class), h('span', {}, explain(review.class, review.san, review.class === 'best' ? null : review.bestSan)));
  }

  function renderOffer() {
    if (!offer) { offerBar.className = 'hidden'; return; }
    offerBar.className = 'offer-bar';
    const text = offer.kind === 'draw' ? tr('Соперник предлагает ничью') : tr('Соперник просит отменить ход');
    fill(offerBar, icon(offer.kind === 'draw' ? 'draw' : 'undo'), h('span', { class: 'grow' }, text),
      h('button', { class: 'btn btn-small btn-secondary', onclick: () => answerOffer(false) }, tr('Нет')),
      h('button', { class: 'btn btn-small btn-primary', onclick: () => answerOffer(true) }, tr('Да')));
  }

  // -- actions

  function goto(ply) {
    if (ply !== null && ply >= game.moves.length) ply = null;
    if (ply !== null && ply < 0) ply = 0;
    viewPly = ply;
    renderBoard(true);
    renderBars();
    renderMoves();
    renderStatus();
  }

  function step(delta) {
    const cur = shownPly();
    goto(Math.max(0, Math.min(game.moves.length, cur + delta)));
  }

  function flip() {
    board.flip();
    renderBars();
    renderEval();
  }

  function onMove(uci) {
    if (!live() || viewPly !== null) return;
    sendMove(uci);
  }

  function setPremove(uci) {
    premove = uci;
    board.setPremove(viewPly === null ? premove : null);
    renderStatus();
  }

  // Our turn has come: play the premove if it is still legal, otherwise drop it and say why.
  function playPremove() {
    if (!premove || !live() || !myColor || game.turn !== myColor) return;
    const uci = premove;
    setPremove(null);
    if (!game.legal.includes(uci)) {
      toast(tr('Премув {move} отменён: после хода соперника он невозможен', { move: premoveText(uci) }), { timeout: 2500 });
      return;
    }
    if (viewPly === null) board.applyMove(uci);
    sendMove(uci);
  }

  async function sendMove(uci) {
    hintStage = { ply: -1, step: 0 };
    board.setArrows([]);
    board.setMarks([]);
    try {
      await app.socket.request({ t: 'move', game: game.id, move: uci }, 15000);
    } catch (err) {
      toast(err.message, { kind: 'error' });
      renderBoard(false);
    }
  }

  async function hint() {
    const ply = game.moves.length;
    try {
      const res = await app.socket.request({ t: 'assist', game: game.id, kind: 'hint' }, 30000);
      if (game.moves.length !== ply || !res.move) return;
      const stepNo = hintStage.ply === ply ? hintStage.step + 1 : 1;
      hintStage = { ply, step: stepNo };
      if (stepNo === 1) {
        board.setMarks([{ square: res.move.slice(0, 2), cls: 'hint' }]);
        toast(tr('Подумайте, куда пойти этой фигурой. Нажмите ещё раз, чтобы увидеть ход.'), { iconName: 'bulb' });
      } else {
        board.setMarks([]);
        board.setArrows([{ from: res.move.slice(0, 2), to: res.move.slice(2, 4), color: '#7fb441' }]);
        toast(tr('Лучший ход: {san}', { san: res.san }), { iconName: 'bulb' });
      }
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  }

  async function threat() {
    try {
      const res = await app.socket.request({ t: 'assist', game: game.id, kind: 'threat' }, 30000);
      if (res.move && res.serious) {
        board.setArrows([{ from: res.move.slice(0, 2), to: res.move.slice(2, 4), color: '#e0402e' }]);
        toast(tr('Соперник угрожает: {san}', { san: res.san }), { iconName: 'target' });
      } else {
        toast(tr('Серьёзных угроз нет'), { iconName: 'check' });
      }
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  }

  async function takeback() {
    try {
      await app.socket.request({ t: 'takeback', game: game.id }, 10000);
      if (!opponentIsBot()) toast(tr('Просьба отменить ход отправлена'));
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  }

  async function offerDraw() {
    if (!(await confirmSheet(tr('Предложить ничью?'), tr('Соперник может согласиться или отказаться.'), tr('Предложить'), 'primary'))) return;
    app.socket.send({ t: 'draw', game: game.id, offer: true });
    toast(tr('Предложение ничьей отправлено'));
  }

  async function resign() {
    const abort = game.moves.length < 2;
    if (settings.get('confirmResign')) {
      const ok = await confirmSheet(abort ? tr('Прервать партию?') : tr('Сдаться?'),
        abort ? tr('Партия не будет засчитана.') : tr('Партия будет проиграна.'), abort ? tr('Прервать') : tr('Сдаться'));
      if (!ok) return;
    }
    app.socket.send({ t: abort ? 'abort' : 'resign', game: game.id });
  }

  function answerOffer(yes) {
    if (!offer) return;
    if (offer.kind === 'draw') app.socket.send({ t: 'draw', game: game.id, offer: yes });
    else app.socket.send({ t: 'takeback', game: game.id, accept: yes });
    offer = null;
    renderOffer();
  }

  async function rematch() {
    try {
      await app.socket.request({ t: 'rematch', game: game.id });
      toast(tr('Реванш предложен'));
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  }

  function moreMenu() {
    const items = [];
    if (assistsOn()) {
      items.push(['draw', tr('Предложить ничью'), offerDraw, game.moves.length >= 2]);
      items.push(['flag', game.moves.length < 2 ? tr('Прервать партию') : tr('Сдаться'), resign, true]);
    }
    items.push(['flip', tr('Перевернуть доску'), flip, true]);
    items.push(['lightning', settings.get('premoves') ? tr('Выключить премувы') : tr('Включить премувы'), () => {
      settings.set('premoves', !settings.get('premoves'));
      if (!settings.get('premoves')) premove = null;
      renderBoard(false);
      renderStatus();
      toast(settings.get('premoves') ? tr('Премувы включены: ходите, пока думает соперник') : tr('Премувы выключены'), { iconName: 'lightning', timeout: 2000 });
    }, live() && myColor]);
    items.push(['chat', tr('Чат партии'), openChat, true]);
    const reportable = [game.white, game.black].filter((p) => p && p.id && (!app.me || p.id !== app.me.id) && !p.bot).map((p) => p.name);
    items.push(['alert', tr('Пожаловаться'), () => reportSheet(reportable, game.id), !!app.me && !app.me.bot && reportable.length > 0]);
    items.push([settings.get('sound') ? 'mute' : 'sound', settings.get('sound') ? tr('Выключить звук') : tr('Включить звук'),
      () => settings.set('sound', !settings.get('sound')), true]);
    if (assistsOn()) {
      items.push(['star', settings.get('assistReview') ? tr('Не оценивать мои ходы') : tr('Оценивать мои ходы'),
        () => { settings.set('assistReview', !settings.get('assistReview')); }, true]);
    }
    let close = null;
    close = sheet(tr('Партия'), h('div', { class: 'list' }, items.filter((i) => i[3]).map(([ic, label, fn]) =>
      h('button', { class: 'list-item clickable', style: { background: 'none', border: '0', width: '100%', color: 'inherit', cursor: 'pointer' },
        onclick: () => { close(); fn(); } }, icon(ic), h('span', { class: 'grow title', style: { textAlign: 'left' } }, label)))));
  }

  function openChat() {
    const room = `game:${game.id}`;
    const lines = h('div', { class: 'chat-lines' });
    const input = h('input', { type: 'text', placeholder: tr('Сообщение'), maxlength: '400' });
    const addLine = (m) => {
      lines.append(h('div', { class: 'chat-line' }, h('b', {}, m.user), m.text));
      lines.scrollTop = lines.scrollHeight;
    };
    const off = app.socket.on('chat', (m) => { if (m.room === room) addLine(m); });
    app.socket.request({ t: 'chatHistory', room }).then((res) => res.messages.forEach(addLine)).catch(() => {});
    const send = () => {
      const text = input.value.trim();
      if (!text) return;
      app.socket.request({ t: 'chat', room, text }).catch((err) => toast(err.message, { kind: 'error' }));
      input.value = '';
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') send(); });
    sheet(tr('Чат партии'), h('div', { class: 'chat-box' }, lines,
      app.me ? h('div', { class: 'chat-form' }, input, h('button', { class: 'btn btn-primary', onclick: send }, icon('send'))) :
        h('p', { class: 'faint' }, tr('Войдите, чтобы писать в чат'))), [], { onclose: off });
  }

  async function reviewLastMove(ply) {
    if (!assistsOn() || !settings.get('assistReview')) return;
    try {
      const res = await app.socket.request({ t: 'assist', game: game.id, kind: 'review' }, 30000);
      if (res.ply !== ply) return;
      reviews.set(ply, res);
      if (shownPly() === ply + 1) {
        board.setBadge({ square: res.move.slice(2, 4), cls: res.class });
        renderCoach(res);
      }
      renderMoves();
      if (['blunder', 'mistake', 'miss'].includes(res.class)) sound.bad();
      else if (['brilliant', 'great'].includes(res.class)) sound.good();
    } catch { /* the assist is optional */ }
  }

  function showResult() {
    if (!alive) return;
    if (resultShown || !game || live() || game.status === 'aborted' && !myColor) return;
    resultShown = true;
    const won = myColor && game.winner === myColor;
    const lost = myColor && game.winner && game.winner !== myColor;
    let title = tr('Ничья');
    if (game.status === 'aborted') title = tr('Партия прервана');
    else if (won) title = tr('Победа!');
    else if (lost) title = tr('Поражение');
    else if (!myColor && game.winner) title = game.winner === 'white' ? tr('Победили белые') : tr('Победили чёрные');
    const diff = (color) => {
      const d = game.ratingDiff && game.ratingDiff[color];
      if (d === undefined || d === null) return null;
      return h('span', { class: 'diff ' + (d > 0 ? 'up' : d < 0 ? 'down' : '') }, d > 0 ? `+${d}` : String(d));
    };
    const rp = (color) => h('div', { class: 'rp' }, avatar(game[color].name, { bot: game[color].bot, size: 'large' }),
      h('b', {}, game[color].name), game[color].rating ? h('span', { class: 'faint' }, String(game[color].rating)) : null, diff(color));
    const body = h('div', { class: 'result-card' },
      h('div', { class: 'result-title ' + (won ? 'win' : lost ? 'loss' : '') }, title),
      h('div', { class: 'result-reason' }, STATUS_TEXT[game.status] || game.status),
      game.voided ? h('div', { class: 'result-reason' }, tr('Рейтинг за эту партию не засчитан: проверка честной игры')) : null,
      h('div', { class: 'result-players' }, rp('white'), h('span', { class: 'vs' }, game.result === '1/2-1/2' ? '½–½' : game.result), rp('black')));
    const buttons = [];
    if (game.status !== 'aborted' && game.moves.length) {
      buttons.push([tr('Разбор партии'), () => { location.hash = `#/analysis/${game.id}`; }, 'primary']);
    }
    if (myColor) buttons.push([tr('Реванш'), () => rematch(), 'secondary']);
    sheet(null, body, buttons);
  }

  // -- socket events

  function onGameMove(m) {
    if (m.game !== game.id) return;
    if (m.ply <= game.moves.length) return;   // already have it
    game.moves.push(m.uci);
    game.san.push(m.san);
    game.fens.push(m.fen);
    Object.assign(game, { fen: m.fen, turn: m.turn, check: m.check, legal: m.legal, drawOffer: m.drawOffer, deadline: m.deadline ?? null });
    setClock(m.clock);
    if (offer && offer.kind === 'takeback') offer = null;
    renderOffer();
    if (viewPly === null) {
      renderBoard(true);
      sound.forSan(m.san);
    }
    renderBars();
    renderMoves();
    renderStatus();
    renderActions();
    const mover = m.turn === 'white' ? 'black' : 'white';
    if (mover === myColor) reviewLastMove(m.ply - 1);
    else coach.classList.add('hidden');
    evalScore = null;
    renderEval(true);
    playPremove();
  }

  function onGameEnd(m) {
    if (m.game !== game.id) return;
    Object.assign(game, { status: m.status, result: m.result, winner: m.winner, ratingDiff: m.ratingDiff, voided: !!m.voided, legal: [] });
    if (m.ratings && myColor) {
      game.white.rating = m.ratings.white;
      game.black.rating = m.ratings.black;
    }
    setClock(m.clock ? { ...m.clock, running: false } : null);
    offer = null;
    premove = null;
    renderOffer();
    renderAll();
    sound.end();
    releaseWake();
    setTimeout(showResult, 500);
  }

  function onTakeback(m) {
    if (m.game !== game.id) return;
    const removed = game.moves.length - m.state.moves.length;
    setGame(m.state);
    for (const ply of [...reviews.keys()]) if (ply >= game.moves.length) reviews.delete(ply);
    viewPly = null;
    offer = null;
    premove = null;
    hintStage = { ply: -1, step: 0 };
    coach.classList.add('hidden');
    renderOffer();
    renderAll(true);
    sound.move();
    if (removed > 0 && myColor) toast(removed === 1 ? tr('Ход отменён') : tr('Ходы отменены'), { iconName: 'undo', timeout: 1500 });
    evalScore = null;
    renderEval(true);
  }

  async function requestWake() {
    try {
      if ('wakeLock' in navigator && live() && myColor && !daily()) wakeLock = await navigator.wakeLock.request('screen');
    } catch { /* not allowed */ }
  }

  function releaseWake() {
    if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
  }

  // -- start

  let g;
  try {
    g = await load();
  } catch (err) {
    fill(main, topBar, empty('alert', tr('Партия не найдена'), tr('Возможно, ссылка устарела.'), h('a', { class: 'btn btn-primary', href: '#/' }, tr('На главную'))));
    return null;
  }
  setGame(g);
  fill(main, root);
  board = new Board(boardHolder, { orientation: myColor || 'white', onMove, onPremove: setPremove });
  renderAll(false);
  if (game.drawOffer && myColor && game.drawOffer !== myColor) { offer = { kind: 'draw' }; renderOffer(); }
  if (game.takebackOffer && myColor && game.takebackOffer !== myColor) { offer = { kind: 'takeback' }; renderOffer(); }
  if (live() && myColor && game.moves.length === 0) sound.start();
  if (!live() && game.moves.length) setTimeout(showResult, 300);
  renderEval(true);
  requestWake();

  ctx.on('gameMove', onGameMove);
  ctx.on('gameEnd', onGameEnd);
  ctx.on('takeback', onTakeback);
  ctx.on('gameFull', (m) => { if (m.game.id === game.id) { setGame(m.game); renderAll(); } });
  ctx.on('drawOffer', (m) => {
    if (m.game !== game.id || m.by === myColor || !myColor) return;
    offer = { kind: 'draw' };
    renderOffer();
    sound.notify();
  });
  ctx.on('drawDeclined', (m) => { if (m.game === game.id && m.by !== myColor) toast(tr('Ничья отклонена')); });
  ctx.on('takebackOffer', (m) => {
    if (m.game !== game.id || m.by === myColor || !myColor) return;
    offer = { kind: 'takeback' };
    renderOffer();
    sound.notify();
  });
  ctx.on('takebackDeclined', (m) => { if (m.game === game.id && m.by !== myColor) toast(tr('Соперник не согласился отменить ход')); });
  // After a reconnect: resubscribe and resync.
  let first = true;
  ctx.onOpen(async () => {
    if (first) { first = false; return; }
    const fresh = await load().catch(() => null);
    if (fresh) { setGame(fresh); renderAll(); }
  });
  const onKey = (e) => {
    if (e.target.tagName === 'INPUT') return;
    if (e.key === 'ArrowLeft') step(-1);
    else if (e.key === 'ArrowRight') step(1);
    else if (e.key === 'f') flip();
  };
  document.addEventListener('keydown', onKey);
  const onVisible = () => { if (document.visibilityState === 'visible') requestWake(); };
  document.addEventListener('visibilitychange', onVisible);
  timer = setInterval(() => { if (game && clockSnap) renderClocks(); }, 100);
  const dailyTimer = setInterval(() => { if (daily() && live()) renderClocks(); }, 30000);

  return () => {
    alive = false;
    clearInterval(timer);
    clearInterval(dailyTimer);
    document.removeEventListener('keydown', onKey);
    document.removeEventListener('visibilitychange', onVisible);
    releaseWake();
    if (board) board.destroy();
    if (!myColor) app.socket.send({ t: 'unwatch', game: id });
  };
}
