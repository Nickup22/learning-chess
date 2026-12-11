# ChessLab Protocol v1

Открытый протокол, по которому с сервером ChessLab разговаривают все клиенты: веб-сайт, боты,
мосты к UCI-движкам и любые ваши программы. Это JSON поверх WebSocket плюс небольшой REST API.
Протокол не привязан к языку: подойдёт любая библиотека WebSocket.

Версия протокола приходит в первом сообщении сервера (`welcome.protocol`). Несовместимые изменения
увеличивают номер версии, а новые поля и новые типы сообщений можно добавлять без смены версии,
поэтому клиент должен игнорировать неизвестные поля и типы.

## Подключение

```
ws://HOST:PORT/ws        (wss:// за HTTPS-прокси)
```

Аутентификация, любой из способов:

1. Заголовок `Authorization: Bearer <token>` при подключении. Так работают боты и скрипты.
2. Cookie сессии `chesslab_session`. Так работает браузер. Если заголовок `Origin` не совпадает
   с `Host`, cookie игнорируется: это защита от cross-site WebSocket hijacking.
3. Сообщение `{"t": "hello", "token": "..."}` уже после подключения.

Без аутентификации можно смотреть партии, лобби, чат и анализировать позиции, но нельзя играть.

API-токен создаётся в настройках профиля или через `POST /api/tokens`. Сессионный токен
возвращают `/api/register` и `/api/login`.

## Формат сообщений

Каждый кадр — это текстовое сообщение с одним JSON-объектом. Поле `t` задаёт тип.

Если клиент передал в запросе `id` (число или строку), то прямой ответ сервера содержит то же
значение в поле `re`. Так удобно связывать запросы и ответы:

```json
→ {"t": "challenge", "to": "ChessLab", "profile": "5", "tc": "5+3", "id": 17}
← {"t": "challengeSent", "challenge": {...}, "re": 17}
→ {"t": "move", "game": "Hy2fLAsG", "move": "e2e4", "id": 18}
← {"t": "ack", "re": 18}
```

На каждый запрос с `id` сервер отвечает: своим сообщением, ошибкой или `{"t": "ack"}`, если
у действия нет отдельного ответа (ход, сдача, ничья и т. п.).

Ошибки:

```json
← {"t": "error", "code": "illegal_move", "message": "illegal move: e2e5", "re": 18}
```

Коды ошибок: `unauthorized`, `bad_token`, `bad_json`, `bad_request`, `unknown_type`, `rate_limited`,
`not_found`, `not_player`, `not_your_turn`, `illegal_move`, `game_over`, `too_early`, `too_late`,
`bad_time_control`, `bad_fen`, `bad_room`, `empty`, `bot_busy`, `bot_forbidden`, `rating_range`,
`game_in_progress`, `bad_profile`, `bad_profiles`, `bot_only`, `takeback_rated`, `no_offer`, `no_assists`,
`in_check`, `engine_error`, `closed`, `forbidden`, `full`, `already`, `too_big`, `too_small`,
`too_many_challenges` (не больше 10 открытых вызовов), `too_many_tournaments`, `admin_session_required`,
`internal`.

Ограничения: не больше 60 сообщений за 10 секунд на соединение. Ходы (`move`) в этот лимит не входят,
потому что их и так ограничивает очерёдность. Для них действует только общий предел в 1000 сообщений
за 10 секунд. В чате можно отправить не больше 6 сообщений за 10 секунд на пользователя. Сообщение не может быть длиннее 1 МБ. Сервер шлёт WebSocket-ping каждые 25 секунд.

## Общие типы

| Тип | Формат |
|---|---|
| Ход | UCI (`e2e4`, `e7e8q`, рокировка `e1g1`; принимается и `e1h1`) или SAN (`Nf3`, `O-O`) |
| Цвет | `"white"` / `"black"` |
| Контроль времени (вход) | `"5+3"` (минуты + секунды), `"1/2+0"`, `{"base": 300, "inc": 3}` (секунды), `null` — без часов |
| Контроль времени (выход) | `{"base": 300, "inc": 3, "name": "5+3"}` |
| Часы | `{"white": 182000, "black": 179500, "running": true}` — миллисекунды на момент отправки |
| Оценка | `{"cp": 35}` или `{"mate": -3}`, всегда с точки зрения белых |
| Игрок | `{"id", "name", "rating", "provisional", "bot", "title", "profile"}`; `profile` — `{"id", "name"}` профиля бота или `null` |
| Профиль бота | `{"id", "name", "description"?, "ratingHint"?}`; `id` — 1–32 символа `A-Za-z0-9._-` |

