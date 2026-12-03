// LX04 acoustic onset probe. Plays a short marker at the current media volume.
#include <aaudio/AAudio.h>
#include <inttypes.h>
#include <math.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>

#define BLOCK 160
#define MARKER_FRAMES 11520
#define PI 3.14159265358979323846
#define FREQ 1300
#define TIMEOUT_NS INT64_C(300000000)

static int64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * INT64_C(1000000000) + ts.tv_nsec;
}

static double ms(int64_t ns) { return (double)ns / 1000000; }

static AAudioStream *open_stream(bool input) {
    AAudioStreamBuilder *builder;
    AAudioStream *stream = NULL;
    if (AAudio_createStreamBuilder(&builder) != AAUDIO_OK) return NULL;
    AAudioStreamBuilder_setDirection(builder, input ? AAUDIO_DIRECTION_INPUT : AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSampleRate(builder, input ? 16000 : 48000);
    AAudioStreamBuilder_setChannelCount(builder, input ? 3 : 2);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    aaudio_result_t result = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    if (result != AAUDIO_OK) return NULL;
    if (AAudioStream_getSampleRate(stream) != (input ? 16000 : 48000) ||
        AAudioStream_getChannelCount(stream) != (input ? 3 : 2) ||
        AAudioStream_getSharingMode(stream) != AAUDIO_SHARING_MODE_SHARED ||
        AAudioStream_getFormat(stream) != AAUDIO_FORMAT_PCM_I16 ||
        AAudioStream_requestStart(stream) != AAUDIO_OK) {
        AAudioStream_close(stream);
        return NULL;
    }
    return stream;
}

static double marker_level(const int16_t *pcm, int channel) {
    double i = 0, q = 0;
    for (int n = 0; n < BLOCK; ++n) {
        double phase = (2 * PI * FREQ / 16000) * n;
        double sample = pcm[3 * n + channel];
        i += sample * cos(phase);
        q += sample * sin(phase);
    }
    return 2 * hypot(i, q) / BLOCK;
}

struct playback {
    AAudioStream *stream;
    int64_t open_ns, write_ns, written_ns, first_frame, anchor_frame, anchor_ns;
    aaudio_result_t timestamp_status;
};

static void *play_marker(void *arg) {
    struct playback *play = arg;
    int16_t marker[MARKER_FRAMES * 2];
    for (int i = 0; i < MARKER_FRAMES; ++i) {
        double envelope = fmin(1, fmin((i + 1) / 96.0, (MARKER_FRAMES-i) / 96.0));
        marker[2*i] = marker[2*i+1] = (int16_t)(4500 * envelope * sin((2 * PI * FREQ / 48000) * i));
    }
    play->open_ns = now_ns();
    play->stream = open_stream(false);
    if (!play->stream) return NULL;
    play->write_ns = now_ns();
    play->first_frame = AAudioStream_getFramesWritten(play->stream);
    if (AAudioStream_write(play->stream, marker, MARKER_FRAMES, TIMEOUT_NS) != MARKER_FRAMES)
        return NULL;
    play->written_ns = now_ns();
    play->timestamp_status = AAudioStream_getTimestamp(play->stream, CLOCK_MONOTONIC,
                                                      &play->anchor_frame, &play->anchor_ns);
    return NULL;
}

int main(void) {
    AAudioStream *input = open_stream(true);
    if (!input) return 2;
    int status = 1;
    struct playback play = {0};
    pthread_t playback_thread;
    bool thread_started = false;
    int16_t pcm[BLOCK * 3];
    double floor[3] = {0}, hit_level[3] = {0};
    int64_t hit_frame[3] = {-1, -1, -1}, hit_read_ns[3] = {0};
    int64_t anchor_frame = 0, anchor_ns = 0;
    aaudio_result_t input_ts = AAUDIO_ERROR_INVALID_STATE;
    for (int i = 0; i < 80; ++i) {
        if (AAudioStream_read(input, pcm, BLOCK, TIMEOUT_NS) != BLOCK) goto done;
        if (i < 20) continue;
        for (int channel = 0; channel < 3; ++channel)
            floor[channel] = fmax(floor[channel], marker_level(pcm, channel));
    }
    if (pthread_create(&playback_thread, NULL, play_marker, &play) != 0) goto done;
    thread_started = true;
    for (int i = 0; i < 90; ++i) {
        int64_t first = AAudioStream_getFramesRead(input);
        if (AAudioStream_read(input, pcm, BLOCK, TIMEOUT_NS) != BLOCK) goto done;
        int64_t read_ns = now_ns();
        for (int channel = 0; channel < 3; ++channel) {
            if (hit_frame[channel] >= 0) continue;
            double level = marker_level(pcm, channel);
            if (level < fmax(1.5, 4 * floor[channel])) continue;
            hit_frame[channel] = first;
            hit_read_ns[channel] = read_ns;
            hit_level[channel] = level;
        }
        if (input_ts != AAUDIO_OK)
            input_ts = AAudioStream_getTimestamp(input, CLOCK_MONOTONIC, &anchor_frame, &anchor_ns);
    }
    pthread_join(playback_thread, NULL);
    thread_started = false;
    if (!play.written_ns) goto done;
    printf("output route=%d open_ms=%.3f write_ms=%.3f first_frame=%" PRId64 " timestamp_status=%d",
           AAudioStream_getDeviceId(play.stream), ms(play.write_ns-play.open_ns),
           ms(play.written_ns-play.write_ns), play.first_frame, play.timestamp_status);
    if (play.timestamp_status == AAUDIO_OK)
        printf(" presentation_from_open_ms=%.3f", ms(play.anchor_ns-play.open_ns +
               (play.first_frame-play.anchor_frame)*INT64_C(1000000000)/48000));
    printf("\n");
    for (int channel = 0; channel < 3; ++channel) {
        printf("input channel=%d baseline=%.1f marker=%.1f timestamp_status=%d", channel,
               floor[channel], hit_level[channel], input_ts);
        if (hit_frame[channel] >= 0) {
            printf(" marker_read_from_open_ms=%.3f", ms(hit_read_ns[channel]-play.open_ns));
            if (input_ts == AAUDIO_OK)
                printf(" marker_block_from_open_ms=%.3f", ms(anchor_ns-play.open_ns +
                       (hit_frame[channel]-anchor_frame)*INT64_C(1000000000)/16000));
        }
        printf("\n");
    }
    printf("xruns input=%d output=%d\n", AAudioStream_getXRunCount(input), AAudioStream_getXRunCount(play.stream));
    status = hit_frame[0] >= 0 && hit_frame[1] >= 0 ? 0 : 3;
done:
    if (thread_started) pthread_join(playback_thread, NULL);
    if (play.stream) AAudioStream_close(play.stream);
    AAudioStream_close(input);
    return status;
}
