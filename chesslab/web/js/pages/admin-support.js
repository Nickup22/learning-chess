// Administrator: fair play (reports, flags, matchmaking bans), the inbox of messages and password resets.

import { icon } from '../icons.js';
import { tr } from '../i18n.js';
import { api } from '../net.js';
import { empty, fill, h, segmented, sheet, spinner, toast } from '../ui.js';
import { adminOnly, adminTabs, fmtTime, personLink, polling } from './admin-common.js';

export const REPORT_REASONS = {
  engine: tr('помощь движка'), abuse: tr('оскорбления в чате'), unfair: tr('нечестная игра, сдача партий нарочно'), other: tr('другое'),
};

const ACCOUNT_STATE = {
  ok: tr('аккаунт есть'), missing: tr('такого аккаунта нет'), disabled: tr('аккаунт заблокирован'), no_password: tr('бот без пароля'),
};

export async function render(main, [page, id], ctx) {
  ctx.title(tr('Администрирование'), { back: true });
  if (!adminOnly(main)) return null;
  const body = h('div', { class: 'stack' });
  main.append(adminTabs(), body);
  if (page === 'fairplay') return fairPlay(body);
  if (id) return ticket(body, Number(id), ctx);
  return inbox(body);
}

function card(title, ...children) {
  return h('div', { class: 'card stack' }, h('h2', {}, title), ...children);
}

function chip(text, kind = '') {
  return h('span', { class: `chip ${kind}` }, text);
}

// -- reports

function resolveReport(r, done) {
  const note = h('input', { type: 'text', maxlength: '300', placeholder: tr('Что сделано (необязательно, видят только администраторы)') });
  sheet(tr('Жалоба рассмотрена?'), h('div', { class: 'form' },
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Жалоба уйдёт из списка открытых. Автор жалобы об этом не узнаёт.')), note), [
    [tr('Отмена'), () => {}, 'secondary'],
    [tr('Рассмотрена'), async () => {
      try { await api('POST', `/api/admin/reports/${r.id}/resolve`, { note: note.value }); toast(tr('Готово'), { kind: 'success' }); await done(); return true; }
      catch (err) { toast(err.message, { kind: 'error' }); return false; }
    }, 'primary'],
  ]);
}

export function reportRow(r, done, { showUser = true } = {}) {
  return h('div', { class: 'list-item' }, icon(r.status === 'new' ? 'alert' : 'check'),
    h('div', { class: 'grow' },
      h('div', { class: 'title', style: { whiteSpace: 'normal' } }, showUser ? [personLink(r.user), ' · '] : null, REPORT_REASONS[r.reason] || r.reason,
        r.game ? [' · ', h('a', { href: `#/game/${r.game}` }, tr('партия {id}', { id: r.game }))] : null),
      r.text ? h('div', { style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } }, r.text) : null,
      h('div', { class: 'sub', style: { whiteSpace: 'normal' } }, [tr('от '), personLink(r.reporter || '?'), ` · ${fmtTime(r.ts)}`,
        r.status === 'resolved' ? ` · ${tr('рассмотрел {admin} {time}', { admin: r.resolvedBy, time: fmtTime(r.resolvedAt) })}${r.resolution ? `: ${r.resolution}` : ''}` : ''])),
    r.status === 'new' ? h('button', { class: 'btn btn-secondary btn-small', onclick: () => resolveReport(r, done) }, tr('Рассмотрена')) : null);
}

async function fairPlay(body) {
  let status = 'new';
  const reportsBox = h('div', { class: 'list' });
  const count = h('span', { class: 'faint' });
  const flagsBox = h('div', { class: 'list' });
  const bansBox = h('div', { class: 'list' });
  const loadReports = async () => {
    const data = await api('GET', `/api/admin/reports?status=${status}&limit=100`);
    count.textContent = tr('открытых: {n}', { n: data.open });
    fill(reportsBox, data.reports.length ? data.reports.map((r) => reportRow(r, loadReports))
      : h('p', { class: 'muted', style: { margin: 0 } }, status === 'new' ? tr('Открытых жалоб нет.') : tr('Жалоб нет.')));
  };
  const why = (r) => ({ engine: tr('похоже на движок'), same_device: tr('партии с аккаунтом с того же устройства'), admin: tr('решение администратора') }[r] || r);
  const loadFairPlay = async () => {
    const fp = await api('GET', '/api/admin/fairplay');
    fill(bansBox, fp.bans.length ? fp.bans.map((b) => h('div', { class: 'list-item' }, icon('shield'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, personLink(b.user)),
        h('div', { class: 'sub', style: { whiteSpace: 'normal' } }, `${tr('до {time}', { time: fmtTime(b.until) })} · ${why(b.reason)}${b.byAdmin ? ` · ${b.byAdmin}` : ''}`)))) :
      h('p', { class: 'muted', style: { margin: 0 } }, tr('Сейчас никому не закрыт поиск соперника.')));
    fill(flagsBox, fp.flags.length ? fp.flags.slice(0, 50).map((f) => h('div', { class: 'list-item' }, icon(f.kind === 'engine' ? 'cpu' : 'users'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, personLink(f.user || '?'), ' · ',
        f.kind === 'engine' ? tr('точность {acc}% за {n} ходов', { acc: f.data && f.data.accuracy, n: f.data && f.data.moves })
          : tr('рейтинговая партия с аккаунтом с того же устройства')),
        h('div', { class: 'sub' }, fmtTime(f.ts), f.game ? [' · ', h('a', { href: `#/game/${f.game}` }, tr('партия {id}', { id: f.game }))] : null)))) :
      h('p', { class: 'muted', style: { margin: 0 } }, tr('Подозрительных партий не было.')));
  };
  body.append(
    card(tr('Жалобы'), h('div', { class: 'row-wrap' }, segmented([['new', tr('Открытые')], ['resolved', tr('Рассмотренные')]], status,
      (v) => { status = v; loadReports(); }), count), reportsBox),
    card(tr('Поиск соперника закрыт'), bansBox),
    card(tr('Отметки честной игры'), h('p', { class: 'faint', style: { margin: 0 } }, tr('Последние отметки сервера. Одна отметка ничего не делает, вторая за 30 дней закрывает поиск.')), flagsBox));
  fill(reportsBox, spinner());
  await Promise.all([loadReports(), loadFairPlay()]);
  return polling(() => Promise.all([status === 'new' ? loadReports() : Promise.resolve(), loadFairPlay()]), 20000);
}

