#include <aaudio/AAudio.h>
#include <speex/speex_echo.h>
#include <inttypes.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static int16_t captures[192000][3];
static int16_t noise[4093];

static void prepare_noise(int level) {
    uint32_t state = UINT32_C(0x1b873593);
    int filtered = 0;
    for (unsigned i = 0; i < sizeof(noise) / sizeof(noise[0]); i++) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        filtered = (filtered + ((state & 1) ? level : -level)) / 2;
        noise[i] = (int16_t)filtered;
    }
}

static void report_alignment(int rate) {
    for (int mic = 0; mic < 2; mic++) {
        int best_lag = 0;
        double best = 0;
        for (int lag = -320; lag <= 320; lag++) {
            int64_t cross = 0, reference_energy = 0, mic_energy = 0;
            for (int i = rate * 6 / 5; i < rate * 12 / 5; i += 4) {
                const int ref = captures[i][2];
                const int near = captures[i + lag][mic];
                cross += ref * near;
                reference_energy += ref * ref;
                mic_energy += near * near;
            }
            if (reference_energy == 0 || mic_energy == 0) continue;
            const double corr = cross / sqrt((double)reference_energy * mic_energy);
            if (fabs(corr) > fabs(best)) {
                best_lag = lag;
                best = corr;
            }
        }
        printf("reference_correlation mic=%d lag_samples=%d lag_ms=%.3f corr=%.3f\n",
               mic + 1, best_lag, 1000.0 * best_lag / rate, best);
    }
}

static int report_aec_gain(int rate, int gain) {
    const int frame = 320;
    const int tail = 2560;
    for (int mic = 0; mic < 2; mic++) {
        SpeexEchoState *aec = speex_echo_state_init(frame, tail);
        if (!aec) return 8;
        speex_echo_ctl(aec, SPEEX_ECHO_SET_SAMPLING_RATE, &rate);
        int16_t near[320], far[320], clean[320];
        uint64_t before[3] = {0}, after[3] = {0}, ref[3] = {0};
        for (int offset = 0; offset < 12 * rate; offset += frame) {
            for (int i = 0; i < frame; i++) {
                near[i] = captures[offset + i][mic] * gain;
                far[i] = captures[offset + i][2] * gain;
            }
            speex_echo_cancellation(aec, near, far, clean);
            int window = offset < rate * 3 / 5 ? 0 : offset >= rate * 2 && offset < rate * 5 ? 1 : offset >= rate * 7 && offset < rate * 10 ? 2 : -1;
            if (window < 0) continue;
            for (int i = 0; i < frame; i++) {
                before[window] += (int64_t)near[i] * near[i];
                after[window] += (int64_t)clean[i] * clean[i];
                ref[window] += (int64_t)far[i] * far[i];
            }
        }
        speex_echo_state_destroy(aec);
        const char *names[] = {"quiet", "2-5s", "7-10s"};
        for (int window = 0; window < 3; window++) {
            printf("aec gain=%d mic=%d window=%s bypass=%" PRIu64 " processed=%" PRIu64 " reference=%" PRIu64 " attenuation_db=%.2f\n",
                gain, mic + 1, names[window], before[window], after[window], ref[window],
                10.0 * log10(((double)before[window] + 1) / ((double)after[window] + 1)));
        }
    }
    return 0;
}

static int64_t monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * INT64_C(1000000000) + ts.tv_nsec;
}

