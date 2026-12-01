import fs from 'node:fs';

const [file] = process.argv.slice(2);
if (!file) throw new Error('Usage: node report-reference-tone.mjs REF.pcm');
const pcm = fs.readFileSync(file);
const sampleRate = 16_000;
const windowMs = 10;
const windowSamples = sampleRate * windowMs / 1000;
if (!pcm.length || pcm.length % (2 * windowSamples)) {
  throw new Error('Expected mono 16 kHz S16LE with complete 10 ms windows');
}

const phases = Array.from({ length: windowSamples }, (_, i) => 2 * Math.PI * 440 * i / sampleRate);
const cos = phases.map(Math.cos);
const sin = phases.map(Math.sin);
const levels = [];
let peak = 0;
for (let start = 0; start < pcm.length / 2; start += windowSamples) {
  let real = 0;
  let imaginary = 0;
  for (let i = 0; i < windowSamples; i++) {
    const sample = pcm.readInt16LE(2 * (start + i));
    real += sample * cos[i];
    imaginary += sample * sin[i];
  }
  const level = Math.hypot(real, imaginary) * 2 / windowSamples;
  levels.push(level);
  peak = Math.max(peak, level);
}

// Use a fixed relative threshold for comparison with the LX04 short-playback probe.
const threshold = peak * 0.3;
const intervals = [];
let start = -1;
for (let i = 0; i <= levels.length; i++) {
  if (i < levels.length && levels[i] > threshold) {
    if (start < 0) start = i;
  } else if (start >= 0) {
    intervals.push({ start_ms: start * windowMs, end_ms: i * windowMs, duration_ms: (i - start) * windowMs });
    start = -1;
  }
}
console.log(JSON.stringify({ window_ms: windowMs, frequency_hz: 440, peak, threshold, intervals }, null, 2));
