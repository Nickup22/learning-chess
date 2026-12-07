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
  brilliant: { name: 'Бриллиантовый ход', short: 'Бриллиант', color: '#1fb8a6', nag: '!!' },
  great: { name: 'Сильный ход', short: 'Сильный', color: '#5b8bd1', nag: '!' },
  best: { name: 'Лучший ход', short: 'Лучший', color: '#76b33d', nag: '' },
  excellent: { name: 'Отличный ход', short: 'Отличный', color: '#93be55', nag: '' },
  good: { name: 'Хороший ход', short: 'Хороший', color: '#8fae84', nag: '' },
  book: { name: 'Книжный ход', short: 'Книжный', color: '#b08d64', nag: '' },
  forced: { name: 'Вынужденный ход', short: 'Вынужденный', color: '#98a1aa', nag: '' },
  inaccuracy: { name: 'Неточность', short: 'Неточность', color: '#efbd34', nag: '?!' },
  mistake: { name: 'Ошибка', short: 'Ошибка', color: '#f2973a', nag: '?' },
  miss: { name: 'Упущение', short: 'Упущение', color: '#ee6b5b', nag: '' },
  blunder: { name: 'Зевок', short: 'Зевок', color: '#e0402e', nag: '??' },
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
    case 'brilliant': return `${san} — бриллиантовый ход: сильная жертва!`;
    case 'great': return `${san} — сильный ход: единственный, который держит позицию.`;
    case 'best': return `${san} — лучший ход.`;
    case 'excellent': return `${san} — отличный ход.`;
    case 'good': return `${san} — хороший ход.` + (bestSan ? ` Лучше было ${bestSan}.` : '');
    case 'book': return `${san} — книжный ход.`;
    case 'forced': return `${san} — вынужденный ход.`;
    case 'inaccuracy': return `${san} — неточность.` + (bestSan ? ` Лучше было ${bestSan}.` : '');
    case 'mistake': return `${san} — ошибка.` + (bestSan ? ` Лучше было ${bestSan}.` : '');
    case 'miss': return `${san} — упущение: соперник ошибся, а шанс не использован.` + (bestSan ? ` Нужно было ${bestSan}.` : '');
    case 'blunder': return `${san} — зевок.` + (bestSan ? ` Лучше было ${bestSan}.` : '');
    default: return san;
  }
}

export { NS };
