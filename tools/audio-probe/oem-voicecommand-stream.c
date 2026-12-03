// Isolated probe for the MediaTek library on the ARMv7 LX04 firmware.
#include <aaudio/AAudio.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { frame_size = 160, channels = 3 };
static const char *ubm = "/vendor/etc/voicecommand/training/ubmfile/";
static const char *model_path = "models/command.bin";
typedef void (*audio_callback)(void *, const int16_t *, int64_t);

// The stock library invokes this callback for the first accepted utterance.
static void discard_audio(void *context, const int16_t *samples, int64_t length) {
    (void)context;
    (void)samples;
    (void)length;
}

static void *symbol(void *lib, const char *name) {
    void *address = dlsym(lib, name);
    if (!address) { fprintf(stderr, "missing %s\n", name); exit(3); }
    return address;
}

static int save_cpu_models(void *lib) {
    int *raw_bytes = symbol(lib, "rawUbmModelSize");
    if (*raw_bytes <= 0 || *raw_bytes > 5000000) return 0;
    FILE *src = fopen("command.pending", "rb");
    if (!src) return 0;
    int ok = fseek(src, 4L + *raw_bytes, SEEK_SET) == 0;
    int32_t header[4];
    ok = ok && fread(header, sizeof(header), 1, src) == 1 &&
        header[0] == 10 && header[1] > 2 && header[2] > 0 && header[3] == 39;
    FILE *out = ok ? fopen("cpu-command.pending", "wb") : NULL;
    ok = out && fwrite(header, sizeof(header), 1, out) == 1;
    unsigned char buffer[2048];
    size_t n;
    while (ok && (n = fread(buffer, 1, sizeof(buffer), src)) > 0)
        ok = fwrite(buffer, 1, n, out) == n;
    ok = ok && !ferror(src);
    fclose(src);
    if (out && fclose(out)) ok = 0;
    if (!ok || mkdir("cpu-seed", 0700)) return 0;
    uint32_t seed[31] = {0}; // 124-byte model structure in this firmware.
    void (*load)(const char *, void *) = symbol(lib, "adptHMM_fixed2float_binary_loader_K2_v5_str");
    void (*write_seed)(const char *, void *) = symbol(lib, "adptHMM_float2fixed_binary_writer_str");
    load("/vendor/etc/voicecommand/training/ubmfile/ubmModel10.bin", seed);
    write_seed("cpu-seed/ubmModel10.bin", seed);
    struct stat st;
    return stat("cpu-seed/ubmModel10.bin", &st) == 0 && st.st_size > 0 &&
        rename("cpu-command.pending", model_path) == 0;
}

static AAudioStream *open_mic(void) {
    AAudioStreamBuilder *builder = NULL;
    AAudioStream *stream = NULL;
    if (AAudio_createStreamBuilder(&builder) != AAUDIO_OK) return NULL;
    AAudioStreamBuilder_setDirection(builder, AAUDIO_DIRECTION_INPUT);
    AAudioStreamBuilder_setSharingMode(builder, AAUDIO_SHARING_MODE_SHARED);
    AAudioStreamBuilder_setSampleRate(builder, 16000);
    AAudioStreamBuilder_setChannelCount(builder, channels);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    int result = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    if (result != AAUDIO_OK) return NULL;
    if (AAudioStream_getSampleRate(stream) == 16000 &&
        AAudioStream_getChannelCount(stream) == channels &&
        AAudioStream_getFormat(stream) == AAUDIO_FORMAT_PCM_I16 &&
        AAudioStream_getSharingMode(stream) == AAUDIO_SHARING_MODE_SHARED &&
        AAudioStream_requestStart(stream) == AAUDIO_OK) return stream;
    AAudioStream_close(stream);
    return NULL;
}

