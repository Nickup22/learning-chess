// The chessboard: rendering, animation, drag and tap input, promotion, arrows and badges.
// It knows nothing about the rules: the page gives it legal moves (UCI strings) from the server.

import { classURL } from './classes.js';
import { FILES, parsePlacement, squareIndex, squareName } from './chess.js';
import { pieceURL } from './pieces.js';
import { BOARD_THEMES, settings } from './state.js';
import { tr } from './i18n.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const PROMO_ORDER = ['q', 'n', 'r', 'b'];

function div(cls) {
  const el = document.createElement('div');
  el.className = cls;
  return el;
}

export class Board {
  constructor(container, { orientation = 'white', onMove = null, onPremove = null, interactive = true, coords = null, watch = true } = {}) {
    this.container = container;
    this.orientation = orientation;
    this.onMove = onMove;
    this.onPremove = onPremove;    // (uci) a premove was chosen; (null) the player cancelled it
    this.interactive = interactive;
    this.showCoords = coords ?? settings.get('coords');
    this.placement = new Array(64).fill(null);
    this.pieces = new Map();       // square index -> element
    this.dests = new Map();        // from square name -> [uci]
    this.movableColor = null;
    this.premoveMode = false;      // moves are premoves: reported, not played on the board
    this.premove = null;           // the pending premove (UCI) to show
    this.selected = null;          // square index
    this.lastMove = null;
    this.checkSquare = null;
    this.arrows = [];
    this.badge = null;
    this.marks = [];
    this.promo = null;

    this.el = div('cb');
    this.el.setAttribute('role', 'img');
    this.squaresEl = div('cb-squares');
    this.coordsEl = div('cb-coords');
    this.hlEl = div('cb-layer cb-hl');
    this.destEl = div('cb-layer cb-dests');
    this.piecesEl = div('cb-layer cb-pieces');
    this.arrowsEl = document.createElementNS(SVG_NS, 'svg');
    this.arrowsEl.setAttribute('class', 'cb-arrows');
    this.arrowsEl.setAttribute('viewBox', '0 0 800 800');
    this.badgeEl = div('cb-layer cb-badges');
    this.el.append(this.squaresEl, this.coordsEl, this.hlEl, this.destEl, this.piecesEl, this.arrowsEl, this.badgeEl);
    container.appendChild(this.el);
    this.applyTheme();
    this.unsubscribe = watch ? settings.on((key) => {
      if (key === 'theme') this.applyTheme();
      if (key === 'coords') { this.showCoords = settings.get('coords'); this.renderCoords(); }
      if (key === 'pieces') for (const el of this.pieces.values()) el.style.backgroundImage = pieceURL(el.dataset.piece);
    }) : () => {};
    this.renderCoords();
    this.bindPointer();
  }

  destroy() {
    this.unsubscribe();
    this.closePromotion();
    if (this.ghost) this.ghost.remove();
    this.el.remove();
  }

  applyTheme() {
    const theme = BOARD_THEMES[settings.get('theme')] || BOARD_THEMES.forest;
    this.el.style.setProperty('--light', theme.light);
    this.el.style.setProperty('--dark', theme.dark);
  }

  // -- geometry

  displayXY(index) {
    const file = index & 7, rank = index >> 3;
    return this.orientation === 'white' ? [file, 7 - rank] : [7 - file, rank];
  }

  indexAtXY(x, y) {
    return this.orientation === 'white' ? (7 - y) * 8 + x : y * 8 + (7 - x);
  }

  squareAt(clientX, clientY) {
    const r = this.el.getBoundingClientRect();
    const x = Math.floor(((clientX - r.left) / r.width) * 8);
    const y = Math.floor(((clientY - r.top) / r.height) * 8);
    if (x < 0 || x > 7 || y < 0 || y > 7) return null;
    return this.indexAtXY(x, y);
  }

  place(el, index) {
    const [x, y] = this.displayXY(index);
    el.style.transform = `translate(${x * 100}%, ${y * 100}%)`;
  }

  // -- position

  setPosition(fen, { lastMove = null, check = null, animate = true } = {}) {
    this.closePromotion();
    this.lastMove = lastMove;
    this.checkSquare = check;
    this.renderPieces(parsePlacement(fen), animate);
    this.renderHighlights();
  }

