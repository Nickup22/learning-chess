// Sounds synthesised with Web Audio: no audio files to ship or license.

import { settings } from './state.js';

let ctx = null;
let noise = null;

function audio() {
  if (!settings.get('sound')) return null;
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    const len = ctx.sampleRate * 0.25;
    noise = ctx.createBuffer(1, len, ctx.sampleRate);
    const data = noise.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 3);
  }
  if (ctx.state === 'suspended') ctx.resume();
  return ctx;
}

// Browsers only allow audio after a user gesture: unlock on the first tap.
export function unlockAudio() {
  const go = () => { audio(); window.removeEventListener('pointerdown', go); };
  window.addEventListener('pointerdown', go);
}

function knock(a, when, { freq = 1700, q = 2.5, gain = 0.6, thump = 140, decay = 0.07 } = {}) {
  const src = a.createBufferSource();
  src.buffer = noise;
  const band = a.createBiquadFilter();
  band.type = 'bandpass';
  band.frequency.value = freq;
  band.Q.value = q;
  const g = a.createGain();
  g.gain.setValueAtTime(gain, when);
  g.gain.exponentialRampToValueAtTime(0.001, when + decay);
  src.connect(band).connect(g).connect(a.destination);
  src.start(when);
  src.stop(when + decay + 0.02);
  const osc = a.createOscillator();
  osc.type = 'sine';
  osc.frequency.setValueAtTime(thump, when);
  osc.frequency.exponentialRampToValueAtTime(thump * 0.6, when + 0.08);
  const og = a.createGain();
  og.gain.setValueAtTime(gain * 0.5, when);
  og.gain.exponentialRampToValueAtTime(0.001, when + 0.09);
  osc.connect(og).connect(a.destination);
  osc.start(when);
  osc.stop(when + 0.1);
}

function tone(a, when, freq, dur = 0.25, gain = 0.18, type = 'sine') {
  const osc = a.createOscillator();
  osc.type = type;
  osc.frequency.value = freq;
  const g = a.createGain();
  g.gain.setValueAtTime(0.0001, when);
  g.gain.exponentialRampToValueAtTime(gain, when + 0.012);
  g.gain.exponentialRampToValueAtTime(0.0001, when + dur);
  osc.connect(g).connect(a.destination);
  osc.start(when);
  osc.stop(when + dur + 0.02);
}

export const sound = {
  move() { const a = audio(); if (a) knock(a, a.currentTime); },
  capture() {
    const a = audio();
    if (!a) return;
    knock(a, a.currentTime, { freq: 1300, gain: 0.8, thump: 110, decay: 0.09 });
    knock(a, a.currentTime + 0.045, { freq: 2200, gain: 0.35, decay: 0.05 });
  },
  castle() {
    const a = audio();
    if (!a) return;
    knock(a, a.currentTime);
    knock(a, a.currentTime + 0.11, { freq: 1500 });
  },
  check() {
    const a = audio();
    if (!a) return;
    knock(a, a.currentTime);
    tone(a, a.currentTime + 0.02, 880, 0.22, 0.12, 'triangle');
  },
  promote() {
    const a = audio();
    if (!a) return;
    knock(a, a.currentTime);
    tone(a, a.currentTime + 0.03, 660, 0.16, 0.1);
    tone(a, a.currentTime + 0.12, 990, 0.22, 0.1);
  },
  start() {
    const a = audio();
    if (!a) return;
    tone(a, a.currentTime, 523, 0.18);
    tone(a, a.currentTime + 0.12, 784, 0.3);
  },
  end() {
    const a = audio();
    if (!a) return;
    tone(a, a.currentTime, 784, 0.2);
    tone(a, a.currentTime + 0.14, 659, 0.2);
    tone(a, a.currentTime + 0.28, 523, 0.45);
  },
  good() {
    const a = audio();
    if (!a) return;
    tone(a, a.currentTime, 660, 0.12, 0.14);
    tone(a, a.currentTime + 0.09, 880, 0.24, 0.14);
  },
  bad() {
    const a = audio();
    if (!a) return;
    tone(a, a.currentTime, 220, 0.25, 0.12, 'triangle');
    tone(a, a.currentTime + 0.12, 180, 0.3, 0.1, 'triangle');
  },
  notify() {
    const a = audio();
    if (!a) return;
    tone(a, a.currentTime, 988, 0.15, 0.1);
    tone(a, a.currentTime + 0.1, 1319, 0.25, 0.1);
  },
  // Pick the sound for a SAN move.
  forSan(san) {
    if (!san) return this.move();
    if (san.includes('#') || san.includes('+')) return this.check();
    if (san.includes('=')) return this.promote();
    if (san.startsWith('O-O')) return this.castle();
    if (san.includes('x')) return this.capture();
    return this.move();
  },
};
