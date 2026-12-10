// Piece sets. All are drawn here as SVG; the player picks one in the settings.

import { chunkySVG } from './piecesets/chunky.js';
import { classicSVG } from './piecesets/classic.js';
import { geoSVG } from './piecesets/geo.js';
import { pixelSVG } from './piecesets/pixel.js';
import { softSVG } from './piecesets/soft.js';
import { settings } from './state.js';
import { tr } from './i18n.js';

export const PIECE_SETS = {
  soft: { name: tr('Фирменные'), svg: softSVG },
  chunky: { name: tr('Пухлые'), svg: chunkySVG },
  classic: { name: tr('Классика'), svg: classicSVG },
  geo: { name: tr('Геометрия'), svg: geoSVG },
  pixel: { name: tr('Пиксели'), svg: pixelSVG },
};

export function pieceSet() {
  const name = settings.get('pieces');
  return PIECE_SETS[name] ? name : 'soft';
}

export function pieceSVG(code, set = pieceSet()) {
  return PIECE_SETS[set].svg(code);
}

const cache = new Map();

export function pieceURL(code, set = pieceSet()) {
  const key = `${set}:${code}`;
  if (!cache.has(key)) cache.set(key, `url("data:image/svg+xml;utf8,${encodeURIComponent(pieceSVG(code, set))}")`);
  return cache.get(key);
}

export const PIECE_CODES = 'KQRBNPkqrbnp';