// -- inbox

function ticketTitle(t) {
  return t.kind === 'password_reset' ? tr('Сброс пароля: {name}', { name: t.username }) : t.subject;
}

async function inbox(body) {
  let status = 'open';
  const list = h('div', { class: 'list' });
  const counts = h('span', { class: 'faint' });
  const load = async () => {
    const data = await api('GET', `/api/admin/support?status=${status}&limit=100`);
    counts.textContent = tr('открытых: {open} · закрытых: {closed}', { open: data.open, closed: data.closed });
    fill(list, data.tickets.length ? data.tickets.map((t) => h('a', { class: 'list-item', href: `#/admin/inbox/${t.id}` },
      icon(t.kind === 'password_reset' ? 'key' : 'mail'),
      h('div', { class: 'grow' },
        h('div', { class: 'title' }, ticketTitle(t), ' ', t.waiting ? chip(tr('ждёт ответа'), 'chip-warn') : null,
          t.account && t.account !== 'ok' ? chip(ACCOUNT_STATE[t.account], 'chip-danger') : null),
        h('div', { class: 'sub' }, `${t.user || t.username || '?'} · ${fmtTime(t.updatedAt)} · ${t.lastFromAdmin ? tr('ответ: ') : ''}${t.last}`)),
      icon('next'))) : empty('mail', status === 'open' ? tr('Открытых обращений нет') : tr('Закрытых обращений нет'), ''));
  };
  body.append(h('div', { class: 'card stack' }, h('div', { class: 'row-wrap' },
    segmented([['open', tr('Открытые')], ['closed', tr('Закрытые')]], status, (v) => { status = v; fill(list, spinner()); load(); }), counts), list));
  fill(list, spinner());
  await load();
  return polling(load, 20000);
}

// The link is shown once: the server keeps only its hash.
export async function makeResetLink(name, ticketId = null) {
  let res;
  try {
    res = await api('POST', `/api/admin/users/${encodeURIComponent(name)}/password-reset`, ticketId ? { ticket: ticketId } : {});
  } catch (err) { toast(err.message, { kind: 'error' }); return false; }
  const url = res.url || `${location.origin}${res.path}`;
  const field = h('input', { type: 'text', readonly: true, value: url, class: 'mono', onfocus: (e) => e.target.select() });
  sheet(tr('Ссылка для сброса пароля'), h('div', { class: 'form' },
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Передайте ссылку {name} любым способом. Она работает один раз, до {time}. Больше её показать нельзя: сервер хранит только отпечаток. Старые ссылки этого аккаунта больше не действуют.',
      { name: res.user, time: fmtTime(res.expiresAt) })),
    field,
    h('button', { class: 'btn btn-secondary', type: 'button', onclick: async () => {
      try { await navigator.clipboard.writeText(url); toast(tr('Скопировано'), { kind: 'success' }); } catch { field.select(); document.execCommand('copy'); }
    } }, icon('copy'), tr('Скопировать'))));
  return true;
}

function linksList(links) {
  if (!links || !links.length) return null;
  return h('div', { class: 'list' }, links.map((l) => h('div', { class: 'list-item' }, icon('key'),
    h('div', { class: 'grow' }, h('div', { class: 'title' }, l.usedAt ? tr('использована {time}', { time: fmtTime(l.usedAt) })
      : l.active ? tr('действует до {time}', { time: fmtTime(l.expiresAt) }) : tr('истекла')),
    h('div', { class: 'sub' }, `${l.user ? `${l.user} · ` : ''}${tr('создал {admin} {time}', { admin: l.admin, time: fmtTime(l.createdAt) })}`)))));
}

