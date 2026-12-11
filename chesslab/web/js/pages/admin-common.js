// Shared pieces of the administrator's pages: the tab row, times, devices, addresses, event lines.

import { icon } from '../icons.js';
import { localeTag, tr } from '../i18n.js';
import { app } from '../state.js';
import { empty, h, timeAgo } from '../ui.js';

const TABS = [
  ['#/admin', 'cpu', tr('Сервер'), /^#\/admin$/],
  ['#/admin/live', 'eye', tr('Сейчас'), /^#\/admin\/live$/],
  ['#/admin/people', 'users', tr('Люди'), /^#\/admin\/(people|address)/],
  ['#/admin/feed', 'bolt', tr('Лента'), /^#\/admin\/feed$/],
  ['#/admin/messages', 'chat', tr('Сообщения'), /^#\/admin\/messages$/],
  ['#/admin/inbox', 'mail', tr('Обращения'), /^#\/admin\/inbox/],
  ['#/admin/fairplay', 'shield', tr('Честная игра'), /^#\/admin\/fairplay$/],
  ['#/admin/announce', 'send', tr('Объявления'), /^#\/admin\/announce$/],
  ['#/admin/audit', 'key', tr('Журнал'), /^#\/admin\/audit$/],
];

export function adminTabs() {
  const hash = location.hash || '#/admin';
  return h('nav', { class: 'admin-tabs' }, TABS.map(([href, ic, label, re]) =>
    h('a', { href, class: re.test(hash) ? 'on' : '' }, icon(ic), label)));
}

// Returns true when the page may be shown; otherwise puts a notice into main.
export function adminOnly(main) {
  if (app.me && app.me.admin) return true;
  main.append(empty('shield', tr('Только для администратора'), tr('Администратором становится первый зарегистрированный аккаунт.')));
  return false;
}

export function fmtTime(ms) {
  if (!ms) return '—';
  return new Date(ms).toLocaleString(localeTag(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

const GB = 1e9;

// Bytes as MB or GB (decimal, like the storage limits).
export function fmtBytes(bytes) {
  if (bytes === null || bytes === undefined) return '—';
  return bytes >= GB ? tr('{n} ГБ', { n: (bytes / GB).toFixed(1) }) : tr('{n} МБ', { n: Math.round(bytes / 1e6) });
}

export function whenText(ms) {
  return ms ? `${fmtTime(ms)} · ${timeAgo(ms)}` : '—';
}

const KINDS = { phone: tr('телефон'), tablet: tr('планшет'), computer: tr('компьютер'), program: tr('программа'), unknown: tr('неизвестно') };

export function deviceText(device) {
  if (!device) return tr('неизвестно');
  const parts = [device.browser, device.os].filter(Boolean);
  const text = parts.length ? parts.join(' · ') : tr('неизвестно');
  return device.kind && device.kind !== 'unknown' ? `${text} · ${KINDS[device.kind] || device.kind}` : text;
}

export function ipLink(ip) {
  if (!ip) return h('span', { class: 'faint' }, '—');
  return h('a', { class: 'mono ip-link', href: `#/admin/address/${encodeURIComponent(ip)}` }, ip);
}

export function personLink(name) {
  return h('a', { class: 'user-link', href: `#/admin/people/${encodeURIComponent(name)}` }, name);
}

export function dot(online) {
  return h('span', { class: 'dot ' + (online ? 'on' : ''), title: online ? tr('в сети') : tr('не в сети') });
}

const FAIL_REASONS = {
  password: tr('неверный пароль'), no_user: tr('такого аккаунта нет'), banned: tr('аккаунт заблокирован'),
};

// One sentence about an event; the person is shown by the caller.
export function eventText(e) {
  const d = e.data || {};
  switch (e.kind) {
    case 'register': return tr('создал аккаунт');
    case 'login': return tr('вошёл в аккаунт');
    case 'login_failed': return tr('неудачный вход: {reason}', { reason: FAIL_REASONS[d.reason] || d.reason || '' });
    case 'logout': return tr('вышел из аккаунта');
    case 'connect': return tr('открыл сайт');
    case 'ip_change': return tr('сменил адрес (был {ip})', { ip: d.from || '—' });
    case 'profile': return tr('изменил описание профиля: «{bio}»', { bio: d.bio || '' });
    case 'token_create': return tr('создал токен «{name}»', { name: d.name || '' });
    case 'token_delete': return tr('удалил токен');
    case 'bot_upgrade': return tr('превратил аккаунт в бота');
    case 'ban': return d.reason ? tr('заблокирован ({by}): {reason}', { by: d.by, reason: d.reason }) : tr('заблокирован ({by})', { by: d.by });
    case 'unban': return tr('разблокирован ({by})', { by: d.by });
    case 'make_admin': return tr('назначен администратором ({by})', { by: d.by });
    case 'remove_admin': return tr('лишён прав администратора ({by})', { by: d.by });
    case 'kicked': return tr('выведен из всех сессий ({by})', { by: d.by });
    case 'avatar': return tr('сменил аватар');
    case 'matchmaking_ban': return tr('поиск соперника закрыт до {time}', { time: fmtTime(d.until) });
    case 'matchmaking_unban': return tr('поиск соперника открыт ({by})', { by: d.by });
    case 'report': return tr('пожаловался на {name}', { name: d.user || '?' });
    case 'password_reset_request': return tr('попросил сбросить пароль');
    case 'password_reset': return tr('сменил пароль по ссылке ({by})', { by: d.by });
    case 'backup_warn': return tr('резервные копии: в облаке уже {used} из {limit}', { used: fmtBytes(d.bytes), limit: fmtBytes(d.limit) });
    case 'backup_stop': return tr('резервные копии остановлены: в облаке {used} из {limit}', { used: fmtBytes(d.bytes), limit: fmtBytes(d.limit) });
    case 'backup_error': return tr('резервные копии не работают: {error}', { error: d.error || '—' });
    case 'backup_stale': return tr('резервные копии: размер облака давно не проверялся');
    case 'backup_ok': return tr('резервные копии снова в порядке');
    default: return e.kind;
  }
}

export const EVENT_ICONS = {
  register: 'plus', login: 'user', login_failed: 'alert', logout: 'logout', connect: 'eye', ip_change: 'refresh',
  profile: 'settings', token_create: 'key', token_delete: 'key', bot_upgrade: 'bot', ban: 'shield', unban: 'shield',
  make_admin: 'shield', remove_admin: 'shield', kicked: 'logout', matchmaking_ban: 'shield', matchmaking_unban: 'shield',
  report: 'alert', password_reset_request: 'key', password_reset: 'key',
  backup_warn: 'alert', backup_stop: 'alert', backup_error: 'alert', backup_stale: 'alert', backup_ok: 'upload', game_start: 'tab-play', game_end: 'flag', chat: 'chat',
};

const AUDIT = {
  view_account: tr('смотрел досье'), view_address: tr('смотрел адрес'), read_private: tr('читал личные сообщения'),
  note: tr('оставил заметку'), note_delete: tr('удалил заметку'), kick: tr('вывел из всех сессий'),
  ban: tr('заблокировал'), unban: tr('разблокировал'), make_admin: tr('назначил администратором'),
  remove_admin: tr('снял права администратора'), revoke_session: tr('закрыл сессию'),
  announce: tr('опубликовал объявление'), announce_on: tr('включил объявление'), announce_off: tr('выключил объявление'),
  announce_delete: tr('удалил объявление'),
  matchmaking_ban: tr('закрыл поиск соперника'), matchmaking_unban: tr('открыл поиск соперника'),
  void_game: tr('отменил рейтинг партии'),
  avatar_delete: tr('убрал аватар'),
  report_resolve: tr('рассмотрел жалобу'), support_reply: tr('ответил на обращение'), support_close: tr('закрыл обращение'),
  support_reopen: tr('открыл обращение снова'), password_reset_link: tr('создал ссылку для сброса пароля'),
  password_reset_used: tr('ссылкой для сброса пароля воспользовались'),
};

export function auditText(a) {
  const d = a.data || {};
  let text = AUDIT[a.action] || a.action;
  if (a.action === 'ban' && d.reason) text += `: ${d.reason}`;
  if (a.action === 'matchmaking_ban' && d.hours) text += ` (${tr('{n} ч', { n: d.hours })}${d.reason ? `: ${d.reason}` : ''})`;
  if (a.action === 'read_private' && d.with) text += ` (${tr('с {name}', { name: d.with })})`;
  if (a.action === 'read_private' && d.search) text += ` (${tr('поиск «{q}»', { q: d.search })})`;
  if (a.action === 'read_private' && d.feed) text += ` (${tr('лента')})`;
  if (a.action === 'note' && d.text) text += `: ${d.text}`;
  if (a.action === 'announce' && d.text) text += `: ${d.text}`;
  if (a.action === 'support_reply' && d.text) text += `: ${d.text}`;
  if (a.action === 'report_resolve' && d.note) text += `: ${d.note}`;
  return text;
}

export function roomLabel(m) {
  if (m.between) return tr('личная переписка: {a} ↔ {b}', { a: m.between[0], b: m.between[1] });
  if (m.room === 'lobby') return tr('общий чат');
  if (m.room.startsWith('game:')) return tr('партия {id}', { id: m.room.slice(5) });
  return m.room;
}

// A chat line with who, where and when.
export function messageRow(m) {
  const where = m.room.startsWith('game:')
    ? h('a', { href: `#/game/${m.room.slice(5)}` }, roomLabel(m))
    : h('span', {}, roomLabel(m));
  return h('div', { class: 'list-item msg-row' },
    h('div', { class: 'grow' },
      h('div', { class: 'msg-head' }, personLink(m.user), h('span', { class: 'faint' }, ' · '), where,
        h('span', { class: 'faint' }, ' · ' + fmtTime(m.ts))),
      h('div', { class: 'msg-text' }, m.text)));
}

export function eventRow(e, { showUser = true } = {}) {
  return h('div', { class: 'list-item ev-row' },
    h('span', { class: 'ev-icon' }, icon(EVENT_ICONS[e.kind] || 'info')),
    h('div', { class: 'grow' },
      h('div', { class: 'ev-text' }, showUser && e.user ? [personLink(e.user), ' '] : null, eventText(e)),
      h('div', { class: 'sub' }, [fmtTime(e.ts), e.ip ? ' · ' : null, e.ip ? ipLink(e.ip) : null,
        e.device && (e.device.browser || e.device.os) ? ` · ${deviceText(e.device)}` : null])));
}

// "Show more" button that loads the next page and says when there is nothing left.
export function moreButton(load) {
  const btn = h('button', { class: 'btn btn-secondary btn-small', style: { alignSelf: 'center' }, onclick: async () => {
    btn.disabled = true;
    const more = await load();
    btn.disabled = false;
    if (!more) btn.remove();
  } }, tr('Показать ещё'));
  return btn;
}

export function polling(fn, ms = 4000) {
  const timer = setInterval(() => { fn().catch(() => {}); }, ms);
  return () => clearInterval(timer);
}
