// Settings: board, sound, help in games, notifications, account, bot account and API tokens.

import { installHelp, logout, refreshMe } from '../app.js';
import { miniBoard } from '../board.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { PIECE_SETS, pieceSet, pieceURL } from '../pieces.js';
import { app, BOARD_THEMES, settings } from '../state.js';
import { avatar, avatarChanged, confirmSheet, fill, h, languageChoice, segmented, sheet, timeAgo, toast, toggle } from '../ui.js';
import { tr } from '../i18n.js';
import { disablePush, enablePush, pushState, testPush } from '../push.js';

const PREVIEW = 'r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 4 4';

export async function render(main, params, ctx) {
  ctx.title(tr('Настройки'), { back: true });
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
    h('div', { class: 'card stack' }, h('h2', {}, tr('Доска')), swatches, h('h3', {}, tr('Фигуры')), sets, preview,
      toggle(tr('Координаты на доске'), settings.get('coords'), set('coords')),
      toggle(tr('Показывать возможные ходы'), settings.get('legalDots'), set('legalDots')),
      toggle(tr('Всегда превращать пешку в ферзя'), settings.get('autoQueen'), set('autoQueen'), tr('Без меню выбора фигуры')),
      h('label', { class: 'field' }, tr('Анимация ходов'),
        segmented([[0, tr('Нет')], [120, tr('Быстро')], [200, tr('Обычно')], [320, tr('Плавно')]], settings.get('animation'), set('animation')))),
    h('div', { class: 'card stack' }, h('h2', {}, tr('Игра')),
      toggle(tr('Звуки'), settings.get('sound'), set('sound')),
      toggle(tr('Премувы'), settings.get('premoves'), set('premoves'),
        tr('Ход заранее, пока думает соперник: сыграется сразу после его хода, если будет возможен')),
      toggle(tr('Подтверждать сдачу'), settings.get('confirmResign'), set('confirmResign')),
      toggle(tr('Шкала оценки в партиях с ботами'), settings.get('assistEval'), set('assistEval'), tr('Только в товарищеских партиях с помощью')),
      toggle(tr('Оценивать мои ходы в партиях с ботами'), settings.get('assistReview'), set('assistReview'), tr('Значок «лучший», «неточность», «зевок» сразу после хода'))),
    h('div', { class: 'card stack' }, h('h2', {}, tr('Приложение')),
      h('label', { class: 'field' }, tr('Язык'), languageChoice()),
      h('button', { class: 'btn btn-secondary', onclick: installHelp }, icon('install'), tr('Установить на главный экран'))),
    app.me && !app.me.bot ? notificationsSection() : null,
    app.me ? await accountSection() : null);
}

const PUSH_STATE_TEXT = {
  on: () => tr('Включены на этом устройстве.'),
  off: () => tr('Выключены на этом устройстве.'),
  blocked: () => tr('Браузер запретил уведомления для этого сайта. Разрешите их в настройках сайта в браузере, потом включите здесь.'),
  unsupported: () => tr('Этот браузер не умеет показывать уведомления.'),
  insecure: () => tr('Уведомления работают, только когда сайт открыт по HTTPS.'),
  ios: () => tr('Сначала добавьте сайт на экран «Домой» и откройте его оттуда.'),
};

// The switch asks the browser for permission only when it is turned on, never by itself.
function notificationsSection() {
  const box = h('div', { class: 'stack' });
  let busy = false;
  const draw = async () => {
    const state = await pushState().catch(() => 'unsupported');
    const change = async (on) => {
      if (busy) return;
      busy = true;
      try {
        if (on) {
          const result = await enablePush();
          if (result === 'on') toast(tr('Уведомления включены'), { kind: 'success' });
        } else {
          await disablePush();
        }
      } catch (err) {
        toast(tr('Не получилось включить уведомления'), { kind: 'error' });
      }
      busy = false;
      draw();
    };
    const sw = toggle(tr('Уведомления'), state === 'on', change,
      tr('Вызовы, а в классике, партиях по переписке и без часов — ходы соперника и итог партии. Приходят, даже когда сайт закрыт или свёрнут.'));
    if (!['on', 'off'].includes(state)) sw.querySelector('input').disabled = true;
    fill(box, sw,
      h('p', { class: 'muted', style: { margin: '0' } }, PUSH_STATE_TEXT[state]()),
      state === 'on' ? h('div', { class: 'row' }, h('button', { class: 'btn btn-secondary btn-small', type: 'button', onclick: async () => {
        try { await testPush(); toast(tr('Проверочное уведомление отправлено'), { kind: 'success' }); } catch (err) { toast(err.message, { kind: 'error' }); }
      } }, icon('send'), tr('Проверить'))) : null,
      h('p', { class: 'faint', style: { fontSize: '.85rem', margin: '0' } },
        tr('На iPhone и iPad уведомления приходят, только если добавить сайт на экран «Домой» (iOS 16.4 и новее) и включить их в приложении, открытом оттуда.'),
        ' ', tr('Каждое устройство включается отдельно.')));
  };
  draw();
  return h('div', { class: 'card stack' }, h('h2', {}, tr('Уведомления')), box);
}

const AVATAR_SIZE = 128;

// Crop the picture to a centred square and shrink it to AVATAR_SIZE in the browser; the server then
// checks the PNG and draws it again from its pixels.
function squarePng(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(tr('Не получилось открыть файл')));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error(tr('Это не картинка, которую умеет открыть браузер')));
      img.onload = () => {
        const side = Math.min(img.naturalWidth, img.naturalHeight);
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = AVATAR_SIZE;
        canvas.getContext('2d').drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side,
          0, 0, AVATAR_SIZE, AVATAR_SIZE);
        canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error(tr('Не получилось открыть файл')))), 'image/png');
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

