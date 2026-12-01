import fs from 'node:fs';
import path from 'node:path';

const [wavPath, tvPath, outputDir] = process.argv.slice(2);
if (!wavPath || !tvPath || !outputDir) {
  throw new Error('Usage: node mix-wake-tv.mjs <16 kHz mono PCM16 WAV> <16 kHz mono TV PCM16> <new output directory>');
}
const rate = 16000;
const wav = fs.readFileSync(wavPath);
if (wav.toString('ascii', 0, 4) !== 'RIFF' || wav.toString('ascii', 8, 12) !== 'WAVE') {
  throw new Error('Expected RIFF/WAVE');
}
const chunks = new Map();
for (let offset = 12; offset + 8 <= wav.length;) {
  const kind = wav.toString('ascii', offset, offset + 4);
  const declared = wav.readUInt32LE(offset + 4);
  // A streamed WAV may leave both RIFF and the last data chunk size unset.
  const length = kind === 'data' && declared === 0xffffffff && wav.readUInt32LE(4) === 0xffffffff
    ? wav.length - offset - 8 : declared;
  const end = offset + 8 + length;
  if (end > wav.length) throw new Error('Truncated WAV chunk');
  chunks.set(kind, wav.subarray(offset + 8, end));
  offset = end + (length % 2);
}
const format = chunks.get('fmt ');
if (!format || format.length < 16 || format.readUInt16LE(0) !== 1 ||
    format.readUInt16LE(2) !== 1 || format.readUInt32LE(4) !== rate || format.readUInt16LE(14) !== 16) {
  throw new Error('Expected 16 kHz mono PCM16 WAV');
}
function pcm(buffer) {
  if (!buffer?.length || buffer.length % 2) throw new Error('Expected nonempty PCM16 samples');
  return Float64Array.from({ length: buffer.length / 2 }, (_, index) => buffer.readInt16LE(index * 2));
}
function rms(samples) {
  return Math.sqrt(samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length);
}
const rawVoice = pcm(chunks.get('data'));
const tv = pcm(fs.readFileSync(tvPath));
const peak = rawVoice.reduce((maximum, sample) => Math.max(maximum, Math.abs(sample)), 0);
const active = sample => Math.abs(sample) > peak * 0.01;
const first = rawVoice.findIndex(active);
if (first < 0) throw new Error('Silent voice');
const voice = rawVoice.slice(first, rawVoice.findLastIndex(active) + 1);
const slot = 2 * rate;
const silence = rate;
const start = Math.floor(rate / 4);
if (voice.length > slot - start || tv.length < 3 * slot) throw new Error('Need a short wake word and six seconds of TV');
const conditions = [null, 12, 6, 0, -6];
const samples = new Float64Array(conditions.length * 3 * (slot + silence));
const trials = [];
const voiceLevel = rms(voice);
for (const [group, snr] of conditions.entries()) {
  for (let repeat = 0; repeat < 3; repeat++) {
    const base = (group * 3 + repeat) * (slot + silence);
    const noise = tv.subarray(repeat * slot, (repeat + 1) * slot);
    const noiseLevel = rms(noise.subarray(start, start + voice.length));
    if (!noiseLevel) throw new Error('Silent TV at wake word position');
    const gain = noiseLevel * 10 ** ((snr ?? 12) / 20) / voiceLevel;
    if (snr !== null) samples.set(noise, base);
    for (const [index, sample] of voice.entries()) samples[base + start + index] += gain * sample;
    trials.push({ condition: snr === null ? 'clean' : `${snr} dB`, start_ms: base / 16,
      speech_ms: (base + start) / 16, speech_end_ms: (base + start + voice.length) / 16, end_ms: (base + slot + silence) / 16 });
  }
}
const mixPeak = samples.reduce((maximum, sample) => Math.max(maximum, Math.abs(sample)), 0);
const scale = Math.min(1, 32767 / mixPeak);
const output = Buffer.alloc(samples.length * 2);
for (const [index, sample] of samples.entries()) output.writeInt16LE(Math.round(scale * sample), index * 2);
fs.mkdirSync(outputDir);
fs.writeFileSync(path.join(outputDir, 'mix.pcm'), output);
fs.writeFileSync(path.join(outputDir, 'trials.json'), JSON.stringify({ rate, scale, trials }, null, 2) + '\n');
