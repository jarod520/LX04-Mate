/* Diagnostic for the LX04 Zipformer KWS probe with ONNX Runtime 1.17.1. */
#include <dlfcn.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "onnxruntime_c_api.h"

#if ORT_API_VERSION != 17
#error This probe requires the ONNX Runtime 1.17 C header.
#endif

enum { ENCODER, DECODER, JOINER, STAGE_COUNT };
enum { FIRST_PASS, REVIEW, THREAD_COUNT };
enum { ENCODER_TRACE_RUNS = 24 };

struct Timing {
    _Atomic uint64_t calls;
    _Atomic uint64_t wall_ns;
    _Atomic uint64_t thread_cpu_ns;
    _Atomic uint64_t errors;
};

static struct Timing timings[THREAD_COUNT][STAGE_COUNT];
static pthread_once_t load_once = PTHREAD_ONCE_INIT;
static const OrtApiBase *runtime_base;
static const OrtApi *runtime_api;
static OrtApiBase profile_base;
static OrtApi profile_api;
static OrtSession *traced_encoder;
static unsigned traced_encoder_runs;
static int selected_encoder;

static void check_trace(OrtStatus *status) {
    if (!status) return;
    fprintf(stderr, "[ort-stages] trace failed: %s\n", runtime_api->GetErrorMessage(status));
    runtime_api->ReleaseStatus(status);
    abort();
}

static OrtStatus *ORT_API_CALL create_session_with_trace(
    const OrtEnv *env, const void *model, size_t model_size,
    const OrtSessionOptions *options, OrtSession **session) {
    const char *prefix = getenv("LX04_KWS_ENCODER_TRACE");
    if (!prefix || !*prefix || selected_encoder) {
        return runtime_api->CreateSessionFromArray(env, model, model_size, options, session);
    }

    /* The pinned Sherpa Zipformer2 constructor loads the first-pass encoder first. */
    selected_encoder = 1;
    OrtSessionOptions *trace_options = NULL;
    check_trace(runtime_api->CloneSessionOptions(options, &trace_options));
    check_trace(runtime_api->EnableProfiling(trace_options, prefix));
    OrtStatus *status = runtime_api->CreateSessionFromArray(env, model, model_size,
                                                          trace_options, session);
    runtime_api->ReleaseSessionOptions(trace_options);
    if (status) return status;

    size_t inputs = 0;
    check_trace(runtime_api->SessionGetInputCount(*session, &inputs));
    if (inputs <= 2) {
        fputs("[ort-stages] first session does not match the Zipformer2 encoder\n", stderr);
        abort();
    }
    traced_encoder = *session;
    return NULL;
}

static void finish_encoder_trace(OrtSession *session) {
    OrtAllocator *allocator = NULL;
    char *path = NULL;
    check_trace(runtime_api->GetAllocatorWithDefaultOptions(&allocator));
    check_trace(runtime_api->SessionEndProfiling(session, allocator, &path));
    fprintf(stderr, "[ort-stages] encoder trace runs=%u path=%s\n", traced_encoder_runs, path);
    allocator->Free(allocator, path);
    traced_encoder = NULL;
}

static void ORT_API_CALL release_session_with_trace(OrtSession *session) {
    if (session && session == traced_encoder) finish_encoder_trace(session);
    runtime_api->ReleaseSession(session);
}

static uint64_t clock_ns(clockid_t clock_id) {
    struct timespec now;
    if (clock_gettime(clock_id, &now) != 0) abort();
    return (uint64_t)now.tv_sec * UINT64_C(1000000000) + (uint64_t)now.tv_nsec;
}

static OrtStatus *ORT_API_CALL profile_run(
    OrtSession *session, const OrtRunOptions *options,
    const char *const *input_names, const OrtValue *const *inputs, size_t input_count,
    const char *const *output_names, size_t output_count, OrtValue **outputs) {
    /* Zipformer2 uses feature + state inputs, one decoder input, and two joiner inputs. */
    const int stage = input_count == 1 ? DECODER : input_count == 2 ? JOINER : ENCODER;
    const int thread = gettid() == getpid() ? FIRST_PASS : REVIEW;
    struct Timing *timing = &timings[thread][stage];
    const uint64_t wall_start = clock_ns(CLOCK_MONOTONIC);
    const uint64_t cpu_start = clock_ns(CLOCK_THREAD_CPUTIME_ID);
    OrtStatus *status = runtime_api->Run(session, options, input_names, inputs, input_count,
                                        output_names, output_count, outputs);
    const uint64_t cpu_ns = clock_ns(CLOCK_THREAD_CPUTIME_ID) - cpu_start;
    const uint64_t wall_ns = clock_ns(CLOCK_MONOTONIC) - wall_start;
    atomic_fetch_add_explicit(&timing->calls, 1, memory_order_relaxed);
    atomic_fetch_add_explicit(&timing->wall_ns, wall_ns, memory_order_relaxed);
    atomic_fetch_add_explicit(&timing->thread_cpu_ns, cpu_ns, memory_order_relaxed);
    if (status) atomic_fetch_add_explicit(&timing->errors, 1, memory_order_relaxed);
    if (thread == FIRST_PASS && session == traced_encoder &&
        ++traced_encoder_runs == ENCODER_TRACE_RUNS) {
        finish_encoder_trace(session);
    }
    return status;
}

static const OrtApi *ORT_API_CALL get_profile_api(uint32_t version) {
    return version == ORT_API_VERSION ? &profile_api : runtime_base->GetApi(version);
}

static void load_runtime(void) {
    void *handle = dlopen("libonnxruntime.so", RTLD_NOW | RTLD_LOCAL);
    const OrtApiBase * (ORT_API_CALL *get_base)(void) = handle ? dlsym(handle, "OrtGetApiBase") : NULL;
    if (!get_base || get_base == OrtGetApiBase) {
        fputs("[ort-stages] cannot resolve original OrtGetApiBase\n", stderr);
        abort();
    }
    runtime_base = get_base();
    runtime_api = runtime_base->GetApi(ORT_API_VERSION);
    if (!runtime_api || strcmp(runtime_base->GetVersionString(), "1.17.1") != 0) {
        fputs("[ort-stages] unsupported ONNX Runtime version\n", stderr);
        abort();
    }
    profile_api = *runtime_api;
    profile_api.Run = profile_run;
    profile_api.CreateSessionFromArray = create_session_with_trace;
    profile_api.ReleaseSession = release_session_with_trace;
    profile_base = *runtime_base;
    profile_base.GetApi = get_profile_api;
}

const OrtApiBase *ORT_API_CALL OrtGetApiBase(void) {
    pthread_once(&load_once, load_runtime);
    return &profile_base;
}

__attribute__((destructor)) static void print_timings(void) {
    static const char *const threads[] = { "first_pass", "review" };
    static const char *const stages[] = { "encoder", "decoder", "joiner" };
    if (!runtime_api) return;
    for (int thread = 0; thread < THREAD_COUNT; ++thread) {
        for (int stage = 0; stage < STAGE_COUNT; ++stage) {
            const struct Timing *timing = &timings[thread][stage];
            fprintf(stderr, "[ort-stages] thread=%s stage=%s calls=%" PRIu64
                    " wall_ns=%" PRIu64 " thread_cpu_ns=%" PRIu64 " errors=%" PRIu64 "\n",
                    threads[thread], stages[stage], atomic_load(&timing->calls),
                    atomic_load(&timing->wall_ns), atomic_load(&timing->thread_cpu_ns),
                    atomic_load(&timing->errors));
        }
    }
}
