// ChessLab's icon set: 24x24 strokes drawn for this project.

const P = {
  play: '<path d="M9 4.5h6M10 4.5c-.6 3 .5 4.8 2 5.5 1.5-.7 2.6-2.5 2-5.5"/><path d="M9.5 10h5l1.5 7h-8z"/><path d="M6.5 20.5h11v-3.5h-11z"/>',
  puzzle: '<path d="M5 9h3.5a2 2 0 1 1 4 0H16v3.5a2 2 0 1 1 0 4V20H5z"/><path d="M5 9V5h11v4"/>',
  analysis: '<path d="M4 19V5"/><path d="M4 19h16"/><path d="M7 15l3.5-4.5 3 3L19 7"/><circle cx="19" cy="7" r="1"/>',
  trophy: '<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4"/><path d="M12 13v4M8.5 20h7M10 17h4"/>',
  more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  user: '<circle cx="12" cy="8.5" r="3.5"/><path d="M5 20c.8-3.6 3.6-5.5 7-5.5s6.2 1.9 7 5.5"/>',
  users: '<circle cx="9" cy="9" r="3"/><path d="M3.5 19c.6-3 2.8-4.6 5.5-4.6s4.9 1.6 5.5 4.6"/><path d="M15.5 6.3a3 3 0 0 1 0 5.4M17 14.6c2 .5 3.2 2 3.6 4.4"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9M4 12h3M11 12h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/><circle cx="9" cy="12" r="2"/>',
  bot: '<rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 8V5"/><circle cx="12" cy="4" r="1"/><circle cx="9.5" cy="13" r="1.2"/><circle cx="14.5" cy="13" r="1.2"/><path d="M10 16.5h4M3 12.5v2.5M21 12.5v2.5"/>',
  flag: '<path d="M6 21V4"/><path d="M6 4.5c4-2 6 2 12 0v8.5c-6 2-8-2-12 0"/>',
  draw: '<path d="M7 17L17 7"/><path d="M6 6.5h3v4"/><path d="M14 14.5c0-1.2 1-1.9 2-1.9s2 .6 2 1.6c0 1.6-4 2.6-4 4.8h4"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
  bulb: '<path d="M9 18h6M10 21h4"/><path d="M8.5 14.5A6 6 0 1 1 15.5 14.5c-.9.7-1.5 1.6-1.5 2.5h-4c0-.9-.6-1.8-1.5-2.5z"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/><circle cx="12" cy="12" r="0.8"/>',
  flip: '<path d="M7 4v16M7 4L4 7M7 4l3 3"/><path d="M17 20V4M17 20l-3-3M17 20l3-3"/>',
  chat: '<path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-5 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z"/>',
  sound: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
  mute: '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>',
  download: '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M5 19.5h14"/>',
  upload: '<path d="M12 15V4M7.5 8.5L12 4l4.5 4.5"/><path d="M5 19.5h14"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  next: '<path d="M9 5l7 7-7 7"/>',
  first: '<path d="M17 5l-7 7 7 7M7 5v14"/>',
  last: '<path d="M7 5l7 7-7 7M17 5v14"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  bolt: '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
  bullet: '<path d="M5 19l9-9"/><path d="M14 10l2.5-5.5L19 5l.5 2.5L14 10z"/><path d="M4 15l2.5 2.5M7 12.5l1.5 1.5"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
  hourglass: '<path d="M7 4h10M7 20h10"/><path d="M8 4c0 4 8 4.5 8 8s-8 4-8 8M16 4c0 4-8 4.5-8 8s8 4 8 8"/>',
  infinity: '<path d="M7.5 9a3 3 0 1 0 0 6c3 0 6-6 9-6a3 3 0 1 1 0 6c-3 0-6-6-9-6z"/>',
  star: '<path d="M12 4l2.4 5 5.4.7-4 3.7 1 5.4L12 16.2 7.2 18.8l1-5.4-4-3.7 5.4-.7z"/>',
  crown: '<path d="M4 8l4 4 4-6 4 6 4-4-1.5 10h-13z"/><path d="M5.5 21h13"/>',
  send: '<path d="M4 12l16-8-6 16-2.5-6.5z"/><path d="M11.5 13.5L20 4"/>',
  refresh: '<path d="M19 12a7 7 0 1 1-2-4.9"/><path d="M19 4.5v4h-4"/>',
  trash: '<path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13"/>',
  logout: '<path d="M10 4H5v16h5"/><path d="M14 8l4 4-4 4M18 12H9"/>',
  shield: '<path d="M12 3.5l7 3v5.5c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6.5z"/><path d="M9 12l2 2 4-4"/>',
  cpu: '<rect x="7" y="7" width="10" height="10" rx="1.5"/><path d="M10 7V4M14 7V4M10 20v-3M14 20v-3M7 10H4M7 14H4M20 10h-3M20 14h-3"/>',
  thermo: '<path d="M10 14.5V5a2 2 0 1 1 4 0v9.5a3.5 3.5 0 1 1-4 0z"/><path d="M12 9v7"/>',
  memory: '<rect x="3.5" y="7" width="17" height="10" rx="1.5"/><path d="M7 10v4M11 10v4M15 10v4M7 17v2.5M12 17v2.5M17 17v2.5"/>',
  home: '<path d="M4 11l8-6.5 8 6.5"/><path d="M6 9.5V20h12V9.5"/>',
  book: '<path d="M12 6.5C10 5 7 4.5 4 5v13c3-.5 6 0 8 1.5 2-1.5 5-2 8-1.5V5c-3-.5-6 0-8 1.5z"/><path d="M12 6.5v13"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.4"/>',
  alert: '<path d="M12 4l9 15.5H3z"/><path d="M12 10v4.5M12 17v.3"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M16 7l2.5 2.5M14 9l2 2"/>',
  mail: '<rect x="3.5" y="6" width="17" height="12" rx="1.5"/><path d="M4 7l8 6 8-6"/>',
  tv: '<rect x="3.5" y="6" width="17" height="12" rx="2"/><path d="M9 3l3 3 3-3M8 21h8"/>',
  swords: '<path d="M4 4l9 9M4 4h4M4 4v4"/><path d="M20 4l-9 9M20 4h-4M20 4v4"/><path d="M8 17l-3 3M16 17l3 3M6.5 14.5l3 3M17.5 14.5l-3 3"/>',
  install: '<rect x="6" y="3" width="12" height="18" rx="2.5"/><path d="M12 8v6M9.5 11.5L12 14l2.5-2.5M10.5 18h3"/>',
  fullscreen: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
  copy: '<rect x="8" y="8" width="11" height="12" rx="1.5"/><path d="M5 16V5a1 1 0 0 1 1-1h9"/>',
  lightning: '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
};

