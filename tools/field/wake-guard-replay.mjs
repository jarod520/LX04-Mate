import assert from 'node:assert/strict';
import { once } from 'node:events';
import net from 'node:net';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';

const [httpPort, gatewayPort] = process.argv.slice(2).map(Number);
const base = `http://127.0.0.1:${httpPort}/api/v0`;
const device = 'lx04-mate';
const blockMs = 80;
const sampleRate = 16_000;
const samples = sampleRate * blockMs / 1000;
const voice = Buffer.alloc(samples * 2);
const silence = Buffer.alloc(samples * 2);
for (let i = 0; i < samples; i++) {
    voice.writeInt16LE(Math.round(6000 * Math.sin(i * 2 * Math.PI * 240 / sampleRate)), i * 2);
}

async function get(path) {
    const response = await fetch(`${base}/${path}`, { signal: AbortSignal.timeout(2000) });
    assert(response.ok, `${path} returned HTTP ${response.status}`);
    return response.json();
}

for (let attempt = 0; ; attempt++) {
    try { await get('voice/log'); break; }
    catch (error) {
        if (attempt === 20) throw error;
        await delay(400);
    }
}

const socket = net.createConnection({ port: gatewayPort, host: '127.0.0.1' });
const lines = createInterface({ input: socket });
const send = frame => socket.write(`${JSON.stringify(frame)}\n`);
let seq = 0;

async function feed(count, speech) {
    const pcm_b64 = (speech ? voice : silence).toString('base64');
    for (let i = 0; i < count; i++) {
        send({ type: 'audio_chunk', device, ts: Date.now(), seq: ++seq, pcm_b64,
            format: 's16le', sample_rate: sampleRate, channels: 1, layout: 'mono', vad_speech: speech });
        await delay(blockMs);
    }
}

async function replay(speechBlocks) {
    const previous = new Set((await get('voice/log')).events.map(event => event.seq));
    await feed(18, false);
    await feed(speechBlocks, true);
    const mic = (await get('mode')).devices.find(item => item.device === device)?.mic;
    assert.equal(mic?.vad?.endpoint?.kind, 'gateway_vad', 'The isolated Core must use the synthetic VAD decisions');
    assert.equal(mic.in_speech, true, 'The speech segment should be open before the keyword');
    send({ type: 'keyword', device, ts: Date.now(), seq: ++seq, keyword: '你好高达',
        fed_ms: speechBlocks * blockMs, rms_dbfs: -64, lag_ms: 40, kws_tier: 'real',
        wake_dur_ms: 827, max_gap_ms: 120, l2_passed: true });
    await feed(15, false);
    const rows = (await get('voice/log')).events
        .filter(event => event.device === device && !previous.has(event.seq));
    console.log(JSON.stringify({ speech_blocks: speechBlocks, events: rows.map(event => ({
        seq: event.seq, kind: event.kind, reason: event.reason,
        open_speech_elapsed_ms: event.open_speech_elapsed_ms, pre_wake_speech_ms: event.pre_wake_speech_ms,
    })) }));
    return rows;
}

try {
    await once(socket, 'connect', { signal: AbortSignal.timeout(3000) });
    const greeting = once(lines, 'line', { signal: AbortSignal.timeout(3000) });
    send({ type: 'hello', protocol: 2, supported_versions: [2, 1, 0], min_protocol: 0,
        gateway: 'home-mate-gateway-linux', gateway_version: '0.0.1', devices: [{ stable_id: device,
            model: 'LX04', capabilities: ['wake_event', 'audio_in', 'audio_out'], audio_profile: 'lx04' }] });
    assert.equal(JSON.parse((await greeting)[0]).type, 'hello_ack');
    send({ type: 'mic_report', device, active: true, layout: 'mono', sample_rate: sampleRate,
        channels: 1, detail: 'synthetic' });

    const rejected = await replay(26);
    const drop = rejected.find(event => event.kind === 'kws_suspect_wake_dropped');
    assert.equal(drop?.reason, 'mid_segment_wake_trigger');
    assert.equal(drop.open_speech_elapsed_ms, 2080);
    assert.equal(drop.pre_wake_speech_ms, 1213);
    assert(!rejected.some(event => event.kind === 'keyword_wake'), 'The rejected case opened a wake');

    const admitted = await replay(10);
    assert(admitted.some(event => event.kind === 'keyword_wake'), 'The short case did not open a wake');
    assert(admitted.some(event => event.kind === 'kws_bare_wake_confirmed'), 'The short case did not confirm bare wake');
} finally {
    lines.close();
    socket.destroy();
}
