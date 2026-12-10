// Game review (#/analysis/ID) and the free analysis board (#/analysis).

import { Board } from '../board.js';
import { kingSquare, moveNumber, sanNode, START_FEN, turnOf } from '../chess.js';
import { CLASS_ORDER, CLASSES, classBadge, explain } from '../classes.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { gameRow } from './profile.js';
import { sound } from '../sound.js';
import { app } from '../state.js';
import {
  avatar, empty, fill, formatScore, h, pageTop, resultText, sheet, spinner, timeAgo, toast, winPercent,
} from '../ui.js';
import { plural, tr } from '../i18n.js';

const QUIET = new Set(['best', 'book', 'forced', 'brilliant', 'great', 'excellent']);

export async function render(main, [gameId], ctx) {
  ctx.immersive(true);
  ctx.title(gameId ? tr('Разбор партии') : tr('Анализ'), { back: true });

  let game = null;                    // stored game (review mode)
  let analysis = null;
  const line = { initialFen: START_FEN, moves: [], san: [], fens: [START_FEN] };
  let cursor = 0;
  let variation = null;               // {base, moves, san, fens}
  let vcursor = 0;
  let engineOn = !gameId;
  let showBest = true;
  let engineLines = [];
  let engineDepth = 0;
  const legalCache = new Map();

  // -- layout
  const root = h('div', { class: 'game' });
  const topBar = pageTop(gameId ? tr('Разбор партии') : tr('Анализ'), [
    h('button', { class: 'icon-btn', 'aria-label': tr('Перевернуть доску'), onclick: () => { board.flip(); renderEvalBar(); renderBars(); } }, icon('flip'))]);
  const barTop = h('div', { class: 'player-bar' });
  const barBottom = h('div', { class: 'player-bar' });
  const evalBar = h('div', { class: 'eval-bar' }, h('div', { class: 'white-part' }), h('div', { class: 'eval-text' }));
  const holder = h('div', { class: 'board-holder' });
  const coach = h('div', { class: 'coach hidden' });
  const variationBar = h('div', { class: 'hidden' });
  const navBar = h('div', { class: 'nav-bar' },
    h('button', { class: 'btn btn-secondary', 'aria-label': tr('В начало'), onclick: () => go(0) }, icon('first')),
    h('button', { class: 'btn btn-secondary', 'aria-label': tr('Назад'), onclick: () => stepBy(-1) }, icon('back')),
    h('button', { class: 'btn btn-secondary', 'aria-label': tr('Вперёд'), onclick: () => stepBy(1) }, icon('next')),
    h('button', { class: 'btn btn-secondary', 'aria-label': tr('В конец'), onclick: () => go(line.moves.length) }, icon('last')));
  const movesBox = h('div', { class: 'moves-strip' });
  const engineBox = h('div', { class: 'engine-lines' });
  const reviewBox = h('div', { class: 'stack' });
  const tools = h('div', { class: 'row' });
  const gameMain = h('div', { class: 'game-main' }, topBar, barTop, h('div', { class: 'game-board-wrap' }, evalBar, holder), barBottom);
  // The step buttons come first so they never move: the coach text and the variation bar change
  // height from move to move, and they sit below the buttons.
  const side = h('div', { class: 'side-panel', style: { gap: '10px', padding: '10px' } },
    navBar, coach, variationBar, movesBox, engineBox, tools, reviewBox);
  root.append(gameMain, side);
  fill(main, spinner());

  const board = new Board(holder, { orientation: 'white', onMove: userMove });

  // -- helpers

  const current = () => (variation ? { fen: variation.fens[vcursor] } : { fen: line.fens[cursor] });

  function evalAt(ply) {
    return analysis && analysis.evals ? analysis.evals[ply] : null;
  }

  function moveInfo(i) {
    return analysis && analysis.moves ? analysis.moves[i] : null;
  }

  async function legalFor(fen) {
    if (legalCache.has(fen)) return legalCache.get(fen);
    const res = await app.socket.request({ t: 'position', fen, moves: [] }).catch(() => null);
    const legal = res ? res.legal : [];
    legalCache.set(fen, legal);
    return legal;
  }

  // -- rendering

  async function renderPosition(animate = true) {
    const fen = current().fen;
    let lastMove = null, san = '';
    if (variation && vcursor > 0) { lastMove = variation.moves[vcursor - 1]; san = variation.san[vcursor - 1]; }
    else if (variation) { lastMove = variation.base > 0 ? line.moves[variation.base - 1] : null; san = variation.base > 0 ? line.san[variation.base - 1] : ''; }
    else if (cursor > 0) { lastMove = line.moves[cursor - 1]; san = line.san[cursor - 1]; }
    const check = /[+#]$/.test(san) ? kingSquare(fen, turnOf(fen)) : null;
    board.setPosition(fen, { lastMove, check, animate });
    board.setArrows(arrows());
    const info = !variation && cursor > 0 ? moveInfo(cursor - 1) : null;
    board.setBadge(info && info.class ? { square: line.moves[cursor - 1].slice(2, 4), cls: info.class } : null);
    renderCoach();
    renderMoves();
    renderEvalBar();
    renderVariationBar();
    renderBars();
    const legal = await legalFor(fen);
    if (current().fen === fen) board.setMovable(turnOf(fen), legal);
    if (engineOn) startEngine();
  }

  function arrows() {
    const list = [];
    if (!variation && cursor > 0 && showBest) {
      const info = moveInfo(cursor - 1);
      const before = evalAt(cursor - 1);
      if (info && before && before.best && !QUIET.has(info.class) && before.best !== line.moves[cursor - 1]) {
        list.push({ from: before.best.slice(0, 2), to: before.best.slice(2, 4), color: '#7fb441' });
      }
    }
    if (engineOn && engineLines[1] && engineLines[1].pv && engineLines[1].pv[0] && (variation || !analysis)) {
      const mv = engineLines[1].pv[0];
      list.push({ from: mv.slice(0, 2), to: mv.slice(2, 4), color: '#5b8bd1', opacity: '0.7' });
    }
    return list;
  }

  function renderCoach() {
    if (variation || !analysis || cursor === 0) {
      if (!variation && analysis && cursor === 0 && analysis.opening) {
        coach.classList.remove('hidden');
        fill(coach, icon('book'), h('span', {}, `${analysis.opening.eco} · ${analysis.opening.name}`));
      } else {
        coach.classList.add('hidden');
      }
      return;
    }
    const info = moveInfo(cursor - 1);
    const before = evalAt(cursor - 1);
    if (!info || !info.class) { coach.classList.add('hidden'); return; }
    coach.classList.remove('hidden');
    const best = before && before.bestSan && before.best !== line.moves[cursor - 1] ? before.bestSan : null;
    const score = evalAt(cursor);
    fill(coach, classBadge(info.class),
      h('span', { class: 'grow' }, explain(info.class, line.san[cursor - 1], best)),
      score ? h('span', { class: 'chip' }, formatScore(score)) : null);
  }

  function renderVariationBar() {
    if (!variation) { variationBar.className = 'hidden'; return; }
    variationBar.className = 'offer-bar';
    variationBar.style.background = 'var(--surface-2)';
    variationBar.style.color = 'var(--text)';
    fill(variationBar, icon('analysis'),
      h('span', { class: 'grow' }, tr('Свой вариант: '), variation.san.map((s, i) => h('span', {
        class: 'mv' + (vcursor === i + 1 ? ' current' : ''), style: { cursor: 'pointer', padding: '0 4px' },
        onclick: () => { vcursor = i + 1; renderPosition(); },
      }, s))),
      h('button', { class: 'btn btn-small btn-secondary', onclick: () => { variation = null; renderPosition(); } }, tr('К партии')));
  }

  function renderMoves() {
    const items = [];
    line.san.forEach((san, i) => {
      const { number, black } = moveNumber(line.initialFen, i);
      if (!black || i === 0) items.push(h('span', { class: 'num' }, `${number}.${black ? '..' : ''}`));
      const info = moveInfo(i);
      items.push(h('span', { class: 'mv' + (!variation && cursor === i + 1 ? ' current' : ''), onclick: () => { variation = null; go(i + 1); } },
        sanNode(san, black ? 'black' : 'white'),
        info && info.class && !['best', 'good', 'excellent', 'book', 'forced'].includes(info.class) ? classBadge(info.class) : null));
    });
    if (!items.length) items.push(h('span', { class: 'faint', style: { padding: '4px 8px' } }, tr('Сделайте ход на доске или загрузите партию')));
    fill(movesBox, items);
    const cur = movesBox.querySelector('.mv.current');
    if (cur) cur.scrollIntoView({ block: 'nearest', inline: 'center' });
  }

  function currentScore() {
    if (variation || !analysis) return engineLines[1] ? engineLines[1].score : null;
    return evalAt(cursor);
  }

  function renderEvalBar() {
    const score = currentScore();
    evalBar.classList.toggle('flipped', board.orientation === 'black');
    // Blank, not hidden: the bar keeps its width, so the board never changes size (and the controls
    // never move) when the score or the engine comes and goes.
    evalBar.classList.toggle('blank', !score && !engineOn && !analysis);
    const pct = winPercent(score);
    evalBar.querySelector('.white-part').style.height = `${pct}%`;
    const text = evalBar.querySelector('.eval-text');
    text.textContent = score ? formatScore(score).replace('+', '') : '';
    text.style.top = pct > 50 ? 'auto' : '0';
    text.style.bottom = pct > 50 ? '0' : 'auto';
    text.style.color = pct > 50 ? '#1d1b18' : '#f1eee6';
  }

  function renderBars() {
    const bottom = board.orientation;
    const top = bottom === 'white' ? 'black' : 'white';
    for (const [el, color] of [[barTop, top], [barBottom, bottom]]) {
      const p = game ? game[color] : { name: color === 'white' ? tr('Белые') : tr('Чёрные') };
      const acc = analysis && analysis.summary && analysis.summary[color] ? analysis.summary[color].accuracy : null;
      fill(el, avatar(p.name, { bot: !!(p.profile || p.bot), size: 'small' }),
        h('div', { class: 'who' }, h('span', { class: 'player-name' }, p.name,
          p.rating ? h('span', { class: 'rating' }, String(p.rating)) : null,
          p.profile ? h('span', { class: 'chip chip-profile' }, tr(p.profile.name)) : null)),
        acc !== null && acc !== undefined ? h('span', { class: 'chip chip-accent' }, tr('точность {acc}', { acc })) : null);
    }
  }

  function renderEngine() {
    if (!engineOn) { engineBox.replaceChildren(); return; }
    const lines = Object.keys(engineLines).sort().map((k) => engineLines[k]).filter(Boolean);
    fill(engineBox, h('div', { class: 'row between faint', style: { fontSize: '.82rem', fontWeight: '800' } },
      h('span', {}, `${app.engine || tr('Движок')}${engineDepth ? tr(' · глубина {engineDepth}', { engineDepth }) : ''}`)),
    lines.map((l) => h('div', { class: 'engine-line' }, h('span', { class: 'score' }, formatScore(l.score)),
      h('span', { class: 'pv' }, (l.pvSan || []).slice(0, 8).join(' ')))));
  }

  // -- engine

  let engineRef = null;
  function startEngine() {
    engineLines = [];
    engineDepth = 0;
    renderEngine();
    const fen = current().fen;
    app.socket.request({ t: 'analyse', fen, moves: [], multipv: 2, movetime: 5000 }, 20000)
      .then((first) => handleEval(first))
      .catch(() => {});
    engineRef = fen;
  }

  function handleEval(m) {
    if (!engineOn || m.fen !== current().fen) return;
    if (m.error) return;
    if (m.multipv) engineLines[m.multipv] = m;
    if (m.depth) engineDepth = Math.max(engineDepth, m.depth);
    renderEngine();
    if (variation || !analysis) { renderEvalBar(); board.setArrows(arrows()); }
  }

  function stopEngine() {
    app.socket.send({ t: 'analyseStop' });
    engineRef = null;
  }

  // -- navigation

  function go(ply) {
    variation = null;
    cursor = Math.max(0, Math.min(line.moves.length, ply));
    renderPosition();
    const san = cursor > 0 ? line.san[cursor - 1] : null;
    if (san) sound.forSan(san);
  }

  function stepBy(d) {
    if (variation) {
      const next = vcursor + d;
      if (next < 0) { variation = null; renderPosition(); return; }
      vcursor = Math.max(0, Math.min(variation.moves.length, next));
      renderPosition();
      return;
    }
    go(cursor + d);
  }

  async function userMove(uci) {
    const fen = current().fen;
    if (!variation && line.moves[cursor] === uci) { go(cursor + 1); return; }
    const res = await app.socket.request({ t: 'position', fen, moves: [uci] }).catch((err) => { toast(err.message, { kind: 'error' }); return null; });
    if (!res) { renderPosition(false); return; }
    legalCache.set(res.fen, res.legal);
    if (!gameId && !variation && cursor === line.moves.length) {
      // Free board at the end of the line: just extend the line.
      line.moves.push(res.moves[0]); line.san.push(res.san[0]); line.fens.push(res.fen);
      cursor += 1;
    } else {
      if (!variation) variation = { base: cursor, moves: [], san: [], fens: [line.fens[cursor]] };
      variation.moves.splice(vcursor); variation.san.splice(vcursor); variation.fens.splice(vcursor + 1);
      variation.moves.push(res.moves[0]); variation.san.push(res.san[0]); variation.fens.push(res.fen);
      vcursor = variation.moves.length;
    }
    sound.forSan(res.san[0]);
    renderPosition(false);
  }

  // -- review summary

  async function renderRecent() {
    if (!app.me) {
      fill(reviewBox, h('div', { class: 'card' }, h('p', { class: 'muted', style: { margin: '0' } },
        tr('Войдите, чтобы здесь появились ваши партии для разбора. А пока можно анализировать любую позицию или загрузить PGN.'))));
      return;
    }
    const games = await api('GET', `/api/users/${encodeURIComponent(app.me.name)}/games?limit=15`).catch(() => []);
    const finished = games.filter((g) => g.status !== 'started' && g.status !== 'aborted' && g.plies > 0);
    fill(reviewBox, h('div', { class: 'card' }, h('h3', { style: { marginBottom: '6px' } }, tr('Ваши недавние партии')),
      finished.length ? h('div', { class: 'list' }, finished.map((g) => gameRow(g, app.me.name))) :
        h('p', { class: 'faint', style: { margin: '0' } }, tr('Сыграйте партию — она появится здесь, и её можно будет разобрать.'))));
  }

  function renderReview() {
    if (!gameId) { renderRecent(); return; }
    if (!analysis) return;
    const s = analysis.summary;
    const white = game.white.name, black = game.black.name;
    const countsRows = CLASS_ORDER.map((cls) => {
      const w = s.white.counts ? s.white.counts[cls] : 0, b = s.black.counts ? s.black.counts[cls] : 0;
      return h('tr', {},
        h('td', { class: 'n', style: { color: CLASSES[cls].color }, onclick: () => jumpTo(cls, 'white') }, String(w)),
        h('td', {}, h('span', { class: 'label' }, classBadge(cls), CLASSES[cls].short)),
        h('td', { class: 'n', style: { color: CLASSES[cls].color }, onclick: () => jumpTo(cls, 'black') }, String(b)));
    });
    fill(reviewBox,
      h('div', { class: 'card review-summary' },
        analysis.opening ? h('div', { class: 'opening-name', style: { marginBottom: '10px' } }, icon('book'),
          `${analysis.opening.eco} · ${analysis.opening.name}`) : null,
        h('div', { class: 'accuracy-row' },
          h('div', { class: 'acc-box white' }, h('div', { class: 'who' }, white), h('div', { class: 'acc' }, s.white.accuracy ?? '—'), h('div', { class: 'who' }, tr('точность'))),
          h('div', { class: 'faint', style: { fontWeight: '900' } }, game.result || ''),
          h('div', { class: 'acc-box black' }, h('div', { class: 'who' }, black), h('div', { class: 'acc' }, s.black.accuracy ?? '—'), h('div', { class: 'who' }, tr('точность')))),
        h('table', { class: 'counts' }, h('tbody', {}, countsRows)),
        evalGraph()),
      h('div', { class: 'row' },
        h('a', { class: 'btn btn-secondary', href: '#/puzzles/mistakes' }, icon('puzzle'), tr('Работа над ошибками')),
        h('a', { class: 'btn btn-ghost', href: `/api/games/${gameId}/pgn` }, icon('download'), 'PGN')),
      h('p', { class: 'faint', style: { fontSize: '.8rem' } },
        tr('{engine}{depth}. Пороги оценок — как у chess.com; бриллиантовые и сильные ходы мы находим по своим правилам.', { engine: analysis.engine || '', depth: analysis.depth ? tr(', глубина {depth}', { depth: analysis.depth }) : '' })));
  }

  function jumpTo(cls, color) {
    const idx = [];
    line.moves.forEach((_, i) => {
      const info = moveInfo(i);
      const mover = moveNumber(line.initialFen, i).black ? 'black' : 'white';
      if (info && info.class === cls && mover === color) idx.push(i + 1);
    });
    if (!idx.length) return;
    const next = idx.find((p) => p > cursor) || idx[0];
    go(next);
  }

  function evalGraph() {
    const evals = analysis.evals || [];
    const n = evals.length;
    if (n < 2) return null;
    const W = 600, H = 100;
    const pts = evals.map((e, i) => [i / (n - 1) * W, H - winPercent(e) / 100 * H]);
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('class', 'eval-graph');
    const area = document.createElementNS(NS, 'path');
    area.setAttribute('d', `M0 ${H} ` + pts.map(([x, y]) => `L${x.toFixed(1)} ${y.toFixed(1)}`).join(' ') + ` L${W} ${H} Z`);
    area.setAttribute('fill', '#f1eee6');
    const mid = document.createElementNS(NS, 'path');
    mid.setAttribute('d', `M0 ${H / 2} L${W} ${H / 2}`);
    mid.setAttribute('stroke', 'rgba(128,128,128,.5)');
    mid.setAttribute('stroke-width', '1');
    svg.append(area, mid);
    (analysis.moves || []).forEach((m, i) => {
      if (!['blunder', 'mistake', 'miss', 'brilliant', 'great'].includes(m.class)) return;
      const [x, y] = pts[i + 1];
      const c = document.createElementNS(NS, 'circle');
      c.setAttribute('cx', x); c.setAttribute('cy', y); c.setAttribute('r', '4');
      c.setAttribute('fill', CLASSES[m.class].color);
      svg.appendChild(c);
    });
    const marker = document.createElementNS(NS, 'path');
    marker.setAttribute('stroke', '#7fb441');
    marker.setAttribute('stroke-width', '3');
    svg.appendChild(marker);
    const place = () => marker.setAttribute('d', `M${cursor / (n - 1) * W} 0 L${cursor / (n - 1) * W} ${H}`);
    place();
    svg.addEventListener('click', (e) => {
      const r = svg.getBoundingClientRect();
      go(Math.round((e.clientX - r.left) / r.width * (n - 1)));
    });
    graphMarker = place;
    return svg;
  }
  let graphMarker = null;

  function renderTools() {
    fill(tools,
      h('button', { class: 'btn btn-small ' + (engineOn ? 'btn-blue' : 'btn-secondary'), onclick: () => {
        engineOn = !engineOn;
        if (engineOn) startEngine(); else { stopEngine(); engineLines = []; renderEngine(); }
        renderTools();
        board.setArrows(arrows());
        renderEvalBar();
      } }, icon('cpu'), engineOn ? tr('Движок включён') : tr('Движок')),
      gameId && analysis ? h('button', { class: 'btn btn-small btn-secondary', onclick: () => { showBest = !showBest; board.setArrows(arrows()); renderTools(); } },
        icon('bulb'), showBest ? tr('Скрыть лучший ход') : tr('Показать лучший ход')) : null,
      !gameId ? h('button', { class: 'btn btn-small btn-secondary', onclick: loadDialog }, icon('upload'), 'PGN / FEN') : null,
      !gameId ? h('button', { class: 'btn btn-small btn-ghost', onclick: () => resetLine(START_FEN) }, icon('refresh'), tr('Сначала')) : null);
  }

  // -- review request

  async function requestReview(card) {
    try {
      const res = await api('POST', `/api/games/${gameId}/analysis`, {});
      if (res.status === 'done') { await reloadAnalysis(); return; }
      showProgress(card, 0, line.moves.length + 1, res.queue || 0);
    } catch (err) {
      toast(err.status === 401 ? tr('Войдите, чтобы запросить разбор') : err.message, { kind: 'error' });
    }
  }

  function showProgress(card, done, total, queue) {
    const pct = total ? Math.round(done / total * 100) : 0;
    fill(card, h('div', { class: 'stack', style: { gap: '8px' } },
      h('b', {}, queue > 0 ? tr('В очереди: {queue}-й', { queue }) : tr('Разбираем партию… {pct}%', { pct })),
      h('div', { class: 'progress' }, h('div', { style: { width: `${pct}%` } })),
      h('span', { class: 'faint', style: { fontSize: '.85rem' } }, tr('Можно уйти со страницы: разбор сохранится.'))));
  }

  async function reloadAnalysis() {
    const data = await api('GET', `/api/games/${gameId}/analysis`);
    if (data.status === 'done') {
      analysis = data.analysis;
      renderReview();
      renderTools();
      renderPosition(false);
      sound.good();
    }
  }

  function reviewPrompt() {
    const card = h('div', { class: 'card' });
    fill(card, h('div', { class: 'stack', style: { gap: '10px' } },
      h('h3', {}, tr('Разбор партии')),
      h('p', { class: 'muted' }, tr('Движок оценит каждый ход: бриллиантовые, лучшие, неточности, ошибки и зевки, точность игроков и лучшие продолжения.')),
      h('button', { class: 'btn btn-primary btn-block', onclick: () => requestReview(card) }, icon('analysis'), tr('Разобрать партию'))));
    return card;
  }

  // -- loading positions

  function resetLine(fen) {
    line.initialFen = fen; line.moves = []; line.san = []; line.fens = [fen];
    cursor = 0; variation = null;
    renderPosition(false);
  }

  function loadDialog() {
    const text = h('textarea', { placeholder: tr('Вставьте PGN партии или FEN позиции'), rows: '7' });
    sheet(tr('Загрузить позицию'), h('div', { class: 'form' }, text,
      h('p', { class: 'faint', style: { fontSize: '.85rem' } }, tr('PGN можно и импортировать в «Мои партии», чтобы сделать полный разбор.'))), [
      [tr('Импортировать'), async () => {
        try {
          const res = await api('POST', '/api/import', { pgn: text.value });
          if (res.games.length === 1) location.hash = `#/analysis/${res.games[0]}`;
          else if (res.games.length) toast(tr('Импортировано {count} {games}', { count: res.games.length, games: tr(plural(res.games.length, 'партия', 'партии', 'партий')) }), { kind: 'success' });
          if (res.errors.length) toast(res.errors[0], { kind: 'error' });
          return res.games.length > 0;
        } catch (err) { toast(err.message, { kind: 'error' }); return false; }
      }, 'secondary'],
      [tr('Открыть'), async () => {
        const value = text.value.trim();
        if (!value) return false;
        try {
          if (value.includes('[') || /\d\.\s*\S/.test(value) || !value.includes('/')) {
            const res = await api('POST', '/api/pgn/parse', { pgn: value });
            line.initialFen = res.initialFen; line.moves = res.moves; line.san = res.san; line.fens = res.fens;
            cursor = line.moves.length; variation = null;
            renderPosition(false);
          } else {
            const res = await app.socket.request({ t: 'position', fen: value, moves: [] });
            resetLine(res.fen);
          }
          return true;
        } catch (err) { toast(err.message, { kind: 'error' }); return false; }
      }, 'primary'],
    ]);
  }

  // -- start

  if (gameId) {
    try {
      game = await api('GET', `/api/games/${gameId}`);
    } catch {
      fill(main, topBar, empty('alert', tr('Партия не найдена'), null, h('a', { class: 'btn btn-primary', href: '#/analysis' }, tr('Открыть анализ'))));
      board.destroy();
      return null;
    }
    line.initialFen = game.initialFen; line.moves = game.moves; line.san = game.san; line.fens = game.fens;
    analysis = game.analysis || null;
    const mine = app.me && (game.black.id === app.me.id) ? 'black' : 'white';
    board.setOrientation(mine);
    topBar.setTitle(`${game.white.name} — ${game.black.name}`);
    ctx.title(tr('Разбор: {white} — {black}', { white: game.white.name, black: game.black.name }), { back: true });
    if (game.status === 'started') {
      fill(main, topBar, empty('clock', tr('Партия ещё идёт'), tr('Разбор будет доступен, когда она закончится.'), h('a', { class: 'btn btn-primary', href: `#/game/${gameId}` }, tr('Смотреть партию'))));
      board.destroy();
      return null;
    }
    app.socket.send({ t: 'watch', game: gameId });   // join the room for analysis progress
  }
  fill(main, root);
  if (gameId && !analysis) {
    const prompt = reviewPrompt();
    reviewBox.append(prompt);
    const status = await api('GET', `/api/games/${gameId}/analysis`).catch(() => null);
    if (status && status.status === 'running') showProgress(prompt, status.done, status.total, status.queue);
    // Opening the review of a finished game starts the analysis right away (signed-in users).
    else if (app.me) requestReview(prompt);
  }
  cursor = 0;
  renderTools();
  renderReview();
  renderPosition(false);
  if (gameId) result();

  function result() {
    if (game && game.status !== 'imported') {
      coach.classList.remove('hidden');
      fill(coach, icon('flag'), h('span', {}, resultText(game)));
    }
  }

  ctx.on('eval', handleEval);
  ctx.on('evalDone', handleEval);
  ctx.on('analysisProgress', (m) => {
    if (m.game !== gameId || analysis) return;
    const card = reviewBox.querySelector('.card');
    if (card) showProgress(card, m.done, m.total, 0);
  });
  ctx.on('analysis', (m) => {
    if (m.game !== gameId) return;
    analysis = m.analysis;
    renderReview();
    renderTools();
    renderPosition(false);
    sound.good();
  });
  ctx.on('analysisError', (m) => { if (m.game === gameId) toast(tr('Разбор не удался: {error}', { error: tr(m.error) }), { kind: 'error' }); });

  const onKey = (e) => {
    if (['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (e.key === 'ArrowLeft') stepBy(-1);
    else if (e.key === 'ArrowRight') stepBy(1);
    else if (e.key === 'ArrowUp' || e.key === 'Home') go(0);
    else if (e.key === 'ArrowDown' || e.key === 'End') go(line.moves.length);
  };
  document.addEventListener('keydown', onKey);
  const origRender = renderPosition;
  void origRender;
  const markerTimer = setInterval(() => { if (graphMarker) graphMarker(); }, 300);
  return () => {
    clearInterval(markerTimer);
    document.removeEventListener('keydown', onKey);
    stopEngine();
    board.destroy();
    if (gameId) app.socket.send({ t: 'unwatch', game: gameId });
    void engineRef;
  };
}
