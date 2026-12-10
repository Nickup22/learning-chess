// Interface language: English (the default), Serbian (Latin script) and Russian.
//
// The code holds the Russian texts and wraps each one in tr(). The Russian text is the key: tr()
// returns it unchanged in Russian, and the tables in locales/ give the translation of every key.
// A text with no translation shows in Russian. Texts from the server (error messages, bot and
// tournament names) are keys too, so the same tables translate them. A key may contain {placeholders}:
// a server text with values in it (say "в турнире не больше 64 участников") is matched to its key.
//
// The language is the one the user picked on this device; without a choice it is the first language
// of the system that the site has, and English otherwise. Picking another language reloads the page:
// pages are drawn once with their texts already filled in, so a reload changes all of them at once.

import en from './locales/en.js';
import sr from './locales/sr.js';

export const LANGUAGES = [
  ['en', 'English'],
  ['sr', 'Srpski'],
  ['ru', 'Русский'],
];

const TABLES = { en: new Map(Object.entries(en)), sr: new Map(Object.entries(sr)) };
const TAGS = { en: 'en-GB', sr: 'sr-Latn-RS', ru: 'ru-RU' };   // for dates and numbers
const STORAGE_KEY = 'chesslab.lang';

function known(code) {
  return LANGUAGES.some(([c]) => c === code);
}

function stored() {
  try {
    const code = localStorage.getItem(STORAGE_KEY);
    return known(code) ? code : null;
  } catch {
    return null;
  }
}

function fromSystem() {
  const tags = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language];
  for (const tag of tags || []) {
    const code = String(tag || '').toLowerCase().split('-')[0];
    if (known(code)) return code;
  }
  return 'en';
}

let current = stored() || fromSystem();

export function lang() {
  return current;
}

// The locale for dates and numbers (toLocaleDateString and Intl).
export function localeTag() {
  return TAGS[current];
}

// Keeps the choice and reloads, so that every text is drawn again in the new language.
export function setLanguage(code) {
  if (!known(code) || code === current) return;
  try {
    localStorage.setItem(STORAGE_KEY, code);
  } catch {
    // No storage (private mode): the choice does not survive the reload.
  }
  location.reload();
}

// The language attribute of the page, for screen readers. Serbian here is the Latin script.
export function applyDocumentLanguage() {
  document.documentElement.lang = current === 'sr' ? 'sr-Latn' : current;
}

// The text in the current language. {name} placeholders are filled from params.
export function tr(text, params) {
  if (current !== 'ru') {
    const table = TABLES[current];
    if (table.has(text)) return fill(table.get(text), params);
    const matched = matchPattern(current, text);
    if (matched !== null) return matched;
  }
  return fill(text, params);
}

// The word form for a count: English has one and many, Russian and Serbian have one, few and many.
// Pass the Russian forms and translate the result: tr(plural(n, 'партия', 'партии', 'партий')).
export function plural(n, one, few, many) {
  if (current === 'en') return n === 1 ? one : many;
  const m10 = n % 10;
  const m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 10 || m100 >= 20)) return few;
  return many;
}

function fill(text, params) {
  if (!params) return String(text);
  return String(text).replace(/\{(\w+)\}/g, (whole, name) => (name in params ? String(params[name]) : whole));
}

// The keys that have placeholders, as regular expressions, built once per language.
const patterns = new Map();

function patternsOf(code) {
  if (!patterns.has(code)) {
    const list = [];
    for (const key of TABLES[code].keys()) {
      const names = [...key.matchAll(/\{(\w+)\}/g)].map((m) => m[1]);
      if (!names.length) continue;
      const source = key.split(/\{\w+\}/).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('(.+?)');
      list.push({ key, names, re: new RegExp(`^${source}$`) });
    }
    list.sort((a, b) => b.key.length - a.key.length);   // the longest key first: the most specific match wins
    patterns.set(code, list);
  }
  return patterns.get(code);
}

function matchPattern(code, text) {
  for (const { key, names, re } of patternsOf(code)) {
    const m = re.exec(text);
    if (!m) continue;
    const params = {};
    names.forEach((name, i) => { params[name] = m[i + 1]; });
    return fill(TABLES[code].get(key), params);
  }
  return null;
}
