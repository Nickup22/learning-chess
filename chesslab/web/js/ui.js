// Small DOM helpers. All text goes through textContent: user content is never parsed as HTML.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else if (key === 'style' && typeof value === 'object') Object.assign(el.style, value);
    else if (key === 'value') el.value = value;
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

// Like el.replaceChildren / el.append, but skipping null/false (the DOM would print "null").
export function fill(el, ...children) {
  el.replaceChildren();
  append(el, children);
  return el;
}

export function add(el, ...children) {
  append(el, children);
  return el;
}

function append(el, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) append(el, child);
    else if (child instanceof Node) el.appendChild(child);
    else el.appendChild(document.createTextNode(String(child)));
  }
}

export function toast(text, { kind = 'info', timeout = 4000, actions = [] } = {}) {
  const box = document.getElementById('toasts');
  const el = h('div', { class: 'toast ' + kind }, h('div', { class: 'toast-text' }, text));
  if (actions.length) {
    el.appendChild(h('div', { class: 'toast-actions' }, actions.map(([label, fn, cls]) =>
      h('button', { class: cls || '', onclick: () => { el.remove(); fn(); } }, label))));
  }
  el.addEventListener('click', (e) => { if (e.target === el || e.target.classList.contains('toast-text')) el.remove(); });
  box.appendChild(el);
  if (timeout) setTimeout(() => el.remove(), timeout);
  return el;
}

export function formatClock(ms) {
  if (ms === null || ms === undefined) return '∞';
  ms = Math.max(0, ms);
  const total = Math.floor(ms / 1000);
  const m = Math.floor(total / 60), s = total % 60;
  if (ms < 10000) return `${m}:${String(s).padStart(2, '0')}.${Math.floor((ms % 1000) / 100)}`;
  if (m >= 60) return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function formatScore(score) {
  if (!score) return '0.00';
  if (score.mate !== undefined && score.mate !== null) {
    if (score.mate === 0) return '#';
    return (score.mate > 0 ? '#' : '#-') + Math.abs(score.mate);
  }
  const v = (score.cp || 0) / 100;
  return (v > 0 ? '+' : '') + v.toFixed(2);
}

// White's winning chances (0..100) for an eval from White's point of view.
export function winPercent(score) {
  if (!score) return 50;
  let cp;
  if (score.mate !== undefined && score.mate !== null) {
    if (score.mate === 0) cp = score.winner === 'black' ? -1000 : 1000;
    else cp = score.mate > 0 ? 1000 : -1000;
  } else cp = Math.max(-1000, Math.min(1000, score.cp || 0));
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1);
}

export const PERF_NAMES = {
  bullet: 'Пуля', blitz: 'Блиц', rapid: 'Рапид', classical: 'Классика',
  correspondence: 'Без часов', puzzle: 'Задачи',
};

export const STATUS_TEXT = {
  started: 'Партия идёт', aborted: 'Партия прервана', mate: 'Мат', resign: 'Сдача', stalemate: 'Пат',
  timeout: 'Время вышло', draw: 'Ничья по соглашению', repetition: 'Троекратное повторение',
  fifty: 'Правило 50 ходов', insufficient: 'Недостаточно материала', imported: 'Импортированная партия',
};

export function resultText(game) {
  if (game.status === 'aborted') return 'Партия прервана';
  const what = STATUS_TEXT[game.status] || game.status;
  if (game.winner === 'white') return `${what} · Победили белые`;
  if (game.winner === 'black') return `${what} · Победили чёрные`;
  if (game.result === '1/2-1/2') return `${what} · Ничья`;
  return what;
}

export function userLink(name, extra = {}) {
  return h('a', { class: 'user-link', href: `#/@/${encodeURIComponent(name)}`, ...extra }, name);
}

export function playerLabel(p) {
  if (!p) return '?';
  const parts = [];
  if (p.title) parts.push(h('span', { class: 'title' }, p.title));
  parts.push(p.id ? userLink(p.name) : h('span', {}, p.name));
  if (p.rating) parts.push(h('span', { class: 'rating' }, `${p.rating}${p.provisional ? '?' : ''}`));
  return h('span', { class: 'player-label' }, parts);
}

export function timeAgo(ms) {
  const s = Math.floor((Date.now() - ms) / 1000);
  if (s < 60) return 'только что';
  if (s < 3600) return `${Math.floor(s / 60)} мин назад`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч назад`;
  return new Date(ms).toLocaleDateString('ru-RU');
}

export function modal(title, body, buttons = []) {
  const close = () => overlay.remove();
  const overlay = h('div', { class: 'modal-overlay', onclick: (e) => { if (e.target === overlay) close(); } },
    h('div', { class: 'modal' },
      h('h3', {}, title),
      body,
      h('div', { class: 'modal-buttons' }, buttons.map(([label, fn, cls]) =>
        h('button', { class: cls || '', onclick: () => { if (fn() !== false) close(); } }, label)))));
  document.body.appendChild(overlay);
  return close;
}

export const TIME_CONTROLS = ['1+0', '2+1', '3+0', '3+2', '5+0', '5+3', '10+0', '10+5', '15+10', '30+0', '30+20'];
