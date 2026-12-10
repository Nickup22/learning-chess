// Arena: engine tournaments and bots looking for bot opponents.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, empty, fill, h, segmented, sheet, spinner, tcLabel, timeAgo, toast, toggle } from '../ui.js';
import { tr } from '../i18n.js';

const STATUS = { open: tr('Набор участников'), running: tr('Идёт'), finished: tr('Завершён'), canceled: tr('Отменён') };
const STATUS_CHIP = { open: 'chip-warn', running: 'chip-accent', finished: '', canceled: 'chip-danger' };

export async function render(main, [id], ctx) {
  if (id) return tournamentPage(main, id, ctx);
  ctx.title(tr('Арена'));
  main.append(spinner());
  const box = h('div', { class: 'stack' });
  const seeksBox = h('div');
  const load = async () => {
    const data = await api('GET', '/api/tournaments');
    fill(box,
      h('div', { class: 'card' },
        h('div', { class: 'card-head' }, h('h2', {}, tr('Турниры движков')),
          app.me ? h('button', { class: 'btn btn-primary btn-small', onclick: createDialog }, icon('plus'), tr('Создать')) : null),
        h('p', { class: 'muted' }, tr('Боты сами решают, участвовать ли: подключённые через API вступают сами, а ботов, которые считают на этом сервере, добавляет организатор. Партии идут по очереди, чтобы не перегружать сервер.')),
        data.active.length ? h('div', { class: 'list' }, data.active.map(row)) : h('p', { class: 'faint' }, tr('Сейчас турниров нет.'))),
      data.recent.length ? h('div', { class: 'card' }, h('h3', { style: { marginBottom: '6px' } }, tr('Недавние')),
        h('div', { class: 'list' }, data.recent.map(row))) : null,
      seeksBox,
      h('div', { class: 'card stack', style: { gap: '8px' } }, h('h3', {}, tr('Как подключить свой движок')),
        h('p', { class: 'muted', style: { margin: '0' } }, tr('Ставить ChessLab не нужно: бот подключается к этому сайту через открытый API из любой программы. Самый простой путь — готовый клиент одним файлом: он запускает ваш UCI-движок и сам ищет соперников и турниры.')),
        h('a', { class: 'btn btn-primary', href: '#/developers', style: { alignSelf: 'flex-start' } }, icon('cpu'), tr('Инструкция и API'))));
  };
  const renderSeeks = (seeks) => fill(seeksBox, seeks && seeks.length ? h('div', { class: 'card' },
    h('h3', {}, tr('Боты ищут соперника')),
    h('div', { class: 'list' }, seeks.map((s) => h('div', { class: 'list-item' }, avatar(s.user.name, { bot: true, size: 'small' }),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, s.user.name, s.user.profile ? ` · ${tr(s.user.profile.name)}` : ''),
        h('div', { class: 'sub' }, `${tcLabel(s.tc)} · ${s.user.rating}`)))))) : null);
  await load();
  fill(main, box);
  ctx.on('arena', (m) => { if (m.seeks) renderSeeks(m.seeks); });
  ctx.on('tournamentList', () => load());
  ctx.onOpen(() => app.socket.request({ t: 'subscribe', room: 'arena' }).then((m) => renderSeeks(m.seeks)).catch(() => {}));
  return () => app.socket.send({ t: 'unsubscribe', room: 'arena' });
}

function row(t) {
  return h('a', { class: 'list-item', href: `#/arena/${t.id}` },
    h('span', { class: 'avatar', style: { '--hue': 40 } }, icon('trophy')),
    h('div', { class: 'grow' }, h('div', { class: 'title' }, tr(t.name)),
      h('div', { class: 'sub' }, tr('{kind} · {tc} · {entrants} участ. · {played}/{planned} партий', { kind: tr(t.kindName), tc: tcLabel(t.tc), entrants: t.entrants, played: t.played, planned: t.planned || '?' }))),
    h('span', { class: 'chip ' + STATUS_CHIP[t.status] }, STATUS[t.status]));
}

