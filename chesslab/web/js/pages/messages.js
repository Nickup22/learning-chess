// Direct messages.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, empty, fill, h, spinner, timeAgo, toast } from '../ui.js';
import { tr } from '../i18n.js';

export async function render(main, [rawName], ctx) {
  if (!app.me) {
    ctx.title(tr('Сообщения'), { back: true });
    main.append(empty('mail', tr('Нужен вход'), tr('Войдите, чтобы переписываться.'), h('a', { class: 'btn btn-primary', href: '#/login' }, tr('Войти'))));
    return;
  }
  if (!rawName) {
    ctx.title(tr('Сообщения'), { back: true });
    main.append(spinner());
    const partners = await api('GET', '/api/messages').catch(() => []);
    const search = h('input', { type: 'search', placeholder: tr('Написать игроку: имя') });
    search.addEventListener('keydown', (e) => { if (e.key === 'Enter' && search.value.trim()) location.hash = `#/messages/${encodeURIComponent(search.value.trim())}`; });
    fill(main, h('div', { class: 'stack' }, search,
      partners.length ? h('div', { class: 'card list' }, partners.map((p) => h('a', { class: 'list-item', href: `#/messages/${encodeURIComponent(p.name)}` },
        avatar(p.name, { size: 'small' }), h('div', { class: 'grow' }, h('div', { class: 'title' }, p.name), h('div', { class: 'sub' }, timeAgo(p.ts))),
        p.online ? h('span', { class: 'online-dot' }) : null, icon('next')))) :
        empty('mail', tr('Переписки пока нет'), tr('Напишите игроку из его профиля или введите имя выше.'))));
    return;
  }
  const name = decodeURIComponent(rawName);
  ctx.title(name, { back: true });
  const room = `dm:${name}`;
  const lines = h('div', { class: 'dm-lines' });
  const input = h('input', { type: 'text', placeholder: tr('Сообщение'), maxlength: '400' });
  const add = (m) => {
    lines.append(h('div', { class: 'bubble' + (m.user === app.me.name ? ' mine' : '') }, m.text, h('small', {}, timeAgo(m.ts))));
    lines.scrollTop = lines.scrollHeight;
  };
  const send = async () => {
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    try { await app.socket.request({ t: 'chat', room, text }); } catch (err) { toast(err.message, { kind: 'error' }); }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') send(); });
  main.append(h('div', { class: 'card stack' }, h('a', { class: 'row', href: `#/@/${encodeURIComponent(name)}` }, avatar(name, { size: 'small' }), h('b', {}, name)),
    lines, h('div', { class: 'chat-form' }, input, h('button', { class: 'btn btn-primary', onclick: send }, icon('send')))));
  ctx.on('chat', (m) => { if (m.room === room) add(m); });
  ctx.onOpen(async () => {
    const res = await app.socket.request({ t: 'chatHistory', room }).catch((err) => { toast(err.message, { kind: 'error' }); return null; });
    if (res) { lines.replaceChildren(); res.messages.forEach(add); }
  });
}
