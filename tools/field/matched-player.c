#include <SLES/OpenSLES.h>
#include <SLES/OpenSLES_Android.h>
#include <aaudio/AAudio.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

#define CHECK(call) do { SLresult result = (call); if (result) { fprintf(stderr, "%s: %u\n", #call, result); exit(1); } } while (0)

static void opensl(const int16_t *pcm, size_t samples) {
    SLObjectItf engine, mix, player;
    SLEngineItf api;
    SLPlayItf play;
    SLAndroidSimpleBufferQueueItf queue;
    SLAndroidConfigurationItf config;
    CHECK(slCreateEngine(&engine, 0, NULL, 0, NULL, NULL));
    CHECK((*engine)->Realize(engine, SL_BOOLEAN_FALSE));
    CHECK((*engine)->GetInterface(engine, SL_IID_ENGINE, &api));
    CHECK((*api)->CreateOutputMix(api, &mix, 0, NULL, NULL));
    CHECK((*mix)->Realize(mix, SL_BOOLEAN_FALSE));
    SLDataLocator_AndroidSimpleBufferQueue input = {SL_DATALOCATOR_ANDROIDSIMPLEBUFFERQUEUE, 1};
    SLDataFormat_PCM format = {SL_DATAFORMAT_PCM, 1, SL_SAMPLINGRATE_16, 16, 16, SL_SPEAKER_FRONT_CENTER, SL_BYTEORDER_LITTLEENDIAN};
    SLDataSource source = {&input, &format};
    SLDataLocator_OutputMix output = {SL_DATALOCATOR_OUTPUTMIX, mix};
    SLDataSink sink = {&output, NULL};
    const SLInterfaceID ids[] = {SL_IID_ANDROIDSIMPLEBUFFERQUEUE, SL_IID_ANDROIDCONFIGURATION};
    const SLboolean required[] = {SL_BOOLEAN_TRUE, SL_BOOLEAN_TRUE};
    CHECK((*api)->CreateAudioPlayer(api, &player, &source, &sink, 2, ids, required));
    CHECK((*player)->GetInterface(player, SL_IID_ANDROIDCONFIGURATION, &config));
    SLint32 stream_type = SL_ANDROID_STREAM_MEDIA;
    CHECK((*config)->SetConfiguration(config, SL_ANDROID_KEY_STREAM_TYPE, &stream_type, sizeof(stream_type)));
    CHECK((*player)->Realize(player, SL_BOOLEAN_FALSE));
    CHECK((*player)->GetInterface(player, SL_IID_PLAY, &play));
    CHECK((*player)->GetInterface(player, SL_IID_ANDROIDSIMPLEBUFFERQUEUE, &queue));
    CHECK((*queue)->Enqueue(queue, pcm, samples * sizeof(*pcm)));
    CHECK((*play)->SetPlayState(play, SL_PLAYSTATE_PLAYING));
    for (int tries = 0; tries < 250; ++tries) {
        SLAndroidSimpleBufferQueueState state;
        CHECK((*queue)->GetState(queue, &state));
        if (!state.count) {
            usleep(250000);
            (*player)->Destroy(player);
            (*mix)->Destroy(mix);
            (*engine)->Destroy(engine);
            return;
        }
        usleep(50000);
    }
    exit(1);
}

static void aaudio(const int16_t *pcm, size_t samples) {
    AAudioStreamBuilder *builder;
    AAudioStream *stream;
    if (AAudio_createStreamBuilder(&builder) != AAUDIO_OK) exit(1);
    AAudioStreamBuilder_setDirection(builder, AAUDIO_DIRECTION_OUTPUT);
    AAudioStreamBuilder_setSampleRate(builder, 16000);
    AAudioStreamBuilder_setChannelCount(builder, 1);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    if (AAudioStreamBuilder_openStream(builder, &stream) != AAUDIO_OK) exit(1);
    AAudioStreamBuilder_delete(builder);
    if (AAudioStream_getSampleRate(stream) != 16000 || AAudioStream_getChannelCount(stream) != 1 ||
        AAudioStream_getFormat(stream) != AAUDIO_FORMAT_PCM_I16 || AAudioStream_requestStart(stream) != AAUDIO_OK) exit(1);
    for (size_t sent = 0; sent < samples;) {
        int frames = AAudioStream_write(stream, pcm + sent, samples - sent, 1000000000);
        if (frames <= 0) exit(1);
        sent += frames;
    }
    usleep(250000);
    AAudioStream_close(stream);
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    int16_t pcm[160000];
    FILE *file = fopen(argv[2], "rb");
    if (!file) return 1;
    size_t samples = fread(pcm, sizeof(*pcm), 160000, file);
    int read_error = ferror(file);
    fclose(file);
    if (read_error || !samples || samples == 160000) return 1;
    if (!strcmp(argv[1], "opensl")) opensl(pcm, samples);
    else if (!strcmp(argv[1], "aaudio")) aaudio(pcm, samples);
    else return 2;
    printf("%s finished: %zu samples\n", argv[1], samples);
}