  renderPieces(next, animate) {
    const duration = animate ? settings.get('animation') : 0;
    this.piecesEl.style.setProperty('--anim', `${duration}ms`);
    const old = new Map(this.pieces);
    const result = new Map();
    // 1. pieces that stay put
    for (let i = 0; i < 64; i++) {
      if (next[i] && old.has(i) && old.get(i).dataset.piece === next[i]) {
        result.set(i, old.get(i));
        old.delete(i);
      }
    }
    // 2. pieces that moved: reuse the nearest leftover element of the same kind
    const created = [];
    for (let i = 0; i < 64; i++) {
      if (!next[i] || result.has(i)) continue;
      let best = null, bestDist = 99;
      for (const [j, el] of old) {
        if (el.dataset.piece !== next[i]) continue;
        const d = Math.hypot((i & 7) - (j & 7), (i >> 3) - (j >> 3));
        if (d < bestDist) { best = j; bestDist = d; }
      }
      if (best !== null) {
        const el = old.get(best);
        old.delete(best);
        el.classList.toggle('no-anim', !duration);
        this.place(el, i);
        result.set(i, el);
      } else {
        created.push(i);
      }
    }
    // 3. leftovers were captured
    for (const el of old.values()) {
      if (duration) {
        el.classList.add('fading');
        setTimeout(() => el.remove(), duration);
      } else {
        el.remove();
      }
    }
    // 4. new pieces (setup, promotion)
    for (const i of created) {
      const el = div('piece no-anim');
      el.dataset.piece = next[i];
      el.style.backgroundImage = pieceURL(next[i]);
      this.place(el, i);
      this.piecesEl.appendChild(el);
      result.set(i, el);
      if (duration && this.pieces.size) {
        el.classList.add('appearing');
        requestAnimationFrame(() => el.classList.remove('appearing'));
      }
    }
    for (const [i, el] of result) el.dataset.square = squareName(i);
    this.pieces = result;
    this.placement = next;
  }

  setMovable(color, dests, { premove = false } = {}) {
    this.movableColor = color;
    this.premoveMode = Boolean(color && premove);
    this.dests = new Map();
    for (const uci of dests || []) {
      const from = uci.slice(0, 2);
      if (!this.dests.has(from)) this.dests.set(from, []);
      this.dests.get(from).push(uci);
    }
    if (this.selected !== null && !this.dests.has(squareName(this.selected))) this.selected = null;
    this.renderHighlights();
  }

  setOrientation(color) {
    if (color === this.orientation) return;
    this.orientation = color;
    for (const [i, el] of this.pieces) { el.classList.add('no-anim'); this.place(el, i); }
    this.renderCoords();
    this.renderHighlights();
    this.renderArrows();
    this.renderBadge();
  }

  flip() {
    this.setOrientation(this.orientation === 'white' ? 'black' : 'white');
  }

  // Local (optimistic) move: update the picture before the server confirms.
  applyMove(uci, { animate = true } = {}) {
    const next = this.placement.slice();
    const from = squareIndex(uci.slice(0, 2)), to = squareIndex(uci.slice(2, 4));
    const piece = next[from];
    if (!piece) return;
    const type = piece.toLowerCase();
    if (type === 'k' && Math.abs(to - from) === 2) {         // castling: move the rook too
      const rookFrom = to > from ? from + 3 : from - 4, rookTo = to > from ? from + 1 : from - 1;
      next[rookTo] = next[rookFrom];
      next[rookFrom] = null;
    }
    if (type === 'p' && (to & 7) !== (from & 7) && !next[to]) {   // en passant
      next[to + (piece === 'P' ? -8 : 8)] = null;
    }
    next[to] = uci.length === 5 ? (piece === 'P' ? uci[4].toUpperCase() : uci[4]) : piece;
    next[from] = null;
    this.renderPieces(next, animate);
    this.lastMove = uci;
    this.checkSquare = null;
    this.selected = null;
    this.dests = new Map();
    this.renderHighlights();
  }

  // -- overlays

  setArrows(arrows) {
    this.arrows = arrows || [];
    this.renderArrows();
  }

  setBadge(badge) {     // {square, cls} or null
    this.badge = badge;
    this.renderBadge();
  }

