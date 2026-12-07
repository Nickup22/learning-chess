// Live games right now.

import { miniBoard } from '../board.js';
import { api } from '../net.js';
import { empty, fill, h, spinner, tcLabel } from '../ui.js';

export async function render(main, params, ctx) {
  ctx.title('Смотреть', { back: true });
  main.append(spinner());
  const grid = h('div', { class: 'tv-grid' });
  const load = async () => {
    const live = await api('GET', '/api/live').catch(() => []);
    fill(main, live.length ? grid : empty('tv', 'Сейчас никто не играет', 'Сыграйте сами — партия появится здесь.',
      h('a', { class: 'btn btn-primary', href: '#/' }, 'Играть')));
    fill(grid, live.map((g) => h('a', { class: 'tv-item', href: `#/game/${g.id}` },
      h('div', { class: 'names' }, h('span', {}, g.black.name + (g.black.profile ? ` · ${g.black.profile.name}` : '')), h('span', {}, g.black.rating || '')),
      miniBoard(g.fen, { lastMove: g.lastMove }),
      h('div', { class: 'names' }, h('span', {}, g.white.name + (g.white.profile ? ` · ${g.white.profile.name}` : '')), h('span', {}, g.white.rating || '')),
      h('div', { class: 'faint' }, `${tcLabel(g.tc)} · ход ${Math.floor(g.ply / 2) + 1}`))));
  };
  await load();
  const timer = setInterval(load, 4000);
  return () => clearInterval(timer);
}
