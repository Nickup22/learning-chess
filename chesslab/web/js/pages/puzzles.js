// Puzzles: rated tactics, and "work on your mistakes" built from your analysed games.

import { Board } from '../board.js';
import { kingSquare, turnOf } from '../chess.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { sound } from '../sound.js';
import { app } from '../state.js';
import { empty, fill, h, pageTop, segmented, spinner, toast } from '../ui.js';
import { tr } from '../i18n.js';

export async function render(main, [mode], ctx) {
  const mistakes = mode === 'mistakes';
  ctx.immersive(true);
  ctx.title(mistakes ? tr('Работа над ошибками') : tr('Задачи'), { back: true });

  let puzzle = null;
  let played = [];          // the player's moves
  let line = [];            // all moves after the puzzle FEN (setup, player, replies)
  let state = 'loading';    // play | wait | solved | failed
  let rating = null;
  let streak = Number(sessionStorage.getItem('chesslab.streak') || 0);
  let solution = null;
  let attempt = 0;
  let hinted = false;

  const root = h('div', { class: 'game' });
  const banner = h('div', { class: 'puzzle-banner' });
  const holder = h('div', { class: 'board-holder' });
  const actions = h('div', { class: 'action-bar' });
  const info = h('div', { class: 'status-line' });
  const top = pageTop(mistakes ? tr('Работа над ошибками') : tr('Задачи'), [
    h('button', { class: 'icon-btn', 'aria-label': tr('Перевернуть'), onclick: () => board.flip() }, icon('flip'))]);
  const tabs = app.me ? segmented([['', tr('Задачи')], ['mistakes', tr('Мои ошибки')]], mistakes ? 'mistakes' : '',
    (v) => { location.hash = v ? '#/puzzles/mistakes' : '#/puzzles'; }) : null;
  const boardArea = h('div', { class: 'game-board-wrap' }, holder);
  // Buttons first: the feedback banner changes height with its text, so it goes below them.
  const sidePanel = h('div', { class: 'side-panel', style: { gap: '8px' } }, actions, banner, info);
  let emptyBox = null;
  root.append(h('div', { class: 'game-main' }, top, tabs ? h('div', { style: { padding: '0 10px 8px' } }, tabs) : null, boardArea), sidePanel);

  // An empty state replaces the board but keeps the navigation and the tabs.
  function showEmpty(content) {
    boardArea.classList.add('hidden');
    sidePanel.classList.add('hidden');
    if (emptyBox) emptyBox.remove();
    emptyBox = h('div', { class: 'page-pad' }, content);
    boardArea.after(emptyBox);
  }
  fill(main, root);
  const board = new Board(holder, { onMove });

  function setBanner(kind, text, extra = null) {
    banner.className = 'puzzle-banner ' + kind;
    fill(banner, kind === '' && puzzle ? h('span', { class: 'turn-dot', style: { background: puzzle.color === 'white' ? '#f1eee6' : '#2b2622' } }) :
      icon(kind === 'ok' ? 'check' : kind === 'fail' ? 'close' : kind === 'solved' ? 'star' : 'puzzle'),
    h('span', { class: 'grow' }, text), extra);
  }

  function renderInfo() {
    const bits = [];
    if (puzzle && !mistakes) bits.push(h('span', { class: 'chip' }, tr('Задача {rating}', { rating: puzzle.rating })));
    if (rating !== null && !mistakes) bits.push(h('span', { class: 'chip chip-accent' }, tr('Ваш рейтинг {rating}', { rating })));
    if (streak > 1) bits.push(h('span', { class: 'streak' }, tr('🔥 {streak} подряд', { streak })));
    fill(info, bits);
  }

  function renderActions() {
    const btn = (ic, label, fn, cls = '') => h('button', { class: 'action ' + cls, onclick: fn }, icon(ic), label);
    const list = [];
    if (state === 'play' || state === 'wait') {
      list.push(btn('bulb', tr('Подсказка'), showHint));
      list.push(btn('eye', tr('Решение'), () => giveUp()));
    } else if (state === 'failed') {
      list.push(btn('refresh', tr('Ещё раз'), retry));
      list.push(btn('eye', tr('Решение'), showSolution));
      list.push(btn('next', tr('Дальше'), next, 'attention'));
    } else if (state === 'solved') {
      if (puzzle && puzzle.gameId) list.push(btn('analysis', tr('Партия'), () => { location.hash = `#/analysis/${puzzle.gameId}`; }));
      list.push(btn('next', tr('Дальше'), next, 'attention'));
    }
    fill(actions, list);
  }

  async function position() {
    const res = await app.socket.request({ t: 'position', fen: puzzle.fen, moves: line });
    return res;
  }

  async function show(res, lastMove, animate = true) {
    const check = res.check ? kingSquare(res.fen, turnOf(res.fen)) : null;
    board.setPosition(res.fen, { lastMove, check, animate });
    board.setMovable(state === 'play' ? puzzle.color : null, state === 'play' ? res.legal : []);
  }

  async function next() {
    state = 'loading';
    board.setArrows([]);
    board.setMarks([]);
    setBanner('', tr('Загружаем задачу…'));
    renderActions();
    let data;
    try {
      data = await api('GET', '/api/puzzles/next' + (mistakes ? '?mode=mistakes' : ''));
    } catch (err) {
      if (err.status === 401) {
        showEmpty(empty('user', tr('Нужен вход'), tr('Ошибки собираются из ваших разобранных партий.'),
          h('a', { class: 'btn btn-primary', href: '#/login' }, tr('Войти'))));
        return;
      }
      throw err;
    }
    if (data.rating !== undefined) rating = data.rating;
    puzzle = data.puzzle;
    if (!puzzle) {
      const box = h('div');
      if (mistakes) {
        fill(box, empty('check', tr('Ошибок для тренировки нет'),
          tr('Сыграйте партию и запустите разбор: ваши ошибки и зевки превратятся в задачи «найдите лучший ход».'),
          h('a', { class: 'btn btn-primary', href: '#/bots' }, tr('Сыграть с ботом'))));
      } else if (data.total === 0) {
        fill(box, empty('puzzle', tr('Задач пока нет'),
          app.me && app.me.admin ? tr('Загрузите базу задач lichess — инструкция на странице сервера.') : tr('Они появятся, когда администратор загрузит базу задач.'),
          app.me && app.me.admin ? h('a', { class: 'btn btn-primary', href: '#/admin' }, tr('Страница сервера')) : null));
      } else {
        fill(box, empty('star', tr('Вы решили все задачи своего уровня'), tr('Загляните позже.')));
      }
      showEmpty(box);
      return;
    }
    if (emptyBox) { emptyBox.remove(); emptyBox = null; boardArea.classList.remove('hidden'); sidePanel.classList.remove('hidden'); }
    played = [];
    line = [];
    attempt = 0;
    hinted = false;
    solution = null;
    board.setOrientation(puzzle.color);
    board.setPosition(puzzle.fen, { animate: false });
    board.setMovable(null, []);
    renderInfo();
    if (puzzle.setup) {
      setBanner('', tr('Соперник делает ход…'));
      await wait(500);
      line = [puzzle.setup];
      const res = await position();
      state = 'play';
      sound.forSan(res.san[res.san.length - 1]);
      await show(res, puzzle.setup);
    } else {
      state = 'play';
      await show(await position(), null, false);
    }
    setBanner('', mistakes ? tr('Найдите ход лучше, чем в партии') : (puzzle.color === 'white' ? tr('Ход белых: найдите лучшее продолжение') : tr('Ход чёрных: найдите лучшее продолжение')));
    renderActions();
  }

  async function onMove(uci) {
    if (state !== 'play') return;
    state = 'wait';
    played.push(uci);
    line.push(uci);
    let res;
    try {
      res = await api('POST', `/api/puzzles/${puzzle.id}/check`, { moves: played });
    } catch (err) {
      toast(err.message, { kind: 'error' });
      return;
    }
    const pos = await position();
    sound.forSan(pos.san[pos.san.length - 1]);
    board.setPosition(pos.fen, { lastMove: uci, check: pos.check ? kingSquare(pos.fen, turnOf(pos.fen)) : null, animate: false });
    if (res.status === 'continue') {
      board.setMarks([{ square: uci.slice(2, 4), cls: 'good' }]);
      setBanner('ok', tr('Верно! Продолжайте'));
      sound.good();
      await wait(450);
      line.push(res.reply);
      const after = await position();
      state = 'play';
      board.setMarks([]);
      sound.forSan(after.san[after.san.length - 1]);
      await show(after, res.reply);
      setBanner('', tr('Найдите следующий ход'));
    } else if (res.status === 'win') {
      state = 'solved';
      if (attempt === 0 && !hinted) streak += 1;
      sessionStorage.setItem('chesslab.streak', String(streak));
      board.setMarks([{ square: uci.slice(2, 4), cls: 'good' }]);
      sound.good();
      const diff = res.ratingDiff !== undefined ? `${res.ratingDiff > 0 ? '+' : ''}${res.ratingDiff}` : '';
      if (res.rating !== undefined) rating = res.rating;
      setBanner('solved', diff ? tr('Решено! Рейтинг {diff}', { diff }) : tr('Решено!'));
      renderInfo();
    } else {
      state = 'failed';
      streak = 0;
      sessionStorage.setItem('chesslab.streak', '0');
      solution = res.solution || null;
      board.setMarks([{ square: uci.slice(2, 4), cls: 'bad' }]);
      sound.bad();
      const diff = res.ratingDiff !== undefined ? res.ratingDiff : null;
      if (res.rating !== undefined) rating = res.rating;
      setBanner('fail', diff !== null ? tr('Неверно. Рейтинг {diff}', { diff }) : tr('Неверно.'));
      renderInfo();
    }
    renderActions();
  }

  async function retry() {
    attempt += 1;
    played = [];
    line = puzzle.setup ? [puzzle.setup] : [];
    state = 'play';
    board.setMarks([]);
    board.setArrows([]);
    await show(await position(), puzzle.setup || null, false);
    setBanner('', tr('Попробуйте ещё раз'));
    renderActions();
  }

  async function showHint() {
    if (state !== 'play') return;
    try {
      const res = await api('POST', `/api/puzzles/${puzzle.id}/hint`, { moves: played });
      board.setMarks([{ square: res.square, cls: 'hint' }]);
      hinted = true;
      setBanner('', tr('Этой фигурой. Задача уже не пойдёт в рейтинг.'));
    } catch (err) {
      toast(err.message, { kind: 'error' });
    }
  }

  async function giveUp() {
    if (state !== 'play') return;
    const res = await api('POST', `/api/puzzles/${puzzle.id}/solution`, {}).catch(() => null);
    if (!res) return;
    state = 'failed';
    streak = 0;
    sessionStorage.setItem('chesslab.streak', '0');
    solution = res.solution;
    if (res.rating !== undefined) rating = res.rating;
    renderInfo();
    await showSolution();
  }

  async function showSolution() {
    if (!solution) return;
    state = 'failed';
    line = puzzle.setup ? [puzzle.setup] : [];
    played = [];
    await show(await position(), puzzle.setup || null, false);
    setBanner('fail', tr('Решение'));
    for (const uci of solution) {
      await wait(700);
      line.push(uci);
      const res = await position();
      sound.forSan(res.san[res.san.length - 1]);
      board.setPosition(res.fen, { lastMove: uci, check: res.check ? kingSquare(res.fen, turnOf(res.fen)) : null });
    }
    renderActions();
  }

  try {
    await next();
  } catch (err) {
    showEmpty(empty('alert', tr('Не удалось загрузить задачу'), err.message));
  }
  return () => board.destroy();
}

function wait(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

export { spinner };
