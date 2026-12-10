// Play against bots: pick a bot, a level (profile), a color and go.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { pieceURL } from '../pieces.js';
import { app } from '../state.js';
import { avatar, empty, fill, h, segmented, sheet, spinner, toast, toggle } from '../ui.js';
import { plural, tr } from '../i18n.js';

const PREF = 'chesslab.botprefs';

function prefs() {
  try { return JSON.parse(localStorage.getItem(PREF) || '{}'); } catch { return {}; }
}

export async function render(main, params, ctx) {
  ctx.title(tr('Игра с ботом'), { back: true });
  main.append(spinner());
  const bots = await api('GET', '/api/bots');
  const hosted = bots.filter((b) => b.hosted);
  const others = bots.filter((b) => !b.hosted);
  fill(main,
    h('p', { class: 'muted' }, tr('Боты не обижаются на отмену хода и подсказки. В товарищеских партиях можно включить помощь.')),
    hosted.length ? h('div', { class: 'bot-list' }, hosted.map((b) => botCard(b))) : null,
    others.length ? [h('div', { class: 'section-title' }, tr('Подключённые движки')),
      h('div', { class: 'bot-list' }, others.map((b) => botCard(b)))] : null,
    !bots.length ? empty('bot', tr('Ботов пока нет'), tr('Администратор может включить встроенных ботов при запуске сервера.')) : null);
}

function botCard(bot) {
  const levels = (bot.profiles || []).length;
  return h('button', { class: 'bot-card', type: 'button', onclick: () => openBot(bot) },
    avatar(bot.name, { bot: true, size: 'large' }),
    h('div', { class: 'grow' },
      h('div', { class: 'row' }, h('b', {}, bot.name), bot.online ? h('span', { class: 'online-dot' }) : h('span', { class: 'chip' }, tr('не в сети'))),
      h('p', {}, tr(bot.bio || '')),
      levels > 1 ? h('span', { class: 'chip chip-profile' }, tr(plural(levels, '{levels} уровень', '{levels} уровня', '{levels} уровней'), { levels })) : null),
    icon('next'));
}

function profileRating(p) {
  const ratings = Object.values(p.ratings || {}).filter((r) => r.games > 0);
  if (ratings.length) {
    const best = ratings.sort((a, b) => b.games - a.games)[0];
    return `${best.rating}${best.provisional ? '?' : ''}`;
  }
  return p.ratingHint ? `≈${p.ratingHint}` : '';
}

function openBot(bot) {
  if (!app.me) {
    toast(tr('Сначала войдите или зарегистрируйтесь'), { actions: [[tr('Войти'), () => { location.hash = '#/login'; }, 'btn-primary']] });
    return;
  }
  const saved = prefs()[bot.name] || {};
  const profiles = bot.profiles || [];
  let profile = saved.profile && profiles.some((p) => p.id === saved.profile) ? saved.profile
    : bot.defaultProfile || (profiles[0] && profiles[0].id) || null;
  let color = saved.color || 'random';
  let tc = saved.tc || '-';
  let assists = saved.assists !== false;
  let rated = false;

  const levelList = h('div', { class: 'level-list' });
  const renderLevels = () => fill(levelList, profiles.map((p, i) => h('button', {
    type: 'button', class: 'level ' + (p.id === profile ? 'on' : ''),
    onclick: () => { profile = p.id; renderLevels(); },
  },
  h('span', { class: 'lvl-num' }, /^\d+$/.test(p.id) ? p.id : String(i + 1)),
  h('div', { class: 'grow' }, h('b', {}, tr(p.name)), p.description ? h('small', {}, tr(p.description)) : null),
  h('span', { class: 'lvl-rating' }, profileRating(p)))));
  renderLevels();
  requestAnimationFrame(() => {
    const on = levelList.querySelector('.level.on');
    if (on) on.scrollIntoView({ block: 'center' });
  });

  const colorPick = h('div', { class: 'color-pick' });
  const renderColors = () => fill(colorPick, [['white', 'K'], ['random', null], ['black', 'k']].map(([c, piece]) =>
    h('button', { type: 'button', class: c === color ? 'on' : '', 'aria-label': c, onclick: () => { color = c; renderColors(); } },
      piece ? h('span', { class: 'swatch', style: { backgroundImage: pieceURL(piece) } })
        : h('span', { class: 'swatch', style: { background: 'linear-gradient(90deg, #f1eee6 50%, #2b2622 50%)', borderRadius: '50%' } }))));
  renderColors();

  const ratedBox = h('div');
  const assistsBox = h('div');
  const renderToggles = () => {
    fill(ratedBox, tc !== '-' ? toggle(tr('Рейтинговая'), rated, (v) => { rated = v; renderToggles(); }, tr('Без подсказок и отмены ходов')) : null);
    fill(assistsBox, !rated ? toggle(tr('Помощь'), assists, (v) => { assists = v; }, tr('Подсказка, угрозы, отмена хода, оценка ходов')) : null);
  };
  renderToggles();

  sheet(bot.name, h('div', { class: 'form' },
    profiles.length > 1 ? h('label', { class: 'field' }, tr('Уровень'), levelList) : null,
    h('label', { class: 'field' }, tr('Играю за'), colorPick),
    h('label', { class: 'field' }, tr('Время'),
      segmented([['-', tr('Без часов')], ['5+3', '5+3'], ['10+5', '10+5'], ['15+10', '15+10']], tc, (v) => {
        tc = v;
        if (tc === '-') rated = false;
        renderToggles();
      })),
    ratedBox, assistsBox),
  [[tr('Играть'), async () => {
    const all = prefs();
    all[bot.name] = { profile, color, tc, assists };
    localStorage.setItem(PREF, JSON.stringify(all));
    try {
      await app.socket.request({ t: 'challenge', to: bot.name, profile, color, tc: tc === '-' ? null : tc,
        rated: rated && tc !== '-', assists });
      return true;
    } catch (err) {
      toast(err.message, { kind: 'error' });
      return false;
    }
  }, 'primary']]);
}