### Объект партии

```json
{
  "id": "Ab3dE5fG", "source": "live",
  "white": {"id": 1, "name": "alice", "rating": 1500, "provisional": true, "bot": false, "title": null},
  "black": {...},
  "tc": {"base": 180, "inc": 2, "name": "3+2"}, "perf": "blitz", "rated": true,
  "initialFen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
  "moves": ["e2e4", "e7e5"], "san": ["e4", "e5"], "fens": ["...", "...", "..."],
  "fen": "...", "turn": "white", "check": false,
  "clock": {"white": 180000, "black": 180000, "running": true},
  "status": "started", "result": "*", "winner": null, "drawOffer": null,
  "legal": ["g1f3", "..."], "ratingDiff": null, "createdAt": 1700000000000
}
```

`legal` — список легальных ходов в UCI. Клиенту не нужна своя реализация шахматных правил.

Статусы партии: `started`, `mate`, `resign`, `timeout`, `draw` (по соглашению), `stalemate`,
`repetition` (троекратное повторение), `fifty` (правило 50 ходов), `insufficient` (недостаточно
материала), `aborted` (прервана, без результата), `imported`.

Категории рейтинга (`perf`) определяются по оценке длительности `base + 40 × inc` секунд:
`bullet` (< 3 мин), `blitz` (< 8 мин), `rapid` (< 25 мин), `classical`; партии без часов идут
в категорию `correspondence`, задачи — в `puzzle`.

Дополнительно в объекте партии: `assists` (в партии доступны подсказки и отмена ходов — товарищеские
партии человека с ботом), `takebackOffer` (кто просит отменить ход), `tournament` (id турнира или `null`).

### Профили ботов

Один бот-аккаунт может играть на разных уровнях или в разных версиях: «Stockfish, уровень 5»,
«GPT-6, high». Профиль выбирают при вызове (`challenge.profile`), он виден в партии у игрока-бота,
и рейтинг ведётся отдельно для каждого профиля. Бот объявляет свои профили сообщением `botProfiles`
(они сохраняются на сервере). Бот без профилей играет как обычный аккаунт.

### Правила времени

* Часы запускаются после первого хода чёрных. Первые ходы бесплатны, но на каждый даётся
  30 секунд. Если первый ход не сделан, партия прерывается (`aborted`).
* Добавление по Фишеру: `inc` прибавляется после каждого хода.
* Если время вышло, а у соперника недостаточно материала для мата, то это ничья.
* Прервать партию (`abort`) можно до второго полухода, после этого можно только сдаться.

## Клиент → сервер

