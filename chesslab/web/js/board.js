// Interactive chess board. Knows nothing about chess rules: legal moves come from the server.

const GLYPH = { k: '♚', q: '♛', r: '♜', b: '♝', n: '♞', p: '♟' };
const FILES = 'abcdefgh';

export function squareName(sq) { return FILES[sq & 7] + ((sq >> 3) + 1); }
export function squareIndex(name) { return (name.charCodeAt(1) - 49) * 8 + (name.charCodeAt(0) - 97); }

export function parseFen(fen) {
  const pieces = new Array(64).fill(null);
  const [placement, turn] = fen.split(' ');
  placement.split('/').forEach((row, i) => {
    let file = 0;
    const rank = 7 - i;
    for (const ch of row) {
      if (/\d/.test(ch)) file += +ch;
      else { pieces[rank * 8 + file] = ch; file++; }
    }
  });
  return { pieces, turn: turn === 'b' ? 'black' : 'white' };
}

function pieceElement(ch) {
  const span = document.createElement('span');
  const white = ch === ch.toUpperCase();
  span.className = 'piece ' + (white ? 'w' : 'b');
  span.textContent = GLYPH[ch.toLowerCase()] + '︎';
  return span;
}

export class BoardView {
  constructor(container, opts = {}) {
    this.orientation = opts.orientation || 'white';
    this.onMove = opts.onMove || null;
    this.interactive = opts.interactive !== false;
    this.coords = opts.coords !== false;
    this.pieces = new Array(64).fill(null);
    this.turn = 'white';
    this.dests = new Map();
    this.movable = null;      // 'white' | 'black' | 'both' | null
    this.lastMove = null;
    this.check = false;
    this.selected = null;
    this.marks = new Map();   // sq -> css class (e.g. analysis markers)
    this.el = document.createElement('div');
    this.el.className = 'board' + (opts.small ? ' small' : '');
    this.wrap = document.createElement('div');
    this.wrap.className = 'board-wrap';
    this.wrap.appendChild(this.el);
    container.appendChild(this.wrap);
    this.squares = [];
    for (let i = 0; i < 64; i++) {
      const div = document.createElement('div');
      this.el.appendChild(div);
      this.squares.push(div);
    }
    if (this.interactive) this.bindPointer();
    this.render();
  }

  destroy() { this.wrap.remove(); }

  sqAt(index) {
    // index: position in the visual grid (0 = top-left)
    const row = Math.floor(index / 8), col = index % 8;
    return this.orientation === 'white' ? (7 - row) * 8 + col : row * 8 + (7 - col);
  }

  setOrientation(color) { this.orientation = color; this.render(); }
  flip() { this.setOrientation(this.orientation === 'white' ? 'black' : 'white'); }

  setPosition(fen, { lastMove = null, check = false } = {}) {
    const parsed = parseFen(fen);
    this.pieces = parsed.pieces;
    this.turn = parsed.turn;
    this.lastMove = lastMove;
    this.check = check;
    this.selected = null;
    this.render();
  }

  setLegal(ucis, movable) {
    this.dests = new Map();
    for (const uci of ucis || []) {
      const from = squareIndex(uci.slice(0, 2));
      if (!this.dests.has(from)) this.dests.set(from, []);
      this.dests.get(from).push(uci);
    }
    this.movable = movable;
    this.render();
  }

  setMarks(marks) { this.marks = marks || new Map(); this.render(); }

  canMoveFrom(sq) {
    const p = this.pieces[sq];
    if (!p || !this.movable || !this.dests.has(sq)) return false;
    const color = p === p.toUpperCase() ? 'white' : 'black';
    return this.movable === 'both' || this.movable === color;
  }

  render() {
    const destSet = new Set();
    if (this.selected !== null) {
      for (const uci of this.dests.get(this.selected) || []) destSet.add(squareIndex(uci.slice(2, 4)));
    }
    const last = this.lastMove ? [squareIndex(this.lastMove.slice(0, 2)), squareIndex(this.lastMove.slice(2, 4))] : [];
    let checkSq = -1;
    if (this.check) {
      const king = this.turn === 'white' ? 'K' : 'k';
      checkSq = this.pieces.indexOf(king);
    }
    for (let i = 0; i < 64; i++) {
      const sq = this.sqAt(i);
      const div = this.squares[i];
      const light = ((sq >> 3) + (sq & 7)) % 2 === 1;
      let cls = 'sq ' + (light ? 'light' : 'dark');
      if (last.includes(sq)) cls += ' last';
      if (sq === checkSq) cls += ' check';
      if (sq === this.selected) cls += ' selected';
      if (destSet.has(sq)) cls += this.pieces[sq] ? ' dest capture' : ' dest';
      if (this.marks.has(sq)) cls += ' ' + this.marks.get(sq);
      div.className = cls;
      div.dataset.sq = sq;
      div.replaceChildren();
      if (this.pieces[sq]) div.appendChild(pieceElement(this.pieces[sq]));
      if (this.coords) {
        const row = Math.floor(i / 8), col = i % 8;
        if (col === 0) {
          const s = document.createElement('span');
          s.className = 'coord rank';
          s.textContent = (sq >> 3) + 1;
          div.appendChild(s);
        }
        if (row === 7) {
          const s = document.createElement('span');
          s.className = 'coord file';
          s.textContent = FILES[sq & 7];
          div.appendChild(s);
        }
      }
    }
  }

