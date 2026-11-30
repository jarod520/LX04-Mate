import fs from 'node:fs';

const [file] = process.argv.slice(2);
if (!file) throw new Error('Usage: node report-wav-level.mjs FILE.wav');

const wav = fs.readFileSync(file);
if (wav.toString('ascii', 0, 4) !== 'RIFF' || wav.toString('ascii', 8, 12) !== 'WAVE') {
  throw new Error('Expected a RIFF/WAVE file');
}
let format;
let pcm;
let data_size_exceeds_file = false;
for (let start = 12; start + 8 <= wav.length;) {
  const chunk = wav.toString('ascii', start, start + 4);
  const size = wav.readUInt32LE(start + 4);
  const end = start + 8 + size;
  if (end > wav.length && chunk !== 'data') throw new Error(`Truncated WAV chunk: ${chunk}`);
  if (chunk === 'fmt ') format = wav.subarray(start + 8, end);
  if (chunk === 'data') {
    // Match hm-core's WAV decoder for streaming headers with an oversized data length.
    data_size_exceeds_file = end > wav.length;
    pcm = wav.subarray(start + 8, Math.min(end, wav.length));
  }
  start = end + (size % 2);
}
if (!format || format.length < 16 || !pcm?.length || pcm.length % 2 ||
    format.readUInt16LE(0) !== 1 || format.readUInt16LE(2) !== 1 || format.readUInt16LE(14) !== 16) {
  throw new Error('Expected mono signed 16-bit PCM');
}
const rate = format.readUInt32LE(4);
if (!rate) throw new Error('Invalid sample rate');
const samples = pcm.length / 2;
const block = Math.max(1, Math.round(rate / 10));
let peak = 0;
let clipped = 0;
let energy = 0;
let maxBlockRms = 0;
for (let start = 0; start < samples; start += block) {
  const end = Math.min(start + block, samples);
  let blockEnergy = 0;
  for (let i = start; i < end; i++) {
    const sample = pcm.readInt16LE(i * 2);
    peak = Math.max(peak, Math.abs(sample));
    if (sample === -32768 || sample === 32767) clipped++;
    blockEnergy += sample ** 2;
  }
  energy += blockEnergy;
  if (end - start === block) maxBlockRms = Math.max(maxBlockRms, Math.sqrt(blockEnergy / block));
}
const dbfs = amplitude => amplitude > 0 ? Number((20 * Math.log10(amplitude / 32768)).toFixed(2)) : null;
console.log(JSON.stringify({
  sample_rate_hz: rate,
  duration_ms: Math.round(samples * 1000 / rate),
  rms_dbfs: dbfs(Math.sqrt(energy / samples)),
  sample_peak_dbfs: dbfs(peak),
  max_full_100ms_rms_dbfs: dbfs(maxBlockRms),
  full_scale_samples: clipped,
  data_size_exceeds_file,
}, null, 2));