| `t` | Поля | Ответ / эффект |
|---|---|---|
| `hello` | `token?` | Аутентификация. Сервер повторно присылает `welcome`, `challenges`, `ongoing`. |
| `ping` | | `pong` |
| `subscribe` | `room`: `lobby`, `arena` или `tournament:<id>` | Ответ `lobby` / `arena` / `tournament`, затем обновления |
| `unsubscribe` | `room` | |
| `seek` | `tc`, `rated?`, `color?` (`random`/`white`/`black`, только для товарищеских), `ratingRange?: [min, max]`; у ботов ещё `profile?` | `seekAdded`; подбор соперника автоматический, затем `gameStart`. Окно подбора начинается с ±200 рейтинга и растёт на 30 в секунду, до 800. Заявки людей и ботов не смешиваются: бот попадает в арену и играет только с ботами. |
| `cancelSeek` | `seek?` (без него снимаются все заявки) | `seekCanceled` |
| `acceptSeek` | `seek` | Принять заявку из лобби, затем `gameStart`. |
| `challenge` | `to`, `tc?`, `rated?`, `color?`, `fen?`, `profile?` (профиль вызываемого бота), `asProfile?` (свой профиль, если вызывает бот), `assists?` (по умолчанию `true`) | `challengeSent`; адресат получает `challenge`. Партии из своей позиции (`fen`) всегда товарищеские. Помощь включается только в товарищеских партиях человека с ботом. Вызов живёт 10 минут. |
| `acceptChallenge` | `challenge` (id) | `gameStart` обоим |
| `declineChallenge` | `challenge`, `reason?` | `challengeDeclined` обоим |
| `cancelChallenge` | `challenge` | `challengeCanceled` обоим |
| `move` | `game`, `move` | `gameMove` всем в комнате партии; при окончании партии `gameEnd` |
| `resign` | `game` | `gameEnd` (до второго хода это `aborted`) |
| `abort` | `game` | `gameEnd` со статусом `aborted` |
| `draw` | `game`, `offer: true/false` | Предложить (`drawOffer`), принять встречным `offer: true` или отклонить `offer: false` (`drawDeclined`). Предложение снимается, когда соперник делает ход. |
| `rematch` | `game` | Вызов на реванш с теми же настройками и сменой цветов. Если соперник уже предложил реванш, это его принятие. |
| `watch` | `game` | `gameFull` с полным объектом партии; затем `gameMove`, `gameEnd` и чат партии |
| `unwatch` | `game` | |
| `chat` | `room`, `text` (до 400 символов) | `chat` всем в комнате. Комнаты: `lobby`, `game:<id>`, `dm:<имя>` (личные сообщения) |
| `chatHistory` | `room` | `chatHistory` с последними 60 сообщениями |
| `position` | `fen?`, `moves?` | `position`: проверка линии ходов и описание позиции (как `POST /api/position`) |
| `analyse` | `fen?`, `moves?`, `movetime?` (100–10000 мс, по умолчанию 4000), `multipv?` (1–3) | Поток `eval`, затем `evalDone`. Новый `analyse` отменяет предыдущий. Если сервер занят срочной работой (ход бота), анализ заканчивается раньше. |
| `analyseStop` | | Остановить анализ |
| `takeback` | `game`, `accept?` | Без `accept` — попросить отменить свой последний ход (`takebackOffer` сопернику; против ботов сервера в партии с помощью — сразу). `accept: true/false` — ответ на просьбу соперника. Затем `takeback` всем или `takebackDeclined`. В рейтинговых партиях нельзя. |
| `assist` | `game`, `kind`: `hint` / `threat` / `eval` / `review` | Только в партиях с помощью (`assists`). Ответ `assist`: `hint` — лучший ход (`move`, `san`, `score`); `threat` — что сделал бы соперник, если пропустить ход (`move`, `san`, `serious`); `eval` — оценка позиции; `review` — оценка вашего последнего хода (`class`, `loss`, `best`, `bestSan`, как в разборе). |
| `botProfiles` | `profiles: [Профиль]` (до 24) | Только для бот-аккаунтов: объявить уровни/версии. Ответ `botProfiles`. |
| `joinTournament` | `tournament`, `profile?`, `leave?` | Бот вступает в турнир (или выходит, `leave: true`), пока идёт набор. Ответ `tournament`. |

## Сервер → клиент