function avatarField() {
  const me = app.me;
  const box = h('div', { class: 'row', style: { alignItems: 'center', gap: '12px' } });
  const input = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp,image/gif', style: { display: 'none' } });
  const done = async (res) => {
    avatarChanged(me.name, res.avatar);
    await refreshMe();
    draw();
  };
  input.addEventListener('change', async () => {
    const file = input.files && input.files[0];
    input.value = '';
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) { toast(tr('Файл слишком большой'), { kind: 'error' }); return; }
    try {
      await done(await api('POST', '/api/account/avatar', await squarePng(file)));
      toast(tr('Аватар обновлён'), { kind: 'success' });
    } catch (err) { toast(err.message, { kind: 'error' }); }
  });
  const draw = () => fill(box, avatar(app.me.name, { bot: app.me.bot, size: 'large' }),
    h('div', { class: 'stack', style: { gap: '6px' } },
      h('button', { class: 'btn btn-secondary btn-small', type: 'button', onclick: () => input.click() }, tr('Загрузить фото')),
      app.me.avatar ? h('button', { class: 'btn btn-ghost btn-small', type: 'button', onclick: async () => {
        try { await done(await api('DELETE', '/api/account/avatar')); } catch (err) { toast(err.message, { kind: 'error' }); }
      } }, tr('Убрать фото')) : null),
    input);
  draw();
  return h('div', { class: 'field' }, tr('Аватар'), box);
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
        t.lastUsed ? tr('создан {created} · использовался {used}', { created: timeAgo(t.createdAt), used: timeAgo(t.lastUsed) }) : tr('создан {created}', { created: timeAgo(t.createdAt) }))),
      h('button', { class: 'btn btn-ghost btn-small', onclick: async () => {
        if (!(await confirmSheet(tr('Удалить токен?'), tr('Программы с этим токеном потеряют доступ.'), tr('Удалить')))) return;
        await api('DELETE', `/api/tokens/${t.id}`);
        loadTokens();
      } }, icon('trash')))) : h('p', { class: 'faint' }, tr('Токенов нет.')));
  };
  loadTokens();
  const newToken = async () => {
    const name = h('input', { type: 'text', placeholder: tr('Название, например «мой движок»'), maxlength: '60' });
    sheet(tr('Новый токен'), h('div', { class: 'form' }, name,
      h('p', { class: 'faint', style: { fontSize: '.85rem' } }, tr('Токен даёт программе доступ к вашему аккаунту через API. Храните его как пароль.'))),
    [[tr('Создать'), async () => {
      const res = await api('POST', '/api/tokens', { name: name.value });
      loadTokens();
      showToken(res.token);
      return true;
    }, 'primary']]);
  };
  return h('div', { class: 'card stack' }, h('h2', {}, tr('Аккаунт')),
    avatarField(),
    h('label', { class: 'field' }, tr('О себе'), bio),
    h('div', { class: 'row' }, h('button', { class: 'btn btn-secondary', onclick: async () => {
      await api('POST', '/api/account/profile', { bio: bio.value });
      await refreshMe();
      toast(tr('Сохранено'), { kind: 'success' });
    } }, tr('Сохранить'))),
    h('h3', { style: { marginTop: '8px' } }, tr('Токены для программ')),
    h('p', { class: 'muted', style: { margin: '0' } }, tr('Нужны, чтобы подключить своего бота или движок. '),
      h('a', { href: '#/developers', style: { color: 'var(--accent)', fontWeight: '800' } }, tr('Как подключить'))),
    tokensBox,
    h('div', { class: 'row' }, h('button', { class: 'btn btn-secondary', onclick: newToken }, icon('plus'), tr('Новый токен'))),
    me.bot ? h('p', { class: 'chip chip-profile', style: { alignSelf: 'flex-start' } }, tr('Это бот-аккаунт')) :
      h('div', { class: 'stack', style: { gap: '6px' } }, h('h3', { style: { marginTop: '8px' } }, tr('Аккаунт для бота')),
        h('p', { class: 'muted', style: { margin: '0' } }, tr('Чтобы подключить свой движок, зарегистрируйте для него отдельный аккаунт и сделайте его ботом. Это возможно, пока на аккаунте нет партий, и обратно не отменяется.')),
        h('div', { class: 'row' }, h('button', { class: 'btn btn-ghost', onclick: async () => {
          if (!(await confirmSheet(tr('Сделать этот аккаунт ботом?'), tr('Бот-аккаунт играет только через API и не может играть с сайта. Это нельзя отменить.'), tr('Сделать ботом')))) return;
          try { await api('POST', '/api/account/bot', {}); await refreshMe(); toast(tr('Теперь это бот-аккаунт'), { kind: 'success' }); location.reload(); } catch (err) { toast(err.message, { kind: 'error' }); }
        } }, icon('bot'), tr('Сделать аккаунтом бота')))),
    h('div', { class: 'row' }, h('button', { class: 'btn btn-ghost', onclick: logout }, icon('logout'), tr('Выйти'))));
}

export function showToken(token) {
  const field = h('input', { type: 'text', value: token, readonly: true });
  sheet(tr('Токен создан'), h('div', { class: 'form' },
    h('p', { class: 'muted' }, tr('Скопируйте его сейчас: потом посмотреть токен будет нельзя, только создать новый.')),
    field,
    h('button', { class: 'btn btn-secondary', onclick: async () => {
      field.select();
      try { await navigator.clipboard.writeText(token); toast(tr('Скопировано'), { kind: 'success' }); } catch { document.execCommand('copy'); }
    } }, icon('copy'), tr('Скопировать'))));
}
