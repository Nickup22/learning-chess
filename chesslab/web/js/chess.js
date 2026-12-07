// Small chess helpers for the client. The server owns the rules (legal moves, SAN, FEN);
// here we only read positions for display (piece placement, material, captured pieces) and
// offer candidate premoves, which the server's legal moves confirm later.

import { pieceURL } from './pieces.js';

export const START_FEN = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1';
export const FILES = 'abcdefgh';
const VALUES = { p: 1, n: 3, b: 3, r: 5, q: 9, k: 0 };

export function squareIndex(name) {            // a1 = 0 ... h8 = 63
  return FILES.indexOf(name[0]) + (Number(name[1]) - 1) * 8;
}

export function squareName(index) {
  return FILES[index & 7] + ((index >> 3) + 1);
}

export function parsePlacement(fen) {          // -> array[64] of piece letters or null
  const squares = new Array(64).fill(null);
  const rows = fen.split(' ')[0].split('/');
  for (let r = 0; r < 8; r++) {
    let file = 0;
    for (const ch of rows[r] || '') {
      if (/\d/.test(ch)) file += Number(ch);
      else squares[(7 - r) * 8 + file++] = ch;
    }
  }
  return squares;
}

export function turnOf(fen) {
  return fen.split(' ')[1] === 'b' ? 'black' : 'white';
}

export function kingSquare(fen, color) {
  const squares = parsePlacement(fen);
  const king = color === 'white' ? 'K' : 'k';
  const i = squares.indexOf(king);
  return i >= 0 ? squareName(i) : null;
}

function countPieces(fen) {
  const counts = { w: {}, b: {} };
  for (const p of parsePlacement(fen)) {
    if (!p) continue;
    const side = p === p.toUpperCase() ? 'w' : 'b';
    const t = p.toLowerCase();
    counts[side][t] = (counts[side][t] || 0) + 1;
  }
  return counts;
}

// Pieces each side has captured since `initialFen` (the start position by default) and the
// material balance (> 0: White is ahead).
export function material(fen, initialFen = START_FEN) {
  const now = countPieces(fen);
  const start = countPieces(initialFen || START_FEN);
  const captured = { white: [], black: [] };   // pieces captured BY white / BY black
  let score = 0;
  for (const t of ['q', 'r', 'b', 'n', 'p']) {
    const w = now.w[t] || 0, b = now.b[t] || 0;
    score += (w - b) * VALUES[t];
    // Promotions can push a count above the start; then nothing of that type is "captured".
    for (let i = 0; i < Math.max(0, (start.b[t] || 0) - b); i++) captured.white.push(t);
    for (let i = 0; i < Math.max(0, (start.w[t] || 0) - w); i++) captured.black.push(t.toUpperCase());
  }
  return { captured, advantage: score };
}

const KNIGHT_STEPS = [[1, 2], [2, 1], [2, -1], [1, -2], [-1, -2], [-2, -1], [-2, 1], [-1, 2]];
const KING_STEPS = [[1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0], [-1, -1], [0, -1], [1, -1]];
const DIAGONALS = [[1, 1], [1, -1], [-1, 1], [-1, -1]];
const LINES = [[1, 0], [-1, 0], [0, 1], [0, -1]];
const RAYS = { b: DIAGONALS, r: LINES, q: [...DIAGONALS, ...LINES] };

// Moves `color` could choose while the opponent is still thinking (premoves), as UCI strings.
// Only the piece's own geometry and the pieces standing now count: whether the move is legal
// is decided when the opponent has moved, against the server's list of legal moves.
// A pawn may aim diagonally at an empty square: the opponent may put a piece there.
export function premoveDests(fen, color) {
  const squares = parsePlacement(fen);
  const white = color === 'white';
  const own = (p) => p && (p === p.toUpperCase()) === white;
  const out = [];
  for (let from = 0; from < 64; from++) {
    const piece = squares[from];
    if (!own(piece)) continue;
    const type = piece.toLowerCase();
    const file = from & 7, rank = from >> 3;
    const at = (df, dr) => {
      const f = file + df, r = rank + dr;
      return f >= 0 && f < 8 && r >= 0 && r < 8 ? r * 8 + f : -1;
    };
    const add = (to) => {
      const uci = squareName(from) + squareName(to);
      if (type === 'p' && (to >> 3) === (white ? 7 : 0)) for (const p of 'qnrb') out.push(uci + p);
      else out.push(uci);
    };
    if (type === 'p') {
      const dir = white ? 1 : -1;
      const one = at(0, dir);
      if (one >= 0 && !squares[one]) {
        add(one);
        const two = at(0, 2 * dir);
        if (rank === (white ? 1 : 6) && two >= 0 && !squares[two]) add(two);
      }
      for (const df of [-1, 1]) {
        const to = at(df, dir);
        if (to >= 0 && !own(squares[to])) add(to);
      }
    } else if (type === 'n' || type === 'k') {
      for (const [df, dr] of type === 'n' ? KNIGHT_STEPS : KING_STEPS) {
        const to = at(df, dr);
        if (to >= 0 && !own(squares[to])) add(to);
      }
      const home = white ? 4 : 60;    // castling from the starting square: the server will check the rights
      if (type === 'k' && from === home) {
        for (const [rookAt, to] of [[home + 3, home + 2], [home - 4, home - 2]]) {
          if (squares[rookAt] === (white ? 'R' : 'r')) add(to);
        }
      }
    } else {
      for (const [df, dr] of RAYS[type]) {
        for (let k = 1; k < 8; k++) {
          const to = at(df * k, dr * k);
          if (to < 0 || own(squares[to])) break;
          add(to);
          if (squares[to]) break;
        }
      }
    }
  }
  return out;
}

const SAN_PIECE = /^([KQRBN])/;

// SAN with a small piece figure instead of the letter: "Nf3" -> [knight]f3.
export function sanNode(san, color) {
  const span = document.createElement('span');
  span.className = 'san';
  const m = SAN_PIECE.exec(san || '');
  if (m) {
    const fig = document.createElement('i');
    fig.className = 'fig';
    fig.style.backgroundImage = pieceURL(color === 'black' ? m[1].toLowerCase() : m[1]);
    span.appendChild(fig);
    span.appendChild(document.createTextNode(san.slice(1)));
  } else {
    span.textContent = san || '';
  }
  return span;
}

export function moveNumber(fen, ply) {
  // Full move number and side for the move played at `ply` (0-based) from the initial FEN.
  const parts = fen.split(' ');
  const startBlack = parts[1] === 'b';
  const first = Number(parts[5]) || 1;
  const index = ply + (startBlack ? 1 : 0);
  return { number: first + Math.floor(index / 2), black: index % 2 === 1 };
}
