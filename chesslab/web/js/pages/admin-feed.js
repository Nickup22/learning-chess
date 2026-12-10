// Administrator: who is online right now, the live activity feed, message search and the audit log.

import { icon } from '../icons.js';
import { tr } from '../i18n.js';
import { api } from '../net.js';
import { avatar, confirmSheet, empty, fill, h, segmented, spinner, timeAgo, toast, toggle } from '../ui.js';
import {
  adminOnly, adminTabs, auditText, deviceText, eventRow, fmtTime, ipLink, messageRow, moreButton, personLink, polling,
} from './admin-common.js';

export async function render(main, params, ctx) {
  ctx.title(tr('Администрирование'), { back: true });
  if (!adminOnly(main)) return;
  const body = h('div', { class: 'stack' });
  main.append(adminTabs(), body);
  const section = params[0];
  if (section === 'live') return live(body);
  if (section === 'feed') return feed(body);
  if (section === 'messages') return messages(body);
  if (section === 'announce') return announce(body);
  return audit(body);
}

function stat(label, value, sub = null) {
  return h('div', { class: 'stat' }, h('div', { class: 'stat-label' }, label), h('div', { class: 'stat-value' }, String(value)),
    sub ? h('div', { class: 'stat-sub' }, sub) : null);
}

// -- right now

async function live(body) {
  body.append(spinner());
  const load = () => api('GET', '/api/admin/overview');
  const draw = (o) => {
    const c = o.counts;
    fill(body,
      h('div', { class: 'stat-grid' },
        stat(tr('В сети'), c.online, tr('гостей без входа: {guests}', { guests: c.guests })),
        stat(tr('Партий идёт'), c.games, tr('соединений: {connections}', { connections: c.connections })),
        stat(tr('Аккаунтов'), c.total, tr('заблокировано: {banned}', { banned: c.banned })),
        stat(tr('За сутки'), c.active_day, tr('новых: {n}', { n: c.new_day })),
        stat(tr('За неделю новых'), c.new_week, tr('администраторов: {n}', { n: c.admins }))),
      onlineCard(o), liveGames(o), guestsCard(o),
      h('div', { class: 'card stack' }, h('h2', {}, tr('Последние события')),
        o.events.length ? h('div', { class: 'list' }, o.events.map((e) => eventRow(e))) : h('p', { class: 'muted' }, tr('Пока ничего не происходило.')),
        h('a', { class: 'btn btn-secondary btn-small', href: '#/admin/feed', style: { alignSelf: 'flex-start' } }, tr('Вся лента'))));
  };
  draw(await load());
  return polling(async () => draw(await load()));
}

function onlineCard(o) {
  const rows = o.online.filter((p) => !p.bot);
  return h('div', { class: 'card stack' },
    h('h2', {}, tr('В сети сейчас')),
    rows.length ? h('div', { class: 'list' }, rows.map((p) => h('div', { class: 'list-item' },
      avatar(p.name, { size: 'small' }),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, personLink(p.name), p.admin ? [' ', h('span', { class: 'chip chip-accent' }, tr('админ'))] : null),
        p.connections.map((c) => h('div', { class: 'sub' }, [ipLink(c.ip), ` · ${deviceText(c.device)} · ${tr('с {time}', { time: fmtTime(c.since) })}`,
          c.games.map((id) => [' · ', h('a', { href: `#/game/${id}` }, tr('в партии'))])]))))))
      : h('p', { class: 'muted' }, tr('Сейчас на сайте никого нет.')));
}

function liveGames(o) {
  if (!o.live.length) return null;
  return h('div', { class: 'card stack' }, h('h2', {}, tr('Партии сейчас')),
    h('div', { class: 'list' }, o.live.map((g) => h('a', { class: 'list-item', href: `#/game/${g.id}` },
      icon('tab-play'),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, `${g.white.name} — ${g.black.name}`),
        h('div', { class: 'sub' }, [g.rated ? tr('рейтинговая') : tr('товарищеская'), ` · ${tr('ход {ply}', { ply: g.ply })} · ${tr('смотрят: {n}', { n: g.watchers })}`])),
      h('span', { class: 'faint' }, timeAgo(g.createdAt))))));
}

function guestsCard(o) {
  if (!o.guests.length) return null;
  return h('div', { class: 'card stack' }, h('h2', {}, tr('Гости (без входа)')),
    h('div', { class: 'list' }, o.guests.map((c) => h('div', { class: 'list-item' }, icon('eye'),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, ipLink(c.ip)),
        h('div', { class: 'sub' }, `${deviceText(c.device)} · ${tr('с {time}', { time: fmtTime(c.since) })}${c.games.length ? ' · ' + tr('смотрит партию') : ''}`))))));
}

// -- feed

const FEED_FILTERS = [['all', tr('Всё')], ['login', tr('Входы')], ['game', tr('Партии')], ['chat', tr('Чат')], ['profile', tr('Профили')]];
const FEED_KINDS = {
  all: '', login: 'register,login,login_failed,logout,ip_change,kicked,ban,unban',
  game: 'game', chat: 'chat', profile: 'profile,token_create,token_delete,bot_upgrade,make_admin,remove_admin',
};