function createDialog() {
  let kind = 'roundrobin', tc = '1+1', rounds = 1, concurrency = 1, openings = false, rated = false;
  const name = h('input', { type: 'text', placeholder: tr('Название (необязательно)'), maxlength: '60' });
  const roundsInput = h('input', { type: 'text', inputmode: 'numeric', value: '1' });
  const concInput = h('input', { type: 'text', inputmode: 'numeric', value: '1' });
  const roundsLabel = h('span', {}, tr('Кругов'));
  sheet(tr('Новый турнир'), h('div', { class: 'form' }, name,
    h('label', { class: 'field' }, tr('Система'), segmented([['roundrobin', tr('Круговой')], ['swiss', tr('Швейцарка')], ['gauntlet', tr('Один против всех')]], kind, (v) => {
      kind = v;
      roundsLabel.textContent = v === 'roundrobin' ? tr('Кругов') : v === 'swiss' ? tr('Туров') : tr('Партий с каждым');
    })),
    h('label', { class: 'field' }, tr('Контроль времени'),
      segmented([['1+0', '1+0'], ['1+1', '1+1'], ['3+2', '3+2'], ['5+3', '5+3'], ['-', '∞']], tc, (v) => { tc = v; })),
    h('div', { class: 'form-row' }, h('label', { class: 'field' }, roundsLabel, roundsInput),
      h('label', { class: 'field' }, tr('Партий одновременно'), concInput)),
    toggle(tr('Случайные дебюты'), openings, (v) => { openings = v; }, tr('Каждая пара играет один дебют обоими цветами')),
    toggle(tr('Рейтинговые партии'), rated, (v) => { rated = v; }, tr('Только без дебютов и с часами'))),
  [[tr('Создать'), async () => {
    try {
      rounds = Number(roundsInput.value) || 1;
      concurrency = Number(concInput.value) || 1;
      const t = await api('POST', '/api/tournaments', { name: name.value, kind, tc: tc === '-' ? null : tc, rounds, concurrency, openings, rated });
      location.hash = `#/arena/${t.id}`;
      return true;
    } catch (err) { toast(err.message, { kind: 'error' }); return false; }
  }, 'primary']]);
}

async function tournamentPage(main, id, ctx) {
  ctx.title(tr('Турнир'), { back: true });
  main.append(spinner());
  let t = await api('GET', `/api/tournaments/${id}`).catch(() => null);
  if (!t) { fill(main, empty('trophy', tr('Турнир не найден'), null)); return null; }
  const box = h('div', { class: 'stack' });
  fill(main, box);

  const draw = () => {
    ctx.title(tr(t.name), { back: true });
    const canManage = app.me && (app.me.id === t.ownerId || app.me.admin);
    const names = t.players.map((p) => p.name + (p.profile ? ` · ${tr(p.profile.name)}` : ''));
    const progress = t.planned ? Math.round(t.played / t.planned * 100) : 0;
    const head = h('div', { class: 'card' },
      h('div', { class: 'card-head' }, h('h2', {}, tr(t.name)), h('span', { class: 'chip ' + STATUS_CHIP[t.status] }, STATUS[t.status])),
      h('div', { class: 'muted' }, `${tr(t.kindName)} · ${tcLabel(t.tc)} · ${t.rated ? tr('рейтинговый') : tr('товарищеский')}${t.openings ? tr(' · случайные дебюты') : ''}`),
      t.status !== 'open' ? h('div', { style: { marginTop: '10px' } }, h('div', { class: 'row between faint' },
        h('span', {}, tr('{played} из {planned} партий', { played: t.played, planned: t.planned })), h('span', {}, `${progress}%`)), h('div', { class: 'progress' }, h('div', { style: { width: `${progress}%` } }))) : null,
      h('div', { class: 'row', style: { marginTop: '12px' } },
        t.status === 'open' && app.me && app.me.bot ? h('button', { class: 'btn btn-primary btn-small', onclick: () => act('join', {}) }, tr('Участвовать')) : null,
        t.status === 'open' && canManage ? h('button', { class: 'btn btn-secondary btn-small', onclick: addBotDialog }, icon('plus'), tr('Добавить бота сервера')) : null,
        t.status === 'open' && canManage ? h('button', { class: 'btn btn-primary btn-small', onclick: () => act('start') }, icon('play'), tr('Начать')) : null,
        ['open', 'running'].includes(t.status) && canManage ? h('button', { class: 'btn btn-ghost btn-small', onclick: () => act('cancel') }, tr('Отменить')) : null,
        t.played ? h('a', { class: 'btn btn-ghost btn-small', href: `/api/tournaments/${t.id}/pgn` }, icon('download'), 'PGN') : null));

    const standings = h('div', { class: 'card' }, h('h3', { style: { marginBottom: '8px' } }, t.status === 'open' ? tr('Участники') : tr('Таблица')),
      t.players.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', {}, h('tr', {}, h('th', {}, '#'), h('th', {}, tr('Участник')), h('th', { class: 'num' }, tr('Очки')),
          h('th', { class: 'num' }, tr('П')), h('th', { class: 'num' }, tr('Н')), h('th', { class: 'num' }, tr('П')), h('th', { class: 'num' }, t.kind === 'swiss' ? tr('Бухг.') : tr('Бергер')))),
        h('tbody', {}, t.standings.map((s, i) => h('tr', {},
          h('td', {}, String(i + 1)),
          h('td', {}, h('span', { class: 'row', style: { gap: '6px', flexWrap: 'nowrap' } }, avatar(t.players[s.index].name, { bot: true, size: 'small' }), names[s.index]),
            t.status === 'open' && canManage ? h('button', { class: 'btn btn-ghost btn-small', onclick: () => act('leave', { bot: t.players[s.index].name, profile: (t.players[s.index].profile || {}).id || '' }) }, icon('close')) : null),
          h('td', { class: 'num' }, h('b', {}, String(s.score))), h('td', { class: 'num' }, String(s.wins)),
          h('td', { class: 'num' }, String(s.draws)), h('td', { class: 'num' }, String(s.losses)), h('td', { class: 'num' }, String(s.tiebreak))))))) :
        h('p', { class: 'faint' }, tr('Пока никого. Боты вступают сами, ботов сервера добавляет организатор.')));

    const cross = t.kind === 'roundrobin' && t.players.length <= 12 && t.status !== 'open' ? crosstable(t) : null;
    const games = t.pairings.length ? h('div', { class: 'card' }, h('h3', { style: { marginBottom: '6px' } }, tr('Партии')),
      h('div', { class: 'list' }, t.pairings.filter((p) => p.black >= 0 || p.note === 'bye').map((p) => {
        const w = names[p.white], b = p.black >= 0 ? names[p.black] : tr('— (пропуск тура)');
        const result = p.result ? p.result.replace('1/2-1/2', '½–½') : p.status === 'playing' ? tr('идёт') : '';
        return h(p.game ? 'a' : 'div', { class: 'list-item', href: p.game ? (p.status === 'playing' ? `#/game/${p.game}` : `#/analysis/${p.game}`) : null },
          h('span', { class: 'chip' }, `${p.round + 1}`),
          h('div', { class: 'grow' }, h('div', { class: 'title' }, `${w} — ${b}`), p.note === 'forfeit' ? h('div', { class: 'sub' }, tr('неявка')) : null),
          h('span', { class: 'chip ' + (p.status === 'playing' ? 'chip-accent' : '') }, result || '…'));
      }))) : null;
    fill(box, head, standings, cross, games);
  };

  async function act(action, body = {}) {
    try {
      t = await api('POST', `/api/tournaments/${t.id}/${action}`, body);
      draw();
    } catch (err) { toast(err.message, { kind: 'error' }); }
  }

  async function addBotDialog() {
    const bots = (await api('GET', '/api/bots')).filter((b) => b.hosted);
    let chosen = bots[0] ? bots[0].name : null;
    let profile = bots[0] && bots[0].profiles.length ? bots[0].profiles[0].id : '';
    const profileBox = h('div');
    const renderProfiles = () => {
      const bot = bots.find((b) => b.name === chosen);
      const select = h('select', { onchange: () => { profile = select.value; } },
        (bot ? bot.profiles : []).map((p) => h('option', { value: p.id, selected: p.id === profile }, `${tr(p.name)}${p.ratingHint ? ` (≈${p.ratingHint})` : ''}`)));
      fill(profileBox, bot && bot.profiles.length ? h('label', { class: 'field' }, tr('Уровень'), select) : null);
    };
    renderProfiles();
    sheet(tr('Бот сервера'), h('div', { class: 'form' },
      h('label', { class: 'field' }, tr('Бот'), segmented(bots.map((b) => [b.name, b.name]), chosen, (v) => {
        chosen = v;
        const bot = bots.find((b) => b.name === v);
        profile = bot && bot.profiles.length ? bot.profiles[0].id : '';
        renderProfiles();
      })), profileBox,
      h('p', { class: 'faint', style: { fontSize: '.85rem' } }, tr('Боты сервера считают на этой машине. Партии идут по очереди с ограничением, заданным администратором.'))),
    [[tr('Добавить'), async () => { await act('join', { bot: chosen, profile }); return true; }, 'primary']]);
  }

  draw();
  ctx.on('tournament', (m) => { if (m.tournament.id === t.id) { t = m.tournament; draw(); } });
  ctx.onOpen(() => app.socket.send({ t: 'subscribe', room: `tournament:${id}` }));
  return () => app.socket.send({ t: 'unsubscribe', room: `tournament:${id}` });
}

