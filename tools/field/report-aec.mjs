import fs from 'node:fs';
import path from 'node:path';

const [folder, ...windows] = process.argv.slice(2);
const rate = 16000;
const maxLag = 160;
if (!folder || !windows.length) {
  console.error('Usage: node report.mjs TRACK_DIR NAME:START_SECONDS:END_SECONDS [...]');
  process.exit(2);
}

const [before, after, reference] = ['pre', 'post', 'ref'].map(name => {
  const bytes = fs.readFileSync(path.join(folder, `${name}.pcm`));
  if (!bytes.length || bytes.length % 2) throw new Error(`Invalid S16LE track: ${name}`);
  return Int16Array.from({ length: bytes.length / 2 }, (_, i) => bytes.readInt16LE(i * 2));
});
if (before.length !== after.length || before.length !== reference.length) {
  throw new Error('All tracks must have the same sample count');
}

function stats(track, start, end) {
  let energy = 0;
  let peak = 0;
  let clipped = 0;
  for (let i = start; i < end; i++) {
    const sample = track[i];
    energy += sample * sample;
    peak = Math.max(peak, Math.abs(sample));
    if (sample === -32768 || sample === 32767) clipped++;
  }
  return { rms: Math.sqrt(energy / (end - start)), peak, clipped };
}

function referenceMatch(track, start, end) {
  const from = Math.max(start, maxLag);
  const to = Math.min(end, reference.length - maxLag);
  if (to <= from) return null;
  const count = to - from;
  let nearSum = 0;
  let nearEnergy = 0;
  for (let i = from; i < to; i++) {
    nearSum += track[i];
    nearEnergy += track[i] * track[i];
  }
  nearEnergy -= nearSum ** 2 / count;
  if (nearEnergy <= 0) return null;
  let best = null;
  for (let lag = -maxLag; lag <= maxLag; lag++) {
    let refSum = 0;
    let refEnergy = 0;
    let cross = 0;
    for (let i = from; i < to; i++) {
      const far = reference[i - lag];
      refSum += far;
      refEnergy += far * far;
      cross += far * track[i];
    }
    refEnergy -= refSum ** 2 / count;
    if (refEnergy <= 0) continue;
    cross -= nearSum * refSum / count;
    const correlation = cross / Math.sqrt(nearEnergy * refEnergy);
    if (!best || Math.abs(correlation) > Math.abs(best.correlation)) {
      best = { lag_samples: lag, correlation, projected_rms: Math.abs(cross) / Math.sqrt(refEnergy * count) };
    }
  }
  return best;
}

function attenuation(beforeRms, afterRms) {
  return beforeRms > 0 && afterRms > 0 ? 20 * Math.log10(beforeRms / afterRms) : null;
}

const results = windows.map(window => {
  const [name, startText, endText, extra] = window.split(':');
  const validTime = value => /^\d+(?:\.\d+)?$/.test(value ?? '');
  const start = Math.round(Number(startText) * rate);
  const end = Math.round(Number(endText) * rate);
  if (!name || extra !== undefined || !validTime(startText) || !validTime(endText) || end <= start || end > before.length) {
    throw new Error(`Invalid measurement window: ${window}`);
  }
  const input = stats(before, start, end);
  const output = stats(after, start, end);
  const ref = stats(reference, start, end);
  const inputMatch = referenceMatch(before, start, end);
  const outputMatch = referenceMatch(after, start, end);
  return {
    name, start_seconds: start / rate, end_seconds: end / rate,
    before: input, after: output, reference: ref,
    total_attenuation_db: attenuation(input.rms, output.rms),
    before_reference_match: inputMatch,
    after_reference_match: outputMatch,
    projected_reference_attenuation_db: attenuation(inputMatch?.projected_rms, outputMatch?.projected_rms),
  };
});
console.log(JSON.stringify(results, null, 2));