function feedRow(item) {
  if (item.type === 'event') return eventRow(item);
  if (item.type === 'chat') return messageRow(item.message);
  const g = item.game;
  const people = `${g.white} — ${g.black}`;
  return h('a', { class: 'list-item ev-row', href: `#/game/${g.id}` },
    h('span', { class: 'ev-icon' }, icon(item.kind === 'game_start' ? 'tab-play' : 'flag')),
    h('div', { class: 'grow' },
      h('div', { class: 'ev-text' }, item.kind === 'game_start' ? tr('партия началась: {players}', { players: people })
        : tr('партия закончилась: {players} ({result})', { players: people, result: g.result })),
      h('div', { class: 'sub' }, `${fmtTime(item.ts)} · ${g.perf || ''}${g.rated ? ' · ' + tr('рейтинговая') : ''}`)));
}

async function feed(body) {
  let filter = 'all';
  let priv = false;
  let newest = 0;
  let oldest = 0;
  const list = h('div', { class: 'list' });
  const controls = h('div', { class: 'stack' });
  const query = (extra) => {
    const q = new URLSearchParams({ limit: '60', ...extra });
    if (FEED_KINDS[filter]) q.set('kinds', FEED_KINDS[filter]);
    if (priv) q.set('private', '1');
    return api('GET', `/api/admin/feed?${q}`);
  };
  const mark = (items) => {
    for (const i of items) { newest = Math.max(newest, i.ts); oldest = oldest ? Math.min(oldest, i.ts) : i.ts; }
  };
  const reload = async () => {
    fill(list, spinner());
    const items = await query({});
    newest = 0; oldest = 0;
    mark(items);
    fill(list, items.length ? items.map(feedRow) : empty('bolt', tr('Событий пока нет'), ''));
    fill(more, items.length >= 60 ? moreButton(older) : null);
  };
  async function older() {
    const items = await query({ before: String(oldest / 1000) });
    mark(items);
    for (const i of items) list.append(feedRow(i));
    return items.length >= 60;
  }
  const more = h('div', { class: 'stack' });
  const draw = () => fill(controls,
    segmented(FEED_FILTERS, filter, (v) => { filter = v; reload(); }),
    toggle(tr('Включая личные сообщения'), priv, (v) => { priv = v; reload(); }, tr('Просмотр записывается в журнал')));
  draw();
  body.append(controls, h('div', { class: 'card' }, list), more);
  await reload();
  return polling(async () => {
    if (!newest) return;
    const items = await query({ since: String(newest / 1000) });
    if (!items.length) return;
    mark(items);
    if (list.querySelector('.empty')) list.replaceChildren();
    list.prepend(...items.map(feedRow));
  });
}

// -- message search

async function messages(body) {
  let scope = 'public';
  let oldest = 0;
  const q = h('input', { type: 'search', placeholder: tr('Текст сообщения'), maxlength: '80' });
  const user = h('input', { type: 'search', placeholder: tr('Автор (имя)'), maxlength: '40' });
  const list = h('div', { class: 'list' });
  const more = h('div', { class: 'stack' });
  const query = (extra = {}) => {
    const p = new URLSearchParams({ scope, limit: '80', ...extra });
    if (q.value.trim()) p.set('q', q.value.trim());
    if (user.value.trim()) p.set('user', user.value.trim());
    return api('GET', `/api/admin/messages?${p}`);
  };
  const show = (items, append) => {
    if (items.length) oldest = items[items.length - 1].id;
    const rows = items.map(messageRow);
    if (append) list.append(...rows);
    else fill(list, rows.length ? rows : empty('search', tr('Ничего не найдено'), ''));
    fill(more, items.length >= 80 ? moreButton(async () => { const next = await query({ before: String(oldest) }); show(next, true); return next.length >= 80; }) : null);
  };
  const run = async () => {
    try { show(await query(), false); } catch (err) { toast(err.message, { kind: 'error' }); }
  };
  let timer = null;
  const later = () => { clearTimeout(timer); timer = setTimeout(run, 300); };
  q.addEventListener('input', later);
  user.addEventListener('input', later);
  body.append(h('div', { class: 'card stack' }, q, user,
    segmented([['public', tr('Открытые')], ['private', tr('Личные')], ['all', tr('Все')]], scope, (v) => { scope = v; run(); }),
    h('p', { class: 'faint', style: { margin: 0, fontSize: '.85rem' } }, tr('Открытые — общий чат и чаты партий. Просмотр личных сообщений записывается в журнал.'))),
  h('div', { class: 'card' }, list), more);
  await run();
  return () => clearTimeout(timer);
}

// -- audit log

