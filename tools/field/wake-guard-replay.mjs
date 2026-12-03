import assert from 'node:assert/strict';
import { once } from 'node:events';
import net from 'node:net';
import { readFile } from 'node:fs/promises';
import { resolve, dirname } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';

const [httpPort, gatewayPort, recordedCase] = process.argv.slice(2);
const base = `http://127.0.0.1:${httpPort}/api/v0`;
const device = 'lx04-mate';
const blockMs = 80;
const sampleRate = 16_000;
const samples = sampleRate * blockMs / 1000;
const voice = Buffer.alloc(samples * 2);
const silence = Buffer.alloc(samples * 2);
const louderVoice = Buffer.alloc(samples * 2);
for (let i = 0; i < samples; i++) {
    const level = Math.round(6000 * Math.sin(i * 2 * Math.PI * 240 / sampleRate));
    voice.writeInt16LE(level, i * 2);
    louderVoice.writeInt16LE(level * 2, i * 2);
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

const socket = net.createConnection({ port: Number(gatewayPort), host: '127.0.0.1' });
const lines = createInterface({ input: socket });
const send = frame => socket.write(`${JSON.stringify(frame)}\n`);
let seq = 0;

async function feed(count, speech, pcm = speech ? voice : silence) {
    const pcm_b64 = pcm.toString('base64');
    for (let i = 0; i < count; i++) {
        send({ type: 'audio_chunk', device, ts: Date.now(), seq: ++seq, pcm_b64,
            format: 's16le', sample_rate: sampleRate, channels: 1, layout: 'mono', vad_speech: speech });
        await delay(blockMs);
    }
}

async function replay(speechBlocks, louderBlocks = 0, holdAfterWakeBlocks = 0) {
    const previous = new Set((await get('voice/log')).events.map(event => event.seq));
    await feed(18, false);
    await feed(speechBlocks - louderBlocks, true);
    await feed(louderBlocks, true, louderVoice);
    const mic = (await get('mode')).devices.find(item => item.device === device)?.mic;
    assert.equal(mic?.vad?.endpoint?.kind, 'gateway_vad', 'The isolated Core must use the synthetic VAD decisions');
    assert.equal(mic.in_speech, true, 'The speech segment should be open before the keyword');
    send({ type: 'keyword', device, ts: Date.now(), seq: ++seq, keyword: '你好高达',
        fed_ms: speechBlocks * blockMs, rms_dbfs: -64, lag_ms: 40, kws_tier: 'real',
        wake_dur_ms: 827, max_gap_ms: 120, l2_passed: true });
    // Wait for the decision before feeding the quiet tail. The gateway can
    // process the tail while keyword dispatch is still waiting to run.
    let decision;
    for (let attempt = 0; attempt < 30 && !decision; attempt++) {
        const rows = (await get('voice/log')).events;
        decision = rows.find(event => event.device === device && !previous.has(event.seq) &&
            ['keyword_wake', 'kws_suspect_wake_dropped'].includes(event.kind));
        if (!decision) await delay(50);
    }
    assert(decision, 'Core did not record a keyword decision before the quiet tail');
    if (holdAfterWakeBlocks) {
        assert.equal(decision.kind, 'keyword_wake');
        await feed(holdAfterWakeBlocks, true);
        const mic = (await get('mode')).devices.find(item => item.device === device)?.mic;
        assert.equal(mic?.in_speech, true, 'The continued speech must keep the capture open');
        const afterHold = (await get('voice/log')).events
            .filter(event => event.device === device && event.seq > decision.seq);
        assert(!afterHold.some(event => ['mic_segment_closed', 'wake_ack', 'wake_ack_after_keyword_window'].includes(event.kind)),
            'The current wake cue path should remain deferred while the capture is open');
        console.log(JSON.stringify({ local_wake_seq: decision.seq, held_capture_ms: holdAfterWakeBlocks * blockMs,
            capture_open: true, cue_dispatched: false }));
    }
    await feed(15, false);
    const rows = (await get('voice/log')).events
        .filter(event => event.device === device && !previous.has(event.seq));
    console.log(JSON.stringify({ speech_blocks: speechBlocks, events: rows.map(event => ({
        seq: event.seq, kind: event.kind, reason: event.reason,
        open_speech_elapsed_ms: event.open_speech_elapsed_ms, pre_wake_speech_ms: event.pre_wake_speech_ms, wake_level_delta_db: event.wake_level_delta_db,
    })) }));
    return rows;
}

async function replayRecording(path) {
    const recording = JSON.parse(await readFile(path, 'utf8'));
    const pcm = await readFile(resolve(dirname(path), recording.pcm));
    assert(pcm.length > 0 && pcm.length % 2 === 0, 'Expected mono 16-bit PCM');
    const response = await fetch(`${base}/mode/${device}`, {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ wake_ack: { enabled: false }, proactive_asr_wake: false }),
        signal: AbortSignal.timeout(2000),
    });
    assert(response.ok, `Mode update returned HTTP ${response.status}`);
    const durationMs = pcm.length * 1000 / (2 * sampleRate);
    const candidates = recording.keywords.map(event => ({ ...event,
        inject_after_ms: event.inject_after_ms ?? event.fed_ms,
    }));
    assert(candidates.every(event => Number.isFinite(event.fed_ms) && event.fed_ms > 0 &&
        Number.isFinite(event.inject_after_ms) && event.inject_after_ms >= event.fed_ms &&
        event.inject_after_ms <= durationMs), 'Invalid keyword feed or injection position');
    candidates.sort((a, b) => a.inject_after_ms - b.inject_after_ms);
    const seen = new Map();
    async function collectRecent() {
        const { events } = await get('voice/log');
        for (const event of events) seen.set(event.seq, event);
    }
    await collectRecent();
    const baseline = Math.max(0, ...seen.keys());
    const epoch = seen.get(baseline)?.core_epoch;
    let pending, collectionError;
    let next = 0;
    for (let offset = 0; offset < pcm.length; offset += silence.length) {
        if ((offset / silence.length) % 12 === 0 && !pending) {
            pending = collectRecent().catch(error => { collectionError ??= error; })
                .finally(() => { pending = undefined; });
        }
        const chunk = pcm.subarray(offset, offset + silence.length);
        send({ type: 'audio_chunk', device, ts: Date.now(), seq: ++seq,
            pcm_b64: chunk.length === silence.length ? chunk.toString('base64') :
                Buffer.concat([chunk, silence.subarray(chunk.length)]).toString('base64'),
            format: 's16le', sample_rate: sampleRate, channels: 1, layout: 'mono' });
        await delay(blockMs);
        const fedMs = (offset + chunk.length) * 1000 / (2 * sampleRate);
        while (next < candidates.length && candidates[next].inject_after_ms <= fedMs) {
            const event = candidates[next++];
            send({ type: 'keyword', device, ts: Date.now(), seq: ++seq, keyword: event.keyword,
                fed_ms: event.fed_ms, rms_dbfs: -64, lag_ms: event.lag_ms, kws_tier: event.tier,
                wake_dur_ms: event.wake_dur_ms, max_gap_ms: event.max_gap_ms, l2_passed: event.l2_passed });
        }
    }
    await delay(300);
    const mic = (await get('mode')).devices.find(item => item.device === device)?.mic;
    assert.equal(mic?.vad?.endpoint?.kind, 'silero', 'The isolated Core must use Silero');
    assert(mic.vad.endpoint.stats.frames > 0, 'Silero did not process the recording');
    const keep = new Set(['keyword_source', 'keyword_wake', 'kws_suspect_wake_dropped',
        'mic_speech_started', 'mic_segment_closed']);
    // Rolling snapshots retain long replays even if the isolated Core has no journal export.
    await pending;
    await collectRecent();
    if (collectionError) throw collectionError;
    const rows = [...seen.values()].filter(event => event.seq > baseline).sort((a, b) => a.seq - b.seq);
    const replayEpoch = epoch ?? rows[0]?.core_epoch;
    for (const [index, event] of rows.entries()) {
        assert.equal(event.core_epoch, replayEpoch, 'Core epoch changed during replay');
        assert.equal(event.seq, baseline + index + 1, 'Gap in replay event sequence');
    }
    const events = rows.filter(event => event.device === device && keep.has(event.kind));
    const received = events.filter(event => event.kind === 'keyword_source').map(event => event.fed_ms);
    assert.deepEqual(received, candidates.map(event => event.fed_ms), 'Keyword inputs recorded by Core');
    console.log(JSON.stringify({ samples: pcm.length / 2, events: events.map(event => ({
        seq: event.seq, kind: event.kind, fed_ms: event.fed_ms, reason: event.reason, duration_ms: event.duration_ms,
        open_speech_elapsed_ms: event.open_speech_elapsed_ms, pre_wake_speech_ms: event.pre_wake_speech_ms, wake_level_delta_db: event.wake_level_delta_db,
    })) }));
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

    if (recordedCase) {
        await replayRecording(recordedCase);
    } else {
        const rejected = await replay(26);
        const drop = rejected.find(event => event.kind === 'kws_suspect_wake_dropped');
        assert.equal(drop?.reason, 'mid_segment_wake_trigger');
        assert.equal(drop.open_speech_elapsed_ms, 2080);
        assert.equal(drop.pre_wake_speech_ms, 1213);
        assert(!rejected.some(event => event.kind === 'keyword_wake'), 'The rejected case opened a wake');

        if (typeof drop.wake_level_delta_db === 'number') {
            assert(Math.abs(drop.wake_level_delta_db) < 0.01, 'Constant level should report 0 dB');
            const louder = await replay(26, 13);
            const louderDrop = louder.find(event => event.kind === 'kws_suspect_wake_dropped');
            assert.equal(louderDrop?.reason, 'mid_segment_wake_trigger');
            assert(Math.abs(louderDrop.wake_level_delta_db - 20 * Math.log10(2)) < 0.01,
                'Doubling amplitude should report a 6.02 dB rise');
            assert(!louder.some(event => event.kind === 'keyword_wake'), 'The level rise changed wake admission');
        }

        const admitted = await replay(10);
        assert(admitted.some(event => event.kind === 'keyword_wake'), 'The short case did not open a wake');
        assert(admitted.some(event => event.kind === 'kws_bare_wake_confirmed'), 'The short case did not confirm bare wake');

        const held = await replay(10, 0, 30);
        const closed = held.find(event => event.kind === 'mic_segment_closed');
        const cue = held.find(event => event.kind === 'wake_ack_after_keyword_window');
        assert(closed && cue && cue.seq > closed.seq, 'The deferred cue must follow capture closure');
    }
} finally {
    lines.close();
    socket.destroy();
}
