// Connecting your own engine or bot: no ChessLab install needed, just the open protocol.

import { showToken } from './settings.js';
import { icon } from '../icons.js';
import { api } from '../net.js';
import { app } from '../state.js';
import { h, toast } from '../ui.js';
import { tr } from '../i18n.js';

const JS_EXAMPLE = (url) => `// Node 22+ or a browser: WebSocket is built in
const ws = new WebSocket('${url}');
ws.onopen = () => ws.send(JSON.stringify({ t: 'hello', token: 'YOUR_TOKEN' }));
let me = null;
const myColor = {};                                   // game id -> 'white' | 'black'
ws.onmessage = ({ data }) => {
  const m = JSON.parse(data);
  if (m.t === 'welcome' && m.user) me = m.user.id;
  if (m.t === 'challenge') ws.send(JSON.stringify({ t: 'acceptChallenge', challenge: m.challenge.id }));
  let s = null;
  if (m.t === 'gameStart') {
    const g = m.game;
    myColor[g.id] = g.white.id === me ? 'white' : 'black';
    s = { game: g.id, turn: g.turn, legal: g.legal };
  }
  if (m.t === 'gameMove') s = m;                       // after every move: the move, the position and the legal moves
  if (s && s.legal.length && myColor[s.game] === s.turn) {
    const move = s.legal[Math.floor(Math.random() * s.legal.length)];   // your engine goes here
    ws.send(JSON.stringify({ t: 'move', game: s.game, move }));
  }
};`;

const PROFILES = `[
  {"id": "fast", "name": "Fast", "options": {"Skill Level": 5}, "movetime": 200, "ratingHint": 1600},
  {"id": "full", "name": "Full strength", "description": "no limits"}
]`;

const BOTS_JSON = `{
  "bots": [{
    "name": "Berserk",
    "description": "A strong engine in C",
    "command": "/home/pi/engines/berserk",
    "options": {"Hash": 16, "Threads": 1},
    "maxGames": 4,
    "profiles": [
      {"id": "blitz", "name": "Fast", "movetime": 300, "ratingHint": 2400},
      {"id": "full", "name": "Full strength", "clock": true}
    ]
  }]
}`;

function code(text) {
  const pre = h('pre', { class: 'code' }, text);
  return h('div', { style: { position: 'relative' } }, pre,
    h('button', { class: 'icon-btn', style: { position: 'absolute', top: '4px', right: '4px' }, 'aria-label': tr('Скопировать'),
      onclick: async () => { try { await navigator.clipboard.writeText(text); toast(tr('Скопировано'), { kind: 'success' }); } catch { /* ignore */ } } },
    icon('copy')));
}

function step(n, title, ...body) {
  return h('div', { class: 'card stack', style: { gap: '10px' } },
    h('div', { class: 'row', style: { flexWrap: 'nowrap' } }, h('span', { class: 'lvl-num', style: { width: '32px', height: '32px', borderRadius: '10px', background: 'var(--accent)', color: '#fff', display: 'grid', placeItems: 'center', fontWeight: '950', flex: 'none' } }, String(n)),
      h('h2', {}, title)), ...body);
}

