import { tr } from './i18n.js';
// Move classifications (same meaning and colors as chess.com's game review, our own badges).

const T = (glyph) => `<text x="12" y="16.3" text-anchor="middle" font-size="12.5" font-weight="900" ` +
  `font-family="Nunito, system-ui, sans-serif" fill="#fff">${glyph}</text>`;

const GLYPHS = {
  brilliant: T('!!'),
  great: T('!'),
  best: '<path d="M12 5.2l2 4.1 4.5.6-3.3 3.1.8 4.5L12 15.4l-4 2.1.8-4.5L5.5 9.9l4.5-.6z" fill="#fff"/>',
  excellent: '<path d="M7.5 11.2h2.2v6.6H7.5zM10.6 11.2l2.6-4.4c.9 0 1.6.8 1.3 1.7l-.6 2.2h3.4c.8 0 1.4.8 1.2 1.6l-.9 4.4c-.1.6-.7 1.1-1.3 1.1h-5.7z" fill="#fff"/>',
  good: '<path d="M7 12.5l3.2 3.2L17 8.8" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>',
  book: '<path d="M12 8.6c-1.4-1-3.4-1.3-5.4-1v8.5c2-.3 4 0 5.4 1 1.4-1 3.4-1.3 5.4-1V7.6c-2-.3-4 0-5.4 1z" fill="#fff"/><path d="M12 8.6v8.5" stroke="#b08d64" stroke-width="1.2"/>',
  forced: '<path d="M7 12h9M13 8.5l3.5 3.5-3.5 3.5" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
  inaccuracy: T('?!'),
  mistake: T('?'),
  miss: '<path d="M8.5 8.5l7 7M15.5 8.5l-7 7" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>',
  blunder: T('??'),
};

export const CLASSES = {
  brilliant: { name: tr('Бриллиантовый ход'), short: tr('Бриллиант'), color: '#1fb8a6', nag: '!!' },
  great: { name: tr('Сильный ход'), short: tr('Сильный'), color: '#5b8bd1', nag: '!' },
  best: { name: tr('Лучший ход'), short: tr('Лучший'), color: '#76b33d', nag: '' },
  excellent: { name: tr('Отличный ход'), short: tr('Отличный'), color: '#93be55', nag: '' },
  good: { name: tr('Хороший ход'), short: tr('Хороший'), color: '#8fae84', nag: '' },
  book: { name: tr('Книжный ход'), short: tr('Книжный'), color: '#b08d64', nag: '' },
  forced: { name: tr('Вынужденный ход'), short: tr('Вынужденный'), color: '#98a1aa', nag: '' },
  inaccuracy: { name: tr('Неточность'), short: tr('Неточность'), color: '#efbd34', nag: '?!' },
  mistake: { name: tr('Ошибка'), short: tr('Ошибка'), color: '#f2973a', nag: '?' },
  miss: { name: tr('Упущение'), short: tr('Упущение'), color: '#ee6b5b', nag: '' },
  blunder: { name: tr('Зевок'), short: tr('Зевок'), color: '#e0402e', nag: '??' },
};

export const CLASS_ORDER = ['brilliant', 'great', 'best', 'excellent', 'good', 'book', 'inaccuracy', 'mistake',
  'miss', 'blunder'];

export function classSVG(cls) {
  const meta = CLASSES[cls];
  if (!meta) return '';
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="11" fill="${meta.color}" ` +
    `stroke="rgba(0,0,0,.25)" stroke-width="1"/>${GLYPHS[cls]}</svg>`;
}

const NS = 'http://www.w3.org/2000/svg';

export function classBadge(cls, extra = '') {
  const span = document.createElement('span');
  span.className = `class-badge ${extra}`;
  span.title = CLASSES[cls] ? CLASSES[cls].name : '';
  span.innerHTML = classSVG(cls);   // static markup from this file only
  return span;
}

export function classURL(cls) {
  return `url("data:image/svg+xml;utf8,${encodeURIComponent(classSVG(cls))}")`;
}

// One-line explanation for the coach panel.
export function explain(cls, san, bestSan) {
  const meta = CLASSES[cls];
  if (!meta) return san;
  switch (cls) {
    case 'brilliant': return tr('{san} — бриллиантовый ход: сильная жертва!', { san });
    case 'great': return tr('{san} — сильный ход: единственный, который держит позицию.', { san });
    case 'best': return tr('{san} — лучший ход.', { san });
    case 'excellent': return tr('{san} — отличный ход.', { san });
    case 'good': return bestSan ? tr('{san} — хороший ход. Лучше было {bestSan}.', { san, bestSan }) : tr('{san} — хороший ход.', { san });
    case 'book': return tr('{san} — книжный ход.', { san });
    case 'forced': return tr('{san} — вынужденный ход.', { san });
    case 'inaccuracy': return bestSan ? tr('{san} — неточность. Лучше было {bestSan}.', { san, bestSan }) : tr('{san} — неточность.', { san });
    case 'mistake': return bestSan ? tr('{san} — ошибка. Лучше было {bestSan}.', { san, bestSan }) : tr('{san} — ошибка.', { san });
    case 'miss': return bestSan ? tr('{san} — упущение: соперник ошибся, а шанс не использован. Нужно было {bestSan}.', { san, bestSan }) : tr('{san} — упущение: соперник ошибся, а шанс не использован.', { san });
    case 'blunder': return bestSan ? tr('{san} — зевок. Лучше было {bestSan}.', { san, bestSan }) : tr('{san} — зевок.', { san });
    default: return san;
  }
}

export { NS };
