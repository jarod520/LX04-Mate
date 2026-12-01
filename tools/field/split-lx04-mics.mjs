import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const [, , inputPath, outputDir] = process.argv;
if (!inputPath || !outputDir) throw new Error('Usage: node split-lx04-mics.mjs <input.pcm> <new-output-directory>');
const pcm = readFileSync(inputPath);
const frameBytes = 6;
if (!pcm.length || pcm.length % frameBytes !== 0) throw new Error('Expected interleaved 3-channel S16LE PCM');

const frames = pcm.length / frameBytes;
const mic0 = Buffer.alloc(frames * 2);
const mic1 = Buffer.alloc(frames * 2);
const mean = Buffer.alloc(frames * 2);
for (let frame = 0; frame < frames; frame++) {
  const left = pcm.readInt16LE(frame * frameBytes);
  const right = pcm.readInt16LE(frame * frameBytes + 2);
  mic0.writeInt16LE(left, frame * 2);
  mic1.writeInt16LE(right, frame * 2);
  mean.writeInt16LE(Math.trunc((left + right) / 2), frame * 2);
}
mkdirSync(outputDir);
writeFileSync(join(outputDir, 'mic0.pcm'), mic0);
writeFileSync(join(outputDir, 'mic1.pcm'), mic1);
writeFileSync(join(outputDir, 'mean.pcm'), mean);
