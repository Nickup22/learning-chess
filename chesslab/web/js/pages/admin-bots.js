// Admin: bots that run on this server (built-in, --bot and bots.json).

import { icon } from '../icons.js';
import { api } from '../net.js';
import { avatar, fill, h, sheet, toast, toggle } from '../ui.js';
import { plural, tr } from '../i18n.js';

const SOURCE = { builtin: tr('встроенный'), cli: tr('флаг --bot'), file: 'bots.json' };

export async function renderServerBots(box) {
  let data = await api('GET', '/api/admin/bots').catch(() => null);
  if (!data) return;

  const draw = () => fill(box, h('div', { class: 'card stack' },
    h('div', { class: 'card-head', style: { marginBottom: '0' } }, h('h2', {}, tr('Боты сервера')),
      h('button', { class: 'btn btn-small btn-secondary', onclick: reload }, icon('refresh'), tr('Перечитать файл'))),
    h('p', { class: 'muted', style: { margin: '0' } }, tr('Эти боты считают на этой машине через общую очередь. Новые движки описываются в файле '),
      h('code', {}, data.file), data.fileExists ? '' : tr(' (файла пока нет)'), tr(' — сервер подхватывает изменения сам. Команду запуска с сайта задать нельзя: если украдут пароль администратора, на сервере не должны запускаться чужие программы.')),
    data.error ? h('div', { class: 'chip chip-danger', style: { whiteSpace: 'normal', padding: '8px 12px' } }, tr(data.error)) : null,
    h('div', { class: 'list' }, data.bots.map((b) => h('div', { class: 'list-item' },
      avatar(b.name, { bot: true, size: 'small' }),
      h('div', { class: 'grow' }, h('div', { class: 'title' }, b.name, ' ', h('span', { class: 'chip' }, SOURCE[b.source] || b.source)),
        h('div', { class: 'sub' }, tr('{count} {profiles} · партий сейчас: {active}/{max}', { count: b.profiles.length, profiles: tr(plural(b.profiles.length, 'профиль', 'профиля', 'профилей')), active: b.activeGames, max: b.maxGames }))),
      h('button', { class: 'btn btn-small btn-secondary', onclick: () => edit(b) }, b.enabled ? tr('Настроить') : tr('Выключен')))))));

  async function reload() {
    try { data = await api('POST', '/api/admin/bots/reload', {}); draw(); toast(tr('Файл перечитан'), { kind: 'success' }); }
    catch (err) { toast(err.message, { kind: 'error' }); }
  }

  async function save(name, body) {
    try { data = await api('POST', `/api/admin/bots/${encodeURIComponent(name)}`, body); draw(); return true; }
    catch (err) { toast(err.message, { kind: 'error' }); return false; }
  }

  function edit(b) {
    let enabled = b.enabled;
    const description = h('input', { type: 'text', value: b.description, maxlength: '300' });
    const maxGames = h('input', { type: 'text', inputmode: 'numeric', value: String(b.maxGames) });
    const profiles = h('textarea', { rows: '10', spellcheck: false });
    profiles.value = JSON.stringify(b.profiles, null, 2);
    const checkBox = h('div');
    sheet(b.name, h('div', { class: 'form' },
      h('div', { class: 'kv' }, h('dt', {}, tr('Команда')), h('dd', {}, h('code', {}, b.command)),
        h('dt', {}, tr('Опции')), h('dd', {}, h('code', {}, JSON.stringify(b.options)))),
      h('button', { class: 'btn btn-secondary btn-small', style: { alignSelf: 'flex-start' }, onclick: async () => {
        fill(checkBox, h('span', { class: 'faint' }, tr('Запускаю движок…')));
        const res = await api('POST', `/api/admin/bots/${encodeURIComponent(b.name)}/check`, {}).catch((err) => ({ ok: false, error: err.message }));
        fill(checkBox, res.ok
          ? h('div', { class: 'stack', style: { gap: '4px' } }, h('b', {}, `✓ ${res.name}${res.author ? ' · ' + res.author : ''}`),
            h('small', { class: 'faint' }, tr('Опции UCI: {options}', { options: Object.entries(res.options).map(([k, o]) =>
              `${k}${o.type === 'spin' ? ` (${o.min}…${o.max})` : ''}`).join(', ') })))
          : h('span', { class: 'chip chip-danger', style: { whiteSpace: 'normal' } }, tr('Не запускается: {error}', { error: tr(res.error) })));
      } }, icon('cpu'), tr('Проверить движок')), checkBox,
      toggle(tr('Включён'), enabled, (v) => { enabled = v; }, tr('Выключенный бот пропадает из списка ботов')),
      h('label', { class: 'field' }, tr('Описание'), description),
      h('label', { class: 'field' }, tr('Партий одновременно'), maxGames),
      h('label', { class: 'field' }, tr('Профили (уровни) — JSON'), profiles),
      h('p', { class: 'faint', style: { margin: '0', fontSize: '.82rem' } },
        tr('Поля профиля: id, name, description, ratingHint, options (UCI), movetime (мс), depth, clock (думать по часам), think ([от, до] с паузы перед ходом).'))),
    [[tr('Сбросить правки'), () => save(b.name, { reset: true }), 'ghost'],
      [tr('Сохранить'), () => {
        let parsed;
        try { parsed = JSON.parse(profiles.value); } catch { toast(tr('В профилях ошибка JSON'), { kind: 'error' }); return false; }
        return save(b.name, { enabled, description: description.value, maxGames: Number(maxGames.value) || b.maxGames, profiles: parsed });
      }, 'primary']]);
  }

  draw();
}