  squareFromPoint(x, y) {
    const rect = this.el.getBoundingClientRect();
    if (x < rect.left || y < rect.top || x >= rect.right || y >= rect.bottom) return null;
    const col = Math.floor((x - rect.left) / (rect.width / 8));
    const row = Math.floor((y - rect.top) / (rect.height / 8));
    return this.sqAt(row * 8 + col);
  }

  bindPointer() {
    let drag = null;
    this.el.addEventListener('contextmenu', (e) => e.preventDefault());
    this.el.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      const sq = this.squareFromPoint(e.clientX, e.clientY);
      if (sq === null) return;
      if (this.selected !== null && this.selected !== sq && this.tryMove(this.selected, sq)) return;
      if (!this.canMoveFrom(sq)) {
        if (this.selected !== null) { this.selected = null; this.render(); }
        return;
      }
      e.preventDefault();
      const wasSelected = this.selected === sq;
      this.selected = sq;
      this.render();
      const ghost = pieceElement(this.pieces[sq]);
      ghost.classList.add('ghost');
      const size = this.el.getBoundingClientRect().width / 8;
      ghost.style.width = ghost.style.height = size + 'px';
      ghost.style.fontSize = (size * 0.85) + 'px';
      drag = { from: sq, ghost, moved: false, wasSelected, startX: e.clientX, startY: e.clientY };
      this.el.setPointerCapture(e.pointerId);
    });
    this.el.addEventListener('pointermove', (e) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) < 4) return;
      if (!drag.moved) {
        drag.moved = true;
        document.body.appendChild(drag.ghost);
        const origin = this.squares.find((d) => +d.dataset.sq === drag.from);
        const piece = origin && origin.querySelector('.piece');
        if (piece) piece.classList.add('dragging');
      }
      const size = parseFloat(drag.ghost.style.width);
      drag.ghost.style.left = (e.clientX - size / 2) + 'px';
      drag.ghost.style.top = (e.clientY - size / 2) + 'px';
    });
    const end = (e) => {
      if (!drag) return;
      const d = drag;
      drag = null;
      d.ghost.remove();
      const sq = this.squareFromPoint(e.clientX, e.clientY);
      if (d.moved) {
        if (sq !== null && sq !== d.from && this.tryMove(d.from, sq)) return;
        this.render();
      } else if (d.wasSelected) {
        this.selected = null;
        this.render();
      }
    };
    this.el.addEventListener('pointerup', end);
    this.el.addEventListener('pointercancel', end);
  }

  tryMove(from, to) {
    const candidates = (this.dests.get(from) || []).filter((u) => squareIndex(u.slice(2, 4)) === to);
    if (!candidates.length) return false;
    this.selected = null;
    if (candidates.length > 1 || candidates[0].length === 5) {
      this.choosePromotion(from, to, candidates);
      return true;
    }
    this.commit(candidates[0]);
    return true;
  }

  commit(uci) {
    // Optimistic update: show the move immediately; the server's answer will confirm it.
    const from = squareIndex(uci.slice(0, 2)), to = squareIndex(uci.slice(2, 4));
    const piece = this.pieces[from];
    if (piece) {
      if (piece.toLowerCase() === 'k' && Math.abs(to - from) === 2) {
        const rookFrom = to > from ? from + 3 : from - 4, rookTo = to > from ? from + 1 : from - 1;
        this.pieces[rookTo] = this.pieces[rookFrom];
        this.pieces[rookFrom] = null;
      }
      if (piece.toLowerCase() === 'p' && (to & 7) !== (from & 7) && !this.pieces[to]) {
        this.pieces[to + (piece === 'P' ? -8 : 8)] = null;
      }
      this.pieces[to] = uci.length === 5 ? (piece === 'P' ? uci[4].toUpperCase() : uci[4]) : piece;
      this.pieces[from] = null;
    }
    this.lastMove = uci;
    this.check = false;
    this.dests = new Map();
    this.render();
    if (this.onMove) this.onMove(uci);
  }

  choosePromotion(from, to, candidates) {
    const overlay = document.createElement('div');
    overlay.className = 'promo';
    const white = this.pieces[from] === 'P';
    for (const p of ['q', 'r', 'b', 'n']) {
      const uci = squareName(from) + squareName(to) + p;
      if (!candidates.includes(uci)) continue;
      const btn = document.createElement('button');
      btn.appendChild(pieceElement(white ? p.toUpperCase() : p));
      btn.addEventListener('click', (e) => { e.stopPropagation(); overlay.remove(); this.commit(uci); });
      overlay.appendChild(btn);
    }
    overlay.addEventListener('click', () => { overlay.remove(); this.render(); });
    this.wrap.appendChild(overlay);
  }
}