async function audit(body) {
  const list = h('div', { class: 'list' });
  const more = h('div', { class: 'stack' });
  let oldest = 0;
  const row = (a) => h('div', { class: 'list-item' }, icon(a.action === 'read_private' ? 'eye' : 'key'),
    h('div', { class: 'grow' },
      h('div', { class: 'title', style: { whiteSpace: 'normal' } }, [personLink(a.admin), ' ', auditText(a), a.target && a.target !== '*' ? [' — ', h('a', { href: a.action === 'view_address' ? `#/admin/address/${encodeURIComponent(a.target)}` : `#/admin/people/${encodeURIComponent(a.target)}` }, a.target)] : null]),
      h('div', { class: 'sub' }, fmtTime(a.ts))));
  const load = async (before) => {
    const items = await api('GET', `/api/admin/audit?limit=80${before ? `&before=${before}` : ''}`);
    if (items.length) oldest = items[items.length - 1].id;
    list.append(...items.map(row));
    return items.length >= 80;
  };
  body.append(h('div', { class: 'card stack' }, h('h2', {}, tr('Журнал действий администраторов')),
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Здесь записано всё, что администраторы меняли, и просмотр личных данных: чтение переписок, досье и адресов.')), list), more);
  if (await load()) more.append(moreButton(() => load(oldest)));
  else if (!list.children.length) fill(list, h('p', { class: 'muted' }, tr('Записей пока нет.')));
  return null;
}


// -- announcements

const HOURS = [[0, tr('Без срока')], [1, tr('1 час')], [24, tr('1 день')], [168, tr('1 неделя')]];

async function announce(body) {
  const boxes = { en: h('textarea', { rows: '3', maxlength: '500', placeholder: 'English' }),
    sr: h('textarea', { rows: '3', maxlength: '500', placeholder: 'Srpski' }),
    ru: h('textarea', { rows: '3', maxlength: '500', placeholder: 'Русский' }) };
  let level = 'info';
  let hours = 0;
  const list = h('div', { class: 'list' });
  let items = [];

  const draw = () => fill(list, items.length ? items.map((a) => {
    const state = a.expired ? tr('истекло') : a.active ? tr('показывается') : tr('выключено');
    return h('div', { class: 'list-item', style: { alignItems: 'flex-start' } }, icon(a.level === 'warning' ? 'alert' : 'info'),
      h('div', { class: 'grow' },
        h('div', { style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontWeight: 700 } }, Object.entries(a.texts).map(([l, t]) => `${l.toUpperCase()}: ${t}`).join('\n')),
        h('div', { class: 'sub' }, `${a.admin} · ${fmtTime(a.createdAt)} · ${state}${a.expiresAt && !a.expired ? ' · ' + tr('до {time}', { time: fmtTime(a.expiresAt) }) : ''} · ${tr('прочитали: {seen} из {audience}', { seen: a.seen, audience: a.audience })}`)),
      h('div', { class: 'row-wrap' },
        a.expired ? null : h('button', { class: 'btn btn-secondary btn-small', onclick: () => toggle(a) }, a.active ? tr('Выключить') : tr('Включить')),
        h('button', { class: 'icon-btn', 'aria-label': tr('Удалить'), onclick: () => remove(a) }, icon('trash'))));
  }) : h('p', { class: 'muted' }, tr('Объявлений пока нет.')));

  async function reload() { items = await api('GET', '/api/admin/announcements'); draw(); }
  async function toggle(a) {
    try { await api('POST', `/api/admin/announcements/${a.id}`, { active: !a.active }); await reload(); }
    catch (err) { toast(err.message, { kind: 'error' }); }
  }
  async function remove(a) {
    if (!(await confirmSheet(tr('Удалить объявление?'), tr('Оно пропадёт у всех, кто его ещё не видел.'), tr('Удалить')))) return;
    try { await api('DELETE', `/api/admin/announcements/${a.id}`); await reload(); }
    catch (err) { toast(err.message, { kind: 'error' }); }
  }
  async function publish() {
    const texts = Object.fromEntries(Object.entries(boxes).map(([l, el]) => [l, el.value.trim()]));
    if (!Object.values(texts).some(Boolean)) { toast(tr('Введите текст объявления'), { kind: 'error' }); return; }
    try {
      await api('POST', '/api/admin/announcements', { texts, level, hours });
      for (const el of Object.values(boxes)) el.value = '';
      toast(tr('Объявление опубликовано'), { kind: 'success' });
      await reload();
    } catch (err) { toast(err.message, { kind: 'error' }); }
  }

  body.append(h('div', { class: 'card stack' }, h('h2', {}, tr('Новое объявление')),
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Каждый увидит его один раз на весь экран при открытии сайта — только если его аккаунт создан раньше объявления. Достаточно одного текста: тем, для кого языка нет, покажется другой.')),
    h('label', { class: 'field' }, 'English', boxes.en), h('label', { class: 'field' }, 'Srpski', boxes.sr), h('label', { class: 'field' }, 'Русский', boxes.ru),
    h('label', { class: 'field' }, tr('Вид'), segmented([['info', tr('Обычное')], ['warning', tr('Важное')]], level, (v) => { level = v; })),
    h('label', { class: 'field' }, tr('Сколько показывать'), segmented(HOURS, hours, (v) => { hours = v; })),
    h('button', { class: 'btn btn-primary', onclick: publish }, tr('Опубликовать'))),
  h('div', { class: 'card stack' }, h('h2', {}, tr('Объявления')), list));
  await reload();
  return null;
}
