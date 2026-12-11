// Administrator: the list of people, a dossier for each account and everything seen from one address.

import { icon } from '../icons.js';
import { tr } from '../i18n.js';
import { api } from '../net.js';
import { avatar, confirmSheet, empty, fill, h, segmented, sheet, spinner, toast } from '../ui.js';
import {
  adminOnly, adminTabs, auditText, deviceText, dot, eventRow, fmtTime, ipLink, messageRow, moreButton, personLink, polling, whenText,
} from './admin-common.js';
import { supportCard } from './admin-support.js';

export async function render(main, params, ctx) {
  ctx.title(tr('Администрирование'), { back: true });
  if (!adminOnly(main)) return;
  const body = h('div', { class: 'stack' });
  main.append(adminTabs(), body);
  const [kind, id] = params;
  if (kind === 'address') return address(body, decodeURIComponent(id));
  if (id) return dossier(body, decodeURIComponent(id), ctx);
  return people(body);
}

function chips(p) {
  return [
    p.admin ? h('span', { class: 'chip chip-accent' }, tr('админ')) : null,
    p.banned ? h('span', { class: 'chip chip-danger' }, tr('заблокирован')) : null,
  ];
}

// -- list

const FILTERS = [['all', tr('Все')], ['online', tr('В сети')], ['new', tr('Новые')], ['admins', tr('Админы')], ['banned', tr('Заблокированные')]];
const SORTS = [['seen', tr('По визиту')], ['created', tr('По регистрации')], ['games', tr('По партиям')], ['messages', tr('По сообщениям')], ['ips', tr('По адресам')]];

async function people(body) {
  let filter = 'all';
  let sort = 'seen';
  let offset = 0;
  const input = h('input', { type: 'search', placeholder: tr('Имя или IP-адрес'), maxlength: '60' });
  const total = h('div', { class: 'faint' });
  const list = h('div', { class: 'list' });
  const more = h('div', { class: 'stack' });
  const query = () => {
    const q = new URLSearchParams({ filter, sort, limit: '40', offset: String(offset) });
    if (input.value.trim()) q.set('q', input.value.trim());
    return api('GET', `/api/admin/people?${q}`);
  };
  const row = (p) => h('a', { class: 'list-item', href: `#/admin/people/${encodeURIComponent(p.name)}` },
    avatar(p.name, { size: 'small' }),
    h('div', { class: 'grow' },
      h('div', { class: 'title' }, dot(p.online), ' ', p.name, ' ', chips(p)),
      h('div', { class: 'sub', style: { whiteSpace: 'normal' } }, [
        p.online ? tr('в сети') : p.lastSeen ? tr('был {time}', { time: fmtTime(p.lastSeen) }) : tr('не заходил'),
        p.lastIp ? ` · ${p.lastIp}` : '', p.device && (p.device.browser || p.device.os) ? ` · ${deviceText(p.device)}` : '',
        ` · ${tr('партий: {n}', { n: p.games })} · ${tr('сообщений: {n}', { n: p.messages })} · ${tr('адресов: {n}', { n: p.addresses })}`])),
    icon('next'));
  const load = async (reset) => {
    if (reset) { offset = 0; fill(list, spinner()); }
    const data = await query();
    if (reset) list.replaceChildren();
    list.append(...data.people.map(row));
    offset += data.people.length;
    total.textContent = tr('Найдено: {n}', { n: data.total });
    if (reset && !data.people.length) fill(list, empty('users', tr('Никого не найдено'), ''));
    return offset < data.total;
  };
  const reload = async () => {
    const hasMore = await load(true);
    fill(more, hasMore ? moreButton(() => load(false)) : null);
  };
  let timer = null;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(reload, 250); });
  body.append(h('div', { class: 'card stack' }, input,
    segmented(FILTERS, filter, (v) => { filter = v; reload(); }),
    h('label', { class: 'field' }, tr('Порядок'), segmented(SORTS, sort, (v) => { sort = v; reload(); })),
    total),
  h('div', { class: 'card' }, list), more);
  await reload();
  return () => clearTimeout(timer);
}

