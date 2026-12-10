"""The interface languages: the English and Serbian tables must cover every text the site shows.

The Russian text is the key of each entry. Texts come from the client code (tr('...') and the word
forms passed to plural()) and from the server (error messages, bot and tournament names).
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / 'chesslab'
WEB = ROOT / 'web' / 'js'
LOCALES = WEB / 'locales'
SERVER = ROOT / 'server'

ENTRY = re.compile(r"^  '((?:\\.|[^'\\])*)': '((?:\\.|[^'\\])*)',$")
CYRILLIC = re.compile('[А-Яа-яЁё]')
PLACEHOLDER = re.compile(r'\{\w+\}')
SKELETON = re.compile(r'\{[^{}]*\}')
STRING_LITERAL = re.compile(r"'((?:\\.|[^'\\\n])*)'|\"((?:\\.|[^\"\\\n])*)\"")
TR_CALL = re.compile(r"\btr\(\s*(?:'((?:\\.|[^'\\\n])*)'|\"((?:\\.|[^\"\\\n])*)\")")

# Russian texts that stay Russian on purpose: a language's name in that language.
KEEP_RUSSIAN = {'Русский'}
# Texts the server composes at run time from the keys below; the client sees the whole text.
COMPOSED = {'Stockfish, Skill Level {skill}, глубина {depth}', 'Турнир движков · {KIND_NAMES[kind]}',
            'Турнир движков · Круговой', 'Турнир движков · Один против всех',
            'Турнир движков · Швейцарская система'}


def unescape(text):
    return re.sub(r'\\(.)', lambda m: m.group(1), text)


def literals(text):
    return [unescape(a or b) for a, b in STRING_LITERAL.findall(text)]


def load_locale(name):
    entries = {}
    for line in (LOCALES / f'{name}.js').read_text(encoding='utf8').splitlines():
        if line.startswith('  '):
            match = ENTRY.match(line)
            assert match, f'{name}.js: not an entry: {line!r}'
            entries[unescape(match.group(1))] = unescape(match.group(2))
    return entries


def client_files():
    return [p for p in sorted(WEB.rglob('*.js')) if 'locales' not in p.parts]


def client_keys():
    """The texts the client looks up: tr('...') and the word forms given to plural()."""
    keys = set()
    for path in client_files():
        text = path.read_text(encoding='utf8')
        for a, b in TR_CALL.findall(text):
            keys.add(unescape(a or b))
        for args in re.findall(r'\bplural\(([^)]*)\)', text):
            keys.update(literals(args))
    return keys


def server_messages():
    """Russian texts in the server code: f-strings become templates, fragments of them are skipped."""
    messages, pieces = [], []
    for path in sorted(SERVER.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf8'))
        in_fstring = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                parts = []
                for part in node.values:
                    if isinstance(part, ast.Constant):
                        parts.append(part.value)
                        in_fstring.add(id(part))
                    else:
                        parts.append('{' + ast.unparse(part.value) + '}')
                text = ''.join(parts)
                if CYRILLIC.search(text):
                    messages.append(text)
        docstrings = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                    docstrings.add(id(first.value))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and CYRILLIC.search(node.value)
                    and id(node) not in in_fstring and id(node) not in docstrings):
                pieces.append(node.value)
    # a piece of a longer message (a concatenation) is not a message of its own
    messages.extend(p for p in pieces if not any(p in m for m in messages))
    return messages


def template_keys(keys):
    return [(key, re.compile('^' + '(.+?)'.join(re.escape(part) for part in PLACEHOLDER.split(key)) + '$'))
            for key in keys if PLACEHOLDER.search(key)]


def covered(text, keys, patterns):
    if text in keys or SKELETON.sub('{}', text) in {SKELETON.sub('{}', k) for k in keys}:
        return True
    return any(pattern.match(text) for _, pattern in patterns)


@pytest.fixture(scope='module')
def tables():
    return {'en': load_locale('en'), 'sr': load_locale('sr')}


def test_languages_have_the_same_keys(tables):
    assert set(tables['en']) == set(tables['sr'])


def test_translations_keep_placeholders_and_are_not_russian(tables):
    for name, table in tables.items():
        for key, value in table.items():
            assert value.strip(), f'{name}: empty translation of {key!r}'
            assert set(PLACEHOLDER.findall(key)) == set(PLACEHOLDER.findall(value)), (name, key, value)
            assert not CYRILLIC.search(value), (name, key, value)


def test_every_text_in_the_client_is_translated(tables):
    keys = client_keys()
    missing = sorted(k for k in keys if any(k not in table for table in tables.values()))
    assert not missing, missing


def test_no_client_text_is_left_in_russian_by_accident():
    keys = client_keys()
    stray = []
    for path in client_files():
        for number, line in enumerate(path.read_text(encoding='utf8').splitlines(), 1):
            if line.strip().startswith(('//', '*', '/*')):
                continue
            for literal in literals(line):
                if CYRILLIC.search(literal) and literal not in keys and literal not in KEEP_RUSSIAN:
                    stray.append(f'{path.relative_to(WEB)}:{number}: {literal!r}')
    assert not stray, stray


def test_every_server_message_is_translated(tables):
    keys = set(tables['en'])
    patterns = template_keys(keys)
    missing = [m for m in server_messages()
               if m not in COMPOSED and not covered(m, keys, patterns)]
    assert not missing, missing


def test_files_import_the_translation_helpers_they_use():
    helpers = {'tr', 'plural', 'localeTag', 'lang', 'languageChoice', 'languageSheet', 'setLanguage'}
    problems = []
    for path in client_files():
        if path.name == 'i18n.js':
            continue
        text = path.read_text(encoding='utf8')
        code = re.sub(r'//[^\n]*', '', text)
        imported = set()
        for names, source in re.findall(r"import\s*\{([^}]*)\}\s*from\s*'([^']+)'", text):
            imported.update(n.strip() for n in names.split(',') if n.strip())
            assert (path.parent / source).resolve().exists(), (path, source)
        for name in helpers:
            if re.search(r'(?<![\w.])%s\s*\(' % name, code) and name not in imported \
                    and not re.search(r'function\s+%s\b' % name, text):
                problems.append(f'{path.relative_to(WEB)} uses {name} without importing it')
    assert not problems, problems
