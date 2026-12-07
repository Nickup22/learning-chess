// Server administration: load of the Raspberry, engine queue, server bots, registration, moderation.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, confirmSheet, empty, fill, h, segmented, sheet, spinner, toast, toggle } from '../ui.js';
import { renderServerBots } from './admin-bots.js';

const MB = 1024 * 1024;

function stat(ic, label, value, sub = null, bar = null) {
  return h('div', { class: 'stat' }, h('div', { class: 'stat-label' }, icon(ic), label), h('div', { class: 'stat-value' }, value),
    sub ? h('div', { class: 'stat-sub' }, sub) : null,
    bar !== null ? h('div', { class: 'bar ' + (bar > 0.85 ? 'hot' : bar > 0.6 ? 'warn' : '') }, h('div', { style: { width: `${Math.min(100, bar * 100)}%` } })) : null);
}

function uptime(s) {
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} д ${hh} ч` : hh ? `${hh} ч ${m} мин` : `${m} мин`;
}

export async function render(main, params, ctx) {
  ctx.title('Сервер', { back: true });
  if (!app.me || !app.me.admin) {
    main.append(empty('shield', 'Только для администратора', 'Администратором становится первый зарегистрированный аккаунт.'));
    return;
  }
  main.append(spinner());
  const statsBox = h('div', { class: 'stat-grid' });
  const queueBox = h('div');
  const controls = h('div', { class: 'stack' });
  const botsBox = h('div', { class: 'stack' });
  let status = null;

  const renderStatus = () => {
    const s = status, sys = s.system, e = s.engines;
    const load = sys.load ? sys.load[0] : null;
    const memUsed = sys.memTotal && sys.memAvailable ? sys.memTotal - sys.memAvailable : null;
    fill(statsBox,
      stat('cpu', 'Нагрузка CPU', load !== null ? `${load}` : '—', `${sys.cpus} ядра · 1/5/15 мин: ${(sys.load || []).join(' / ')}`, load !== null ? load / sys.cpus : null),
      stat('thermo', 'Температура', sys.temperature !== null ? `${sys.temperature}°` : '—', sys.temperature > 75 ? 'горячо — нужен кулер?' : null,
        sys.temperature !== null ? (sys.temperature - 30) / 55 : null),
      stat('memory', 'Память', memUsed !== null ? `${Math.round(memUsed / MB)} МБ` : '—',
        sys.memTotal ? `из ${Math.round(sys.memTotal / MB)} МБ · сервер ${Math.round((sys.rss || 0) / MB)} МБ` : null, memUsed && sys.memTotal ? memUsed / sys.memTotal : null),
      stat('bolt', 'Движки', `${e.busy} / ${e.slots}`, `процессов: ${e.processes} · в очереди: ${Object.values(e.queued).reduce((a, b) => a + b, 0)}`, e.busy / e.slots),
      stat('tab-play', 'Партии', String(s.games), `с ботами сервера: ${s.botGames} · турнирных: ${s.arenaRunning}`),
      stat('users', 'Онлайн', String(s.online), `соединений: ${s.connections}`),
      stat('analysis', 'Разборы', String(s.reviewsRunning), `в очереди: ${s.reviewQueue}`),
      stat('tab-puzzle', 'Задачи', String(s.puzzles)),
      stat('clock', 'Работает', uptime(s.uptime), `ChessLab ${s.version} · база ${Math.round((sys.dbSize || 0) / MB)} МБ`));
    const running = e.running || [];
    fill(queueBox, running.length ? h('div', { class: 'card' }, h('h3', { style: { marginBottom: '6px' } }, 'Сейчас считают движки'),
      h('div', { class: 'list' }, running.map((j) => h('div', { class: 'list-item' }, h('span', { class: 'chip' }, j.kind),
        h('div', { class: 'grow title' }, j.label), h('span', { class: 'faint' }, `${j.seconds} с`))))) : null);
  };

  const renderControls = () => {
    const s = status;
    const cpus = s.system.cpus || 4;
    fill(controls, h('div', { class: 'card stack' }, h('h2', {}, 'Настройки'),
      s.registrationLocked ? h('p', { class: 'faint' }, 'Регистрация закрыта флагом --closed при запуске.') :
        toggle('Регистрация открыта', s.registration, (v) => save({ registration: v }), 'Новые люди могут создавать аккаунты'),
      h('label', { class: 'field' }, 'Ядер для движков',
        segmented(Array.from({ length: cpus }, (_, i) => [i + 1, String(i + 1)]), s.engines.slots, (v) => save({ workers: v }))),
      h('p', { class: 'faint', style: { margin: '0', fontSize: '.85rem' } }, 'Сколько поисков движков идёт одновременно. На Raspberry Pi 5 оставьте одно ядро самому серверу.'),
      h('label', { class: 'field' }, 'Турнирных партий одновременно',
        segmented([[0, 'пауза'], [1, '1'], [2, '2'], [3, '3'], [4, '4'], [6, '6']], s.arenaGames, (v) => save({ arenaGames: v })))),
    h('div', { class: 'card stack' }, h('h2', {}, 'Пользователи'), userSearch()),
    h('div', { class: 'card stack' }, h('h2', {}, 'База задач'),
      h('p', { class: 'muted', style: { margin: '0' } }, `Сейчас задач: ${s.puzzles}. База задач lichess распространяется свободно (CC0). Загрузите её на сервере:`),
      h('pre', { class: 'code' }, 'wget https://database.lichess.org/lichess_db_puzzle.csv.zst\nzstd -d lichess_db_puzzle.csv.zst\npython3 -m chesslab import-puzzles lichess_db_puzzle.csv --limit 50000 --db data/chesslab.sqlite3')));
  };

  async function save(body) {
    try {
      status = await api('POST', '/api/admin/settings', body);
      renderStatus();
      renderControls();
    } catch (err) { toast(err.message, { kind: 'error' }); }
  }

  function userSearch() {
    const input = h('input', { type: 'search', placeholder: 'Имя пользователя' });
    const box = h('div', { class: 'list' });
    input.addEventListener('input', async () => {
      const q = input.value.trim();
      if (!q) { box.replaceChildren(); return; }
      const users = await api('GET', `/api/users?q=${encodeURIComponent(q)}`).catch(() => []);
      fill(box, users.map((u) => h('div', { class: 'list-item' }, avatar(u.name, { bot: u.bot, size: 'small' }),
        h('div', { class: 'grow title' }, u.name), u.builtin ? h('span', { class: 'chip' }, 'бот сервера') :
          h('button', { class: 'btn btn-small btn-secondary', onclick: () => moderate(u) }, 'Права'))));
    });
    return h('div', { class: 'stack', style: { gap: '6px' } }, input, box);
  }

  function moderate(u) {
    sheet(u.name, h('p', { class: 'muted' }, 'Администратор видит эту страницу и меняет настройки сервера. Заблокированный не может войти, его токены удаляются.'), [
      ['Сделать админом', () => setUser(u, { admin: true }), 'secondary'],
      ['Снять админа', () => setUser(u, { admin: false }), 'secondary'],
      ['Заблокировать', async () => {
        if (!(await confirmSheet(`Заблокировать ${u.name}?`, 'Все его сессии и токены будут удалены.', 'Заблокировать'))) return false;
        return setUser(u, { disabled: true });
      }, 'danger'],
      ['Разблокировать', () => setUser(u, { disabled: false }), 'secondary'],
    ]);
  }

  async function setUser(u, body) {
    try {
      const res = await api('POST', `/api/admin/users/${encodeURIComponent(u.name)}`, body);
      toast(`${res.name}: ${res.disabled ? 'заблокирован' : 'активен'}${res.admin ? ', администратор' : ''}`, { kind: 'success' });
      return true;
    } catch (err) { toast(err.message, { kind: 'error' }); return false; }
  }

  status = await api('GET', '/api/admin/status');
  fill(main, h('div', { class: 'stack' }, statsBox, queueBox, botsBox, controls));
  renderStatus();
  renderControls();
  renderServerBots(botsBox);
  const timer = setInterval(async () => {
    try { status = await api('GET', '/api/admin/status'); renderStatus(); } catch { /* ignore */ }
  }, 4000);
  return () => clearInterval(timer);
}
