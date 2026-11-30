import fs from 'node:fs';

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) throw new Error('Usage: node candidate-speech-gain.mjs IN.pcm OUT.pcm');
const pcm = fs.readFileSync(inputPath);
if (!pcm.length || pcm.length % 2) throw new Error('Expected mono 16 kHz signed 16-bit PCM');
const count = pcm.length / 2;
const nominalGain = 10 ** (12 / 20);
const peakLimit = Math.floor(32767 * 10 ** (-2 / 20));
const release = Math.exp(-1 / (16000 * 0.050));
const attack = Math.exp(-1 / (16000 * 0.004));
const gains = new Float64Array(count);
let gain = nominalGain;
for (let i = 0; i < count; i++) {
  const sample = Math.abs(pcm.readInt16LE(i * 2));
  gain = Math.min(peakLimit / Math.max(1, sample), nominalGain + (gain - nominalGain) * release);
  gains[i] = gain;
}
const output = Buffer.alloc(pcm.length);
gain = nominalGain;
let energyIn = 0;
let energyOut = 0;
let peak = 0;
for (let i = count - 1; i >= 0; i--) {
  gain = Math.min(gains[i], nominalGain + (gain - nominalGain) * attack);
  const sample = pcm.readInt16LE(i * 2);
  const adjusted = Math.round(sample * gain);
  if (Math.abs(adjusted) > peakLimit) throw new Error('Peak limit exceeded');
  output.writeInt16LE(adjusted, i * 2);
  energyIn += sample ** 2;
  energyOut += adjusted ** 2;
  peak = Math.max(peak, Math.abs(adjusted));
}
fs.writeFileSync(outputPath, output, { flag: 'wx' });
console.log(JSON.stringify({ samples: count, gain_db_rms: energyIn ? 10 * Math.log10(energyOut / energyIn) : null, peak }));
