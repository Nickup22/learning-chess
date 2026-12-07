// Small chess helpers for the client. The server owns the rules (legal moves, SAN, FEN);
// here we only read positions for display: piece placement, material, captured pieces.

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
