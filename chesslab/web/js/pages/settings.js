// Settings: board, sound, help in games, account, bot account and API tokens.

import { installHelp, logout, refreshMe } from '../app.js';
import { miniBoard } from '../board.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { PIECE_SETS, pieceSet, pieceURL } from '../pieces.js';
import { app, BOARD_THEMES, settings } from '../state.js';
import { confirmSheet, fill, h, segmented, sheet, timeAgo, toast, toggle } from '../ui.js';

const PREVIEW = 'r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4';

export async function render(main, params, ctx) {
  ctx.title('Настройки', { back: true });
  const swatches = h('div', { class: 'theme-swatches' });
  const preview = h('div', { style: { maxWidth: '260px' } });
  const renderThemes = () => {
    fill(swatches, Object.entries(BOARD_THEMES).map(([key, t]) => h('button', {
      type: 'button', class: 'theme-swatch ' + (settings.get('theme') === key ? 'on' : ''),
      onclick: () => { settings.set('theme', key); renderThemes(); renderSets(); },
    }, h('span', { class: 'sw', style: { background: `conic-gradient(${t.dark} 90deg, ${t.light} 90deg 180deg, ${t.dark} 180deg 270deg, ${t.light} 270deg) 0 0 / 50% 50%` } }), t.name)));
    fill(preview, miniBoard(PREVIEW, { lastMove: 'g1f3' }));
  };
  renderThemes();
  const sets = h('div', { class: 'theme-swatches' });
  const renderSets = () => {
    const t = BOARD_THEMES[settings.get('theme')] || BOARD_THEMES.forest;
    const squares = `linear-gradient(90deg, ${t.light} 33.3%, ${t.dark} 33.3% 66.7%, ${t.light} 66.7%)`;
    fill(sets, Object.entries(PIECE_SETS).map(([key, s]) => h('button', {
      type: 'button', class: 'theme-swatch piece-swatch ' + (pieceSet() === key ? 'on' : ''),
      onclick: () => { settings.set('pieces', key); renderSets(); renderThemes(); },
    }, h('span', { class: 'sw', style: { background: squares } }, ['N', 'q', 'P'].map((c) => h('i', { style: { backgroundImage: pieceURL(c, key) } }))), s.name)));
  };
  renderSets();
  const set = (key) => (v) => settings.set(key, v);
  main.append(
    h('div', { class: 'card stack' }, h('h2', {}, 'Доска'), swatches, h('h3', {}, 'Фигуры'), sets, preview,
      toggle('Координаты на доске', settings.get('coords'), set('coords')),
      toggle('Показывать возможные ходы', settings.get('legalDots'), set('legalDots')),
      toggle('Всегда превращать пешку в ферзя', settings.get('autoQueen'), set('autoQueen'), 'Без меню выбора фигуры'),
      h('label', { class: 'field' }, 'Анимация ходов',
        segmented([[0, 'Нет'], [120, 'Быстро'], [200, 'Обычно'], [320, 'Плавно']], settings.get('animation'), set('animation')))),
    h('div', { class: 'card stack' }, h('h2', {}, 'Игра'),
      toggle('Звуки', settings.get('sound'), set('sound')),
      toggle('Премувы', settings.get('premoves'), set('premoves'),
        'Ход заранее, пока думает соперник: сыграется сразу после его хода, если будет возможен'),
      toggle('Подтверждать сдачу', settings.get('confirmResign'), set('confirmResign')),
      toggle('Шкала оценки в партиях с ботами', settings.get('assistEval'), set('assistEval'), 'Только в товарищеских партиях с помощью'),
      toggle('Оценивать мои ходы в партиях с ботами', settings.get('assistReview'), set('assistReview'), 'Значок «лучший», «неточность», «зевок» сразу после хода')),
    h('div', { class: 'card stack' }, h('h2', {}, 'Приложение'),
      h('button', { class: 'btn btn-secondary', onclick: installHelp }, icon('install'), 'Установить на главный экран')),
    app.me ? await accountSection() : null);
}