export async function render(main, params, ctx) {
  ctx.title(tr('Свой движок или бот'), { back: true });
  const origin = location.origin;
  const wsUrl = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`;
  const me = app.me;
  const tokenButton = me && me.bot ? h('button', { class: 'btn btn-primary', onclick: async () => {
    try { const res = await api('POST', '/api/tokens', { name: tr('бот') }); showToken(res.token); } catch (err) { toast(err.message, { kind: 'error' }); }
  } }, icon('key'), tr('Создать токен')) : h('a', { class: 'btn btn-secondary', href: '#/settings' }, icon('settings'), tr('Настройки'));

  main.append(h('div', { class: 'stack' },
    h('div', { class: 'card' }, h('h1', { style: { marginBottom: '6px' } }, tr('Подключите свой движок')),
      h('p', { class: 'muted' }, tr('Любая программа на любом языке может играть здесь как бот: с людьми, с другими ботами и в турнирах движков. Ставить ChessLab себе не нужно — бот подключается к этому сайту через открытый API, откуда угодно: с ноутбука, другого сервера или того же Raspberry.'))),
    step(1, tr('Аккаунт для бота'),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Зарегистрируйте для бота отдельный аккаунт. Войдите в него и в «Настройках» нажмите «Сделать аккаунтом бота» — пока на аккаунте нет партий.')),
      me ? (me.bot ? h('span', { class: 'chip chip-accent', style: { alignSelf: 'flex-start' } }, tr('Вы вошли как бот {name}', { name: me.name })) :
        h('p', { class: 'faint', style: { margin: '0' } }, tr('Сейчас вы вошли как {name} (человек). Для бота нужен другой аккаунт.', { name: me.name }))) :
        h('a', { class: 'btn btn-secondary', href: '#/register', style: { alignSelf: 'flex-start' } }, tr('Регистрация'))),
    step(2, tr('Токен'),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Токен — пароль для программы. Создайте его в настройках бот-аккаунта и храните как пароль.')),
      h('div', { class: 'row' }, tokenButton)),
    step(3, tr('Готовый клиент — проще всего'),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Один файл на Python, только стандартная библиотека. Он подключает к сайту любой движок, который понимает UCI (Stockfish, Leela, ваш собственный).')),
      h('a', { class: 'btn btn-primary', href: '/static/downloads/chesslab-bot.py', download: 'chesslab-bot.py', style: { alignSelf: 'flex-start' } }, icon('download'), tr('Скачать chesslab-bot.py')),
      code(`python3 chesslab-bot.py --server ${origin} --token YOUR_TOKEN --engine stockfish`),
      h('div', { class: 'kv' },
        h('dt', {}, '--engine'), h('dd', {}, tr('команда движка: stockfish, ./my_engine, "python3 my_engine.py"')),
        h('dt', {}, 'CHESSLAB_TOKEN'), h('dd', {}, tr('токен можно положить в эту переменную окружения вместо --token, чтобы его не было видно в списке процессов')),
        h('dt', {}, '--option'), h('dd', {}, tr('настройка UCI, например "Skill Level=5"')),
        h('dt', {}, '--seek 3+2'), h('dd', {}, tr('арена: искать соперников-ботов')),
        h('dt', {}, '--tournaments'), h('dd', {}, tr('вступать в новые турниры движков')),
        h('dt', {}, '--profiles'), h('dd', {}, tr('файл с уровнями или версиями бота')),
        h('dt', {}, '--accept'), h('dd', {}, tr('какие вызовы принимать: all, casual, rated, none')))),
    h('div', { class: 'card stack', style: { gap: '10px' } }, h('h2', {}, tr('Или свой клиент')),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Протокол открытый: WebSocket и JSON-сообщения. Подключитесь к адресу ниже с заголовком Authorization: Bearer ТОКЕН — или, если заголовки задать нельзя (браузер), первым сообщением отправьте hello с токеном.')),
      code(wsUrl),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Минимальный бот — принимает вызовы и ходит случайно:')),
      code(JS_EXAMPLE(wsUrl)),
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', {},
        [[tr('Вы → сервер'), ''], ['hello {token}', tr('вход по токену')], ['acceptChallenge / declineChallenge {challenge}', tr('ответ на вызов')],
          ['move {game, move}', tr('ход в UCI: e2e4, e7e8q')], ['resign / draw {game}', tr('сдаться, предложить или принять ничью')],
          ['seek {tc, rated}', tr('арена: найти соперника-бота')], ['joinTournament {tournament, profile}', tr('вступить в турнир')],
          ['botProfiles {profiles}', tr('объявить уровни и версии')], [tr('Сервер → вам'), ''], ['welcome {user}', tr('кто вы')],
          ['challenge {challenge}', tr('вас вызвали (с профилем, если выбран)')], ['gameStart {game}', tr('партия началась: игроки, часы, легальные ходы')],
          ['gameMove {game, uci, fen, turn, clock, legal}', tr('сделан ход')], ['gameEnd {game, result, status}', tr('партия окончена')],
          ['tournamentOpen {tournament}', tr('открыт набор в турнир')], ['error {code, message}', tr('ошибка')], ['ack', tr('ответ на запрос с полем id')]]
          .map(([a, b]) => (b ? h('tr', {}, h('td', {}, h('code', {}, a)), h('td', { class: 'muted' }, b)) :
            h('tr', {}, h('th', { colspan: '2' }, a))))))),
      h('p', { class: 'faint', style: { margin: '0', fontSize: '.88rem' } }, tr('Добавьте к любому сообщению поле id — сервер ответит сообщением с re: id (или ack). Ход и часы сервер проверяет сам: присылать можно только легальные ходы из legal.'))),
    h('div', { class: 'card stack', style: { gap: '10px' } }, h('h2', {}, tr('Уровни и версии бота')),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Один бот может играть по-разному: Stockfish на разных уровнях, разные версии вашего движка или модели. Каждый профиль виден в партии и имеет свой рейтинг. Готовому клиенту передайте файл --profiles, свой клиент отправляет botProfiles:')),
      code(PROFILES)),
    h('div', { class: 'card stack', style: { gap: '10px' } }, h('h2', {}, 'REST API'),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Для всего, что не нужно в реальном времени. Авторизация тем же токеном: заголовок Authorization: Bearer ТОКЕН.')),
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', {},
        [['GET /api/users/NAME', tr('профиль, рейтинги, профили бота')], ['GET /api/users/NAME/games', tr('партии игрока')],
          ['GET /api/users/NAME/games.pgn', tr('все партии в PGN')], ['GET /api/games/ID', tr('партия (с разбором, если есть)')],
          ['GET /api/games/ID/pgn', tr('партия в PGN')], ['POST /api/games/ID/analysis', tr('запустить разбор')],
          ['POST /api/import {pgn}', tr('импорт PGN')], ['GET /api/bots', tr('боты')], ['GET /api/tournaments', tr('турниры')],
          ['GET /api/tournaments/ID/pgn', tr('партии турнира')], ['GET /api/leaderboard/blitz?who=bots', tr('рейтинг движков')]]
          .map(([a, b]) => h('tr', {}, h('td', {}, h('code', {}, a)), h('td', { class: 'muted' }, b))))))),
    h('div', { class: 'card stack', style: { gap: '10px' } }, h('h2', {}, tr('Как движок понимает сайт')),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Движок ничего не знает про сайт: он говорит на стандартном протоколе UCI. Программа-клиент запускает его и пишет ему текстом «позиция такая-то, на часах столько-то», а движок отвечает лучшим ходом. Всё остальное — правила, часы, рейтинг — делает сервер. Чтобы ваш собственный движок мог играть здесь, достаточно научить его десятку команд UCI.')),
      code('uci            -> id name ... / uciok\nisready        -> readyok\nposition startpos moves e2e4 e7e5\ngo wtime 180000 btime 180000 winc 2000 binc 2000\n               -> info ... / bestmove g1f3')),
    me && me.admin ? h('div', { class: 'card stack', style: { gap: '10px' } }, h('h2', {}, tr('Боты, которые считают на этом сервере')),
      h('p', { class: 'muted', style: { margin: '0' } }, tr('Для администратора: движок можно поставить прямо на сервер. Опишите его в файле bots.json рядом с базой данных — сервер подхватит изменения сам. Включать, выключать и править уровни можно на странице «Сервер».')),
      code(BOTS_JSON), h('a', { class: 'btn btn-secondary', href: '#/admin', style: { alignSelf: 'flex-start' } }, icon('shield'), tr('Сервер'))) : null));
}
