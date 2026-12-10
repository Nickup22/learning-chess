"""Server-hosted bots described in a JSON file (default: data/bots.json next to the database).

    {
      "bots": [
        {
          "name": "Berserk",
          "description": "Сильный движок на C",
          "command": "/home/pi/engines/berserk",
          "options": {"Hash": 16, "Threads": 1},
          "maxGames": 8,
          "profiles": [
            {"id": "blitz", "name": "Быстрый", "movetime": 300, "ratingHint": 2400},
            {"id": "full", "name": "Полная сила", "clock": true}
          ]
        }
      ]
    }

Commands come only from this file on the server. The admin page can switch bots on and
off and edit their descriptions and profiles, but never what program runs: whoever
steals an admin password must not be able to start programs on the machine.
"""

from __future__ import annotations

import json
import os
import re

from .bots import MAX_PROFILES, PROFILE_ID, BotProfile, BotSpec
from .engines import EngineSpec

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,19}$")
OPTION_VALUE = (str, int, float, bool)
# UCI options that point the engine at files: "Debug Log File" makes Stockfish create or truncate any
# file the server may write, EvalFile/SyzygyPath/BookFile make it read arbitrary paths. They are fine in
# bots.json, which only someone with access to the machine can edit, but not from the admin page.
FILE_OPTION = re.compile(r"file|path|dir|log|book|syzygy|tablebase|egtb|weights|network", re.IGNORECASE)
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class BotConfigError(ValueError):
    pass


def _options(value, where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, OPTION_VALUE)
                                              for k, v in value.items()):
        raise BotConfigError(f"{where}: options должны быть объектом {{\"имя\": значение}}")
    return dict(value)


def _int(value, where: str, lo: int, hi: int) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise BotConfigError(f"{where}: ожидалось целое от {lo} до {hi}")
    return value


def parse_profile(item, where: str) -> BotProfile:
    if not isinstance(item, dict):
        raise BotConfigError(f"{where}: профиль должен быть объектом")
    pid = item.get("id")
    if not isinstance(pid, str) or not PROFILE_ID.match(pid):
        raise BotConfigError(f"{where}: id профиля — латиница, цифры, «.», «_», «-», до 32 символов")
    name = item.get("name") or pid
    if not isinstance(name, str):
        raise BotConfigError(f"{where}: name должен быть строкой")
    movetime = _int(item.get("movetime"), f"{where}.movetime", 10, 600_000)
    depth = _int(item.get("depth"), f"{where}.depth", 1, 99)
    clock = bool(item.get("clock", movetime is None and depth is None))
    think = item.get("think", [0.3, 0.9])
    if (not isinstance(think, list) or len(think) != 2 or not all(isinstance(x, (int, float)) for x in think)
            or not 0 <= think[0] <= think[1] <= 10):
        raise BotConfigError(f"{where}.think: [от, до] в секундах")
    return BotProfile(pid, name.strip()[:40], str(item.get("description", ""))[:200],
                      _int(item.get("ratingHint"), f"{where}.ratingHint", 1, 4000),
                      _options(item.get("options"), where), movetime=movetime, depth=depth, use_clock=clock,
                      think=(float(think[0]), float(think[1])))


def parse_profiles(items, where: str) -> list[BotProfile]:
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_PROFILES:
        raise BotConfigError(f"{where}: нужен список из 1–{MAX_PROFILES} профилей")
    profiles = [parse_profile(p, f"{where}[{i}]") for i, p in enumerate(items)]
    ids = [p.id for p in profiles]
    if len(set(ids)) != len(ids):
        raise BotConfigError(f"{where}: id профилей повторяются")
    return profiles


def parse_bot(item, index: int) -> BotSpec:
    where = f"bots[{index}]"
    if not isinstance(item, dict):
        raise BotConfigError(f"{where}: бот должен быть объектом")
    name = item.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        raise BotConfigError(f"{where}: имя — 2–20 латинских букв, цифр, «_» или «-»")
    command = item.get("command")
    if isinstance(command, str) and command.strip():
        command_value = command
    elif isinstance(command, list) and command and all(isinstance(c, str) for c in command):
        command_value = list(command)
    else:
        raise BotConfigError(f"{where}: command — путь к движку (строка или список аргументов)")
    profiles = parse_profiles(item["profiles"], f"{where}.profiles") if "profiles" in item else [
        BotProfile("default", "Обычный", use_clock=True, think=(0.0, 0.0))]
    return BotSpec(name, str(item.get("description") or f"UCI-движок {name}")[:300],
                   EngineSpec.of(name, command_value, _options(item.get("options"), where)), profiles,
                   max_games=_int(item.get("maxGames"), f"{where}.maxGames", 1, 64) or 8, source="file",
                   enabled=bool(item.get("enabled", True)))


