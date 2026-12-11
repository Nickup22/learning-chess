// Server administration: load of the Raspberry, engine queue, server bots, registration, moderation.

import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { avatar, confirmSheet, empty, fill, h, segmented, sheet, spinner, timeAgo, toast, toggle } from '../ui.js';
import { adminTabs, fmtBytes, fmtTime } from './admin-common.js';
import { renderServerBots } from './admin-bots.js';
import { tr } from '../i18n.js';

const MB = 1024 * 1024;

function stat(ic, label, value, sub = null, bar = null) {
  return h('div', { class: 'stat' }, h('div', { class: 'stat-label' }, icon(ic), label), h('div', { class: 'stat-value' }, value),
    sub ? h('div', { class: 'stat-sub' }, sub) : null,
    bar !== null ? h('div', { class: 'bar ' + (bar > 0.85 ? 'hot' : bar > 0.6 ? 'warn' : '') }, h('div', { style: { width: `${Math.min(100, bar * 100)}%` } })) : null);
}

// Off-site backups (deploy/backups.py writes the status, the server passes it on).
function backupStat(b) {
  if (!b || !b.enabled) return stat('upload', tr('Резервные копии'), tr('выключены'), tr('база не копируется в облако'));
  const limit = b.limitBytes || 10e9;
  return stat('upload', tr('Резервные копии'), fmtBytes(b.bytes),
    tr('из {limit} · выгрузка: {time}', { limit: fmtBytes(limit), time: b.lastUpload ? timeAgo(b.lastUpload) : '—' }),
    b.bytes !== null && b.bytes !== undefined ? b.bytes / limit : null);
}

function backupNotice(b) {
  const card = (chip, kind, text, command) => h('div', { class: 'card stack' },
    h('h3', {}, tr('Резервные копии'), ' ', h('span', { class: `chip ${kind}` }, chip)),
    h('p', { class: 'muted', style: { margin: '0' } }, text),
    command ? h('pre', { class: 'code' }, command) : null,
    b && b.checkedAt ? h('p', { class: 'faint', style: { margin: '0', fontSize: '.85rem' } }, tr('Проверено: {time}', { time: fmtTime(b.checkedAt) })) : null);
  if (!b || !b.enabled) {
    return card(tr('выключены'), 'chip-warn', tr('База не копируется в облако. Как включить — в README, раздел «Резервные копии». Коротко, на сервере:'),
      'sudo python3 deploy/install.py backup-setup');
  }
  const sizes = { used: fmtBytes(b.bytes), limit: fmtBytes(b.limitBytes), stop: fmtBytes(b.stopBytes) };
  if (b.level === 'warn') {
    return card(tr('много'), 'chip-warn', tr('В облаке уже {used} из {limit}. На {stop} копирование остановится само, чтобы не выйти за лимит. Загляните в бакет в панели Cloudflare.', sizes));
  }
  if (b.level === 'stop') {
    return card(tr('остановлены'), 'chip-danger', tr('Копирование остановлено: в облаке {used}, лимит {limit}. Удалите старые копии в панели Cloudflare и включите копирование на сервере:', sizes),
      'sudo python3 deploy/install.py backup-on');
  }
  if (b.level === 'error') {
    return card(tr('ошибка'), 'chip-danger', tr('Копирование не работает: {error}', { error: b.error || b.recentError || '—' }),
      'sudo python3 deploy/install.py status');
  }
  if (b.level === 'stale') {
    return card(tr('нет проверки'), 'chip-warn', tr('Размер облака не проверялся больше трёх часов: проверка на сервере не запускается.'),
      'systemctl status chesslab-backup-guard.timer');
  }
  if (b.recentError) {
    return card(tr('была ошибка'), 'chip-warn', tr('За последний час была ошибка, копирование продолжается: {error}', { error: b.recentError }));
  }
  return null;
}

function uptime(s) {
  const d = Math.floor(s / 86400), hh = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? tr('{d} д {hh} ч', { d, hh }) : hh ? tr('{hh} ч {m} мин', { hh, m }) : tr('{m} мин', { m });
}

