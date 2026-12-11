// Challenge links: make one, send it to a friend, list and cancel your open ones.
// The friend's side is pages/invite.js (the address /c/<token> lands there).

import { api } from './net.js';
import { h, sheet, tcLabel, toast } from './ui.js';
import { localeTag, tr } from './i18n.js';

export function linkUrl(link) {
  return `${location.origin}${link.path}`;
}

export function describeLink(link) {
  const kind = link.rated ? tr('рейтинговая') : tr('товарищеская');
  return `${link.tc ? tcLabel(link.tc) : tr('без часов')} · ${kind}`;
}

export function untilText(link) {
  return new Date(link.expiresAt).toLocaleString(localeTag(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

export async function createLink({ tc, rated, color = 'random' }) {
  return api('POST', '/api/invites', { tc: tc === '-' ? null : tc, rated, color });
}

export async function openLinks() {
  return api('GET', '/api/invites');
}

export async function cancelLink(link) {
  return api('DELETE', `/api/invites/${link.token}`);
}

// Send the link the way the device can: the share menu, else the clipboard, else a sheet to copy from.
// Browsers allow both only right after a tap, which a slow network can use up: the sheet's own buttons
// then get a fresh tap.
export async function shareLink(link) {
  const url = linkUrl(link);
  const text = tr('Сыграем в шахматы? {what}', { what: describeLink(link) });
  if (navigator.share) {
    try { await navigator.share({ title: 'ChessLab', text, url }); return; } catch (err) { if (err && err.name === 'AbortError') return; }
  }
  try {
    await navigator.clipboard.writeText(`${text}\n${url}`);
    toast(tr('Ссылка скопирована, отправьте её другу'), { kind: 'success' });
  } catch {
    const box = h('input', { type: 'text', readonly: true, value: url, style: { width: '100%' } });
    box.addEventListener('focus', () => box.select());
    const buttons = [[tr('Скопировать'), async () => {
      try {
        await navigator.clipboard.writeText(`${text}\n${url}`);
        toast(tr('Ссылка скопирована, отправьте её другу'), { kind: 'success' });
        return true;
      } catch {
        box.focus();
        return false;
      }
    }, navigator.share ? 'secondary' : 'primary']];
    if (navigator.share) {
      buttons.push([tr('Отправить'), async () => {
        try { await navigator.share({ title: 'ChessLab', text, url }); return true; } catch { return false; }
      }, 'primary']);
    }
    sheet(tr('Ссылка для друга'), h('div', { class: 'stack' },
      h('p', { class: 'muted' }, tr('Скопируйте ссылку и отправьте её другу: по ней сразу начнётся партия с вами.')), box), buttons);
  }
}
