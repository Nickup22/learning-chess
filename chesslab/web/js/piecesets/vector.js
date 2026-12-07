// Shared drawing for the vector piece sets (viewBox 0 0 100 100). A piece is a stack of closed
// shapes, filled with its side's colors and outlined, then open detail strokes and dots on top.
//
// A set: { base, shapes: {p, n, b, r, q, k}, colors: {w, b}, fill, stroke, detailWidth, shadow }
//   base     a plinth path drawn first under every piece (optional)
//   shapes   {parts: [closed paths, back to front], details: [open paths], dots: [[cx, cy, r]],
//             shine: [closed paths of highlights]}
//   colors   per side: light/dark (gradient or split fill), line (outline), detail (inner lines),
//            shine (highlights)
//   fill     'gradient' (soft light to dark), 'vertical' (light top, darker bottom of each part),
//            'split' (flat, the right half in shade) or 'flat'

export function vectorSVG(code, set) {
  const side = code === code.toUpperCase() ? 'w' : 'b';
  const shape = set.shapes[code.toLowerCase()];
  const c = set.colors[side];
  let defs = '';
  let fill = c.light;
  if (set.fill === 'gradient') {
    defs = `<linearGradient id="f" x1="0" y1="0" x2="1" y2="0.35">` +
      `<stop offset="0.2" stop-color="${c.light}"/><stop offset="0.95" stop-color="${c.dark}"/></linearGradient>`;
    fill = 'url(#f)';
  } else if (set.fill === 'vertical') {
    defs = `<linearGradient id="f" x1="0" y1="0" x2="0.25" y2="1">` +
      `<stop offset="0.15" stop-color="${c.light}"/><stop offset="1" stop-color="${c.dark}"/></linearGradient>`;
    fill = 'url(#f)';
  } else if (set.fill === 'split') {
    defs = `<linearGradient id="f" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="100" y2="0">` +
      `<stop offset="0.5" stop-color="${c.light}"/><stop offset="0.5" stop-color="${c.dark}"/></linearGradient>`;
    fill = 'url(#f)';
  }
  const stroke = `stroke="${c.line}" stroke-width="${set.stroke}" stroke-linejoin="round" stroke-linecap="round"`;
  const parts = [...(set.base ? [set.base] : []), ...shape.parts]
    .map((d) => `<path d="${d}" fill="${fill}" ${stroke}/>`).join('');
  const details = (shape.details || [])
    .map((d) => `<path d="${d}" fill="none" stroke="${c.detail}" stroke-width="${set.detailWidth}" stroke-linecap="round" stroke-linejoin="round"/>`).join('');
  const dots = (shape.dots || [])
    .map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${c.detail}"/>`).join('');
  const shine = (shape.shine || []).map((d) => `<path d="${d}" fill="${c.shine}"/>`).join('');
  const shadow = set.shadow ? `<ellipse cx="50" cy="${set.shadow}" rx="30" ry="4.5" fill="#000" opacity=".16"/>` : '';
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">${defs ? `<defs>${defs}</defs>` : ''}` +
    `${shadow}${parts}${shine}${details}${dots}</svg>`;
}

// A closed circle as a path, so it can sit in a list of parts.
export const circle = (cx, cy, r) => `M${cx} ${cy - r} A${r} ${r} 0 1 1 ${cx - 0.01} ${cy - r} Z`;
