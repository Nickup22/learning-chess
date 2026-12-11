// "Write to the administrators": the person's tickets and the conversation in each.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { empty, fill, h, spinner, timeAgo, toast } from '../ui.js';
import { tr } from '../i18n.js';

const TEXT_MAX = 2000;

function textarea(placeholder) {
  return h('textarea', { rows: '4', maxlength: String(TEXT_MAX), placeholder, style: { fontFamily: 'inherit', fontSize: '1rem' } });
}

export async function render(main, [id], ctx) {
  ctx.title(tr('Мои обращения'), { back: true });
  if (!app.me) {
    main.append(empty('mail', tr('Нужен вход'), tr('Войдите, чтобы написать администрации.'),
      h('a', { class: 'btn btn-primary', href: '#/login' }, tr('Войти'))));
    return null;
  }
  return id ? thread(main, Number(id), ctx) : list(main, ctx);
}

async function list(main, ctx) {
  main.append(spinner());
  const input = textarea(tr('Вопрос, предложение или проблема — опишите, что случилось'));
  const send = h('button', { class: 'btn btn-primary', type: 'submit' }, icon('send'), tr('Отправить'));
  const form = h('form', { class: 'card form' }, h('h3', {}, tr('Написать администрации')),
    h('p', { class: 'faint', style: { margin: 0, fontSize: '.85rem' } }, tr('Ответ придёт сюда, в «Мои обращения». Если вы на сайте, появится уведомление.')),
    input, send);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    send.disabled = true;
    try {
      const t = await api('POST', '/api/support/tickets', { text: input.value });
      toast(tr('Сообщение отправлено'), { kind: 'success' });
      location.hash = `#/support/${t.id}`;
    } catch (err) { toast(err.message, { kind: 'error' }); } finally { send.disabled = false; }
  });
  const box = h('div', { class: 'card list' });
  const load = async () => {
    const tickets = await api('GET', '/api/support/tickets');
    fill(box, tickets.length ? tickets.map((t) => h('a', { class: 'list-item', href: `#/support/${t.id}` },
      icon(t.unread ? 'mail' : 'chat'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, t.subject),
        h('div', { class: 'sub' }, `${t.lastFromAdmin ? tr('Ответ администрации: ') : ''}${t.last} · ${timeAgo(t.updatedAt)}`)),
      t.unread ? h('span', { class: 'chip chip-accent' }, tr('новый ответ')) : t.status === 'closed' ? h('span', { class: 'chip' }, tr('закрыто')) : null,
      icon('next'))) : h('p', { class: 'faint', style: { margin: 0 } }, tr('Обращений пока нет.')));
  };
  await load();
  fill(main, h('div', { class: 'stack' }, form, h('div', { class: 'section-title' }, tr('Мои обращения')), box));
  ctx.on('supportReply', () => { load().catch(() => {}); });
  return null;
}

async function thread(main, id, ctx) {
  main.append(spinner());
  let t;
  const lines = h('div', { class: 'dm-lines', style: { maxHeight: 'none' } });
  const head = h('div', { class: 'row-wrap' });
  const input = textarea(tr('Ответ'));
  const send = h('button', { class: 'btn btn-primary', type: 'submit' }, icon('send'), tr('Отправить'));
  const form = h('form', { class: 'form' }, input, send);
  const draw = () => {
    fill(lines, t.messages.map((m) => h('div', { class: 'bubble' + (m.admin ? '' : ' mine'), style: { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } },
      m.admin ? h('b', { style: { display: 'block', fontSize: '.8rem' } }, tr('Администрация')) : null, m.text, h('small', {}, timeAgo(m.ts)))));
    fill(head, t.status === 'closed'
      ? h('span', { class: 'chip' }, tr('Обращение закрыто. Если напишете ещё, оно откроется снова.'))
      : h('button', { class: 'btn btn-secondary btn-small', type: 'button', onclick: close }, tr('Закрыть обращение')));
  };
  const load = async () => { t = await api('GET', `/api/support/tickets/${id}`); draw(); };
  async function close() {
    try { await api('POST', `/api/support/tickets/${id}/close`, {}); await load(); } catch (err) { toast(err.message, { kind: 'error' }); }
  }
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    send.disabled = true;
    try {
      t = await api('POST', `/api/support/tickets/${id}/messages`, { text: input.value });
      input.value = '';
      draw();
    } catch (err) { toast(err.message, { kind: 'error' }); } finally { send.disabled = false; }
  });
  try { await load(); } catch (err) {
    fill(main, empty('mail', tr('Обращение не найдено'), err.message, h('a', { class: 'btn btn-primary', href: '#/support' }, tr('Мои обращения'))));
    return null;
  }
  fill(main, h('div', { class: 'card stack' }, head, lines, form));
  ctx.on('supportReply', (msg) => { if (msg.ticket === id) load().catch(() => {}); });
  return null;
}
