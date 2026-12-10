// "Signature": ChessLab's own soft shapes. A shared base and collars keep the family
// consistent; white pieces are ivory, black ones graphite, both with a soft gradient.

import { vectorSVG } from './vector.js';

const SET = {
  base: 'M22 86 Q22 80 28 80 H72 Q78 80 78 86 V88 Q78 93 73 93 H27 Q22 93 22 88 Z',
  fill: 'gradient',
  stroke: 3.4,
  detailWidth: 3,
  shadow: 93,
  colors: {
    w: { light: '#ffffff', dark: '#ddd3be', line: '#2b2622', detail: '#2b2622' },
    b: { light: '#5a534c', dark: '#211d1a', line: '#0f0d0c', detail: '#d8cfbf' },
  },
  shapes: {
    p: {
      parts: [
        'M41 47 Q40 64 31 78 H69 Q60 64 59 47 Z',
        'M37 44 Q37 41 40 41 H60 Q63 41 63 44 V46 Q63 49 60 49 H40 Q37 49 37 46 Z',
        'M50 15 A14 14 0 1 1 49.99 15 Z',
      ],
    },
    r: {
      parts: [
        'M35 42 L33 73 H67 L65 42 Z',
        'M30 73 H70 Q73 73 73 76 V80 H27 V76 Q27 73 30 73 Z',
        'M31 37 H69 Q71 37 71 39 V44 H29 V39 Q29 37 31 37 Z',
        'M27 14 Q27 12 29 12 H37 Q39 12 39 14 V20 H44 V14 Q44 12 46 12 H54 Q56 12 56 14 V20 H61 V14 Q61 12 63 12 H71 ' +
          'Q73 12 73 14 V34 Q73 37 70 37 H30 Q27 37 27 34 Z',
      ],
    },
    b: {
      parts: [
        'M42 63 Q40 72 32 78 H68 Q60 72 58 63 Z',
        'M37 58 Q37 55 40 55 H60 Q63 55 63 58 V61 Q63 64 60 64 H40 Q37 64 37 61 Z',
        'M50 20 C62 28 68 40 63 52 Q62 56 58 56 H42 Q38 56 37 52 C32 40 38 28 50 20 Z',
        'M50 7 A6.5 6.5 0 1 1 49.99 7 Z',
      ],
      details: ['M56 31 L45 45'],
    },
    q: {
      parts: [
        'M38 67 Q37 73 31 78 H69 Q63 73 62 67 Z',
        'M33 61 H67 Q70 61 70 64 V66 Q70 69 67 69 H33 Q30 69 30 66 V64 Q30 61 33 61 Z',
        'M22 30 L35 50 L39 25 L50 47 L61 25 L65 50 L78 30 L69 61 H31 Z',
        'M22 23 A5.5 5.5 0 1 1 21.99 23 Z', 'M39 18 A5.5 5.5 0 1 1 38.99 18 Z',
        'M61 18 A5.5 5.5 0 1 1 60.99 18 Z', 'M78 23 A5.5 5.5 0 1 1 77.99 23 Z',
      ],
    },
    k: {
      parts: [
        'M38 67 Q37 73 31 78 H69 Q63 73 62 67 Z',
        'M33 61 H67 Q70 61 70 64 V66 Q70 69 67 69 H33 Q30 69 30 66 V64 Q30 61 33 61 Z',
        'M50 37 C44 24 26 25 26 39 C26 47 31 54 34 61 H66 C69 54 74 47 74 39 C74 25 56 24 50 37 Z',
        'M47 6 H53 V13 H59 V19 H53 V31 H47 V19 H41 V13 H47 Z',
      ],
      details: ['M50 37 V58'],
    },
    n: {
      parts: [
        'M72 79 C77 62 77 42 67 29 L65 12 L56 21 C45 19 34 25 27 36 L18 50 C15 55 19 61 25 60 ' +
          'L35 57 C40 56 44 53 47 50 C43 60 37 69 32 79 Z',
      ],
      details: ['M60 30 C66 40 69 52 68 66'],
      dots: [[41, 34, 3.4], [24, 51, 1.9]],
    },
  },
};

export const softSVG = (code) => vectorSVG(code, SET);
