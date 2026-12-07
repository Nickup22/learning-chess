// "Пухлые": stout, rounded pieces with a thick outline and a soft shine, made to read at a
// glance on a small phone screen. They fill more of the square than the other sets.

import { circle, vectorSVG } from './vector.js';

const COLLAR = 'M29 63 Q29 58 35 58 H65 Q71 58 71 63 Q71 68 65 68 H35 Q29 68 29 63 Z';
const FOOT = 'M36 67 Q35 74 25 80 H75 Q65 74 64 67 Z';

const SET = {
  base: 'M17 85 Q17 79 24 79 H76 Q83 79 83 85 V87 Q83 94 76 94 H24 Q17 94 17 87 Z',
  fill: 'vertical',
  stroke: 4.4,
  detailWidth: 4.2,
  shadow: 0,
  colors: {
    w: { light: '#fffdf8', dark: '#ded2bd', line: '#3a332c', detail: '#3a332c', shine: 'rgba(255,255,255,.95)' },
    b: { light: '#625b54', dark: '#34302c', line: '#191715', detail: '#c9c0b3', shine: 'rgba(255,255,255,.16)' },
  },
  shapes: {
    p: {
      parts: [
        'M39 50 Q37 67 26 80 H74 Q63 67 61 50 Z',
        'M32 48 Q32 42 39 42 H61 Q68 42 68 48 Q68 54 61 54 H39 Q32 54 32 48 Z',
        circle(50, 28, 16),
      ],
      shine: ['M38 22 Q41 15 48 14 Q43 19 42 27 Q39 27 38 22 Z'],
    },
    r: {
      parts: [
        'M33 43 L30 72 H70 L67 43 Z',
        'M26 71 H74 Q79 71 79 76 V80 H21 V76 Q21 71 26 71 Z',
        'M23 13 Q23 9 27 9 H35 Q38 9 38 12 V18 H44 V12 Q44 9 47 9 H53 Q56 9 56 12 V18 H62 V12 Q62 9 65 9 H73 ' +
          'Q77 9 77 13 V38 Q77 45 70 45 H30 Q23 45 23 38 Z',
      ],
      shine: ['M29 16 H33 V38 Q29 38 29 34 Z', 'M37 49 H41 L39 67 H35 Z'],
    },
    n: {
      parts: [
        'M75 81 C81 62 80 39 69 26 L68 7 L56 18 C44 16 31 22 24 34 L13 49 C9 57 15 64 24 63 ' +
          'L35 59 C40 58 44 55 47 52 C43 62 36 71 30 81 Z',
      ],
      details: ['M61 28 C68 39 71 52 70 68'],
      dots: [[40, 33, 4.2], [21, 52, 2.4]],
      shine: ['M30 36 Q37 26 47 22 Q40 29 35 37 Z'],
    },
    b: {
      parts: [
        FOOT,
        'M50 17 C67 26 73 42 67 55 Q65 60 59 60 H41 Q35 60 33 55 C27 42 33 26 50 17 Z',
        COLLAR,
        circle(50, 11, 7.5),
      ],
      details: ['M58 31 L46 45'],
      shine: ['M38 40 Q39 31 46 25 Q43 33 43 43 Q39 45 38 40 Z'],
    },
    q: {
      parts: [
        FOOT,
        'M30 59 L16 28 L33 45 L34 20 L45 42 L50 15 L55 42 L66 20 L67 45 L84 28 L70 59 Z',
        COLLAR,
        circle(16, 24, 6), circle(34, 16, 6), circle(50, 11, 6.5), circle(66, 16, 6), circle(84, 24, 6),
      ],
      shine: ['M33 54 Q31 50 30 46 L35 50 Z'],
    },
    k: {
      parts: [
        'M46 3 H54 V10 H61 V18 H54 V30 H46 V18 H39 V10 H46 Z',
        FOOT,
        'M50 38 C43 23 21 23 21 40 C21 49 27 55 31 59 H69 C73 55 79 49 79 40 C79 23 57 23 50 38 Z',
        COLLAR,
      ],
      details: ['M50 39 V56'],
      shine: ['M27 38 Q29 30 37 30 Q32 34 31 42 Q27 43 27 38 Z'],
    },
  },
};

export const chunkySVG = (code) => vectorSVG(code, SET);