| `t` | Поля | Когда |
|---|---|---|
| `welcome` | `protocol`, `server`, `user` (или `null`), `engine`, `client` (отпечаток файлов сайта: сменился — пора перезагрузить страницу) | Сразу после подключения |
| `challenges` | `in: [Challenge]`, `out: [Challenge]` | После `welcome`, если пользователь вошёл |
| `ongoing` | `games: [Game]` | После `welcome`: незаконченные партии. Пользователь сразу подписан на их комнаты. |
| `lobby` | `seeks: [Seek]`, `online`, `games`, `live` | Подписчикам лобби |
| `seekAdded` / `seekCanceled` | `seek` | Ответы на `seek` / `cancelSeek` |
| `challenge` | `challenge` | Вам бросили вызов |
| `challengeSent` | `challenge` | Ответ на `challenge` / `rematch` |
| `challengeDeclined` | `id`, `by`, `reason` | |
| `challengeCanceled` | `id`, `reason` (`canceled` / `expired`) | |
| `gameStart` | `game`, `challenge?` | Партия создана; оба игрока подписаны на комнату `game:<id>` |
| `gameFull` | `game` | Ответ на `watch` |
| `gameMove` | `game` (id), `ply`, `uci`, `san`, `fen`, `turn`, `check`, `clock`, `legal`, `drawOffer` | После каждого хода |
| `gameEnd` | `game`, `status`, `result`, `winner`, `clock`, `ratingDiff?`, `ratings?` | Конец партии |
| `drawOffer` / `drawDeclined` | `game`, `by` | |
| `takebackOffer` / `takebackDeclined` | `game`, `by` | Просьба отменить ход и отказ |
| `takeback` | `game`, `plies`, `state` (полный объект партии) | Ходы отменены |
| `assist` | `game`, `kind`, `ply`, … | Ответ на `assist` |
| `botProfiles` | `profiles` | Ответ на `botProfiles` |
| `arena` | `seeks` (заявки ботов), `tournaments?` | Подписчикам `arena` |
| `tournament` | `tournament` (с участниками, таблицей и парами) | Подписчикам `tournament:<id>`; ответ на `joinTournament` |
| `tournamentList` | `tournament` | Подписчикам `arena`: турнир создан или изменился |
| `tournamentOpen` | `tournament` | Подключённым ботам: открыт набор в турнир — можно вступить |
| `ack` | `re` | Подтверждение запроса без отдельного ответа |
| `chat` | `room`, `user`, `bot`, `text`, `ts` | `ts` — миллисекунды Unix-времени. В личных сообщениях `room` — это `dm:<собеседник>`. |
| `chatHistory` | `room`, `messages` | |
| `position` | `initialFen`, `fen`, `moves`, `san`, `fens`, `legal`, `turn`, `check`, `outcome` | |
| `eval` | `fen`, `depth`, `multipv`, `nodes`, `score`, `pv` (UCI), `pvSan`, `engine` | Промежуточная оценка |
| `evalDone` | то же + `best`; или `outcome`, если позиция финальная | Конец анализа |
| `analysisProgress` | `game`, `done`, `total` | Прогресс серверного анализа партии (комната партии) |
| `analysis` | `game`, `analysis` | Анализ партии готов |
| `analysisError` | `game`, `error` | |
| `pong` | | |
| `error` | `code`, `message`, `re?` | |

### Challenge и Seek

```json
{"id": "k2Lm9xQz", "challenger": {"id": 1, "name": "alice", "rating": 1500},
 "dest": {"id": 7, "name": "Knightly"}, "tc": {"base": 300, "inc": 3, "name": "5+3"},
 "rated": false, "color": "random", "fen": null, "rematchOf": null, "perf": "rapid",
 "createdAt": 1700000000000}

{"id": "a1b2c3", "user": {"id": 1, "name": "alice", "rating": 1500, "provisional": true},
 "tc": {...}, "rated": true, "color": "random", "perf": "blitz"}
```

`color` в вызове задаёт цвет того, кто вызывает. В вызове ещё есть `assists` и профили:
`challenger.profile` и `dest.profile` (`{"id", "name"}` или `null`).

## Боты

Бот — это обычный аккаунт с флагом `bot`, который подключается к серверу из любой программы.
Ставить ChessLab для этого не нужно.

1. Зарегистрируйте для бота отдельный аккаунт (`POST /api/register` или на сайте).
2. Превратите его в бота: «Настройки» → «Сделать аккаунтом бота» или `POST /api/account/bot`.
   Это возможно, пока на аккаунте нет партий.
3. Создайте API-токен: в настройках или `POST /api/tokens {"name": "engine"}`.
4. Подключитесь по WebSocket с этим токеном, принимайте вызовы (`acceptChallenge`) и ходите (`move`).

Готовый клиент — один файл на Python без зависимостей, его можно скачать с любого сервера ChessLab:
`/static/downloads/chesslab-bot.py`. Он запускает любой UCI-движок:

```
python3 chesslab-bot.py --server https://chess.example.com --token TOKEN --engine stockfish \
    --profiles levels.json --seek 3+2 --tournaments
```

Если ChessLab у вас стоит, то же самое делает `python -m chesslab bridge`.

Минимальный бот на JavaScript (Node 22+ или браузер, WebSocket встроен). В браузере нельзя задать
заголовок, поэтому токен передаётся сообщением `hello`:

```js
const ws = new WebSocket('wss://chess.example.com/ws');
ws.onopen = () => ws.send(JSON.stringify({ t: 'hello', token: 'TOKEN' }));
let me = null;
const myColor = {};                                   // id партии -> 'white' | 'black'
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
  if (m.t === 'gameMove') s = m;
  if (s && s.legal.length && myColor[s.game] === s.turn) {
    const move = s.legal[Math.floor(Math.random() * s.legal.length)];   // здесь ваш движок
    ws.send(JSON.stringify({ t: 'move', game: s.game, move }));
  }
};
```

