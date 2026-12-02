#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/prctl.h>
#include <signal.h>
#include <unistd.h>
#include <time.h>
#include <inttypes.h>
#include <pthread.h>

#include "spatial-reference.h"

static _Atomic unsigned calls, output_bytes, wake_callbacks, submitted_frames;
static _Atomic unsigned wake_standard, wake_suspect;
static FILE *out;
// Measured delay from input microphone samples to enhanced PCM on LX04.
#define LX04_ALIGNMENT_FRAMES 1920u
#define REFERENCE_RING_FRAMES 16000u
static int paired_output;
static int16_t reference_ring[REFERENCE_RING_FRAMES];
static pthread_mutex_t reference_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t reference_written;
static uint64_t paired_frames;
static struct spatial_reference spatial;
static int spatial_enabled;
static uint64_t spatial_processing_ns, spatial_max_block_ns;

static uint64_t time_ns(void) {
    struct timespec stamp;
    if (clock_gettime(CLOCK_MONOTONIC, &stamp)) _exit(7);
    return (uint64_t)stamp.tv_sec * UINT64_C(1000000000) + (uint64_t)stamp.tv_nsec;
}

static void save_reference(const int16_t *input, unsigned frames) {
    const uint64_t start = spatial_enabled ? time_ns() : 0;
    pthread_mutex_lock(&reference_lock);
    for (unsigned i = 0; i < frames; ++i) {
        const int16_t left = input[3*i], right = input[3*i+1];
        if (spatial_enabled) {
            int16_t filtered[SPATIAL_HOP];
            const unsigned count = spatial_push(&spatial, left, right, filtered);
            for (unsigned j = 0; j < count; ++j) {
                reference_ring[reference_written++ % REFERENCE_RING_FRAMES] = filtered[j];
            }
        } else {
            const int32_t mean = ((int32_t)left + right) / 2;
            reference_ring[reference_written++ % REFERENCE_RING_FRAMES] = (int16_t)mean;
        }
    }
    pthread_mutex_unlock(&reference_lock);
    if (spatial_enabled) {
        const uint64_t elapsed = time_ns() - start;
        spatial_processing_ns += elapsed;
        if (elapsed > spatial_max_block_ns) spatial_max_block_ns = elapsed;
    }
}