// -- dossier

function section(title, ...children) {
  return h('div', { class: 'card stack' }, h('h2', {}, title), ...children);
}

function kv(rows) {
  return h('dl', { class: 'kv' }, rows.filter(Boolean).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]));
}

async function dossier(body, name, ctx) {
  body.append(spinner());
  let d;
  try { d = await api('GET', `/api/admin/people/${encodeURIComponent(name)}`); }
  catch (err) { fill(body, empty('users', tr('Не получилось открыть страницу'), err.message)); return null; }
  ctx.title(d.user.name, { back: true });
  const box = h('div', { class: 'stack' });
  fill(body, box);

  const reload = async () => {
    d = await api('GET', `/api/admin/people/${encodeURIComponent(name)}`);
    draw();
  };

  const act = async (fn, okText) => {
    try { await fn(); if (okText) toast(okText, { kind: 'success' }); await reload(); return true; }
    catch (err) { toast(err.message, { kind: 'error' }); return false; }
  };

  const ban = () => {
    const reason = h('input', { type: 'text', maxlength: '300', placeholder: tr('Причина (видна только администраторам)') });
    sheet(tr('Заблокировать {name}?', { name }), h('div', { class: 'form' }, h('p', { class: 'muted' }, tr('Все его сессии и токены будут удалены.')), reason), [
      [tr('Отмена'), () => {}, 'secondary'],
      [tr('Заблокировать'), () => act(() => api('POST', `/api/admin/users/${encodeURIComponent(name)}`, { disabled: true, reason: reason.value }), tr('Заблокирован')), 'danger'],
    ]);
  };
  const unban = () => act(() => api('POST', `/api/admin/users/${encodeURIComponent(name)}`, { disabled: false }), tr('Разблокирован'));
  const kick = async () => {
    if (!(await confirmSheet(tr('Вывести {name} из аккаунта?', { name }), tr('Все его сессии и токены будут удалены, он сможет войти снова.'), tr('Вывести')))) return;
    await act(() => api('POST', `/api/admin/people/${encodeURIComponent(name)}/kick`, {}), tr('Сессии закрыты'));
  };

  function draw() {
    const u = d.user;
    const s = d.stats;
    fill(box,
      h('div', { class: 'card stack' },
        h('div', { class: 'list-item', style: { border: 0, padding: 0 } }, avatar(u.name, { bot: u.bot }),
          h('div', { class: 'grow' }, h('div', { class: 'title', style: { fontSize: '1.1rem' } }, dot(u.online), ' ', u.name, ' ', chips(u)),
            h('div', { class: 'sub' }, u.online ? tr('сейчас в сети') : u.lastSeen ? tr('был {time}', { time: whenText(u.lastSeen) }) : tr('не заходил')))),
        u.banned ? h('div', { class: 'chip chip-danger', style: { whiteSpace: 'normal', padding: '8px 12px' } },
          tr('Заблокирован {time}', { time: fmtTime(u.bannedAt) }) + (u.bannedReason ? `: ${u.bannedReason}` : '')) : null,
        u.bio ? h('p', { class: 'muted', style: { margin: 0 } }, u.bio) : null,
        h('div', { class: 'row-wrap' },
          h('a', { class: 'btn btn-secondary btn-small', href: `#/@/${encodeURIComponent(u.name)}` }, tr('Открыть профиль')),
          u.builtin ? null : [
            u.banned ? h('button', { class: 'btn btn-secondary btn-small', onclick: unban }, tr('Разблокировать'))
              : h('button', { class: 'btn btn-danger btn-small', onclick: ban }, tr('Заблокировать')),
            h('button', { class: 'btn btn-secondary btn-small', onclick: kick }, tr('Вывести из аккаунта')),
            u.avatar ? h('button', { class: 'btn btn-secondary btn-small', onclick: () => act(() => api('DELETE', `/api/admin/users/${encodeURIComponent(name)}/avatar`), tr('Аватар убран')) }, tr('Убрать аватар')) : null,
          ])),
      h('div', { class: 'stat-grid' },
        stat(tr('Зарегистрирован'), fmtTime(u.createdAt)),
        stat(tr('Последний IP'), u.lastIp ? ipLink(u.lastIp) : '—', deviceText(u.device)),
        stat(tr('Партий'), s.games, tr('сейчас идёт: {n}', { n: s.live })),
        stat(tr('Сообщений'), s.public_messages + s.private_messages, tr('личных: {n}', { n: s.private_messages })),
        stat(tr('Входов'), s.logins, tr('неудачных: {n}', { n: s.failed_logins })),
        stat(tr('Задач решал'), s.puzzles)),
      u.connections.length ? section(tr('Подключения сейчас'), h('div', { class: 'list' }, u.connections.map((c) => h('div', { class: 'list-item' }, icon('eye'),
        h('div', { class: 'grow' }, h('div', { class: 'title' }, ipLink(c.ip)),
          h('div', { class: 'sub' }, `${deviceText(c.device)} · ${tr('с {time}', { time: fmtTime(c.since) })}`),
          c.games.map((id) => h('a', { class: 'sub', href: `#/game/${id}`, style: { display: 'block' } }, tr('смотреть партию {id}', { id })))))))) : null,
      notesCard(), fairPlayCard(), supportCard(d, name, reload), sameDeviceCard(), addressesCard(), relatedCard(), sessionsCard(), historyCard(), gamesCard(), messagesCard(), auditCard());
  }

  function stat(label, value, sub = null) {
    return h('div', { class: 'stat' }, h('div', { class: 'stat-label' }, label), h('div', { class: 'stat-value stat-small' }, value), sub ? h('div', { class: 'stat-sub' }, sub) : null);
  }

  function notesCard() {
    const input = h('textarea', { rows: '2', maxlength: '1000', placeholder: tr('Заметка о человеке — её видят только администраторы') });
    const add = () => {
      if (!input.value.trim()) return;
      act(() => api('POST', `/api/admin/people/${encodeURIComponent(name)}/notes`, { text: input.value }));
    };
    return section(tr('Заметки'),
      d.notes.length ? h('div', { class: 'list' }, d.notes.map((n) => h('div', { class: 'list-item' },
        h('div', { class: 'grow' }, h('div', { style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } }, n.text),
          h('div', { class: 'sub' }, `${n.admin} · ${fmtTime(n.ts)}`)),
        h('button', { class: 'icon-btn', 'aria-label': tr('Удалить'), onclick: () => act(() => api('DELETE', `/api/admin/people/${encodeURIComponent(name)}/notes/${n.id}`)) }, icon('trash'))))) : null,
      input, h('button', { class: 'btn btn-secondary btn-small', style: { alignSelf: 'flex-start' }, onclick: add }, tr('Добавить заметку')));
  }

  function addressesCard() {
    return section(tr('Адреса'), d.addresses.length ? h('div', { class: 'list' }, d.addresses.map((a) => h('div', { class: 'list-item' },
      icon('eye'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, ipLink(a.ip), a.others.length ? [' ', h('span', { class: 'chip chip-warn' }, tr('ещё аккаунтов: {n}', { n: a.others.length }))] : null),
        h('div', { class: 'sub' }, `${tr('впервые {time}', { time: fmtTime(a.first) })} · ${tr('в последний раз {time}', { time: fmtTime(a.last) })} · ${tr('раз: {n}', { n: a.count })}`))))) :
      h('p', { class: 'muted' }, tr('Адресов пока нет: человек ещё не входил после включения журнала.')));
  }

  function relatedCard() {
    if (!d.related.length) return null;
    return section(tr('Возможные другие аккаунты'),
      h('p', { class: 'muted', style: { margin: 0 } }, tr('Заходили с тех же адресов. Это может быть семья или общая сеть, а может быть один человек с двумя аккаунтами.')),
      h('div', { class: 'list' }, d.related.map((r) => h('a', { class: 'list-item', href: `#/admin/people/${encodeURIComponent(r.name)}` },
        avatar(r.name, { size: 'small' }),
        h('div', { class: 'grow' }, h('div', { class: 'title' }, r.name, ' ', r.banned ? h('span', { class: 'chip chip-danger' }, tr('заблокирован')) : null),
          h('div', { class: 'sub' }, r.addresses.join(', '))),
        icon('next')))));
  }

  function fairPlayCard() {
    const fp = d.fairPlay;
    if (!fp || d.user.bot) return null;
    const why = (r) => ({ engine: tr('похоже на движок'), same_device: tr('партии с аккаунтом с того же устройства'), admin: tr('решение администратора') }[r] || r);
    const closeSearch = () => {
      let hours = '24';
      const reason = h('input', { type: 'text', maxlength: '300', placeholder: tr('Причина (видна игроку)') });
      sheet(tr('Закрыть {name} поиск соперника?', { name }), h('div', { class: 'form' },
        h('p', { class: 'muted' }, tr('Боты, задачи и товарищеские партии с друзьями останутся доступны.')),
        segmented([['24', tr('сутки')], ['72', tr('3 дня')], ['168', tr('неделя')]], hours, (v) => { hours = v; }), reason), [
        [tr('Отмена'), () => {}, 'secondary'],
        [tr('Закрыть поиск'), () => act(() => api('POST', `/api/admin/users/${encodeURIComponent(name)}/matchmaking-ban`, { hours: Number(hours), reason: reason.value }), tr('Поиск закрыт')), 'danger'],
      ]);
    };
    const lift = () => act(() => api('DELETE', `/api/admin/users/${encodeURIComponent(name)}/matchmaking-ban`), tr('Поиск открыт'));
    const flagText = (f) => f.kind === 'engine'
      ? tr('точность {acc}% за {n} ходов', { acc: f.data && f.data.accuracy, n: f.data && f.data.moves })
      : tr('рейтинговая партия с аккаунтом с того же устройства');
    return section(tr('Честная игра'),
      fp.ban ? h('div', { class: 'chip chip-danger', style: { whiteSpace: 'normal', padding: '8px 12px' } },
        tr('Поиск соперника закрыт до {time}', { time: fmtTime(fp.ban.until) }) + `: ${why(fp.ban.reason)}`) : null,
      h('div', { class: 'row-wrap' }, fp.ban
        ? h('button', { class: 'btn btn-secondary btn-small', onclick: lift }, tr('Открыть поиск соперника'))
        : h('button', { class: 'btn btn-secondary btn-small', onclick: closeSearch }, tr('Закрыть поиск соперника'))),
      fp.flags.length ? h('div', { class: 'list' }, fp.flags.map((f) => h(f.game ? 'a' : 'div', { class: 'list-item', href: f.game ? `#/game/${f.game}` : undefined },
        icon(f.kind === 'engine' ? 'cpu' : 'users'),
        h('div', { class: 'grow' }, h('div', { class: 'title' }, flagText(f)), h('div', { class: 'sub' }, fmtTime(f.ts)))))) :
        h('p', { class: 'muted', style: { margin: 0 } }, tr('Подозрительных партий не было.')));
  }

  function sameDeviceCard() {
    if (!(d.sameDevice || []).length) return null;
    return section(tr('Аккаунты на том же устройстве'),
      h('p', { class: 'muted', style: { margin: 0 } }, tr('Входили из того же браузера. Скорее всего, это один человек, но может быть и семья с общим компьютером.')),
      h('div', { class: 'list' }, d.sameDevice.map((r) => h('a', { class: 'list-item', href: `#/admin/people/${encodeURIComponent(r.name)}` },
        avatar(r.name, { size: 'small' }),
        h('div', { class: 'grow' }, h('div', { class: 'title' }, r.name, ' ', r.banned ? h('span', { class: 'chip chip-danger' }, tr('заблокирован')) : null),
          h('div', { class: 'sub mono' }, r.devices.join(', '))),
        icon('next')))));
  }

  function sessionsCard() {
    return section(tr('Сессии и устройства'), d.sessions.length ? h('div', { class: 'list' }, d.sessions.map((t) => h('div', { class: 'list-item' },
      icon(t.kind === 'api' ? 'key' : 'user'),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, t.kind === 'api' ? tr('Токен «{name}»', { name: t.name }) : deviceText(t.device)),
        h('div', { class: 'sub' }, [`${tr('вход {time}', { time: fmtTime(t.createdAt) })} · ${tr('активна {time}', { time: fmtTime(t.lastUsed) })} · `, ipLink(t.lastIp || t.ip),
          t.kind === 'api' ? ` · ${deviceText(t.device)}` : ''])),
      h('button', { class: 'icon-btn', 'aria-label': tr('Закрыть сессию'), title: tr('Закрыть сессию'), onclick: () => act(() => api('DELETE', `/api/admin/sessions/${t.id}`), tr('Сессия закрыта')) }, icon('close'))))) :
      h('p', { class: 'muted' }, tr('Активных сессий нет.')));
  }

  function historyCard() {
    const list = h('div', { class: 'list' }, d.events.map((e) => eventRow(e, { showUser: false })));
    let oldest = d.events.length ? d.events[d.events.length - 1].id : 0;
    const more = h('div', { class: 'stack' });
    if (d.events.length >= 40) {
      more.append(moreButton(async () => {
        const items = await api('GET', `/api/admin/people/${encodeURIComponent(name)}/events?before=${oldest}&limit=60`);
        if (items.length) oldest = items[items.length - 1].id;
        list.append(...items.map((e) => eventRow(e, { showUser: false })));
        return items.length >= 60;
      }));
    }
    return section(tr('Хронология'), d.events.length ? list : h('p', { class: 'muted' }, tr('Событий пока нет.')), more);
  }

  function gamesCard() {
    return section(tr('Партии'), d.games.length ? h('div', { class: 'list' }, d.games.map((g) => h('a', { class: 'list-item', href: `#/game/${g.id}` },
      icon('tab-play'),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, `${g.white} — ${g.black}`, ' ', g.live ? h('span', { class: 'chip chip-accent' }, tr('идёт')) : null),
        h('div', { class: 'sub' }, `${fmtTime(g.createdAt)} · ${g.perf || g.source}${g.rated ? ' · ' + tr('рейтинговая') : ''}${g.result !== '*' ? ' · ' + g.result : ''} · ${tr('ходов: {n}', { n: g.plies })}`)),
      icon('next')))) : h('p', { class: 'muted' }, tr('Партий нет.')));
  }

  function messagesCard() {
    const list = h('div', { class: 'list' }, d.messages.map(messageRow));
    let oldest = d.messages.length ? d.messages[d.messages.length - 1].id : 0;
    const more = h('div', { class: 'stack' });
    if (d.messages.length >= 40) {
      more.append(moreButton(async () => {
        const items = await api('GET', `/api/admin/people/${encodeURIComponent(name)}/messages?before=${oldest}&limit=60`);
        if (items.length) oldest = items[items.length - 1].id;
        list.append(...items.map(messageRow));
        return items.length >= 60;
      }));
    }
    const threads = d.threads.length ? h('div', { class: 'stack' }, h('h3', {}, tr('Личные переписки')),
      h('p', { class: 'faint', style: { margin: 0, fontSize: '.85rem' } }, tr('Просмотр записывается в журнал.')),
      h('div', { class: 'list' }, d.threads.map((t) => h('button', { class: 'list-item clickable', style: { textAlign: 'left', width: '100%' }, onclick: () => openThread(t.with) },
        icon('mail'), h('div', { class: 'grow' }, h('div', { class: 'title' }, t.with),
          h('div', { class: 'sub' }, `${tr('сообщений: {n}', { n: t.count })} · ${tr('последнее {time}', { time: fmtTime(t.last) })}`)), icon('next'))))) : null;
    return section(tr('Сообщения'), d.messages.length ? list : h('p', { class: 'muted' }, tr('Открытых сообщений нет.')), more, threads);
  }

  async function openThread(other) {
    let lines;
    try { lines = await api('GET', `/api/admin/people/${encodeURIComponent(name)}/thread/${encodeURIComponent(other)}`); }
    catch (err) { toast(err.message, { kind: 'error' }); return; }
    sheet(`${name} ↔ ${other}`, h('div', { class: 'list' }, lines.map((m) => h('div', { class: 'list-item msg-row' },
      h('div', { class: 'grow' }, h('div', { class: 'msg-head' }, h('b', {}, m.user), h('span', { class: 'faint' }, ' · ' + fmtTime(m.ts))), h('div', { class: 'msg-text' }, m.text))))), []);
  }

  function auditCard() {
    if (!d.audit.length) return null;
    return section(tr('Что делали администраторы'), h('div', { class: 'list' }, d.audit.map((a) => h('div', { class: 'list-item' },
      icon(a.action === 'read_private' ? 'eye' : 'key'),
      h('div', { class: 'grow' }, h('div', { class: 'title', style: { whiteSpace: 'normal' } }, [a.admin, ' ', auditText(a)]), h('div', { class: 'sub' }, fmtTime(a.ts)))))));
  }

  draw();
  return polling(async () => {
    const fresh = await api('GET', `/api/admin/people/${encodeURIComponent(name)}`);
    if (fresh.user.online !== d.user.online || fresh.user.connections.length !== d.user.connections.length) { d = fresh; draw(); }
  }, 8000);
}