def load_file(path: str) -> list[BotSpec]:
    """Bots from the file; [] when it does not exist. Raises BotConfigError on a bad file."""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise BotConfigError(f"{path}: {exc}") from None
    bots = data.get("bots", []) if isinstance(data, dict) else data
    if not isinstance(bots, list):
        raise BotConfigError(f"{path}: ожидался объект {{\"bots\": [...]}}")
    specs = [parse_bot(item, i) for i, item in enumerate(bots)]
    names = [s.username.lower() for s in specs]
    if len(set(names)) != len(names):
        raise BotConfigError(f"{path}: имена ботов повторяются")
    return specs


def profile_json(p: BotProfile) -> dict:
    data = {"id": p.id, "name": p.name}
    if p.description:
        data["description"] = p.description
    if p.rating_hint:
        data["ratingHint"] = p.rating_hint
    if p.options:
        data["options"] = p.options
    if p.movetime is not None:
        data["movetime"] = p.movetime
    if p.depth is not None:
        data["depth"] = p.depth
    data["clock"] = p.use_clock
    data["think"] = list(p.think)
    return data


def check_admin_options(profiles) -> None:
    """Engine options in profiles edited on the admin page: no file or path options, no control characters."""
    for i, item in enumerate(profiles or []):
        options = item.get("options") if isinstance(item, dict) else None
        if not isinstance(options, dict):
            continue
        for name, value in options.items():
            if not isinstance(name, str) or CONTROL.search(name) or CONTROL.search(str(value)):
                raise BotConfigError(f"profiles[{i}].options: управляющие символы в опциях запрещены")
            if FILE_OPTION.search(name):
                raise BotConfigError(f"profiles[{i}].options: опцию «{name}» (файлы и пути) можно задать "
                                     "только в файле ботов на сервере")


def apply_override(spec: BotSpec, override: dict) -> None:
    """Admin edits (stored in the database): enabled, description, maxGames, profiles."""
    if "enabled" in override:
        spec.enabled = bool(override["enabled"])
    if isinstance(override.get("description"), str):
        spec.description = override["description"][:300]
    if isinstance(override.get("maxGames"), int):
        spec.max_games = max(1, min(64, override["maxGames"]))
    if "profiles" in override:
        check_admin_options(override["profiles"])   # also for edits stored before this check existed
        spec.profiles = parse_profiles(override["profiles"], "profiles")


def validate_override(body: dict) -> dict:
    """Check an admin edit; returns the part to store. Commands and engine options are not editable."""
    if not isinstance(body, dict):
        raise BotConfigError("ожидался объект")
    if "command" in body or "options" in body:
        raise BotConfigError("команду и опции запуска движка меняют только в файле на сервере")
    clean = {}
    if "enabled" in body:
        clean["enabled"] = bool(body["enabled"])
    if "description" in body:
        if not isinstance(body["description"], str):
            raise BotConfigError("description должен быть строкой")
        clean["description"] = body["description"][:300]
    if "maxGames" in body:
        clean["maxGames"] = _int(body["maxGames"], "maxGames", 1, 64)
    if "profiles" in body:
        parse_profiles(body["profiles"], "profiles")
        check_admin_options(body["profiles"])
        clean["profiles"] = body["profiles"]
    return clean


def spec_json(spec: BotSpec, active_games: int = 0) -> dict:
    command = spec.engine.command
    return {"name": spec.username, "description": spec.description, "source": spec.source,
            "enabled": spec.enabled, "command": " ".join(command),
            "options": spec.engine.options, "maxGames": spec.max_games, "activeGames": active_games,
            "profiles": [profile_json(p) for p in spec.profiles]}
