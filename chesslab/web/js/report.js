// "Report": tell the administrators about a player, from a game or from a profile.

import { api } from './net.js';
import { h, segmented, sheet, toast } from './ui.js';
import { tr } from './i18n.js';

const REASONS = [
  ['engine', tr('Помощь движка')],
  ['abuse', tr('Оскорбления в чате')],
  ['unfair', tr('Нечестная игра, сдача партий нарочно')],
  ['other', tr('Другое')],
];
const TEXT_MAX = 500;

// players: names the report can be about (one from a profile or for a player; two for a spectator).
export function reportSheet(players, gameId = null) {
  let user = players[0];
  let reason = null;
  const choice = h('div', { class: 'stack', style: { gap: '6px' } });
  const drawReasons = () => choice.replaceChildren(...REASONS.map(([value, label]) =>
    h('label', { class: 'row', style: { gap: '8px', cursor: 'pointer' } },
      h('input', { type: 'radio', name: 'report-reason', value, checked: reason === value, onchange: () => { reason = value; } }),
      h('span', {}, label))));
  drawReasons();
  const text = h('textarea', { rows: '3', maxlength: String(TEXT_MAX), placeholder: tr('Что случилось? (необязательно)'),
    style: { fontFamily: 'inherit', fontSize: '1rem' } });
  const body = h('div', { class: 'form' },
    players.length > 1 ? h('label', { class: 'field' }, tr('На кого'),
      segmented(players.map((p) => [p, p]), user, (v) => { user = v; })) : null,
    h('p', { class: 'muted', style: { margin: 0 } }, gameId ? tr('Жалоба на игрока в этой партии. Её увидят только администраторы.')
      : tr('Жалобу увидят только администраторы.')),
    choice, text);
  sheet(players.length > 1 ? tr('Пожаловаться') : tr('Пожаловаться на {name}', { name: user }), body, [
    [tr('Отмена'), () => {}, 'secondary'],
    [tr('Отправить'), async () => {
      if (!reason) { toast(tr('Выберите причину'), { kind: 'error' }); return false; }
      try {
        await api('POST', '/api/reports', { user, game: gameId, reason, text: text.value.trim() });
        toast(tr('Спасибо! Администратор посмотрит жалобу.'), { kind: 'success', timeout: 5000 });
        return true;
      } catch (err) {
        toast(err.message, { kind: 'error' });
        return err.status === 409 || err.status === 429;
      }
    }, 'primary'],
  ]);
}
