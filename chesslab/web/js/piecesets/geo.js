// "Geometric": pieces built from circles, triangles and rectangles, flat colors with the right
// half in shade, as if lit from the left.

import { circle, vectorSVG } from './vector.js';

const SET = {
  base: 'M23 80 H77 V90 H23 Z',
  fill: 'split',
  stroke: 2.6,
  detailWidth: 3.6,
  shadow: 0,
  colors: {
    w: { light: '#f7f2e8', dark: '#d9cfbd', line: '#2d2925', detail: '#2d2925' },
    b: { light: '#4b5260', dark: '#30353f', line: '#121418', detail: '#e9e4da' },
  },
  shapes: {
    p: {
      parts: ['M50 40 L67 80 H33 Z', circle(50, 34, 13)],
    },
    r: {
      parts: ['M33 37 H67 V80 H33 Z', 'M27 15 H39 V23 H45 V15 H55 V23 H61 V15 H73 V37 H27 Z'],
    },
    n: {
      parts: ['M31 80 L38 58 L25 59 L17 49 L35 27 L39 12 L48 21 H57 L72 37 L74 80 Z'],
      details: ['M58 25 L66 37'],
      dots: [[40, 36, 3.4]],
    },
    b: {
      parts: ['M50 62 L65 80 H35 Z', 'M50 19 C68 33 68 56 50 68 C32 56 32 33 50 19 Z', circle(50, 14, 5.5)],
      details: ['M58 35 L46 47'],
    },
    q: {
      parts: [
        'M37 62 H63 L60 80 H40 Z',
        'M24 30 L38 46 L50 24 L62 46 L76 30 L68 64 H32 Z',
        circle(24, 25, 5), circle(50, 18, 5.5), circle(76, 25, 5),
      ],
    },
    k: {
      parts: [
        'M45 6 H55 V15 H64 V25 H55 V36 H45 V25 H36 V15 H45 Z',
        'M30 36 H70 L62 80 H38 Z',
      ],
      details: ['M36 62 H64'],
    },
  },
};

export const geoSVG = (code) => vectorSVG(code, SET);