  setMarks(marks) {     // [{square, cls}]
    this.marks = marks || [];
    this.renderHighlights();
  }

  setPremove(uci) {     // UCI or null
    if ((uci || null) === this.premove) return;
    this.premove = uci || null;
    this.renderHighlights();
  }

  renderCoords() {
    this.coordsEl.replaceChildren();
    if (!this.showCoords) return;
    for (let x = 0; x < 8; x++) {
      const index = this.indexAtXY(x, 7);
      const el = div('coord file ' + (((index & 7) + (index >> 3)) % 2 ? 'on-light' : 'on-dark'));
      el.textContent = FILES[index & 7];
      el.style.left = `${x * 12.5}%`;
      this.coordsEl.appendChild(el);
    }
    for (let y = 0; y < 8; y++) {
      const index = this.indexAtXY(0, y);
      const el = div('coord rank ' + (((index & 7) + (index >> 3)) % 2 ? 'on-light' : 'on-dark'));
      el.textContent = String((index >> 3) + 1);
      el.style.top = `${y * 12.5}%`;
      this.coordsEl.appendChild(el);
    }
  }

  square(index, cls) {
    const el = div('sq ' + cls);
    this.place(el, index);
    return el;
  }

  renderHighlights() {
    const hl = [];
    if (this.lastMove) {
      hl.push(this.square(squareIndex(this.lastMove.slice(0, 2)), 'last'));
      hl.push(this.square(squareIndex(this.lastMove.slice(2, 4)), 'last'));
    }
    if (this.checkSquare) hl.push(this.square(squareIndex(this.checkSquare), 'check'));
    if (this.premove) {
      hl.push(this.square(squareIndex(this.premove.slice(0, 2)), 'premove'));
      hl.push(this.square(squareIndex(this.premove.slice(2, 4)), 'premove'));
    }
    for (const m of this.marks) hl.push(this.square(squareIndex(m.square), m.cls));
    const dots = [];
    if (this.selected !== null) {
      hl.push(this.square(this.selected, 'selected'));
      if (settings.get('legalDots')) {
        for (const uci of this.dests.get(squareName(this.selected)) || []) {
          const to = squareIndex(uci.slice(2, 4));
          if (dots.some((d) => d.dataset.to === String(to))) continue;
          const el = this.square(to, this.placement[to] ? 'dest capture' : 'dest');
          el.dataset.to = String(to);
          dots.push(el);
        }
      }
    }
    this.hlEl.replaceChildren(...hl);
    this.destEl.replaceChildren(...dots);
    for (const [i, el] of this.pieces) el.classList.toggle('lifted', i === this.selected);
  }

  renderArrows() {
    const svg = this.arrowsEl;
    svg.replaceChildren();
    for (const a of this.arrows) {
      const [fx, fy] = this.displayXY(squareIndex(a.from));
      const [tx, ty] = this.displayXY(squareIndex(a.to));
      const x1 = fx * 100 + 50, y1 = fy * 100 + 50, x2 = tx * 100 + 50, y2 = ty * 100 + 50;
      const len = Math.hypot(x2 - x1, y2 - y1);
      if (!len) continue;
      const ux = (x2 - x1) / len, uy = (y2 - y1) / len;
      const head = 38, width = a.width || 15;
      const sx = x1 + ux * 22, sy = y1 + uy * 22;          // start a bit off the center
      const ex = x2 - ux * head, ey = y2 - uy * head;
      const px = -uy, py = ux;
      const g = document.createElementNS(SVG_NS, 'g');
      g.setAttribute('opacity', a.opacity || '0.85');
      const line = document.createElementNS(SVG_NS, 'path');
      line.setAttribute('d', `M${sx} ${sy} L${ex} ${ey}`);
      line.setAttribute('stroke', a.color || '#7fb441');
      line.setAttribute('stroke-width', String(width));
      line.setAttribute('stroke-linecap', 'round');
      const tip = document.createElementNS(SVG_NS, 'path');
      const hw = width * 1.55;
      tip.setAttribute('d', `M${x2 - ux * 6} ${y2 - uy * 6} L${ex + px * hw} ${ey + py * hw} L${ex - px * hw} ${ey - py * hw} Z`);
      tip.setAttribute('fill', a.color || '#7fb441');
      tip.setAttribute('stroke', a.color || '#7fb441');
      tip.setAttribute('stroke-linejoin', 'round');
      tip.setAttribute('stroke-width', '4');
      g.append(line, tip);
      svg.appendChild(g);
    }
  }

