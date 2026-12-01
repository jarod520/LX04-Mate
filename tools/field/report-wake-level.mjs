import { readFileSync } from 'node:fs';

const [path, ...positions] = process.argv.slice(2);
if (!path || positions.length === 0) {
    throw new Error('Usage: node report-wake-level.mjs <mono-s16le.pcm> <fed_ms> [...]');
}
const pcm = readFileSync(path);
if (pcm.length % 2 !== 0) throw new Error('Expected 16-bit PCM');
const samplesPerMillisecond = 16;
const windowMs = 800;

function rms(fromMs, toMs) {
    const start = Math.round(fromMs * samplesPerMillisecond);
    const end = Math.round(toMs * samplesPerMillisecond);
    if (start < 0 || end > pcm.length / 2) return null;
    let power = 0;
    for (let sample = start; sample < end; sample++) {
        power += pcm.readInt16LE(sample * 2) ** 2;
    }
    return Math.sqrt(power / (end - start));
}

function relativeDb(level, reference) {
    return level > 0 && reference > 0 ? 20 * Math.log10(level / reference) : null;
}

for (const position of positions) {
    const fedMs = Number(position);
    if (!Number.isInteger(fedMs) || fedMs <= 0 || fedMs * samplesPerMillisecond > pcm.length / 2) {
        throw new Error(`Invalid keyword position: ${position}`);
    }
    for (const offsetMs of [120, 240, 360, 480]) {
        const end = fedMs - offsetMs;
        const start = end - windowMs;
        const candidateRms = rms(start, end);
        const precedingRms = rms(start - windowMs, start);
        const followingRms = rms(end, end + windowMs);
        console.log(JSON.stringify({ fed_ms: fedMs, offset_ms: offsetMs, candidate_rms: candidateRms,
            preceding_rms: precedingRms, following_rms: followingRms,
            preceding_delta_db: relativeDb(candidateRms, precedingRms),
            following_delta_db: relativeDb(candidateRms, followingRms) }));
    }
}