static int read_frame(AAudioStream *mic, int16_t *mono) {
    if (!mic) {
        size_t bytes = fread(mono, 1, frame_size * sizeof(*mono), stdin);
        if (bytes == 0 && feof(stdin)) return 0;
        return bytes == frame_size * sizeof(*mono) ? 1 : -1;
    }
    int16_t interleaved[frame_size * channels];
    for (int n = 0; n < frame_size;) {
        int count = AAudioStream_read(mic, interleaved + n * channels, frame_size - n, 1000000000);
        if (count <= 0) return -1;
        n += count;
    }
    // Channel 0 is the first mic. Do not mix in the playback reference.
    for (int i = 0; i < frame_size; ++i) mono[i] = interleaved[channels * i];
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 4) { fprintf(stderr, "usage: probe train|test mic|stdin SECONDS (fresh private cwd per enrollment)\n"); return 2; }
    int train = !strcmp(argv[1], "train"), live = !strcmp(argv[2], "mic");
    char *end;
    long seconds = strtol(argv[3], &end, 10);
    if ((!train && strcmp(argv[1], "test")) || (!live && strcmp(argv[2], "stdin")) ||
        *end || seconds < 1 || seconds > 300) return 2;
    setvbuf(stdout, NULL, _IOLBF, 0);
    umask(077);
    void *lib = dlopen("/system/lib/libvoicerecognition.so", RTLD_NOW | RTLD_LOCAL);
    if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 3; }
    int (*version)(void) = symbol(lib, "getVoiceUnlockVersion");
    if (version() != 20151219) return 3;
    int (*info_dir)(const char *) = symbol(lib, "wakeup_InfoDir");
    int (*train_init)(int, const char *, int, audio_callback, void *) = symbol(lib, "wakeupTrainingInit");
    int (*test_init)(const char *, const char *, int) = symbol(lib, "wakeupTestingInit");
    int (*feed_train)(int16_t *) = symbol(lib, "wakeupTrainEndpointDetectionWrap");
    int (*diagnose)(int *, int) = symbol(lib, "wakeup_PCMDiagnosis");
    int (*finalize)(int) = symbol(lib, "wakeup_onTraining");
    int (*feed_test)(int16_t *, int) = symbol(lib, "wakeupTestEndpointDetection");
    int (*command)(int *) = symbol(lib, "wakeup_onTesting");
    char directory[256];
    if (!getcwd(directory, sizeof(directory)-1)) return 3;
    strcat(directory, "/");
    info_dir(directory);
    if (train) {
        if (mkdir("models", 0700)) { perror("use a fresh enrollment directory"); return 4; }
        int fd = open("command.pending", O_WRONLY | O_CREAT | O_EXCL, 0600);
        if (fd < 0 || train_init(10, ubm, fd, discard_audio, NULL) != 1) return 4;
    } else {
        struct stat model, noise;
        if (stat(model_path, &model) || model.st_size <= 0 ||
            stat("noiseTemplate.binary", &noise) || noise.st_size != 516) return 4;
        if (access("cpu-seed/ubmModel10.bin", R_OK) || test_init("models/", "cpu-seed/", 2) != 1) return 4;
    }
    AAudioStream *mic = live ? open_mic() : NULL;
    if (live && !mic) return 5;
    printf("ready pid=%d mode=%s source=%s\n", getpid(), argv[1], argv[2]);
    long frames = 0;
    int read_status = 0, percent = 0, hits = 0, peak = 0;
    for (; frames < seconds * 100; ) {
        int16_t mono[frame_size];
        read_status = read_frame(mic, mono);
        if (read_status != 1) break;
        ++frames;
        for (int i=0; i<frame_size; ++i) if (abs(mono[i]) > peak) peak = abs(mono[i]);
        if (train) {
            int endpoint = feed_train(mono);
            if (endpoint == 1) {
                int quality = diagnose(&percent, 0);
                printf("endpoint_ms=%ld quality=%d progress=%d\n", frames * 10, quality, percent);
                if (quality == 0 && percent == 100) break;
            } else if (endpoint) printf("endpoint_ms=%ld code=%d\n", frames * 10, endpoint);
        } else if (feed_test(mono, 2) == 1) {
            int id = -1;
            command(&id);
            printf("hit_ms=%ld id=%d\n", frames * 10, id);
            ++hits;
        }
    }
    if (mic) {
        printf("xruns=%d\n", AAudioStream_getXRunCount(mic));
        AAudioStream_requestStop(mic);
        AAudioStream_close(mic);
    }
    printf("blocks=%ld peak=%d hits=%d progress=%d\n", frames, peak, hits, percent);
    if (read_status < 0) return 5;
    if (!train) return 0;
    if (percent != 100) return 6;
    struct stat result;
    if (finalize(2) != 1 || !save_cpu_models(lib) || stat(model_path, &result)) return 7;
    if (rename("command.pending","command.bundle")) return 7;
    printf("saved_model_bytes=%lld\n", (long long)result.st_size);
    return 0;
}