  renderBadge() {
    this.badgeEl.replaceChildren();
    if (!this.badge || !this.badge.cls) return;
    const holder = this.square(squareIndex(this.badge.square), 'badge-sq');
    const icon = div('badge');
    icon.style.backgroundImage = classURL(this.badge.cls);
    holder.appendChild(icon);
    this.badgeEl.appendChild(holder);
  }

  // -- input

  canMoveFrom(index) {
    const piece = this.placement[index];
    if (!piece || !this.movableColor) return false;
    const white = piece === piece.toUpperCase();
    return (this.movableColor === 'white') === white;
  }

  isDest(from, to) {
    return (this.dests.get(squareName(from)) || []).some((u) => u.slice(2, 4) === squareName(to));
  }

  bindPointer() {
    let press = null;   // {from, x, y, id, dragging, wasSelected}
    const el = this.el;
    el.addEventListener('contextmenu', (e) => e.preventDefault());
    el.addEventListener('pointerdown', (e) => {
      if (!this.interactive || this.promo || (e.pointerType === 'mouse' && e.button !== 0)) return;
      const sq = this.squareAt(e.clientX, e.clientY);
      if (sq === null) return;
      if (this.selected !== null && sq !== this.selected && this.isDest(this.selected, sq)) {
        e.preventDefault();
        this.tryMove(this.selected, sq, false);
        return;
      }
      if (!this.canMoveFrom(sq)) {
        if (this.selected !== null) { this.selected = null; this.renderHighlights(); }
        if (this.premove && this.onPremove) this.onPremove(null);   // a tap elsewhere cancels the premove
        return;
      }
      e.preventDefault();
      press = { from: sq, x: e.clientX, y: e.clientY, id: e.pointerId, dragging: false,
        wasSelected: this.selected === sq };
      this.selected = sq;
      this.renderHighlights();
      try { el.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    });
    el.addEventListener('pointermove', (e) => {
      if (!press || e.pointerId !== press.id) return;
      if (!press.dragging) {
        if (Math.hypot(e.clientX - press.x, e.clientY - press.y) < 6) return;
        press.dragging = true;
        this.startDrag(press.from);
      }
      this.moveGhost(e.clientX, e.clientY);
    });
    const finish = (e, cancelled) => {
      if (!press || e.pointerId !== press.id) return;
      const p = press;
      press = null;
      if (p.dragging) {
        const target = cancelled ? null : this.squareAt(e.clientX, e.clientY);
        this.endDrag(p.from);
        if (target !== null && target !== p.from && this.isDest(p.from, target)) {
          this.tryMove(p.from, target, true);
        } else {
          this.renderHighlights();
        }
      } else if (p.wasSelected) {
        this.selected = null;          // tapping a selected piece again drops it
        this.renderHighlights();
      }
    };
    el.addEventListener('pointerup', (e) => finish(e, false));
    el.addEventListener('pointercancel', (e) => finish(e, true));
  }

  // The dragged piece hangs from the fingers like a pendulum: it leans with the
  // horizontal speed and settles back when the hand stops.
  startDrag(from) {
    const pieceEl = this.pieces.get(from);
    if (!pieceEl) return;
    pieceEl.classList.add('dragging');
    const size = this.el.getBoundingClientRect().width / 8;
    const ghost = div('piece-ghost');
    ghost.style.backgroundImage = pieceURL(pieceEl.dataset.piece);
    ghost.style.width = ghost.style.height = `${size * 1.15}px`;
    document.body.appendChild(ghost);
    this.ghost = ghost;
    this.tilt = { x: 0, y: 0, angle: 0, target: 0, lastX: null, lastT: 0 };
    const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const frame = () => {
      if (this.ghost !== ghost) return;
      const t = this.tilt;
      if (!reduce) {
        t.target *= 0.86;                              // let go of the lean when the hand stops
        t.angle += (t.target - t.angle) * 0.22;        // ease toward it
      }
      this.placeGhost();
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  placeGhost() {
    if (!this.ghost) return;
    const half = parseFloat(this.ghost.style.width) / 2;
    const t = this.tilt;
    this.ghost.style.transform = `translate(${t.x - half}px, ${t.y - half * 1.25}px) rotate(${t.angle.toFixed(2)}deg)`;
  }

  moveGhost(x, y) {
    if (!this.ghost) return;
    const t = this.tilt;
    const now = performance.now();
    if (t.lastX !== null) {
      const vx = (x - t.lastX) / Math.max(8, now - t.lastT);     // px per ms
      t.target = Math.max(-28, Math.min(28, t.target * 0.5 + vx * 14));
    }
    t.lastX = x;
    t.lastT = now;
    t.x = x;
    t.y = y;
    this.placeGhost();
    const sq = this.squareAt(x, y);
    this.el.querySelectorAll('.sq.hover').forEach((n) => n.remove());
    if (sq !== null) this.hlEl.appendChild(this.square(sq, 'hover'));
  }

  endDrag(from) {
    const pieceEl = this.pieces.get(from);
    if (pieceEl) pieceEl.classList.remove('dragging');
    if (this.ghost) { this.ghost.remove(); this.ghost = null; }
    this.el.querySelectorAll('.sq.hover').forEach((n) => n.remove());
  }

  tryMove(from, to, dragged) {
    const candidates = (this.dests.get(squareName(from)) || []).filter((u) => u.slice(2, 4) === squareName(to));
    if (!candidates.length) return false;
    if (candidates.some((u) => u.length === 5)) {
      if (settings.get('autoQueen')) {
        this.commit(candidates.find((u) => u.endsWith('q')) || candidates[0], dragged);
      } else {
        this.openPromotion(from, to, candidates, dragged);
      }
      return true;
    }
    this.commit(candidates[0], dragged);
    return true;
  }

  commit(uci, dragged) {
    if (this.premoveMode) {      // the position stays: the page plays the move when its turn comes
      this.selected = null;
      this.renderHighlights();
      if (this.onPremove) this.onPremove(uci);
      return;
    }
    this.applyMove(uci, { animate: !dragged });
    if (this.onMove) this.onMove(uci);
  }

  // Promotion chooser over the target file. A choice needs its own fresh press: the tap
  // that made the move must not pick (or close) the menu.
  openPromotion(from, to, candidates, dragged) {
    this.closePromotion();
    const white = this.placement[from] === 'P';
    const [x, y] = this.displayXY(to);
    const fromTop = y === 0;
    const backdrop = div('cb-promo-backdrop');
    const column = div('cb-promo ' + (fromTop ? 'top' : 'bottom'));
    column.style.left = `${x * 12.5}%`;
    let armed = null;
    for (const p of PROMO_ORDER) {
      const uci = candidates.find((u) => u.endsWith(p));
      if (!uci) continue;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'cb-promo-btn';
      btn.setAttribute('aria-label', { q: tr('Ферзь'), n: tr('Конь'), r: tr('Ладья'), b: tr('Слон') }[p]);
      btn.style.backgroundImage = pieceURL(white ? p.toUpperCase() : p);
      btn.addEventListener('pointerdown', (e) => { e.stopPropagation(); armed = btn; });
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (armed !== btn && e.detail !== 0) return;
        this.closePromotion();
        this.commit(uci, dragged);
      });
      column.appendChild(btn);
    }
    const opened = performance.now();
    backdrop.addEventListener('pointerdown', (e) => {
      e.stopPropagation();
      if (performance.now() - opened < 250) return;
      this.closePromotion();
      this.selected = null;
      this.renderHighlights();
    });
    backdrop.appendChild(column);
    this.el.appendChild(backdrop);
    this.promo = backdrop;
    const first = column.querySelector('button');
    if (first) first.focus({ preventScroll: true });
  }

  closePromotion() {
    if (this.promo) { this.promo.remove(); this.promo = null; }
  }
}

// A small static board (previews, lists).
export function miniBoard(fen, { orientation = 'white', lastMove = null } = {}) {
  const holder = document.createElement('div');
  holder.className = 'mini-board';
  const board = new Board(holder, { orientation, interactive: false, coords: false, watch: false });
  board.setPosition(fen, { lastMove, animate: false });
  holder.board = board;
  return holder;
}
