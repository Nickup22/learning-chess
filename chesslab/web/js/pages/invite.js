// A challenge link (/c/<token>): who invites and to what, and one button to start the game.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, empty, fill, h, playerName, spinner, toast } from '../ui.js';
import { tr } from '../i18n.js';
import { cancelLink, describeLink, shareLink, untilText } from '../invites.js';
import { rememberReturn } from '../return.js';

const CLOSED = {
  used: () => tr('По этой ссылке уже начали партию.'),
  canceled: () => tr('Приглашение отменено.'),
  expired: () => tr('Срок действия ссылки истёк. Попросите друга прислать новую.'),
};

// The sender picked a colour for themselves; the friend reads what they will play.
function yourColor(link) {
  if (link.mine) return { white: tr('Вы играете белыми'), black: tr('Вы играете чёрными') }[link.color] || tr('Цвет выберется случайно');
  return { white: tr('Вы играете чёрными'), black: tr('Вы играете белыми') }[link.color] || tr('Цвет выберется случайно');
}

export async function render(main, [token], ctx) {
  ctx.title(tr('Приглашение'));
  main.append(spinner());
  let link;
  try {
    link = await api('GET', `/api/invites/${encodeURIComponent(token)}`);
  } catch (err) {
    fill(main, empty('alert', err.status === 404 ? tr('Ссылка не найдена') : tr('Не получилось открыть приглашение'),
      err.message, h('a', { class: 'btn btn-primary', href: '#/' }, tr('На главную'))));
    return;
  }
  const actions = h('div', { class: 'stack', style: { gap: '8px' } });
  const card = h('div', { class: 'card stack', style: { maxWidth: '460px', margin: '0 auto', textAlign: 'center' } },
    h('div', { style: { display: 'grid', placeItems: 'center' } }, link.from ? avatar(link.from.name, { size: 'large' }) : null),
    h('h2', {}, link.mine ? tr('Ваше приглашение') : tr('Вас приглашают сыграть')),
    link.from ? h('div', {}, playerName(link.from)) : null,
    h('div', { class: 'row-wrap', style: { justifyContent: 'center' } },
      h('span', { class: 'chip' }, describeLink(link)), h('span', { class: 'chip' }, yourColor(link))),
    actions);
  fill(main, card);

  if (link.state !== 'open') {
    fill(actions, h('p', { class: 'muted' }, (CLOSED[link.state] || CLOSED.expired)()),
      link.game ? h('a', { class: 'btn btn-primary btn-block', href: `#/game/${link.game}` }, icon('tab-play'), tr('К партии')) : null,
      h('a', { class: 'btn btn-secondary btn-block', href: '#/' }, tr('На главную')));
    return;
  }
  if (link.mine) {
    fill(actions, h('p', { class: 'muted' }, tr('Отправьте эту ссылку другу. Ссылка действует до {time}.', { time: untilText(link) })),
      h('button', { class: 'btn btn-primary btn-block', type: 'button', onclick: () => shareLink(link) }, icon('send'), tr('Отправить ссылку')),
      h('button', { class: 'btn btn-secondary btn-block', type: 'button', onclick: async () => {
        try { await cancelLink(link); toast(tr('Ссылка отменена')); location.hash = '#/'; } catch (err) { toast(err.message, { kind: 'error' }); }
      } }, icon('trash'), tr('Отменить ссылку')));
    return;
  }
  if (!app.me) {
    const go = (hash) => () => { rememberReturn(location.hash); location.hash = hash; };
    fill(actions, h('p', { class: 'muted' }, tr('Чтобы принять вызов, войдите или зарегистрируйтесь — потом вы вернётесь сюда.')),
      h('button', { class: 'btn btn-primary btn-block', type: 'button', onclick: go('#/register') }, tr('Зарегистрироваться')),
      h('button', { class: 'btn btn-secondary btn-block', type: 'button', onclick: go('#/login') }, tr('Войти')));
    return;
  }
  const accept = h('button', { class: 'btn btn-primary btn-big btn-block', type: 'button', onclick: async () => {
    accept.disabled = true;
    try {
      const res = await api('POST', `/api/invites/${encodeURIComponent(token)}/accept`);
      location.hash = `#/game/${res.game}`;
    } catch (err) {
      toast(err.message, { kind: 'error' });
      accept.disabled = false;
    }
  } }, icon('swords'), tr('Принять'));
  fill(actions, accept, h('a', { class: 'btn btn-ghost btn-block', href: '#/' }, tr('Не сейчас')));
}