static void write_paired(const int16_t *enhanced, unsigned frames) {
    // Existing callback validation caps the payload at 32,000 samples.
    static int16_t output[64000];
    flockfile(out);
    pthread_mutex_lock(&reference_lock);
    for (unsigned i = 0; i < frames; ++i) {
        const uint64_t position = paired_frames + i;
        int16_t reference = 0;
        if (position >= LX04_ALIGNMENT_FRAMES) {
            const uint64_t index = position - LX04_ALIGNMENT_FRAMES;
            if (index >= reference_written || reference_written - index > REFERENCE_RING_FRAMES) {
                fprintf(stderr, "[vpm] aligned reference unavailable at %" PRIu64 "\n", index);
                _exit(8);
            }
            reference = reference_ring[index % REFERENCE_RING_FRAMES];
        }
        output[2*i] = enhanced[i];
        output[2*i+1] = reference;
    }
    paired_frames += frames;
    pthread_mutex_unlock(&reference_lock);
    if (fwrite(output, sizeof(int16_t) * 2, frames, out) != frames) _exit(5);
    funlockfile(out);
}
static void ignore_event(void *ctx, const void *data) { (void)ctx; (void)data; }
static int wakeup(void *ctx, const void *data, int kind) {
    (void)ctx;
    if (data) {
        ++wake_callbacks;
        // MiVpmService sends nonzero kinds through its suspect notification path.
        if (kind == 0) {
            ++wake_standard;
        } else {
            ++wake_suspect;
        }
        fprintf(stderr, "stock_wakeup_callback kind=%d submitted_frames=%u\n",
                kind, atomic_load(&submitted_frames));
    }
    return 0;
}
static void log_event(int level, const char *tag, const char *fmt, ...) {
    (void)level; (void)tag; (void)fmt;
}
static void processed(void *ctx, const uint32_t *data) {
    (void)ctx;
    if (!data || data[0] != 1 || !data[6] || !data[2] || data[2] > 64000 || data[2] % 2) return;
    if (paired_output) {
        write_paired((const int16_t *)(uintptr_t)data[6], data[2] / sizeof(int16_t));
    } else if (fwrite((const void *)(uintptr_t)data[6], 1, data[2], out) != data[2]) {
        _exit(5);
    }
    ++calls;
    output_bytes += data[2];
}
int main(int argc, char **argv) {
    int stock_start = 0;
    int live_fifo = 0;
    int drain_full = 0;
    int stream = 0;
    int trace_feed = 0;
    unsigned pace_us = 20000;
    int custom_pace = 0;
    const char *config_dir = NULL;
    const char *spatial_profile = NULL;
    for (int i = 1; i < argc; ++i) {
        if (!stock_start && strcmp(argv[i], "--stock-start") == 0) {
            stock_start = 1;
        } else if (!live_fifo && strcmp(argv[i], "--live-fifo") == 0) {
            live_fifo = 1;
        } else if (!stream && strcmp(argv[i], "--stdio") == 0) {
            stream = 1;
        } else if (!drain_full && strcmp(argv[i], "--drain-full") == 0) {
            drain_full = 1;
        } else if (!paired_output && strcmp(argv[i], "--paired-output") == 0) {
            paired_output = 1;
        } else if (!spatial_profile && strcmp(argv[i], "--spatial-reference-profile") == 0 && i + 1 < argc) {
            spatial_profile = argv[++i];
        } else if (!trace_feed && strcmp(argv[i], "--trace-feed") == 0) {
            trace_feed = 1;
        } else if (!custom_pace && strcmp(argv[i], "--pace-us") == 0 && i + 1 < argc) {
            const char *value = argv[++i];
            char *end;
            const unsigned long parsed = strtoul(value, &end, 10);
            if (*value < '0' || *value > '9' || *end || parsed < 20000 || parsed > 100000) {
                fprintf(stderr, "--pace-us requires 20000 to 100000 microseconds\n");
                return 1;
            }
            pace_us = (unsigned)parsed;
            custom_pace = 1;
        } else if (!config_dir && strcmp(argv[i], "--config-dir") == 0 &&
                   i + 1 < argc && argv[i + 1][0] && argv[i + 1][0] != '-') {
            config_dir = argv[++i];
        } else {
            fprintf(stderr, "usage: %s [--stock-start] [--config-dir DIR] [--live-fifo | --stdio] [--drain-full] [--pace-us N] [--trace-feed] [--paired-output [--spatial-reference-profile FILE]]\n", argv[0]);
            return 1;
        }
    }
    if (paired_output && (!stock_start || (!live_fifo && !stream))) {
        fprintf(stderr, "--paired-output requires --stock-start and --live-fifo or --stdio\n");
        return 1;
    }
    if (spatial_profile) {
        if (!paired_output || spatial_init(&spatial, spatial_profile)) {
            fprintf(stderr, "[vpm] spatial profile invalid or paired output unavailable\n");
            return 1;
        }
        spatial_enabled = 1;
    }
    if (!config_dir) config_dir = "/vendor/etc/hrsc";
    if (stream && (!stock_start || live_fifo || drain_full)) return 1;
    if (custom_pace && (live_fifo || stream)) {
        fprintf(stderr, "--pace-us is only available for file replay\n");
        return 1;
    }
    if (trace_feed && (live_fifo || stream)) {
        fprintf(stderr, "--trace-feed is only available for file replay\n");
        return 1;
    }
    if (live_fifo) {
        struct stat input_stat, output_stat;
        if (lstat("record.pcm", &input_stat) || !S_ISFIFO(input_stat.st_mode) ||
            lstat("processed.pcm", &output_stat) || !S_ISFIFO(output_stat.st_mode)) {
            fprintf(stderr, "--live-fifo requires record.pcm and processed.pcm FIFOs\n");
            return 1;
        }
    }
    FILE *in;
    if (stream) {
        const pid_t parent = getppid();
        if (parent == 1 || prctl(PR_SET_PDEATHSIG, SIGKILL) || parent != getppid()) return 1;
        const int pcm_fd = dup(STDOUT_FILENO);
        if (pcm_fd < 0 || dup2(STDERR_FILENO, STDOUT_FILENO) < 0) return 1;
        in = stdin;
        out = fdopen(pcm_fd, "wb");
    } else {
        in = fopen("record.pcm", "rb");
        out = fopen("processed.pcm", "wb");
    }
    if (!in || !out) return 1;
    setvbuf(out, NULL, _IONBF, 0);
    _Static_assert(sizeof(void *) == 4, "ARMv7 ABI required");
    // Private ABI for the LX04 firmware documented in the handoff notes.
    static uint32_t config[25];
    static int16_t frame[960];
    void *lib = dlopen("/system/lib/libvpm.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    int (*init)(uint32_t *) = (void *)dlsym(lib,"vpm_init");
    int (*start)(void) = (void *)dlsym(lib,"vpm_start");
    void (*feed)(uint32_t *) = (void *)dlsym(lib,"vpm_process");
    int (*stop)(void) = (void *)dlsym(lib,"vpm_stop");
    int (*release)(void) = (void *)dlsym(lib,"vpm_release");
    if (!init || !start || !feed || !stop || !release) return 1;
    // MiVpmService::VpmWrapper::init storage order on firmware 1763530915.
    // Keep the original probe values for comparisons without --stock-start.
    config[0] = stock_start ? 16000 : 3;
    config[1] = stock_start ? 3 : 2;
    config[6] = stock_start ? 2 : 0;
    config[3] = 16000;
    config[4] = 1;
    config[7] = config[8] = 600;
    config[9] = 6000;
    config[10] = 400;
    config[11] = config[12] = 1;
    config[13] = 1; // Enable the enhanced PCM callback.
    config[14] = 0x3e99999a;
    config[15] = 1;
    config[16] = (uintptr_t)config_dir;
    config[18] = (uintptr_t)log_event;
    for (unsigned i = 19; i < 25; ++i) config[i] = (uintptr_t)ignore_event;
    config[20] = (uintptr_t)wakeup;
    config[23] = (uintptr_t)processed;
    int result = init(config);
    fprintf(stderr,"init=%d\n",result);
    if (result) return 2;
    result = start();
    fprintf(stderr,"start=%d\n",result);
    if (result) return 3;
    if (stock_start) {
        int (*set_paras)(const void *) = (void *)dlsym(lib, "vpm_set_paras");
        uint32_t timeout_ms = 6000;
        struct { uint32_t key; const uint32_t *value; } parameter = {1, &timeout_ms};
        const int status = set_paras ? set_paras(&parameter) : -1;
        fprintf(stderr, "stock_start_parameter=%d\n", status);
        if (status) {
            stop();
            release();
            return 6;
        }
    }
    uint32_t input[5] = {sizeof(frame), 0, 0, 0, (uintptr_t)frame};
    unsigned input_blocks = 0;
    size_t bytes;
    while ((bytes = fread(frame, 1, sizeof(frame), in)) == sizeof(frame)) {
        // Publish the input cursor before feed, which may invoke callbacks synchronously.
        atomic_fetch_add(&submitted_frames, sizeof(frame) / (3 * sizeof(frame[0])));
        if (trace_feed) {
            struct timespec stamp;
            if (clock_gettime(CLOCK_REALTIME, &stamp)) return 7;
            fprintf(stderr, "feed realtime=%" PRId64 ".%09ld submitted_frames=%u\n",
                    (int64_t)stamp.tv_sec, stamp.tv_nsec, atomic_load(&submitted_frames));
        }
        if (paired_output) save_reference(frame, sizeof(frame) / (3 * sizeof(frame[0])));
        feed(input);
        ++input_blocks;
        if (drain_full && input_blocks % 500 == 0) {
            fprintf(stderr, "checkpoint submitted=%u emitted=%u\n",
                    atomic_load(&submitted_frames), atomic_load(&output_bytes) / 2);
        }
        if (!live_fifo && !stream) usleep(pace_us);
    }
    const int input_ok = bytes == 0 && !ferror(in) && input_blocks > 0;
    fclose(in);
    if (drain_full) {
        const unsigned expected_bytes = atomic_load(&submitted_frames) * sizeof(int16_t);
        const unsigned bytes_at_eof = atomic_load(&output_bytes);
        unsigned waited_ms = 0;
        while (input_ok && waited_ms < 9000 && atomic_load(&output_bytes) < expected_bytes) {
            usleep(100000);
            waited_ms += 100;
        }
        fprintf(stderr, "drain bytes_at_eof=%u expected_bytes=%u waited_ms=%u\n",
                bytes_at_eof, expected_bytes, waited_ms);
    } else {
        usleep(400000);
    }
    const unsigned blocks = atomic_load(&calls);
    const unsigned emitted = atomic_load(&output_bytes);
    fprintf(stderr, "input_blocks=%u callbacks=%u bytes=%u\n", input_blocks, blocks, emitted);
    fprintf(stderr, "stock_wakeup_callbacks=%u standard=%u suspect=%u\n",
            atomic_load(&wake_callbacks), atomic_load(&wake_standard), atomic_load(&wake_suspect));
    if (spatial_enabled && input_blocks) {
        fprintf(stderr, "spatial ready_frames=%" PRIu64 " mean_ms_per_input_block=%.3f max_ms_per_input_block=%.3f\n",
                reference_written, spatial_processing_ns / (1000000.0 * input_blocks),
                spatial_max_block_ns / 1000000.0);
    }
    const int complete = input_ok && blocks &&
        (!drain_full || emitted == atomic_load(&submitted_frames) * sizeof(int16_t));
    stop();
    release();
    if (spatial_enabled) spatial_release(&spatial);
    return complete ? 0 : 4;
}