// Filled glyphs for the main navigation (the tab bar): bolder and easy to tell apart.
const F = 'fill="currentColor" stroke="none"';
const TABS = {
  'tab-play': ['0 0 100 100', `<path ${F} fill-rule="evenodd" d="M70 79 C76 62 76 42 66 29 L64 11 L55 20 C44 18 33 24 26 35 ` +
    `L16 50 C13 55 17 61 23 60 L34 57 C39 56 43 53 46 50 C42 60 36 69 31 79 Z M40 31 A4 4 0 1 0 40.01 31 Z"/>` +
    `<path ${F} d="M20 86 Q20 82 26 82 H74 Q80 82 80 86 V89 Q80 94 74 94 H26 Q20 94 20 89 Z"/>`],
  'tab-puzzle': ['0 0 24 24', `<path ${F} d="M4 8.5a1.5 1.5 0 0 1 1.5-1.5H9a3 3 0 1 1 6 0h3.5A1.5 1.5 0 0 1 20 8.5V12a3 3 0 1 1 0 6v1.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 19.5z"/>`],
  'tab-analysis': ['0 0 24 24', `<circle cx="10.5" cy="10.5" r="6.6" fill="none" stroke="currentColor" stroke-width="2.6"/>` +
    `<path d="M15.6 15.6L20.5 20.5" stroke="currentColor" stroke-width="3.4" stroke-linecap="round"/>` +
    `<path d="M7 12.2l2.2-2.4 2 1.8 2.6-3.3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`],
  'tab-arena': ['0 0 24 24', `<path ${F} d="M7 3.5h10v6a5 5 0 0 1-10 0z"/>` +
    `<path d="M7 5.5H4.5c0 3 1.2 4.8 3.2 5.2M17 5.5h2.5c0 3-1.2 4.8-3.2 5.2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>` +
    `<path ${F} d="M10.6 14.2h2.8l.6 3.3h-4z"/><rect ${F} x="7.5" y="17.5" width="9" height="3" rx="1"/>`],
  'tab-more': ['0 0 24 24', `<rect ${F} x="4" y="4" width="7" height="7" rx="2"/><rect ${F} x="13" y="4" width="7" height="7" rx="2"/>` +
    `<rect ${F} x="4" y="13" width="7" height="7" rx="2"/><rect ${F} x="13" y="13" width="7" height="7" rx="2"/>`],
};

const NS = 'http://www.w3.org/2000/svg';

export function icon(name, cls = '') {
  const svg = document.createElementNS(NS, 'svg');
  if (TABS[name]) {
    svg.setAttribute('viewBox', TABS[name][0]);
    svg.setAttribute('class', `icon ${cls}`);
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = TABS[name][1];   // static markup from this file only
    return svg;
  }
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', `icon ${cls}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.9');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.innerHTML = P[name] || P.info;   // static markup from this file only
  return svg;
}

export const ICONS = [...Object.keys(P), ...Object.keys(TABS)];
