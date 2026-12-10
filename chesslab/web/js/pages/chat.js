// Lobby chat.

import { icon } from '../icons.js';
import { app } from '../state.js';
import { h, timeAgo, toast } from '../ui.js';
import { tr } from '../i18n.js';

export async function render(main, params, ctx) {
  ctx.title(tr('Общий чат'), { back: true });
  const lines = h('div', { class: 'dm-lines' });
  const input = h('input', { type: 'text', placeholder: app.me ? tr('Сообщение') : tr('Войдите, чтобы писать'), maxlength: '400', disabled: !app.me });
  const add = (m) => {
    lines.append(h('div', { class: 'bubble' + (app.me && m.user === app.me.name ? ' mine' : '') },
      h('a', { href: `#/@/${encodeURIComponent(m.user)}`, style: { fontWeight: '900', marginRight: '6px' } }, m.user), m.text, h('small', {}, timeAgo(m.ts))));
    lines.scrollTop = lines.scrollHeight;
  };
  const send = async () => {
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    try { await app.socket.request({ t: 'chat', room: 'lobby', text }); } catch (err) { toast(err.message, { kind: 'error' }); }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') send(); });
  main.append(h('div', { class: 'card stack' }, lines,
    h('div', { class: 'chat-form' }, input, h('button', { class: 'btn btn-primary', onclick: send, disabled: !app.me }, icon('send')))));
  ctx.on('chat', (m) => { if (m.room === 'lobby') add(m); });
  ctx.onOpen(async () => {
    app.socket.send({ t: 'subscribe', room: 'lobby' });
    const res = await app.socket.request({ t: 'chatHistory', room: 'lobby' }).catch(() => null);
    if (res) { lines.replaceChildren(); res.messages.forEach(add); }
  });
  return () => app.socket.send({ t: 'unsubscribe', room: 'lobby' });
}