async function ticket(body, id, ctx) {
  body.append(spinner());
  let t;
  const box = h('div', { class: 'stack' });
  const input = h('textarea', { rows: '4', maxlength: '2000', style: { fontFamily: 'inherit', fontSize: '1rem' } });
  const send = h('button', { class: 'btn btn-primary', type: 'submit' }, icon('send'), tr('Ответить'));
  const form = h('form', { class: 'form' }, input, send);
  const act = async (fn) => {
    try { t = await fn(); draw(); return true; } catch (err) { toast(err.message, { kind: 'error' }); return false; }
  };
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    send.disabled = true;
    act(() => api('POST', `/api/admin/support/${id}/messages`, { text: input.value })).then((ok) => {
      if (ok) input.value = '';
      send.disabled = false;
    });
  });
  const setStatus = (status) => act(() => api('POST', `/api/admin/support/${id}/status`, { status }));
  function draw() {
    const reset = t.kind === 'password_reset';
    ctx.title(reset ? tr('Сброс пароля') : tr('Обращение'), { back: true });
    input.placeholder = reset ? tr('Заметка для администраторов: человек её не увидит') : tr('Ответ: человек увидит его в «Мои обращения»');
    fill(box,
      h('div', { class: 'card stack' },
        h('h2', {}, ticketTitle(t)),
        h('div', { class: 'sub' }, reset ? [tr('имя: '), h('b', {}, t.username), ' · ', ACCOUNT_STATE[t.account] || t.account]
          : [tr('от '), personLink(t.user || '?')], ` · ${fmtTime(t.createdAt)}`,
        t.status === 'closed' ? ` · ${tr('закрыл {admin} {time}', { admin: t.closedBy || '—', time: fmtTime(t.closedAt) })}` : ''),
        reset ? h('p', { class: 'muted', style: { margin: 0 } }, tr('Не создавайте ссылку, пока не убедились, что пишет владелец аккаунта: например, спросите о последних партиях аккаунта или свяжитесь по уже известному вам каналу.')) : null,
        h('div', { class: 'row-wrap' },
          reset && t.account === 'ok' ? h('button', { class: 'btn btn-primary btn-small', onclick: async () => { if (await makeResetLink(t.username, t.id)) act(() => api('GET', `/api/admin/support/${id}`)); } },
            icon('key'), tr('Создать ссылку для сброса')) : null,
          reset && t.account === 'ok' ? h('a', { class: 'btn btn-secondary btn-small', href: `#/admin/people/${encodeURIComponent(t.username)}` }, tr('Досье')) : null,
          !reset && t.user ? h('a', { class: 'btn btn-secondary btn-small', href: `#/admin/people/${encodeURIComponent(t.user)}` }, tr('Досье')) : null,
          t.status === 'open' ? h('button', { class: 'btn btn-secondary btn-small', onclick: () => setStatus('closed') }, tr('Закрыть'))
            : h('button', { class: 'btn btn-secondary btn-small', onclick: () => setStatus('open') }, tr('Открыть снова'))),
        linksList(t.links)),
      h('div', { class: 'card stack' },
        h('div', { class: 'dm-lines', style: { maxHeight: 'none' } }, t.messages.map((m) => h('div', { class: 'bubble' + (m.admin ? ' mine' : ''), style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } },
          h('b', { style: { display: 'block', fontSize: '.8rem' } }, m.author), reset && !m.admin ? tr('Как связаться: ') : null, m.text, h('small', {}, fmtTime(m.ts))))),
        form));
  }
  try { t = await api('GET', `/api/admin/support/${id}`); } catch (err) {
    fill(body, empty('mail', tr('Обращение не найдено'), err.message));
    return null;
  }
  fill(body, box);
  draw();
  return null;
}

// -- the dossier card

export function supportCard(d, name, reload) {
  const s = d.support;
  if (!s) return null;
  const open = s.reports.filter((r) => r.status === 'new').length;
  return h('div', { class: 'card stack' }, h('h2', {}, tr('Жалобы и обращения')),
    h('div', { class: 'sub' }, `${tr('жалоб на игрока: {n}, открытых: {open}', { n: s.reports.length, open })} · ${tr('сам отправил жалоб: {n}', { n: s.filed })}`),
    s.reports.length ? h('div', { class: 'list' }, s.reports.map((r) => reportRow(r, reload, { showUser: false }))) : null,
    s.tickets.length ? h('div', { class: 'list' }, s.tickets.map((t) => h('a', { class: 'list-item', href: `#/admin/inbox/${t.id}` },
      icon(t.kind === 'password_reset' ? 'key' : 'mail'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, ticketTitle(t)),
        h('div', { class: 'sub' }, `${t.status === 'open' ? tr('открыто') : tr('закрыто')} · ${fmtTime(t.updatedAt)}`)), icon('next')))) : null,
    linksList(s.links),
    s.canReset ? h('div', { class: 'row-wrap' }, h('button', { class: 'btn btn-secondary btn-small', onclick: async () => { if (await makeResetLink(name)) reload(); } },
      icon('key'), tr('Ссылка для сброса пароля'))) : null);
}
