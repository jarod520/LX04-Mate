#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const int initialize = argc == 2 && strcmp(argv[1], "--init-training") == 0;
    if (argc != 1 && !initialize) return 1;
    void *library = dlopen("/system/lib/libvoicerecognition.so", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) {
        fprintf(stderr, "dlopen: %s\n", dlerror());
        return 2;
    }
    const char *names[] = {
        "wakeupTrainingInit", "wakeup_TrainingRelease", "wakeupTrainingPhase",
        "wakeupTrainEndpointDetection", "wakeup_onTraining",
        "wakeupTestingInit", "wakeup_TestingRelease", "wakeupTestEndpointDetection",
        "wakeup_onTesting_frameBased", "wakeup_onTesting", "wakeup_InfoDir",
    };
    unsigned missing = 0;
    for (unsigned i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
        const int available = dlsym(library, names[i]) != NULL;
        printf("%s=%s\n", names[i], available ? "available" : "missing");
        if (!available) ++missing;
    }
    uint32_t (*version)(void) = (uint32_t (*)(void))dlsym(library, "getVoiceUnlockVersion");
    if (version == NULL) ++missing;
    if (missing) return 3;
    const uint32_t installed_version = version();
    printf("getVoiceUnlockVersion=%u\n", installed_version);
    if (!initialize) return 0;

    // This calling convention is recovered for this specific ARMv7 build.
    if (installed_version != 20151219u) return 4;
    int (*init)(int, const char *, const char *) =
        (int (*)(int, const char *, const char *))dlsym(library, "wakeupTrainingInit_str");
    void *const *model = dlsym(library, "speakerModel4Train");
    int (*feed)(int16_t *) = (int (*)(int16_t *))dlsym(library, "wakeupTrainEndpointDetectionWrap");
    const int *enrolled = dlsym(library, "MCCleanUtt4TrainingNum");
    if (init == NULL || model == NULL || feed == NULL || enrolled == NULL) return 4;
    char directory[480];
    if (getcwd(directory, sizeof(directory) - 2) == NULL) return 5;
    strcat(directory, "/");
    const char *ubm = "/vendor/etc/voicecommand/training/ubmfile/";
    const int result = init(0, ubm, directory);
    printf("training_init=%d speaker_model=%s\n", result, *model ? "allocated" : "absent");
    if (result != 1 || *model == NULL) return 6;

    // One call reads 160 signed samples in this build.
    unsigned transitions = 0;
    for (unsigned i = 0; i < 100; ++i) {
        int16_t silence[160] = {0};
        if (feed(silence) != 0) ++transitions;
    }
    printf("silent_frames=100 nonzero_returns=%u enrolled_utterances=%d\n", transitions, *enrolled);
    return *enrolled == 0 ? 0 : 7;
}