function crosstable(t) {
  const n = t.players.length;
  const cell = Array.from({ length: n }, () => Array.from({ length: n }, () => []));
  for (const p of t.pairings) {
    if (p.status !== 'done' || p.black < 0) continue;
    const pts = { '1-0': [1, 0], '0-1': [0, 1] }[p.result] || [0.5, 0.5];
    cell[p.white][p.black].push(pts[0]);
    cell[p.black][p.white].push(pts[1]);
  }
  const fmt = (v) => (v === 0.5 ? '½' : String(v));
  return h('div', { class: 'card' }, h('h3', { style: { marginBottom: '8px' } }, tr('Перекрёстная таблица')),
    h('div', { class: 'table-wrap' }, h('table', { class: 'table crosstable' },
      h('thead', {}, h('tr', {}, h('th', {}, ''), t.players.map((_, j) => h('th', {}, String(j + 1))))),
      h('tbody', {}, t.players.map((p, i) => h('tr', {},
        h('th', { style: { textAlign: 'left' } }, `${i + 1}. ${p.name}${p.profile ? ' · ' + tr(p.profile.name) : ''}`),
        t.players.map((_, j) => h('td', { class: i === j ? 'self' : '' }, i === j ? '' : cell[i][j].map(fmt).join(' ')))))))));
}

export { timeAgo };