export async function render(main, params, ctx) {
  ctx.title(tr('Сервер'), { back: true });
  if (!app.me || !app.me.admin) {
    main.append(empty('shield', tr('Только для администратора'), tr('Администратором становится первый зарегистрированный аккаунт.')));
    return;
  }
  main.append(spinner());
  const statsBox = h('div', { class: 'stat-grid' });
  const queueBox = h('div');
  const backupBox = h('div');
  const controls = h('div', { class: 'stack' });
  const botsBox = h('div', { class: 'stack' });
  let status = null;

  const renderStatus = () => {
    const s = status, sys = s.system, e = s.engines;
    const load = sys.load ? sys.load[0] : null;
    const memUsed = sys.memTotal && sys.memAvailable ? sys.memTotal - sys.memAvailable : null;
    fill(statsBox,
      stat('cpu', tr('Нагрузка CPU'), load !== null ? `${load}` : '—', tr('{cpus} ядра · 1/5/15 мин: {load}', { cpus: sys.cpus, load: (sys.load || []).join(' / ') }), load !== null ? load / sys.cpus : null),
      stat('thermo', tr('Температура'), sys.temperature !== null ? `${sys.temperature}°` : '—', sys.temperature > 75 ? tr('горячо — нужен кулер?') : null,
        sys.temperature !== null ? (sys.temperature - 30) / 55 : null),
      stat('memory', tr('Память'), memUsed !== null ? tr('{n} МБ', { n: Math.round(memUsed / MB) }) : '—',
        sys.memTotal ? tr('из {total} МБ · сервер {server} МБ', { total: Math.round(sys.memTotal / MB), server: Math.round((sys.rss || 0) / MB) }) : null, memUsed && sys.memTotal ? memUsed / sys.memTotal : null),
      stat('bolt', tr('Движки'), `${e.busy} / ${e.slots}`, tr('процессов: {processes} · в очереди: {queued}', { processes: e.processes, queued: Object.values(e.queued).reduce((a, b) => a + b, 0) }), e.busy / e.slots),
      stat('tab-play', tr('Партии'), String(s.games), tr('с ботами сервера: {botGames} · турнирных: {arenaRunning}', { botGames: s.botGames, arenaRunning: s.arenaRunning })),
      stat('users', tr('Онлайн'), String(s.online), tr('соединений: {connections}', { connections: s.connections })),
      stat('analysis', tr('Разборы'), String(s.reviewsRunning), tr('в очереди: {reviewQueue}', { reviewQueue: s.reviewQueue })),
      stat('tab-puzzle', tr('Задачи'), String(s.puzzles)),
      stat('clock', tr('Работает'), uptime(s.uptime), tr('ChessLab {version} · база {db} МБ', { version: s.version, db: Math.round((sys.dbSize || 0) / MB) })),
      backupStat(s.backup));
    fill(backupBox, backupNotice(s.backup));
    const running = e.running || [];
    fill(queueBox, running.length ? h('div', { class: 'card' }, h('h3', { style: { marginBottom: '6px' } }, tr('Сейчас считают движки')),
      h('div', { class: 'list' }, running.map((j) => h('div', { class: 'list-item' }, h('span', { class: 'chip' }, j.kind),
        h('div', { class: 'grow title' }, tr(j.label)), h('span', { class: 'faint' }, tr('{seconds} с', { seconds: j.seconds })))))) : null);
  };

  const renderControls = () => {
    const s = status;
    const cpus = s.system.cpus || 4;
    fill(controls, h('div', { class: 'card stack' }, h('h2', {}, tr('Настройки')),
      s.registrationLocked ? h('p', { class: 'faint' }, tr('Регистрация закрыта флагом --closed при запуске.')) :
        toggle(tr('Регистрация открыта'), s.registration, (v) => save({ registration: v }), tr('Новые люди могут создавать аккаунты')),
      h('label', { class: 'field' }, tr('Ядер для движков'),
        segmented(Array.from({ length: cpus }, (_, i) => [i + 1, String(i + 1)]), s.engines.slots, (v) => save({ workers: v }))),
      h('p', { class: 'faint', style: { margin: '0', fontSize: '.85rem' } }, tr('Сколько поисков движков идёт одновременно. На Raspberry Pi 5 оставьте одно ядро самому серверу.')),
      h('label', { class: 'field' }, tr('Турнирных партий одновременно'),
        segmented([[0, tr('пауза')], [1, '1'], [2, '2'], [3, '3'], [4, '4'], [6, '6']], s.arenaGames, (v) => save({ arenaGames: v })))),
    h('div', { class: 'card stack' }, h('h2', {}, tr('Пользователи')), userSearch()),
    h('div', { class: 'card stack' }, h('h2', {}, tr('База задач')),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Сейчас задач: {puzzles}. База задач lichess распространяется свободно (CC0). Загрузите её на сервере:', { puzzles: s.puzzles })),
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
    const input = h('input', { type: 'search', placeholder: tr('Имя пользователя') });
    const box = h('div', { class: 'list' });
    input.addEventListener('input', async () => {
      const q = input.value.trim();
      if (!q) { box.replaceChildren(); return; }
      const users = await api('GET', `/api/users?q=${encodeURIComponent(q)}`).catch(() => []);
      fill(box, users.map((u) => h('div', { class: 'list-item' }, avatar(u.name, { bot: u.bot, size: 'small' }),
        h('div', { class: 'grow title' }, u.name), u.builtin ? h('span', { class: 'chip' }, tr('бот сервера')) :
          h('button', { class: 'btn btn-small btn-secondary', onclick: () => moderate(u) }, tr('Права')))));
    });
    return h('div', { class: 'stack', style: { gap: '6px' } }, input, box);
  }

  function moderate(u) {
    sheet(u.name, h('p', { class: 'muted' }, tr('Администратор видит эту страницу и меняет настройки сервера. Заблокированный не может войти, его токены удаляются.')), [
      [tr('Сделать админом'), () => setUser(u, { admin: true }), 'secondary'],
      [tr('Снять админа'), () => setUser(u, { admin: false }), 'secondary'],
      [tr('Заблокировать'), async () => {
        if (!(await confirmSheet(tr('Заблокировать {name}?', { name: u.name }), tr('Все его сессии и токены будут удалены.'), tr('Заблокировать')))) return false;
        return setUser(u, { disabled: true });
      }, 'danger'],
      [tr('Разблокировать'), () => setUser(u, { disabled: false }), 'secondary'],
    ]);
  }

  async function setUser(u, body) {
    try {
      const res = await api('POST', `/api/admin/users/${encodeURIComponent(u.name)}`, body);
      toast(`${res.name}: ${res.disabled ? tr('заблокирован') : tr('активен')}${res.admin ? tr(', администратор') : ''}`, { kind: 'success' });
      return true;
    } catch (err) { toast(err.message, { kind: 'error' }); return false; }
  }

  status = await api('GET', '/api/admin/status');
  fill(main, adminTabs(), h('div', { class: 'stack' }, statsBox, backupBox, queueBox, botsBox, controls));
  renderStatus();
  renderControls();
  renderServerBots(botsBox);
  const timer = setInterval(async () => {
    try { status = await api('GET', '/api/admin/status'); renderStatus(); } catch { /* ignore */ }
  }, 4000);
  return () => clearInterval(timer);
}
