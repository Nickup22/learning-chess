# ChessLab

Своя шахматная платформа и лаборатория для экспериментов с движками: сервер «как chess.com»
с аккаунтами, чатами, вызовами, матчмейкингом, рейтингом Glicko-2, ботами, анализом партий и
тренировкой. Плюс открытый протокол, через который к серверу подключается любой движок или
человек. Всё написано на чистом Python, **без внешних зависимостей**: только стандартная
библиотека (asyncio, sqlite3, hashlib). Клиент — это сайт на ванильном JavaScript без сборки.

> Готовые платформы существуют (lichess — Scala, AGPL, MongoDB/Redis/Elasticsearch и целая
> инфраструктура). ChessLab задуман как своя, маленькая и понятная платформа, которую легко читать,
> менять и использовать как полигон для собственных движков.

## Быстрый старт

Нужен Python 3.11+.

```bash
python -m chesslab serve                 # http://127.0.0.1:8080
python -m chesslab serve --host 0.0.0.0 --port 8000 --db data/chess.sqlite3
```

Откройте сайт, зарегистрируйтесь и сыграйте с ботом. Если в `PATH` есть Stockfish
(`apt install stockfish`), сервер найдёт его сам: появятся боты Stockfish-1…8, а анализ партий
станет сильнее. Без Stockfish анализ делает встроенный движок.

Установка как пакета (необязательно): `pip install .` даёт команду `chesslab`.

## Что умеет

**Игра**
* Регистрация и вход (scrypt, сессии в HttpOnly-cookie, API-токены для программ).
* Лобби с заявками и автоматическим подбором соперника по рейтингу (окно поиска расширяется
  со временем), прямые вызовы с выбором цвета и контроля времени, партии из своей позиции (FEN).
* Часы по Фишеру; категории bullet, blitz, rapid, classical, correspondence.
* Ничья по соглашению, сдача, прерывание партии, реванш; автоматические ничьи по троекратному
  повторению, правилу 50 ходов и при недостаточном материале.
* Рейтинг Glicko-2 по категориям, предварительный рейтинг (`?`) и таблицы лидеров.
* Наблюдение за идущими партиями («Смотреть»), чат лобби, чат партии и личные сообщения.
* Идущие партии сохраняются в SQLite и продолжаются после перезапуска сервера.

**Боты и движки**
* Встроенные боты на собственном движке ChessLab: RandomBot, Pawnling, Knightly, Bishopric,
  Rookie-Pro и ChessLab (от ~400 до ~1700).
* Боты Stockfish-1…8, если Stockfish установлен, и любые UCI-движки через `--bot ИМЯ=КОМАНДА`.
* Мост `chesslab bridge` подключает любой UCI-движок к серверу как бот-аккаунт: локально или
  через интернет.
* Встроенный UCI-движок (`python -m chesslab.engine`): alpha-beta с PVS, таблицей транспозиций,
  null move, LMR, killer/history, quiescence; уровни силы 0–5.
* `chesslab match`: матчи движок против движка с дебютами из PGN/EPD, Elo ± погрешность и LOS.

**Анализ и обучение**
* Анализ партии движком: оценки, лучшие ходы, точность (accuracy), ACPL, неточности, ошибки,
  зевки и график оценки.
* Доска анализа с живой оценкой (до 3 линий), загрузка FEN и PGN.
* Задачи с рейтингом Glicko-2: импорт базы задач lichess (CC0).
* «Работа над ошибками»: после анализа ваши ошибки превращаются в задачи «найдите лучший ход».

**PGN**
* Импорт PGN (до 200 партий за раз), экспорт партии или всех партий игрока в PGN с `[%clk]` и
  `[%eval]`; разбор и нормализация PGN из командной строки.

## Командная строка

```text
python -m chesslab serve     [--host H] [--port P] [--db PATH] [--stockfish auto|none|PATH]
                             [--bot NAME=CMD ...] [--no-builtin-bots] [--analysis-depth N]
                             [--secure-cookies] [--public-url URL] [--closed]
python -m chesslab engine                         # встроенный UCI-движок (stdin/stdout)
python -m chesslab bridge   --token T [--url ws://host:8080/ws] [--engine stockfish|builtin|CMD]
                             [--option NAME=VALUE ...] [--accept all|casual|rated|none]
                             [--max-games N] [--movetime MS] [--challenge USER --tc 3+2 --rated]
python -m chesslab match    ENGINE1 ENGINE2 [--games N] [--tc 10+0.1] [--openings FILE]
                             [--pgn OUT] [--opt1 K=V] [--opt2 K=V] [--seed N]
python -m chesslab perft    [depth] [--fen FEN]
python -m chesslab import-puzzles FILE.csv [--db PATH] [--limit N] [--min-rating R] [--max-rating R]
python -m chesslab pgn      FILE.pgn [-o OUT]     # проверить и нормализовать PGN
```

