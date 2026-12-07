// "More": everything that is not in the tab bar.

import { installHelp, logout } from '../app.js';
import { icon } from '../icons.js';
import { app } from '../state.js';
import { avatar, h } from '../ui.js';

export async function render(main, params, ctx) {
  ctx.title('Ещё');
  const item = (href, ic, title, sub, onclick = null) => h(onclick ? 'button' : 'a', {
    class: 'list-item clickable', href: onclick ? null : href, onclick, type: onclick ? 'button' : null,
    style: onclick ? { background: 'none', border: '0', width: '100%', color: 'inherit', cursor: 'pointer', textAlign: 'left' } : null,
  }, h('span', { class: 'avatar small', style: { '--hue': 30 } }, icon(ic)),
  h('div', { class: 'grow' }, h('div', { class: 'title' }, title), sub ? h('div', { class: 'sub' }, sub) : null), icon('next'));
  const me = app.me;
  main.append(
    me ? h('a', { class: 'card profile-head', href: `#/@/${encodeURIComponent(me.name)}` },
      avatar(me.name, { bot: me.bot, size: 'large' }),
      h('div', { class: 'grow' }, h('h2', {}, me.name), h('div', { class: 'muted' }, me.bot ? 'Бот-аккаунт' : 'Мой профиль')), icon('next'))
      : h('div', { class: 'card stack' }, h('h3', {}, 'Вы не вошли'),
        h('div', { class: 'row' }, h('a', { class: 'btn btn-primary', href: '#/login' }, 'Войти'),
          h('a', { class: 'btn btn-secondary', href: '#/register' }, 'Регистрация'))),
    h('div', { class: 'section-title' }, 'Разделы'),
    h('div', { class: 'card list' },
      item('#/bots', 'bot', 'Игра с ботом', 'Уровни от новичка до Stockfish'),
      item('#/tv', 'tv', 'Смотреть', 'Партии, которые идут сейчас'),
      item('#/top', 'crown', 'Рейтинг', 'Лучшие игроки и движки'),
      item('#/messages', 'mail', 'Сообщения', 'Личная переписка'),
      item('#/chat', 'chat', 'Общий чат', 'Чат лобби'),
      item('#/developers', 'cpu', 'Свой движок или бот', 'API и готовый клиент для подключения')),
    h('div', { class: 'section-title' }, 'Приложение'),
    h('div', { class: 'card list' },
      item('#/settings', 'settings', 'Настройки', 'Доска, звук, помощь, аккаунт'),
      item(null, 'install', 'Установить приложение', 'На главный экран, без адресной строки', installHelp),
      me && me.admin ? item('#/admin', 'shield', 'Сервер', 'Нагрузка, боты сервера, регистрация') : null,
      me ? item(null, 'logout', 'Выйти', null, logout) : null));
}