int main(int argc, char **argv) {
    const int marked_record = argc == 3 && !strcmp(argv[1], "input-record-wake");
    const int record = marked_record || ((argc == 3 || argc == 4) && !strcmp(argv[1], "input-record"));
    int record_seconds = marked_record ? 120 : 20;
    if (record && argc == 4) {
        char *end;
        const long seconds = strtol(argv[3], &end, 10);
        if (*end || seconds < 20 || seconds > 180) return 2;
        record_seconds = (int)seconds;
    }
    if (!record && (argc != 2 || (strcmp(argv[1], "input") && strcmp(argv[1], "input3") && strcmp(argv[1], "output") && strcmp(argv[1], "input-align") && strcmp(argv[1], "output-noise") && strcmp(argv[1], "input-aec") && strcmp(argv[1], "output-aec") && strcmp(argv[1], "input-coexist") && strcmp(argv[1], "cue")))) return 2;
    const double tone_peak = !strcmp(argv[1], "cue") ? 8192.0 : 850.0;
    const int input = strncmp(argv[1], "input", 5) == 0;
    const int align = !strcmp(argv[1], "input-align");
    const int aec_input = !strcmp(argv[1], "input-aec");
    const int aec_output = !strcmp(argv[1], "output-aec");
    const int use_noise = !strcmp(argv[1], "output-noise") || aec_output;
    const int coexist = !strcmp(argv[1], "input-coexist");
    if (use_noise) prepare_noise(aec_output ? 4000 : 850);
    const int wanted_channels = (!strcmp(argv[1], "input3") || align || aec_input || coexist || record) ? 3 : 2;
    const int rate = input ? 16000 : 48000;
    AAudioStreamBuilder *builder = NULL;
    AAudioStream *stream = NULL;
    aaudio_result_t result = AAudio_createStreamBuilder(&builder);
    if (result != AAUDIO_OK) {
        printf("create result=%s (%d)\n", AAudio_convertResultToText(result), result);
        return 3;
    }
    AAudioStreamBuilder_setDirection(builder, input ? AAUDIO_DIRECTION_INPUT : AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSharingMode(builder, AAUDIO_SHARING_MODE_SHARED);
    AAudioStreamBuilder_setPerformanceMode(builder, AAUDIO_PERFORMANCE_MODE_NONE);
    AAudioStreamBuilder_setSampleRate(builder, rate);
    AAudioStreamBuilder_setChannelCount(builder, wanted_channels);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    result = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    printf("open result=%s (%d)\n", AAudio_convertResultToText(result), result);
    if (result != AAUDIO_OK) return 4;
    const int actual_rate = AAudioStream_getSampleRate(stream);
    const int channels = AAudioStream_getChannelCount(stream);
    const int format = AAudioStream_getFormat(stream);
    const int sharing = AAudioStream_getSharingMode(stream);
    printf("stream rate=%d channels=%d format=%d sharing=%d device=%d burst=%d capacity=%d\n",
           actual_rate, channels, format, sharing, AAudioStream_getDeviceId(stream),
           AAudioStream_getFramesPerBurst(stream), AAudioStream_getBufferCapacityInFrames(stream));
    FILE *raw = NULL;
    int rc = 5;
    if (actual_rate != rate || channels != wanted_channels || format != AAUDIO_FORMAT_PCM_I16 ||
        (record && sharing != AAUDIO_SHARING_MODE_SHARED)) goto done;
    result = AAudioStream_requestStart(stream);
    printf("start result=%s (%d)\n", AAudio_convertResultToText(result), result);
    if (result != AAUDIO_OK) goto done;
    if (record) {
        raw = fopen(argv[2], "wb");
        if (!raw) {
            perror("open recording");
            goto done;
        }
        printf("CAPTURE_READY seconds=%d channels=3 rate=16000\n", record_seconds);
        fflush(stdout);
    }
    const int target = rate * (record ? record_seconds : input ? (coexist ? 30 : aec_input ? 12 : 3) : (aec_output ? 10 : 2));
    const int block = rate / 50;
    const int ramp = rate / 40;
    int16_t samples[960 * 3];
    int frames = 0, different = 0, nonzero[3] = {0};
    uint64_t energy[3] = {0};
    double tone_sin[3] = {0}, tone_cos[3] = {0};
    int peak[3] = {0};
    const int64_t started = monotonic_ns();
    while (frames < target && monotonic_ns() - started < ((int64_t)target / rate + 2) * INT64_C(1000000000)) {
        const int want = target - frames < block ? target - frames : block;
        if (input) {
            result = AAudioStream_read(stream, samples, want, INT64_C(300000000));
        } else {
            for (int i = 0; i < want; i++) {
                int n = frames + i;
                double gain = n < ramp ? (double)n / ramp : 1.0;
                if (target - n < ramp) gain = (double)(target - n) / ramp;
                const double sample = use_noise ? noise[(n / 3) % 4093] : tone_peak * sin(6.283185307179586 * 440.0 * n / rate);
                const int16_t s = (int16_t)(gain * sample);
                samples[2 * i] = samples[2 * i + 1] = s;
            }
            result = AAudioStream_write(stream, samples, want, INT64_C(300000000));
        }
        if (result < 0) {
            printf("io result=%s (%d) frames=%d\n", AAudio_convertResultToText(result), result, frames);
            break;
        }
        if (raw && fwrite(samples, sizeof(int16_t) * channels, result, raw) != (size_t)result) {
            perror("write recording");
            break;
        }
        if (input) {
            for (int i = 0; i < result; i++) {
                const int sample_index = frames + i;
                const double angle = 6.283185307179586 * 440.0 * sample_index / rate;
                different += samples[channels * i] != samples[channels * i + 1];
                for (int ch = 0; ch < channels; ch++) {
                    const int value = samples[channels * i + ch];
                    const int abs = value < 0 ? -value : value;
                    if (align || aec_input) captures[sample_index][ch] = (int16_t)value;
                    nonzero[ch] += value != 0;
                    if (abs > peak[ch]) peak[ch] = abs;
                    energy[ch] += (uint64_t)(value * value);
                    if (!coexist && !record) {
                        tone_sin[ch] += value * sin(angle);
                        tone_cos[ch] += value * cos(angle);
                    }
                }
                if (!align && !aec_input && !coexist && !record && (sample_index + 1) % (rate / 5) == 0) {
                    const int window = sample_index / (rate / 5);
                    printf("tone window_ms=%d amplitude=%.2f,%.2f,%.2f\n", window * 200,
                           10.0 * hypot(tone_sin[0], tone_cos[0]) / rate,
                           10.0 * hypot(tone_sin[1], tone_cos[1]) / rate,
                           10.0 * hypot(tone_sin[2], tone_cos[2]) / rate);
                    memset(tone_sin, 0, sizeof(tone_sin));
                    memset(tone_cos, 0, sizeof(tone_cos));
                }
            }
        }
        if (record && (marked_record || record_seconds == 20)) {
            const int count = marked_record ? 10 : 3;
            const int first_seconds = marked_record ? 20 : 5;
            const int interval_seconds = marked_record ? 8 : 4;
            for (int i = 0; i < count; i++) {
                const int seconds = first_seconds + i * interval_seconds;
                const int marker_frame = rate * seconds;
                if (frames < marker_frame && frames + result >= marker_frame) {
                    printf("SAY_WAKE attempt=%d frame=%d seconds=%d\n", i + 1, marker_frame, seconds);
                    fflush(stdout);
                }
            }
        }
        frames += result;
    }
    printf("io mode=%s frames=%d target=%d elapsed_ms=%" PRId64 " state=%d xruns=%d device=%d\n",
           argv[1], frames, target, (monotonic_ns() - started) / 1000000,
           AAudioStream_getState(stream), AAudioStream_getXRunCount(stream), AAudioStream_getDeviceId(stream));
    if (input && frames > 0) {
        printf("input_stats nonzero=%d,%d,%d peak=%d,%d,%d rms=%.2f,%.2f,%.2f different_frames=%d\n",
               nonzero[0], nonzero[1], nonzero[2], peak[0], peak[1], peak[2], sqrt((double)energy[0] / frames),
               sqrt((double)energy[1] / frames), sqrt((double)energy[2] / frames), different);
    }
    if (!input && frames == target) {
        const int64_t drain_started = monotonic_ns();
        const struct timespec poll = {0, 10000000};
        while (AAudioStream_getFramesRead(stream) < frames &&
               monotonic_ns() - drain_started < INT64_C(400000000)) {
            nanosleep(&poll, NULL);
        }
        printf("drain read=%" PRId64 " written=%" PRId64 "\n",
               AAudioStream_getFramesRead(stream), AAudioStream_getFramesWritten(stream));
    }
    result = AAudioStream_requestStop(stream);
    printf("stop result=%s (%d)\n", AAudio_convertResultToText(result), result);
    rc = frames == target && result == AAUDIO_OK ? 0 : 6;
done:
    if (raw && fclose(raw) != 0) {
        perror("close recording");
        rc = 6;
    }
    result = AAudioStream_close(stream);
    printf("close result=%s (%d)\n", AAudio_convertResultToText(result), result);
    if (align && rc == 0 && result == AAUDIO_OK) report_alignment(rate);
    if (aec_input && rc == 0 && result == AAUDIO_OK) {
        int max_peak = peak[0] > peak[1] ? peak[0] : peak[1];
        if (peak[2] > max_peak) max_peak = peak[2];
        for (int gain = 1; gain <= 64 && max_peak <= INT16_MAX / gain && rc == 0; gain *= 8) rc = report_aec_gain(rate, gain);
    }
    return result == AAUDIO_OK ? rc : 7;
}