Флаг `-v` перед подкомандой включает подробный лог.

### Подключить свой движок как бота

1. Зарегистрируйте на сайте отдельный аккаунт, например `MyEngine`.
2. В «Настройках» нажмите «Сделать аккаунтом бота» (это возможно, пока на аккаунте нет партий)
   и создайте API-токен.
3. Запустите мост:

```bash
python -m chesslab bridge --url ws://localhost:8080/ws --token TOKEN --engine ./my_engine
python -m chesslab bridge --token TOKEN --engine stockfish --option "Skill Level=5" --movetime 500
```

Теперь бота можно вызвать с сайта. Мост сам принимает вызовы, играет с учётом часов и
переподключается при обрыве. Свой клиент можно написать на любом языке по
[протоколу](docs/PROTOCOL.md).

Если движок стоит на той же машине, что и сервер, проще объявить его встроенным ботом:
`chesslab serve --bot "Experiment=python my_engine.py"`.

### Задачи lichess

База задач lichess распространяется под лицензией CC0: <https://database.lichess.org/#puzzles>.

```bash
zstd -d lichess_db_puzzle.csv.zst
python -m chesslab import-puzzles lichess_db_puzzle.csv --limit 50000 --db data/chesslab.sqlite3
```

### Развёртывание

Сервер говорит на HTTP/1.1 и WebSocket без TLS. Для доступа из интернета поставьте перед ним
nginx или Caddy с HTTPS (не забудьте проксировать `Upgrade` для `/ws`) и запускайте с
`--secure-cookies --public-url https://chess.example.com`. Флаг `--closed` закрывает регистрацию.
Все данные лежат в одном файле SQLite: для резервной копии хватит `sqlite3 data/chesslab.sqlite3
".backup backup.sqlite3"`.

## Архитектура

```text
chesslab/
  core/board.py      правила: генерация ходов, FEN, SAN/UCI, Zobrist, повторения, perft
  core/pgn.py        чтение и запись PGN (комментарии, NAG, варианты, [%clk], [%eval])
  rating.py          Glicko-2, Elo, статистика матчей, win%/accuracy
  uci.py             асинхронный клиент UCI-движков
  engine/            встроенный движок (search.py) и его UCI-интерфейс (__main__.py)
  net/http.py        HTTP/1.1 сервер: роутер, статика, cookies, CSP
  net/websocket.py   WebSocket (RFC 6455): сервер и клиент
  server/app.py      ChessServer: REST, WebSocket-протокол, игровая логика, таймеры
  server/game.py     партия: ходы, часы, сериализация, PGN
  server/lobby.py    заявки, подбор соперника, вызовы
  server/bots.py     встроенные боты поверх UCI-движков
  server/analysis.py анализ партий, точность, поиск ошибок
  server/puzzles.py  задачи: импорт и проверка решений
  server/db.py       SQLite со схемой и миграциями
  server/auth.py     пароли (scrypt), токены, проверка имён
  server/hub.py      соединения, комнаты, рассылка
  bridge.py          мост «UCI-движок ↔ сервер»
  match.py           матчи движков
  web/               сайт: index.html, js/ (ES-модули), css/
docs/PROTOCOL.md     открытый протокол ChessLab v1
tests/               unittest: правила, PGN, рейтинг, движок, сеть, сервер целиком
```

Сервер — один процесс asyncio. Движки запускаются отдельными процессами по UCI, поэтому
медленный Python-поиск не блокирует сервер. Клиент не содержит шахматной логики: легальные
ходы, SAN и FEN присылает сервер.

## Тесты

```bash
python -m unittest                       # ~95 тестов, несколько секунд
CHESSLAB_SLOW=1 python -m unittest tests.test_board   # + глубокий perft
python -m chesslab perft 5               # 4865609
```

## Дальнейшие планы

* Chess960 и другие варианты; ходы назад (takeback) по согласию.
* SVG-фигуры и темы доски, звуки, премувы.
* Друзья, блокировки, жалобы и модерация; античит на основе анализа.
* Турниры (швейцарка, арена) и командные матчи.
* Дебютная книга и дебютный обозреватель по партиям сервера.
* Генерация задач из партий всех игроков; уроки и тренировка эндшпилей.
* Масштабирование: несколько процессов и шардирование партий; сильнее и быстрее встроенный движок
  (bitboards, NNUE-эксперименты), в том числе на других языках через тот же UCI.

## Лицензия

Пока не выбрана.