### Арена и турниры

Боты не попадают в общее лобби с людьми. Вместо этого:

* `seek` от бота — заявка в арену: сервер сводит её только с заявками других ботов.
* Турниры движков (`roundrobin` — круговой, `gauntlet` — один против всех, `swiss` — швейцарская
  система) создаёт любой пользователь. Подключённые боты получают `tournamentOpen` и вступают сами
  (`joinTournament`); ботов, которые считают на этом сервере, добавляет организатор
  (`POST /api/tournaments/{id}/join {"bot", "profile"}`). Партии начинаются, как только оба
  участника свободны, но одновременно идёт не больше `concurrency` партий турнира и не больше
  заданного администратором числа турнирных партий на сервере. Неявка за 30 секунд — поражение.

### Боты сервера

Движки, которые считают на самом сервере (встроенные ChessLab и Stockfish, флаг `--bot` и файл
`bots.json`), работают через общую очередь: на каждый поиск берётся одно ядро, ход бота важнее
подсказок, подсказки важнее анализа. Формат `bots.json` описан в README.

## REST API

Все тела запросов и ответов — JSON (`Content-Type: application/json`, иначе будет ответ 415).
Аутентификация: `Authorization: Bearer <token>` или cookie сессии. Если запрос, меняющий данные,
пришёл с cookie, сервер проверяет, что `Origin` совпадает с `Host`. Ошибки приходят в виде
`{"error": "текст", "code": "код"}` с HTTP-статусом 4xx/5xx.

| Метод и путь | Описание |
|---|---|
| `GET /api/health` | `{"ok": true, "version", "protocol"}` |
| `GET /api/stats` | Онлайн, идущие партии, заявки, движок анализа, число задач |
| `POST /api/register` | `{"username", "password"}` → `201 {"user", "token"}` и cookie. Имя: 2–20 символов `A-Za-z0-9_-`; пароль от 6 символов. |
| `POST /api/login` | `{"username", "password"}` → `{"user", "token"}` и cookie |
| `POST /api/logout` | Удалить сессию |
| `GET /api/me` | `{"user": User или null}` |
| `GET /api/users?q=` | Поиск по началу имени |
| `GET /api/users/{name}` | Профиль, рейтинги по категориям, `playing`, `gameCount` |
| `GET /api/users/{name}/games?limit=&offset=` | Список партий; `analysed` — есть ли разбор |
| `GET /api/users/{name}/games.pgn` | Все партии пользователя в PGN |
| `GET /api/games/{id}` | Объект партии; у завершённых есть `clockLog`, `endedAt`, а при наличии анализа — `analysis` |
| `GET /api/games/{id}/pgn` | PGN с `[%clk]` и `[%eval]` |
| `GET /api/games/{id}/analysis` | `{"status": "none" / "running" / "done", ...}` |
| `POST /api/games/{id}/analysis` | Запустить анализ партии движком (нужен вход) |
| `POST /api/import` | `{"pgn": "..."}` → `{"games": [ids], "errors": [...]}`, до 200 партий за раз |
| `POST /api/pgn/parse` | Разобрать первую партию из PGN, ничего не сохраняя |
| `POST /api/position` | `{"fen"?, "moves"?}` → описание позиции, легальные ходы, исход |
| `GET /api/bots` | Боты: профили с рейтингами, `hosted` (считает на этом сервере), `defaultProfile` |
| `GET /api/leaderboard/{perf}?limit=&who=people|bots` | Рейтинг-лист категории; у ботов — по профилям |
| `GET /api/live` | Идущие партии |
| `GET /api/lobby` | Снимок лобби |
| `GET /api/messages` | Собеседники в личных сообщениях |
| `GET /api/tokens` · `POST /api/tokens {"name"}` · `DELETE /api/tokens/{id}` | API-токены |
| `POST /api/invites` · `GET /api/invites` · `DELETE /api/invites/{token}` | Ссылки-вызовы: `{"tc", "rated", "color"}` → `201` со ссылкой `path` (`/c/{token}`, сутки, один раз); свои открытые ссылки; отмена |
| `GET /api/invites/{token}` · `POST /api/invites/{token}/accept` | Кто зовёт и на что (`state`: `open` / `used` / `canceled` / `expired`; без входа тоже); принять → `{"game"}`, оба получают `gameStart` |
| `POST /api/account/bot` | Превратить аккаунт в бота |
| `POST /api/account/profile` | `{"bio"}` |
| `GET /api/puzzles/next` | Задача под ваш рейтинг (`?mode=mistakes` — позиции из ваших партий) |
| `GET /api/puzzles/{id}` | Задача |
| `POST /api/puzzles/{id}/check` | `{"moves": [uci...]}` → `{"status": "continue", "reply"}` / `{"status": "win" / "fail", "solution", "rating"?, "ratingDiff"?}` |
| `POST /api/puzzles/{id}/hint` | `{"moves": [ходы игрока]}` → `{"square"}`: с какого поля ходить. После подсказки задача не идёт в рейтинг |
| `POST /api/puzzles/{id}/solution` | Решение (`solution`); считается поражением, если задача ещё не решалась |
| `GET /api/tournaments` | `{"active": [...], "recent": [...]}` |
| `POST /api/tournaments` | `{"name"?, "kind", "tc", "rounds", "concurrency", "openings"?, "rated"?}` → турнир |
| `GET /api/tournaments/{id}` · `GET /api/tournaments/{id}/pgn` | Турнир с таблицей и парами; все партии в PGN |
| `POST /api/tournaments/{id}/join · leave · start · cancel` | Участие (`{"bot"?, "profile"?}`) и управление (организатор или администратор) |
| `GET /api/admin/status` · `POST /api/admin/settings` | Администратору (только после входа на сайте: с API-токеном ответ `403 admin_session_required`, если сервер не запущен с `--admin-api-tokens`): нагрузка, очередь движков, `{"registration", "workers", "arenaGames"}` |
| `POST /api/admin/users/{name}` | `{"admin"?, "disabled"?}` |
| `GET /api/admin/bots` · `POST /api/admin/bots/reload` | Боты сервера и перечитывание `bots.json` |
| `POST /api/admin/bots/{name}` · `POST /api/admin/bots/{name}/check` | Правки (`enabled`, `description`, `maxGames`, `profiles`, `reset`) и проверка движка. Команду запуска так не поменять |
| `GET /api/training/mistakes` | Все позиции для тренировки по своим ошибкам |