// -- one address

async function address(body, ip) {
  body.append(spinner());
  const d = await api('GET', `/api/admin/address/${encodeURIComponent(ip)}`);
  fill(body,
    h('div', { class: 'card stack' }, h('h2', { class: 'mono' }, ip),
      h('p', { class: 'muted', style: { margin: 0 } }, tr('Аккаунты, которые заходили с этого адреса, и всё, что с него происходило.'))),
    section(tr('Аккаунты'), d.accounts.length ? h('div', { class: 'list' }, d.accounts.map((a) => h('a', { class: 'list-item', href: `#/admin/people/${encodeURIComponent(a.name)}` },
      avatar(a.name, { size: 'small' }),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, dot(a.online), ' ', a.name, ' ', a.banned ? h('span', { class: 'chip chip-danger' }, tr('заблокирован')) : null),
        h('div', { class: 'sub' }, `${tr('впервые {time}', { time: fmtTime(a.first) })} · ${tr('в последний раз {time}', { time: fmtTime(a.last) })} · ${tr('раз: {n}', { n: a.count })}`)),
      icon('next')))) : h('p', { class: 'muted' }, tr('Аккаунтов нет.'))),
    d.guests.length ? section(tr('Гости сейчас'), h('div', { class: 'list' }, d.guests.map((c) => h('div', { class: 'list-item' }, icon('eye'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, deviceText(c.device)), h('div', { class: 'sub' }, tr('с {time}', { time: fmtTime(c.since) }))))))) : null,
    section(tr('События'), d.events.length ? h('div', { class: 'list' }, d.events.map((e) => eventRow(e))) : h('p', { class: 'muted' }, tr('Событий нет.'))));
  return null;
}