async function accountSection() {
  const me = app.me;
  const bio = h('textarea', { rows: '3', maxlength: '400', style: { fontFamily: 'inherit', fontSize: '1rem' } });
  bio.value = me.bio || '';
  const tokensBox = h('div', { class: 'list' });
  const loadTokens = async () => {
    const tokens = await api('GET', '/api/tokens').catch(() => []);
    fill(tokensBox, tokens.length ? tokens.map((t) => h('div', { class: 'list-item' }, icon('key'),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, t.name), h('div', { class: 'sub' },
        `создан ${timeAgo(t.createdAt)}${t.lastUsed ? ` · использовался ${timeAgo(t.lastUsed)}` : ''}`)),
      h('button', { class: 'btn btn-ghost btn-small', onclick: async () => {
        if (!(await confirmSheet('Удалить токен?', 'Программы с этим токеном потеряют доступ.', 'Удалить'))) return;
        await api('DELETE', `/api/tokens/${t.id}`);
        loadTokens();
      } }, icon('trash')))) : h('p', { class: 'faint' }, 'Токенов нет.'));
  };
  loadTokens();
  const newToken = async () => {
    const name = h('input', { type: 'text', placeholder: 'Название, например «мой движок»', maxlength: '60' });
    sheet('Новый токен', h('div', { class: 'form' }, name,
      h('p', { class: 'faint', style: { fontSize: '.85rem' } }, 'Токен даёт программе доступ к вашему аккаунту через API. Храните его как пароль.')),
    [['Создать', async () => {
      const res = await api('POST', '/api/tokens', { name: name.value });
      loadTokens();
      showToken(res.token);
      return true;
    }, 'primary']]);
  };
  return h('div', { class: 'card stack' }, h('h2', {}, 'Аккаунт'),
    h('label', { class: 'field' }, 'О себе', bio),
    h('div', { class: 'row' }, h('button', { class: 'btn btn-secondary', onclick: async () => {
      await api('POST', '/api/account/profile', { bio: bio.value });
      await refreshMe();
      toast('Сохранено', { kind: 'success' });
    } }, 'Сохранить')),
    h('h3', { style: { marginTop: '8px' } }, 'Токены для программ'),
    h('p', { class: 'muted', style: { margin: '0' } }, 'Нужны, чтобы подключить своего бота или движок. ',
      h('a', { href: '#/developers', style: { color: 'var(--accent)', fontWeight: '800' } }, 'Как подключить')),
    tokensBox,
    h('div', { class: 'row' }, h('button', { class: 'btn btn-secondary', onclick: newToken }, icon('plus'), 'Новый токен')),
    me.bot ? h('p', { class: 'chip chip-profile', style: { alignSelf: 'flex-start' } }, 'Это бот-аккаунт') :
      h('div', { class: 'stack', style: { gap: '6px' } }, h('h3', { style: { marginTop: '8px' } }, 'Аккаунт для бота'),
        h('p', { class: 'muted', style: { margin: '0' } }, 'Чтобы подключить свой движок, зарегистрируйте для него отдельный аккаунт и сделайте его ботом. Это возможно, пока на аккаунте нет партий, и обратно не отменяется.'),
        h('div', { class: 'row' }, h('button', { class: 'btn btn-ghost', onclick: async () => {
          if (!(await confirmSheet('Сделать этот аккаунт ботом?', 'Бот-аккаунт играет только через API и не может играть с сайта. Это нельзя отменить.', 'Сделать ботом'))) return;
          try { await api('POST', '/api/account/bot', {}); await refreshMe(); toast('Теперь это бот-аккаунт', { kind: 'success' }); location.reload(); } catch (err) { toast(err.message, { kind: 'error' }); }
        } }, icon('bot'), 'Сделать аккаунтом бота'))),
    h('div', { class: 'row' }, h('button', { class: 'btn btn-ghost', onclick: logout }, icon('logout'), 'Выйти')));
}

export function showToken(token) {
  const field = h('input', { type: 'text', value: token, readonly: true });
  sheet('Токен создан', h('div', { class: 'form' },
    h('p', { class: 'muted' }, 'Скопируйте его сейчас: потом посмотреть токен будет нельзя, только создать новый.'),
    field,
    h('button', { class: 'btn btn-secondary', onclick: async () => {
      field.select();
      try { await navigator.clipboard.writeText(token); toast('Скопировано', { kind: 'success' }); } catch { document.execCommand('copy'); }
    } }, icon('copy'), 'Скопировать')));
}
