// "Классика": tournament Staunton silhouettes, drawn flat like a printed diagram. White pieces
// are paper with an ink outline, black ones ink with light inner lines.

import { circle, vectorSVG } from './vector.js';

const FOOT = 'M28 81 Q39 77 40 71 H60 Q61 77 72 81 Z';
const BAND = 'M33 67 Q33 64 36 64 H64 Q67 64 67 67 V69 Q67 72 64 72 H36 Q33 72 33 69 Z';

const SET = {
  base: 'M19 91 V87 Q19 81 26 81 H74 Q81 81 81 87 V91 Z',
  fill: 'flat',
  stroke: 3,
  detailWidth: 2.8,
  shadow: 0,
  colors: {
    w: { light: '#fbf9f4', line: '#1e1b18', detail: '#1e1b18' },
    b: { light: '#2a2622', line: '#0c0b0a', detail: '#efe9dd' },
  },
  shapes: {
    p: {
      parts: [
        'M28 81 Q41 77 43 57 H38 Q35 57 35 53 Q35 49 39 48 L45 45.5 A12 12 0 1 1 55 45.5 L61 48 ' +
          'Q65 49 65 53 Q65 57 62 57 H57 Q59 77 72 81 Z',
      ],
    },
    r: {
      parts: [
        'M36 73 L38 41 H62 L64 73 Z',
        'M27 81 Q27 73 34 72 H66 Q73 73 73 81 Z',
        'M30 41 V17 H39 V24 H46 V17 H54 V24 H61 V17 H70 V41 Z',
      ],
      details: ['M33 34 H67', 'M37 65 H63'],
    },
    n: {
      parts: [
        'M33 81 C33 70 39 63 45 57 C39 57 33 59 28 61 C22 63 17 59 18 53 C19 48 23 45 27 41 ' +
          'C31 36 35 29 41 25 L43 14 L49 21 L56 12 L58 23 C70 29 77 44 76 60 C75 70 72 77 71 81 Z',
      ],
      details: ['M59 27 C67 36 70 49 69 66', 'M27 61 L33 58.5'],
      dots: [[39, 34, 2.8], [23.5, 53.5, 1.7]],
    },
    b: {
      parts: [
        'M30 81 Q41 77 42 69 H58 Q59 77 70 81 Z',
        'M36 68 Q36 63 42 63 H58 Q64 63 64 68 Q64 71 61 71 H39 Q36 71 36 68 Z',
        'M50 21 C61 29 67 41 64 52 C62 58 59 62 57 63 H43 C41 62 38 58 36 52 C33 41 39 29 50 21 Z',
        circle(50, 15, 5.5),
      ],
      details: ['M50 35 V51', 'M43 43 H57'],
    },
    q: {
      parts: [
        FOOT,
        'M35 64 L18 30 L31 45 L34 21 L43 42 L50 16 L57 42 L66 21 L69 45 L82 30 L65 64 Z',
        BAND,
        circle(18, 27, 4), circle(34, 18, 4), circle(50, 13, 4), circle(66, 18, 4), circle(82, 27, 4),
      ],
      details: ['M37 56 H63'],
    },
    k: {
      parts: [
        'M47 5 H53 V11 H59 V17 H53 V38 H47 V17 H41 V11 H47 Z',
        FOOT,
        'M35 64 C26 56 19 46 24 37 C29 29 42 30 50 41 C58 30 71 29 76 37 C81 46 74 56 65 64 Z',
        BAND,
      ],
      details: ['M50 42 V63'],
    },
  },
};

export const classicSVG = (code) => vectorSVG(code, SET);
