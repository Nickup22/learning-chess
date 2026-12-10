// Leaderboards for people and engines.

import { api } from '../net.js';
import { avatar, fill, h, PERF_NAMES, segmented, spinner } from '../ui.js';
import { plural, tr } from '../i18n.js';

export async function render(main, params, ctx) {
  ctx.title(tr('Рейтинг'), { back: true });
  let perf = localStorage.getItem('chesslab.topPerf') || 'blitz';
  let who = 'people';
  const table = h('div', { class: 'card' });
  const load = async () => {
    fill(table, spinner());
    const rows = await api('GET', `/api/leaderboard/${perf}?who=${who}&limit=100`).catch(() => []);
    fill(table, rows.length ? h('div', { class: 'list' }, rows.map((r, i) => h('a', { class: 'list-item', href: `#/@/${encodeURIComponent(r.name)}` },
      h('b', { style: { width: '28px', textAlign: 'right', color: i < 3 ? 'var(--warn)' : 'var(--text-faint)' } }, String(i + 1)),
      avatar(r.name, { bot: r.bot, size: 'small' }),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, r.title ? h('span', { class: 'title-badge', style: { marginRight: '6px' } }, r.title) : null, r.name,
        r.profile ? h('span', { class: 'chip chip-profile', style: { marginLeft: '6px' } }, tr(r.profile.name)) : null),
      h('div', { class: 'sub' }, tr(plural(r.games, '{games} партия', '{games} партии', '{games} партий'), { games: r.games }))),
      h('b', {}, `${r.rating}${r.provisional ? '?' : ''}`)))) : h('p', { class: 'faint' }, tr('Пока никого: нужны рейтинговые партии.')));
  };
  main.append(h('div', { class: 'stack' },
    segmented([['people', tr('Люди')], ['bots', tr('Движки')]], who, (v) => { who = v; load(); }),
    segmented(['bullet', 'blitz', 'rapid', 'classical', 'puzzle'].map((p) => [p, PERF_NAMES[p]]), perf, (v) => {
      perf = v; localStorage.setItem('chesslab.topPerf', v); load();
    }),
    table));
  load();
}
