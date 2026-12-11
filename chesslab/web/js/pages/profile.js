// A player's (or bot's) profile: ratings, bot levels, recent games.

import { friendDialog } from './home.js';
import { reportSheet } from '../report.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, empty, fill, h, PERF_ICONS, PERF_NAMES, spinner, tcLabel, timeAgo } from '../ui.js';
import { localeTag, tr } from '../i18n.js';

export async function render(main, [rawName], ctx) {
  const name = decodeURIComponent(rawName);
  ctx.title(name, { back: true });
  main.append(spinner());
  let user;
  try {
    user = await api('GET', `/api/users/${encodeURIComponent(name)}`);
  } catch {
    fill(main, empty('user', tr('Игрок не найден'), null, h('a', { class: 'btn btn-primary', href: '#/' }, tr('На главную'))));
    return;
  }
  const games = await api('GET', `/api/users/${encodeURIComponent(name)}/games?limit=30`).catch(() => []);
  const isMe = app.me && app.me.id === user.id;
  const ratingCard = (perf, r) => h('div', { class: 'rating-card' },
    h('div', { class: 'rc-top' }, icon(PERF_ICONS[perf] || 'star'), PERF_NAMES[perf] || perf),
    h('div', { class: 'rc-value' }, `${r.rating}${r.provisional ? '?' : ''}`),
    h('small', {}, `${r.games} ${r.games === 1 ? tr('партия') : tr('партий')} · +${r.wins} =${r.draws} −${r.losses}`));
  const ratings = Object.entries(user.ratings || {}).filter(([, r]) => r.games > 0 || r.perf === 'puzzle');
  fill(main,
    h('div', { class: 'card' },
      h('div', { class: 'profile-head' }, avatar(user.name, { bot: user.bot, size: 'large' }),
        h('div', { class: 'grow' },
          h('h1', {}, user.title ? h('span', { class: 'title-badge', style: { marginRight: '6px', fontSize: '.8rem', verticalAlign: 'middle' } }, user.title) : null, user.name),
          h('div', { class: 'row muted', style: { gap: '8px' } }, user.online ? [h('span', { class: 'online-dot' }), tr('в сети')] : tr('не в сети'),
            h('span', {}, tr('· с {date}', { date: new Date(user.createdAt).toLocaleDateString(localeTag()) }))))),
      user.bio ? h('p', { class: 'muted' }, tr(user.bio)) : null,
      !isMe && app.me ? h('div', { class: 'row', style: { marginTop: '10px' } },
        user.bot && user.builtin ? h('a', { class: 'btn btn-primary', href: '#/bots' }, icon('tab-play'), tr('Играть')) :
          h('button', { class: 'btn btn-primary', onclick: () => friendDialog(user.name) }, icon('swords'), tr('Вызвать')),
        !user.builtin ? h('a', { class: 'btn btn-secondary', href: `#/messages/${encodeURIComponent(user.name)}` }, icon('mail'), tr('Написать')) : null,
        !user.builtin ? h('button', { class: 'btn btn-ghost', onclick: () => reportSheet([user.name]) }, icon('flag'), tr('Пожаловаться')) : null) : null,
      isMe ? h('div', { class: 'row', style: { marginTop: '10px' } }, h('a', { class: 'btn btn-secondary', href: '#/settings' }, icon('settings'), tr('Настройки'))) : null,
      (user.playing || []).length ? h('div', { class: 'row', style: { marginTop: '10px' } },
        user.playing.map((id) => h('a', { class: 'btn btn-blue btn-small', href: `#/game/${id}` }, icon('eye'), tr('Смотреть партию')))) : null),
    ratings.length ? [h('div', { class: 'section-title' }, tr('Рейтинги')),
      h('div', { class: 'rating-cards' }, ratings.map(([perf, r]) => ratingCard(perf, r)))] : null,
    user.bot && (user.profiles || []).length ? [h('div', { class: 'section-title' }, tr('Уровни и версии')),
      h('div', { class: 'card list' }, user.profiles.map((p) => {
        const best = Object.entries(p.ratings || {}).filter(([, r]) => r.games > 0).sort((a, b) => b[1].games - a[1].games)[0];
        return h('div', { class: 'list-item' }, h('span', { class: 'chip chip-profile' }, tr(p.name)),
          h('div', { class: 'grow' }, h('div', { class: 'sub' }, tr(p.description || ''))),
          h('b', {}, best ? `${best[1].rating}${best[1].provisional ? '?' : ''}` : p.ratingHint ? `≈${p.ratingHint}` : '—'));
      }))] : null,
    h('div', { class: 'section-title' }, `${tr('Партии')}${user.gameCount ? ` · ${user.gameCount}` : ''}`),
    games.length ? h('div', { class: 'card list' }, games.map((g) => gameRow(g, user.name))) :
      h('div', { class: 'card' }, h('p', { class: 'faint' }, tr('Партий пока нет.'))),
    games.length ? h('a', { class: 'btn btn-ghost', href: `/api/users/${encodeURIComponent(user.name)}/games.pgn` }, icon('download'), tr('Все партии в PGN')) : null);
}

export function gameRow(g, me) {
  const asWhite = g.white === me;
  const opp = asWhite ? g.black : g.white;
  const oppRating = asWhite ? g.blackRating : g.whiteRating;
  const diff = asWhite ? g.whiteDiff : g.blackDiff;
  let res = 'none', label = '·';
  if (g.result === '1/2-1/2') { res = 'draw'; label = '½'; }
  else if (g.result === '1-0' || g.result === '0-1') {
    const won = (g.result === '1-0') === asWhite;
    res = won ? 'win' : 'loss';
    label = won ? tr('В') : tr('П');
  }
  if (g.source === 'import') { res = 'none'; label = tr('И'); }
  return h('a', { class: 'list-item', href: g.status === 'started' ? `#/game/${g.id}` : `#/analysis/${g.id}` },
    h('span', { class: 'res ' + res }, label),
    h('div', { class: 'grow' }, h('div', { class: 'title' }, g.source === 'import' ? `${g.white} — ${g.black}` : opp, oppRating ? h('span', { class: 'faint' }, ` ${oppRating}`) : null),
      h('div', { class: 'sub' }, `${g.source === 'import' ? tr('импорт') : tcLabel(g.tc ? { name: g.tc } : null)} · ${g.rated ? tr('рейтинговая') : tr('товарищеская')} · ${timeAgo(g.createdAt)}`)),
    g.analysed ? h('span', { class: 'chip chip-accent' }, tr('разобрана')) : null,
    diff !== null && diff !== undefined ? h('span', { class: 'diff ' + (diff > 0 ? 'up' : diff < 0 ? 'down' : '') }, diff > 0 ? `+${diff}` : String(diff)) : null);
}
