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
→ {"t": "challenge", "to": "Knightly", "tc": "5+3", "id": 17}
← {"t": "challengeSent", "challenge": {...}, "re": 17}
```

Ошибки:

```json
← {"t": "error", "code": "illegal_move", "message": "illegal move: e2e5", "re": 18}
```

Коды ошибок: `unauthorized`, `bad_token`, `bad_json`, `bad_request`, `unknown_type`, `rate_limited`,
`not_found`, `not_player`, `not_your_turn`, `illegal_move`, `game_over`, `too_early`, `too_late`,
`bad_time_control`, `bad_fen`, `bad_room`, `empty`, `bot_busy`, `bot_forbidden`, `rating_range`,
`game_in_progress`, `internal`.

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
| Игрок | `{"id", "name", "rating", "provisional", "bot", "title"}` |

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
| `subscribe` | `room: "lobby"` | Ответ `lobby`, затем рассылка `lobby` при изменениях (не чаще раза в секунду). |
| `unsubscribe` | `room` | |
| `seek` | `tc`, `rated?`, `color?` (`random`/`white`/`black`, только для товарищеских), `ratingRange?: [min, max]` | `seekAdded`; подбор соперника автоматический, затем `gameStart`. Окно подбора начинается с ±200 рейтинга и растёт на 30 в секунду, до 800. |
| `cancelSeek` | `seek?` (без него снимаются все заявки) | `seekCanceled` |
| `acceptSeek` | `seek` | Принять заявку из лобби, затем `gameStart`. |
| `challenge` | `to`, `tc?`, `rated?`, `color?`, `fen?` | `challengeSent`; адресат получает `challenge`. Партии из своей позиции (`fen`) всегда товарищеские. Вызов живёт 10 минут. |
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
| `analyse` | `fen?`, `moves?`, `movetime?` (100–30000 мс, по умолчанию 4000), `multipv?` (1–3) | Поток `eval`, затем `evalDone`. Новый `analyse` отменяет предыдущий. |
| `analyseStop` | | Остановить анализ |

## Сервер → клиент

| `t` | Поля | Когда |
|---|---|---|
| `welcome` | `protocol`, `server`, `user` (или `null`), `engine` | Сразу после подключения |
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

`color` в вызове задаёт цвет того, кто вызывает.

## Боты

Бот — это обычный аккаунт с флагом `bot`. Чтобы его сделать:

1. Зарегистрируйте аккаунт (`POST /api/register`).
2. Превратите его в бота: `POST /api/account/bot`. Это возможно, пока на аккаунте нет партий.
3. Создайте API-токен: `POST /api/tokens {"name": "engine"}`.
4. Подключитесь по WebSocket с этим токеном, принимайте вызовы (`acceptChallenge`) и ходите (`move`).

Ботам нельзя создавать и принимать заявки в общем лобби, но можно бросать и принимать вызовы.

Готовый мост для любого UCI-движка входит в поставку: `python -m chesslab bridge`. Минимальный
бот на Python с любой библиотекой WebSocket выглядит так (здесь используется клиент из ChessLab):

```python
import asyncio, random
from chesslab.net.websocket import connect

async def main():
    ws = await connect("ws://localhost:8080/ws", {"Authorization": "Bearer TOKEN"})
    me, my_color = None, {}                      # game id -> "white" / "black"
    while (msg := await ws.recv_json()) is not None:
        t, state = msg["t"], None
        if t == "welcome":
            me = msg["user"]["id"]
        elif t == "challenge":
            await ws.send_json({"t": "acceptChallenge", "challenge": msg["challenge"]["id"]})
        elif t == "gameStart":
            game = msg["game"]
            my_color[game["id"]] = "white" if game["white"]["id"] == me else "black"
            state = {"game": game["id"], "turn": game["turn"], "legal": game["legal"]}
        elif t == "gameMove":
            state = msg
        if state and state["legal"] and my_color.get(state["game"]) == state["turn"]:
            move = random.choice(state["legal"])  # подключите сюда свой движок
            await ws.send_json({"t": "move", "game": state["game"], "move": move})

asyncio.run(main())
```

Аккуратная реализация с часами, `ongoing` после переподключения, реваншами и пулом движков
есть в `chesslab/bridge.py`.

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
| `GET /api/users/{name}/games?limit=&offset=` | Список партий |
| `GET /api/users/{name}/games.pgn` | Все партии пользователя в PGN |
| `GET /api/games/{id}` | Объект партии; у завершённых есть `clockLog`, `endedAt`, а при наличии анализа — `analysis` |
| `GET /api/games/{id}/pgn` | PGN с `[%clk]` и `[%eval]` |
| `GET /api/games/{id}/analysis` | `{"status": "none" / "running" / "done", ...}` |
| `POST /api/games/{id}/analysis` | Запустить анализ партии движком (нужен вход) |
| `POST /api/import` | `{"pgn": "..."}` → `{"games": [ids], "errors": [...]}`, до 200 партий за раз |
| `POST /api/pgn/parse` | Разобрать первую партию из PGN, ничего не сохраняя |
| `POST /api/position` | `{"fen"?, "moves"?}` → описание позиции, легальные ходы, исход |
| `GET /api/bots` | Боты с рейтингами и ориентировочной силой (`ratingHint`) |
| `GET /api/leaderboard/{perf}?limit=` | Рейтинг-лист категории |
| `GET /api/live` | Идущие партии |
| `GET /api/lobby` | Снимок лобби |
| `GET /api/messages` | Собеседники в личных сообщениях |
| `GET /api/tokens` · `POST /api/tokens {"name"}` · `DELETE /api/tokens/{id}` | API-токены |
| `POST /api/account/bot` | Превратить аккаунт в бота |
| `POST /api/account/profile` | `{"bio"}` |
| `GET /api/puzzles/next` | Задача под ваш рейтинг (`?mode=mistakes` — позиции из ваших партий) |
| `GET /api/puzzles/{id}` | Задача |
| `POST /api/puzzles/{id}/check` | `{"moves": [uci...]}` → `{"status": "continue", "reply"}` / `{"status": "win" / "fail", "solution", "rating"?, "ratingDiff"?}` |
| `GET /api/training/mistakes` | Все позиции для тренировки по своим ошибкам |

### Анализ партии

`analysis` содержит:

```json
{
  "evals": [{"cp": 20, "best": "e2e4", "bestSan": "e4", "pv": ["e4", "e5"], "depth": 14}, ...],
  "moves": [{"judgment": null | "inaccuracy" | "mistake" | "blunder", "accuracy": 97.3, "winDrop": 1.2}, ...],
  "summary": {"white": {"accuracy": 88.1, "acpl": 31, "inaccuracies": 2, "mistakes": 1, "blunders": 0},
              "black": {...}}
}
```

Оценки (`evals`, длина = число ходов + 1) даны с точки зрения белых. Модель «процента победы» и
точности такая же, как у lichess: win% = 50 + 50·(2/(1+e^(−0.00368208·cp)) − 1). Ход считается
неточностью, ошибкой или зевком, если win% игрока падает на 5, 10 или 15 пунктов соответственно
(и ход не совпал с лучшим ходом движка).
