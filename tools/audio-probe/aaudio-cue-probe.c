#include <aaudio/AAudio.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { channels = 2, sample_rate = 48000, period = 2048 };

static int64_t monotonic_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int exercise(const int16_t *pcm, int total, int prime, int use_stop) {
    AAudioStreamBuilder *builder = NULL;
    AAudioStream *stream = NULL;
    if (AAudio_createStreamBuilder(&builder) != AAUDIO_OK) return 1;
    AAudioStreamBuilder_setDirection(builder, AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSharingMode(builder, AAUDIO_SHARING_MODE_SHARED);
    AAudioStreamBuilder_setSampleRate(builder, sample_rate);
    AAudioStreamBuilder_setChannelCount(builder, channels);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    int result = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    if (result < 0 || !stream) return 2;
    const int capacity = AAudioStream_getBufferCapacityInFrames(stream);
    const int burst = AAudioStream_getFramesPerBurst(stream);
    int primed = 0, written = 0, first = -1, before = -1, after = -1;
    int max_write_ms = 0, state = -1;
    if (AAudioStream_getSampleRate(stream) != sample_rate ||
        AAudioStream_getChannelCount(stream) != channels ||
        AAudioStream_getFormat(stream) != AAUDIO_FORMAT_PCM_I16 ||
        AAudioStream_getSharingMode(stream) != AAUDIO_SHARING_MODE_SHARED) {
        result = -1;
        goto done;
    }
    if (prime) {
        primed = AAudioStream_write(stream, pcm, total < period ? total : period, 0);
        if (primed < 0) { result = primed; goto done; }
        written = primed;
    }
    result = AAudioStream_requestStart(stream);
    if (result < 0) goto done;
    while (written < total) {
        const int requested = total - written < period ? total - written : period;
        const int64_t started = monotonic_ms();
        result = AAudioStream_write(stream, pcm + (size_t)written * channels, requested, 350000000);
        const int elapsed = (int)(monotonic_ms() - started);
        if (elapsed > max_write_ms) max_write_ms = elapsed;
        if (result <= 0) { if (!result) result = -2; goto done; }
        written += result;
        if (first < 0) first = AAudioStream_getXRunCount(stream);
    }
    before = AAudioStream_getXRunCount(stream);
    result = 0;
    if (use_stop) {
        result = AAudioStream_requestStop(stream);
        if (result < 0) goto done;
        const int64_t deadline = monotonic_ms() + 700;
        aaudio_stream_state_t current = AAudioStream_getState(stream);
        while (current == AAUDIO_STREAM_STATE_STOPPING) {
            const int64_t remaining = deadline - monotonic_ms();
            if (remaining <= 0) break;
            aaudio_stream_state_t next = current;
            result = AAudioStream_waitForStateChange(stream, current, &next, remaining * 1000000);
            if (result < 0) break;
            current = next;
        }
        if (result >= 0 && current != AAUDIO_STREAM_STATE_STOPPED) result = -3;
    } else {
        int64_t deadline = monotonic_ms() + 500;
        while (AAudioStream_getFramesRead(stream) < AAudioStream_getFramesWritten(stream) &&
               monotonic_ms() < deadline)
            usleep(5000);
        if (AAudioStream_getFramesRead(stream) < AAudioStream_getFramesWritten(stream)) result = -4;
    }
    after = AAudioStream_getXRunCount(stream);
done:
    state = AAudioStream_getState(stream);
    printf("prime=%d stop=%d primed=%d burst=%d capacity=%d input=%d written=%d read=%" PRId64
           " first_xruns=%d stream_xruns=%d closed_xruns=%d max_write_ms=%d state=%d result=%d\n",
           prime, use_stop, primed, burst, capacity, total, written, AAudioStream_getFramesRead(stream),
           first, before, after, max_write_ms, state, result);
    fflush(stdout);
    AAudioStream_close(stream);
    return result < 0;
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *file = fopen(argv[1], "rb");
    if (!file) return 2;
    int16_t *pcm = malloc(480000 * sizeof(*pcm));
    if (!pcm) { fclose(file); return 2; }
    size_t samples = fread(pcm, sizeof(*pcm), 480000, file);
    if (!samples || samples % channels || !feof(file)) {
        fclose(file);
        free(pcm);
        return 2;
    }
    fclose(file);
    int failed = 0;
    for (int order = 0; order < 3; ++order) {
        for (int pass = 0; pass < 3; ++pass) {
            int mode = (order + pass) % 3;
            failed |= exercise(pcm, (int)samples / channels, mode != 0, mode == 2);
            usleep(250000);
        }
    }
    free(pcm);
    return failed;
}