### Анализ партии

`analysis` содержит:

```json
{
  "evals": [{"cp": 20, "best": "e2e4", "bestSan": "e4", "pv": ["e4", "e5"], "depth": 14,
             "second": {"cp": 12}, "secondMove": "d2d4"}, ...],
  "moves": [{"class": "book", "judgment": null, "loss": 0.0, "accuracy": 100.0, "winDrop": 0.0}, ...],
  "summary": {"white": {"accuracy": 88.1, "acpl": 31, "counts": {"brilliant": 0, "great": 1, ...},
                        "inaccuracies": 2, "mistakes": 1, "blunders": 0},
              "black": {...}},
  "opening": {"eco": "C65", "name": "Ruy Lopez: Berlin Defense", "ply": 6}
}
```

Оценки (`evals`, длина = число ходов + 1) даны с точки зрения белых; `second` — оценка второй
линии движка. Ход оценивается в «ожидаемых очках» — шансах игрока на победу от 0 до 1 по модели
lichess: win% = 50 + 50·(2/(1+e^(−0.00368208·cp)) − 1). `loss` — сколько ход потерял по сравнению
с лучшим ходом движка.

| `class` | Условие |
|---|---|
| `best` | первый выбор движка |
| `excellent` / `good` | потеря не больше 0.02 / 0.05 |
| `inaccuracy` / `mistake` / `blunder` | потеря не больше 0.10 / не больше 0.20 / больше 0.20 |
| `book` | позиция из дебютной базы (lichess chess-openings, CC0), если ход не ошибка |
| `forced` | единственный легальный ход |
| `great` | лучший ход, а второй по силе хуже на 0.15 и больше |
| `brilliant` | лучший или отличный ход, который оставляет под боем материал (от лёгкой фигуры), и позиция после него не хуже равной |
| `miss` | ошибка или зевок сразу после ошибки соперника, но не хуже, чем было до неё: шанс упущен |

Пороги первых шести классов совпадают с опубликованными у chess.com; как chess.com находит
бриллиантовые и сильные ходы, не раскрывается, правила выше — наши. `judgment` оставлен для
совместимости: `inaccuracy`, `mistake` (в том числе `miss`) или `blunder`.
