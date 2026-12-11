// "More": everything that is not in the tab bar.

import { installHelp, logout } from '../app.js';
import { icon } from '../icons.js';
import { app } from '../state.js';
import { avatar, h } from '../ui.js';
import { tr } from '../i18n.js';

export async function render(main, params, ctx) {
  ctx.title(tr('Ещё'));
  const item = (href, ic, title, sub, onclick = null) => h(onclick ? 'button' : 'a', {
    class: 'list-item clickable', href: onclick ? null : href, onclick, type: onclick ? 'button' : null,
    style: onclick ? { background: 'none', border: '0', width: '100%', color: 'inherit', cursor: 'pointer', textAlign: 'left' } : null,
  }, h('span', { class: 'avatar small', style: { '--hue': 30 } }, icon(ic)),
  h('div', { class: 'grow' }, h('div', { class: 'title' }, title), sub ? h('div', { class: 'sub' }, sub) : null), icon('next'));
  const me = app.me;
  main.append(
    me ? h('a', { class: 'card profile-head', href: `#/@/${encodeURIComponent(me.name)}` },
      avatar(me.name, { bot: me.bot, size: 'large' }),
      h('div', { class: 'grow' }, h('h2', {}, me.name), h('div', { class: 'muted' }, me.bot ? tr('Бот-аккаунт') : tr('Мой профиль'))), icon('next'))
      : h('div', { class: 'card stack' }, h('h3', {}, tr('Вы не вошли')),
        h('div', { class: 'row' }, h('a', { class: 'btn btn-primary', href: '#/login' }, tr('Войти')),
          h('a', { class: 'btn btn-secondary', href: '#/register' }, tr('Регистрация')))),
    h('div', { class: 'section-title' }, tr('Разделы')),
    h('div', { class: 'card list' },
      item('#/bots', 'bot', tr('Игра с ботом'), tr('Уровни от новичка до Stockfish')),
      item('#/tv', 'tv', tr('Смотреть'), tr('Партии, которые идут сейчас')),
      item('#/top', 'crown', tr('Рейтинг'), tr('Лучшие игроки и движки')),
      item('#/messages', 'mail', tr('Сообщения'), tr('Личная переписка')),
      item('#/chat', 'chat', tr('Общий чат'), tr('Чат лобби')),
      item('#/developers', 'cpu', tr('Свой движок или бот'), tr('API и готовый клиент для подключения')),
      me ? item('#/support', 'send', tr('Написать администрации'), tr('Вопросы, проблемы и мои обращения')) : null),
    h('div', { class: 'section-title' }, tr('Приложение')),
    h('div', { class: 'card list' },
      item('#/settings', 'settings', tr('Настройки'), tr('Доска, звук, помощь, аккаунт')),
      item(null, 'install', tr('Установить приложение'), tr('На главный экран, без адресной строки'), installHelp),
      me && me.admin ? item('#/admin', 'shield', tr('Сервер'), tr('Люди, сообщения, лента событий, нагрузка, боты')) : null,
      me ? item(null, 'logout', tr('Выйти'), null, logout) : null));
}
