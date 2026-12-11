// Sign in and sign up.

import { signedIn } from '../app.js';
import { api } from '../net.js';
import { takeReturn } from '../return.js';
import { h, toast } from '../ui.js';
import { tr } from '../i18n.js';

export async function render(main, [mode], ctx) {
  const register = mode === 'register';
  ctx.title(register ? tr('Регистрация') : tr('Вход'));
  const name = h('input', { type: 'text', autocomplete: 'username', placeholder: tr('Имя'), required: true, maxlength: '20' });
  const pass = h('input', { type: 'password', autocomplete: register ? 'new-password' : 'current-password', placeholder: tr('Пароль'), required: true });
  const submit = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'submit' }, register ? tr('Создать аккаунт') : tr('Войти'));
  const form = h('form', { class: 'form' }, name, pass,
    register ? h('p', { class: 'faint', style: { fontSize: '.85rem', margin: '0' } }, tr('Имя: 2–20 латинских букв, цифр, «_» или «-». Пароль — от 6 символов.')) : null,
    register ? h('p', { class: 'faint', style: { fontSize: '.85rem', margin: '0' } }, tr('Администрация видит партии, сообщения (в том числе личные), IP-адреса и журнал входов — это нужно для модерации.')) : null,
    submit,
    register ? null : h('a', { href: '#/forgot', class: 'faint', style: { textAlign: 'center', fontSize: '.9rem' } }, tr('Забыли пароль?')));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    submit.disabled = true;
    try {
      const data = await api('POST', register ? '/api/register' : '/api/login', { username: name.value.trim(), password: pass.value });
      await signedIn(data.user);
      toast(register ? tr('Добро пожаловать, {name}!', { name: data.user.name }) : tr('С возвращением, {name}', { name: data.user.name }), { kind: 'success' });
      // back to the challenge link the visitor opened before signing in, if any
      location.hash = takeReturn() || '#/';
    } catch (err) {
      toast(err.message, { kind: 'error' });
    } finally {
      submit.disabled = false;
    }
  });
  main.append(h('div', { class: 'auth-wrap' },
    h('div', { class: 'auth-logo' }, h('span', { class: 'brand-mark' }, h('img', { src: '/static/icons/knight.svg', alt: '' })), h('h1', {}, 'ChessLab')),
    h('div', { class: 'card' }, form),
    h('p', { class: 'muted', style: { textAlign: 'center' } }, register ? tr('Уже есть аккаунт? ') : tr('Нет аккаунта? '),
      h('a', { href: register ? '#/login' : '#/register', style: { color: 'var(--accent)', fontWeight: '850' } }, register ? tr('Войти') : tr('Зарегистрироваться')))));
  name.focus();
}
