// A forgotten password: ask the administrators for help, then set a new one with the link they send.

import { signedIn } from '../app.js';
import { api } from '../net.js';
import { empty, fill, h, spinner, toast } from '../ui.js';
import { tr } from '../i18n.js';

function wrap(...children) {
  return h('div', { class: 'auth-wrap' },
    h('div', { class: 'auth-logo' }, h('span', { class: 'brand-mark' }, h('img', { src: '/static/icons/knight.svg', alt: '' })), h('h1', {}, 'ChessLab')),
    ...children);
}

export async function render(main, [mode, token], ctx) {
  if (mode === 'reset') return reset(main, token, ctx);
  ctx.title(tr('Забыли пароль?'), { back: true });
  const name = h('input', { type: 'text', autocomplete: 'username', placeholder: tr('Имя'), required: true, maxlength: '20' });
  const contact = h('textarea', { rows: '3', maxlength: '300', required: true, placeholder: tr('Как с вами связаться: Telegram, почта, телефон…'),
    style: { fontFamily: 'inherit', fontSize: '1rem' } });
  const submit = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'submit' }, tr('Отправить администратору'));
  const form = h('form', { class: 'form' },
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Почту ChessLab не спрашивает, поэтому пароль сбрасывает администратор. Он проверит, что аккаунт ваш, и пришлёт ссылку, по которой можно задать новый пароль. Ссылка работает сутки.')),
    name, contact, submit);
  const card = h('div', { class: 'card' }, form);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    submit.disabled = true;
    try {
      await api('POST', '/api/support/password-reset', { username: name.value.trim(), contact: contact.value.trim() });
      fill(card, h('div', { class: 'stack' }, h('h3', {}, tr('Запрос отправлен')),
        h('p', { class: 'muted', style: { margin: 0 } }, tr('Если такой аккаунт есть, администратор свяжется с вами так, как вы указали.')),
        h('a', { class: 'btn btn-secondary', href: '#/login' }, tr('Ко входу'))));
    } catch (err) {
      toast(err.message, { kind: 'error' });
    } finally {
      submit.disabled = false;
    }
  });
  main.append(wrap(card));
  name.focus();
  return null;
}

async function reset(main, token, ctx) {
  ctx.title(tr('Новый пароль'));
  main.append(spinner());
  let user;
  try {
    user = (await api('POST', '/api/password-reset/check', { token })).user;
  } catch (err) {
    fill(main, empty('key', tr('Ссылка не работает'), tr('Ссылка недействительна или устарела. Попросите администратора прислать новую.'),
      h('a', { class: 'btn btn-primary', href: '#/forgot' }, tr('Забыли пароль?'))));
    return null;
  }
  // Keep the link out of the address bar and the history once it has been read.
  history.replaceState(history.state, '', '#/reset');
  const pass = h('input', { type: 'password', autocomplete: 'new-password', placeholder: tr('Новый пароль'), required: true });
  const again = h('input', { type: 'password', autocomplete: 'new-password', placeholder: tr('Ещё раз'), required: true });
  const submit = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'submit' }, tr('Сохранить пароль'));
  const form = h('form', { class: 'form' },
    h('p', { class: 'muted', style: { margin: 0 } }, tr('Аккаунт {name}. После смены пароля все входы на других устройствах закроются.', { name: user })),
    h('input', { type: 'text', autocomplete: 'username', value: user, hidden: true, readonly: true }),
    pass, again,
    h('p', { class: 'faint', style: { fontSize: '.85rem', margin: '0' } }, tr('Пароль — от 6 символов.')),
    submit);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (pass.value !== again.value) { toast(tr('Пароли не совпадают'), { kind: 'error' }); return; }
    submit.disabled = true;
    try {
      const data = await api('POST', '/api/password-reset', { token, password: pass.value });
      await signedIn(data.user);
      toast(tr('Пароль изменён'), { kind: 'success' });
      location.hash = '#/';
    } catch (err) {
      toast(err.message, { kind: 'error' });
    } finally {
      submit.disabled = false;
    }
  });
  fill(main, wrap(h('div', { class: 'card' }, form)));
  pass.focus();
  return null;
}
