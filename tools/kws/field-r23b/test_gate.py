"""Extract and execute the actual field gate decision with fixed, non-audio scores.

The C snippets are sliced straight out of verify11.c / temporal11.c / gate5.c,
so this exercises the shipped decision code and route helpers rather than a
Python re-model. Score profiles stand in for the R24b-plan edge groups:
near-homophone, missing onset / tail, dispersed gap >= 500 ms, slow speech
and high-pitch child hits.

Run: python3 test_gate.py [C compiler, default: cc]
"""
from pathlib import Path
import subprocess, tempfile, sys

base = Path(__file__).resolve().parent / 'source'

verify = (base / 'verify11.c').read_text()
# R25: the shipped decision formulas live in route25.h; the wake13 dual-anchor
# state machine and the gate's dual-anchor helpers are pure headers too.
route25 = (base / 'route25.h').read_text()
anchor25 = (base / 'anchor25.h').read_text()
gate25 = (base / 'gate25.h').read_text()
# R25 GATEWAY_PCM_TEE: read-only non-blocking PCM tee module.
pcmtee = (base / 'pcmtee.h').read_text()
# R25 [diag] read-only diagnostic scores (HM_DIAG_SCORES=1).
diag25 = (base / 'diag25.h').read_text()
allow = (base / 'temporal11.c').read_text().split('int allow10(', 1)[1]

gate = (base / 'gate5.c').read_text()
# timing21 / fragmented21 plus the pure R24b route helpers.
t_start = gate.index('static long timing21(')
t_end = gate.index('\ntypedef struct {', t_start)
timing = gate[t_start:t_end]
# Stage-latency helpers (clock reads + the same-utterance repeat ring).
l_start = gate.index('static uint64_t lat_mono_ms(')
l_end = gate.index('\n/* ---- R25 [diag] read-only diagnostic scores: start ---- */', l_start)
latency = gate[l_start:l_end]
# The shipped [diag] emission path (env gate, record fill, rate limit).
d_start = gate.index('/* ---- R25 [diag] read-only diagnostic scores: start ---- */')
d_end = gate.index('/* ---- R25 [diag] read-only diagnostic scores: end ---- */', d_start)
diag_block = gate[d_start:d_end]

harness = r"""
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <stdint.h>
#include <stddef.h>
#include <time.h>
#include <sys/time.h>
#include <unistd.h>

""" + route25 + r"""
""" + anchor25 + r"""
""" + gate25 + r"""

""" + pcmtee + r"""
""" + diag25 + r"""

int allow10(""" + allow + r"""
""" + timing + r"""

#define SAMPLE_RATE 16000
""" + latency + r"""

static void log_msg(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fflush(stderr);
}
/* verify11.c exports read by the [diag] block. */
float verify_diag_aux = -1.0f;
float verify_diag_complete = -1.0f;
float verify_diag_cnn = -1.0f;
int verify_cnn_skipped = 0;

""" + diag_block + r"""

/* Mirrors the shipped verify11.c branch dispatch (route25.h formulas). */
static float gate(int wake13_review,float prob,float aux,float completeness,int dispersed21){
    if(prob<0 || aux<0) return -1.0f;
    if(wake13_review==4 || wake13_review==5)
        return route25_route45(wake13_review,prob,aux,completeness);
    if(wake13_review==3 || wake13_review==7)
        return route25_route3(prob,aux,completeness,wake13_review==7);
    if(wake13_review==2){
        Route25Route2Guard r2cfg;
        route25_route2_config(&r2cfg);
        return route25_route2_guard(aux,completeness,r2cfg.min_aux,r2cfg.min_complete);
    }
    if(wake13_review!=2 && ((prob<.0001f && aux<(wake13_review?.85f:.98f)) || (wake13_review && aux<.50f)))
        return 0.0f;
    if(!allow10(prob,aux) && !(prob>=1e-8f && aux>=0.995f) && !(wake13_review && aux>.9f) && wake13_review!=2)
        return 0.0f;
    float cutoff=allow10(prob,aux)?(dispersed21?0.85f:0.05f):0.50f;
    return completeness<0 ? -1.0f : (float)(completeness>=cutoff || wake13_review==2);
}

static int checks=0, failed=0;
static void expect_eq(const char *name,long got,long want){
    checks++;
    if(got!=want){failed++;printf("FAIL %s: got %ld want %ld\n",name,got,want);}
}
static void expect_lt0(const char *name,long got){
    checks++;
    if(!(got<0)){failed++;printf("FAIL %s: got %ld want <0\n",name,got);}
}
static long t21(const char *s,const char *key){return timing21(s,key);}
static int frag(const char *s,long window_ms){return fragmented21(s,window_ms);}

/* ---- R25 route2 guard test helpers ---- */
static void r2_env_clear(void){
    unsetenv("ROUTE2_GUARD"); unsetenv("ROUTE2_MIN_AUX");
    unsetenv("ROUTE2_MIN_COMPLETE");
}
static int diag_count_substr(const char *path, const char *needle, char *first, size_t fcap){
    FILE *f = fopen(path, "r");
    if (!f) return -1;
    char buf[1024]; int n = 0;
    while (fgets(buf, sizeof buf, f)) {
        if (strstr(buf, needle)) {
            if (n == 0 && first && fcap) { snprintf(first, fcap, "%s", buf); }
            n++;
        }
    }
    fclose(f);
    return n;
}
static int diag_file_contains(const char *path, const char *needle){
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    char buf[1024]; int found = 0;
    while (fgets(buf, sizeof buf, f)) {
        if (strstr(buf, needle)) { found = 1; break; }
    }
    fclose(f);
    return found;
}
static int diag_token_count(const char *line){
    int n = 0, in = 0;
    for (const char *p = line; *p && *p != '\n'; p++) {
        if (*p == ' ') in = 0;
        else if (!in) { in = 1; n++; }
    }
    return n;
}
/* Silence/redirect fd 2 to a temp path until diag_restore_stderr called. */
static int diag_redirect_stderr(char *path, size_t pcap){
    snprintf(path, pcap, "/tmp/diag-test-XXXXXX");
    int fd = mkstemp(path);
    if (fd < 0) return -1;
    int saved = dup(STDERR_FILENO);
    dup2(fd, STDERR_FILENO);
    close(fd);
    return saved;
}
static void diag_restore_stderr(int saved){
    if (saved >= 0) { fflush(stderr); dup2(saved, STDERR_FILENO); close(saved); }
}
/* One simulated gate decision + shipped [diag] emission path. */
static int diag_sim_one(int route, int cross24, float cnn, float aux, float complete, int skip){
    verify_diag_aux = aux; verify_diag_complete = complete; verify_diag_cnn = cnn;
    verify_cnn_skipped = skip;
    /* verify11.c leaves cnn at 0.0f when it skips the head; diag prints null. */
    float dcnn = skip ? 0.0f : cnn;
    float p = gate(route, dcnn, aux, complete, 0);
    int accepted = p > 0.5f;
    int final_err = p < 0.0f;
    char rb[64];
    if (route == 2) {
        Route25Route2Guard g2; route25_route2_config(&g2);
        route25_route2_reason(aux, complete, g2.min_aux, g2.min_complete, rb, sizeof rb);
    } else if (route == 4 || route == 5) {
        route25_route45_reason(route, cnn, aux, complete, rb, sizeof rb);
    } else if (route == 3 || route == 7) {
        route25_route3_reason(cnn, aux, complete, route == 7, rb, sizeof rb);
    } else {
        snprintf(rb, sizeof rb, "%s", complete < 0 ? "complete_neg" : (accepted ? "accept" : "complete_cutoff"));
    }
    gate_diag_note_decision(route, cross24, accepted, final_err, rb, 87);
    return accepted;
}
typedef struct { int route, cross24, skip; float cnn, aux, complete; } DiagProfile;
static const DiagProfile diag_profiles[] = {
    {0,0,0, .95f,.999f,.999f}, {0,0,0,.00005f,.60f,.60f}, {0,0,0,.00005f,.999f,.99f},
    {0,0,0, 0.0f,.999f,.95f}, {2,1,1, -1.0f,.002f,.044f}, {2,1,1,-1.0f,.80f,.70f},
    {2,0,1, -1.0f,.001f,.20f}, {3,0,0,1e-7f,.48f,1.0f}, {3,0,0,.001f,.91f,.51f},
    {3,0,0,.000001f,.99f,.31f}, {3,0,1,.000001f,.99f,.31f}, {7,1,0,1e-3f,.95f,.95f},
    {7,1,0,1e-3f,.91f,.49f}, {7,1,0,1e-7f,.92f,.92f}, {4,0,1, -1.0f,.90f,.50f},
    {4,0,1, -1.0f,.899f,.90f}, {5,0,0,1e-6f,.90f,.50f}, {5,0,0,0.0f,.90f,.50f},
    {1,0,0,.0002f,.86f,.06f}, {1,0,0,.0002f,.499f,.99f}, {2,1,1,-1.0f,.20f,.20f},
    {2,1,1,-1.0f,.199f,.30f}, {0,0,0,.0002f,.60f,.84f}, {3,0,0,.00005f,.90f,.60f},
};
#define DIAG_NPROF ((int)(sizeof(diag_profiles)/sizeof(diag_profiles[0])))
static void r2_env_set(const char *g,const char *a,const char *c){
    r2_env_clear();
    if(g) setenv("ROUTE2_GUARD",g,1);
    if(a) setenv("ROUTE2_MIN_AUX",a,1);
    if(c) setenv("ROUTE2_MIN_COMPLETE",c,1);
}
static long r2_cfg_is(float want_aux,float want_comp){
    Route25Route2Guard g; route25_route2_config(&g);
    return g.min_aux==want_aux && g.min_complete==want_comp;
}
static long r2_reason_is(float aux,float complete,float ma,float mc,const char *want){
    char rb[96]; route25_route2_reason(aux,complete,ma,mc,rb,sizeof rb);
    return strcmp(rb,want)==0;
}

/* ---- R25 GATEWAY_PCM_TEE test helpers ---- */
static int ptee_test_mkdtemp(char *out, size_t n){
    snprintf(out, n, "/tmp/ptee-test-XXXXXX");
    return mkdtemp(out) != NULL;
}
static void ptee_test_rng(uint8_t *b, size_t n, unsigned seed){
    unsigned x = seed ? seed : 1u;
    for (size_t i = 0; i < n; i++) {
        x = x * 1664525u + 1013904223u;
        b[i] = (uint8_t)(x >> 24);
    }
}
static size_t ptee_test_read_file(const char *path, uint8_t *out, size_t cap){
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    size_t n = fread(out, 1, cap, f);
    fclose(f);
    return n;
}
static int ptee_test_path_cmp(const void *a, const void *b){
    return strcmp((const char *)a, (const char *)b);
}
static void ptee_test_unset_env(void){
    unsetenv("GATEWAY_PCM_TEE"); unsetenv("TEE_PATH"); unsetenv("TEE_MODE");
    unsetenv("TEE_SEGMENT_SECS"); unsetenv("TEE_SEGMENT_BYTES");
    unsetenv("TEE_KEEP_SEGMENTS"); unsetenv("TEE_LOG_SECS");
    unsetenv("TEE_RETRY_MS"); unsetenv("TEE_WRITE_TIMEOUT_MS");
    unsetenv("TEE_DROP_LOG"); unsetenv("TEE_QUEUE_SLOTS");
}

int main(void){
    /* ---- 1. R23b baseline (the original 13 boundary checks) ---- */
    expect_eq("r23b.1 route3 low-cnn low-aux", gate(3,1e-7f,.48f,1,0),0);
    expect_eq("r23b.2 route3 aux<.98 cnn<1e-4", gate(3,.00002f,.979f,1,0),0);
    expect_eq("r23b.3 route3 clause2 comp<.50", gate(3,.001f,.91f,.49f,0),0);
    expect_eq("r23b.4 route3 clause2 comp>=.50", gate(3,.001f,.91f,.51f,0),1);
    expect_eq("r23b.5 route3 clause1 comp<.30", gate(3,.000001f,.99f,.29f,0),0);
    expect_eq("r23b.6 route3 clause1 comp>=.30", gate(3,.000001f,.99f,.31f,0),1);
    expect_eq("r23b.7 main weak cnn aux<.98", gate(0,.00005f,.949f,.99f,0),0);
    expect_eq("r23b.8 main weak cnn aux>=.98", gate(0,.00005f,.999f,.99f,0),1);
    expect_eq("r23b.9 main strong", gate(0,.95f,.999f,.999f,0),1);
    expect_eq("r23b.10 main dispersed comp<.30 (was cutoff .30)", gate(0,.95f,.999f,.20f,1),0);
    expect_lt0("r23b.11 negative completeness", gate(3,.1f,1,-1,0));
    expect_eq("r23b.12 route4 strong19 bypasses cnn", gate(4,.00000001f,.99f,.98f,0),1);
    expect_eq("r23b.13 route5 weak19 needs cnn>=1e-6", gate(5,.00000001f,.99f,.98f,0),0);

    /* ---- 2. R24b route 7 rescue: aux>=0.90 AND completeness>=0.90 ---- */
    expect_eq("r24b.1 route3 same scores rejected w/o cross24", gate(3,.00005f,.95f,.95f,0),0);
    expect_eq("r24b.2 route7 rescue 0.95/0.95", gate(7,.00005f,.95f,.95f,0),1);
    expect_eq("r24b.3 route7 exact boundary 0.90/0.90", gate(7,.00005f,.90f,.90f,0),1);
    expect_eq("r24b.4 route7 aux below 0.90", gate(7,.00005f,.899f,.95f,0),0);
    expect_eq("r24b.5 route7 complete below 0.90", gate(7,.00005f,.95f,.899f,0),0);
    expect_eq("r24b.6 route7 additive: R23b clause1 kept", gate(7,.000001f,.99f,.31f,0),1);
    expect_eq("r24b.7 route7 additive: R23b clause2 kept", gate(7,.001f,.91f,.51f,0),1);
    expect_eq("r24b.8 route7 below both clauses", gate(7,.001f,.91f,.49f,0),0);
    expect_eq("r24b.9 route7 high aux low completeness", gate(7,.00005f,.999f,.20f,0),0);
    expect_eq("r24b.10 route7 negative completeness", gate(7,.00005f,.95f,-1,0),-1);

    /* ---- 3. R24b dispersed (max_gap_ms>=500) cutoff 0.30 -> 0.85 ---- */
    /* blind-202-type near-homophone: cnn 2e-4, aux .60, comp .60, gap>=500 */
    expect_eq("r24b.11 near-homophone dispersed comp .60 blocked", gate(0,.0002f,.60f,.60f,1),0);
    expect_eq("r24b.12 near-homophone non-dispersed comp .60 passes", gate(0,.0002f,.60f,.60f,0),1);
    expect_eq("r24b.13 dispersed strong scores comp .84 blocked", gate(0,.95f,.99f,.84f,1),0);
    expect_eq("r24b.14 dispersed strong scores comp .85 passes", gate(0,.95f,.99f,.85f,1),1);
    expect_eq("r24b.15 slow/child non-dispersed comp .84 passes", gate(0,.95f,.99f,.84f,0),1);
    expect_eq("r24b.16 near-homophone cnn<1e-4 aux<.98 rejected", gate(0,.00005f,.60f,.60f,1),0);
    expect_eq("r24b.17 near-homophone dispersed comp .86 passes", gate(0,.0002f,.60f,.86f,1),1);
    /* non-dispersed cutoff stays 0.05 around the boundary */
    expect_eq("r24b.18 non-dispersed comp .06 passes", gate(0,.95f,.99f,.06f,0),1);
    expect_eq("r24b.19 non-dispersed comp .04 rejected", gate(0,.95f,.99f,.04f,0),0);
    /* allow10 false + aux>=.995 bypass path keeps its 0.50 cutoff */
    expect_eq("r24b.20 bypass cutoff .50 comp .51 passes", gate(0,5e-8f,.995f,.51f,1),1);
    expect_eq("r24b.21 bypass cutoff .50 comp .49 rejected", gate(0,5e-8f,.995f,.49f,1),0);

    /* ---- 4. wake19 high-pitch child routes 4 / 5 ---- */
    expect_eq("r24b.22 route4 exact boundary .90/.50", gate(4,0.0f,.90f,.50f,0),1);
    expect_eq("r24b.23 route4 comp .499 rejected", gate(4,0.0f,.90f,.499f,0),0);
    expect_eq("r24b.24 route4 aux .899 rejected", gate(4,0.0f,.899f,.90f,0),0);
    expect_eq("r24b.25 route5 cnn 1e-6 boundary passes", gate(5,1e-6f,.90f,.50f,0),1);
    expect_eq("r24b.26 route5 cnn 1e-7 rejected", gate(5,1e-7f,.90f,.50f,0),0);
    expect_eq("r24b.27 route5 comp .49 rejected", gate(5,1e-6f,.90f,.49f,0),0);
    expect_lt0("r24b.28 route4 negative completeness", gate(4,0.0f,.95f,-1,0));

    /* ---- 5. route 1 (wake13 without consensus/overlap) boundaries ---- */
    expect_eq("r24b.29 route1 comp .06 passes (cutoff .05)", gate(1,.0001f,.86f,.06f,0),1);
    expect_eq("r24b.30 route1 comp .04 rejected", gate(1,.0001f,.86f,.04f,0),0);
    expect_eq("r24b.31 route1 weak cnn aux<.85 rejected", gate(1,1e-5f,.84f,1,0),0);
    expect_eq("r24b.32 route1 aux .50 boundary passes", gate(1,.0002f,.50f,.06f,0),1);
    expect_eq("r24b.33 route1 aux .499 rejected", gate(1,.0002f,.499f,.99f,0),0);

    /* ---- 6. route 2 consensus: known completeness bypass (observation) ---- */
    /* R23b-handoff: route 2 can still bypass completeness; keep this as a
       characterization check until that path is tightened on purpose. */
    expect_eq("r24b.34 route2 known bypass comp .01", gate(2,.01f,.30f,.01f,0),1);
    expect_lt0("r24b.35 route2 negative completeness still rejects", gate(2,.01f,.30f,-1,0));

    /* ---- 6b. R25 route2_consensus guard (route25.h, env-gated) ----
     * 08:46:56 living-room TV false wake: route=2 aux=0.0017 complete=0.044
     * (peak=14.96, cnn=skip, ACCEPT reason=route2_consensus); 08:47:26 real
     * wake: aux=0.987 complete=0.996. Default env must keep old behavior. */
    {
        const float tv_aux = 0.0017f, tv_comp = 0.044f;
        const float real_aux = 0.987f, real_comp = 0.996f;

        /* default env: guard off, zero regression */
        r2_env_clear();
        expect_eq("route2.default.cfg_zero", r2_cfg_is(0.0f,0.0f), 1);
        expect_eq("route2.default.pass_tv_values", gate(2,0.0f,tv_aux,tv_comp,0), 1);
        expect_eq("route2.default.pass_low", gate(2,0.01f,.30f,.01f,0), 1);
        expect_eq("route2.default.pass_real", gate(2,0.0f,real_aux,real_comp,0), 1);
        expect_lt0("route2.default.neg_complete_sentinel", gate(2,0.0f,real_aux,-1.0f,0));
        expect_eq("route2.default.reason_accept",
            r2_reason_is(.30f,.01f,0.0f,0.0f,"route2_consensus"), 1);
        expect_eq("route2.default.reason_sentinel",
            r2_reason_is(.98f,-1.0f,0.0f,0.0f,"complete_neg"), 1);

        /* pure guard directly at candidate 0.20/0.20 */
        expect_eq("route2.direct.aux_low_reject", (long)route25_route2_guard(.10f,.50f,.20f,.20f), 0);
        expect_eq("route2.direct.complete_low_reject", (long)route25_route2_guard(.50f,.10f,.20f,.20f), 0);
        expect_eq("route2.direct.both_low_reject", (long)route25_route2_guard(.10f,.10f,.20f,.20f), 0);
        expect_eq("route2.direct.pass", (long)route25_route2_guard(.50f,.50f,.20f,.20f), 1);
        expect_eq("route2.direct.exact_boundary_pass", (long)route25_route2_guard(.20f,.20f,.20f,.20f), 1);
        expect_eq("route2.direct.neg_complete_sentinel", (long)route25_route2_guard(.99f,-1.0f,.20f,.20f), -1);

        /* ROUTE2_GUARD=1 preset = 0.20/0.20 (safe minimal candidate) */
        r2_env_set("1",NULL,NULL);
        expect_eq("route2.preset.cfg_020_020", r2_cfg_is(0.20f,0.20f), 1);
        expect_eq("route2.preset.tv_reject", gate(2,0.0f,tv_aux,tv_comp,0), 0);
        expect_eq("route2.preset.real_pass", gate(2,0.0f,real_aux,real_comp,0), 1);
        expect_eq("route2.preset.only_aux_low", gate(2,0.0f,.10f,.50f,0), 0);
        expect_eq("route2.preset.only_complete_low", gate(2,0.0f,.50f,.10f,0), 0);
        expect_eq("route2.preset.both_low", gate(2,0.0f,.10f,.10f,0), 0);
        expect_eq("route2.preset.aux_exact_020_pass", gate(2,0.0f,.20f,.996f,0), 1);
        expect_eq("route2.preset.comp_exact_020_pass", gate(2,0.0f,.987f,.20f,0), 1);
        expect_eq("route2.preset.aux_0199_reject", gate(2,0.0f,.199f,.996f,0), 0);
        expect_eq("route2.preset.comp_0199_reject", gate(2,0.0f,.987f,.199f,0), 0);
        expect_eq("route2.preset.both_exact_pass", gate(2,0.0f,.20f,.20f,0), 1);
        expect_lt0("route2.preset.neg_complete_sentinel", gate(2,0.0f,.987f,-1.0f,0));
        expect_eq("route2.preset.reason_low_aux", r2_reason_is(.10f,.50f,.20f,.20f,"route2_low_aux"), 1);
        expect_eq("route2.preset.reason_low_complete", r2_reason_is(.50f,.10f,.20f,.20f,"route2_low_complete"), 1);
        expect_eq("route2.preset.reason_low_both_tv", r2_reason_is(tv_aux,tv_comp,.20f,.20f,"route2_low_both"), 1);
        expect_eq("route2.preset.reason_accept_real", r2_reason_is(real_aux,real_comp,.20f,.20f,"route2_consensus"), 1);
        expect_eq("route2.preset.reason_sentinel", r2_reason_is(real_aux,-1.0f,.20f,.20f,"complete_neg"), 1);

        /* explicit A/B tier 0.50/0.30 */
        r2_env_set(NULL,"0.50","0.30");
        expect_eq("route2.tier5030.cfg", r2_cfg_is(0.50f,0.30f), 1);
        expect_eq("route2.tier5030.tv_reject", gate(2,0.0f,tv_aux,tv_comp,0), 0);
        expect_eq("route2.tier5030.real_pass", gate(2,0.0f,real_aux,real_comp,0), 1);
        expect_eq("route2.tier5030.aux_low", gate(2,0.0f,.40f,.60f,0), 0);
        expect_eq("route2.tier5030.comp_low", gate(2,0.0f,.60f,.25f,0), 0);
        expect_eq("route2.tier5030.boundary_pass", gate(2,0.0f,.50f,.30f,0), 1);
        expect_eq("route2.tier5030.aux_0499_reject", gate(2,0.0f,.499f,.30f,0), 0);
        expect_eq("route2.tier5030.comp_0299_reject", gate(2,0.0f,.50f,.299f,0), 0);

        /* explicit A/B tier 0.80/0.50 */
        r2_env_set(NULL,"0.80","0.50");
        expect_eq("route2.tier8050.cfg", r2_cfg_is(0.80f,0.50f), 1);
        expect_eq("route2.tier8050.tv_reject", gate(2,0.0f,tv_aux,tv_comp,0), 0);
        expect_eq("route2.tier8050.real_pass", gate(2,0.0f,real_aux,real_comp,0), 1);
        expect_eq("route2.tier8050.boundary_pass", gate(2,0.0f,.80f,.50f,0), 1);
        expect_eq("route2.tier8050.aux_0799_reject", gate(2,0.0f,.799f,.50f,0), 0);
        expect_eq("route2.tier8050.comp_0499_reject", gate(2,0.0f,.80f,.499f,0), 0);

        /* explicit knobs override the preset field by field */
        r2_env_set("1","0.80",NULL);
        expect_eq("route2.override.aux_cfg", r2_cfg_is(0.80f,0.20f), 1);
        expect_eq("route2.override.aux_050_reject", gate(2,0.0f,.50f,.50f,0), 0);
        expect_eq("route2.override.aux_090_pass", gate(2,0.0f,.90f,.50f,0), 1);
        r2_env_set("1",NULL,"0.50");
        expect_eq("route2.override.comp_cfg", r2_cfg_is(0.20f,0.50f), 1);
        r2_env_set("1","0",NULL);
        expect_eq("route2.override.zero_disables_aux", r2_cfg_is(0.0f,0.20f), 1);
        expect_eq("route2.override.zero_aux_low_pass", gate(2,0.0f,tv_aux,.50f,0), 1);
        expect_eq("route2.override.zero_aux_comp_low_reject", gate(2,0.0f,tv_aux,.10f,0), 0);
        r2_env_set(NULL,"0.50",NULL);
        expect_eq("route2.single.aux_only_cfg", r2_cfg_is(0.50f,0.0f), 1);
        expect_eq("route2.single.aux_only_reject", gate(2,0.0f,.40f,.001f,0), 0);
        expect_eq("route2.single.aux_only_pass", gate(2,0.0f,.50f,.001f,0), 1);
        r2_env_set(NULL,NULL,"0.50");
        expect_eq("route2.single.comp_only_cfg", r2_cfg_is(0.0f,0.50f), 1);
        expect_eq("route2.single.comp_only_reject", gate(2,0.0f,.001f,.40f,0), 0);
        expect_eq("route2.single.comp_only_pass", gate(2,0.0f,.001f,.50f,0), 1);

        /* malformed / non-preset env values are ignored */
        r2_env_set("1","abc",NULL);
        expect_eq("route2.invalid.aux_abc_keeps_preset", r2_cfg_is(0.20f,0.20f), 1);
        r2_env_set("1","-0.1",NULL);
        expect_eq("route2.invalid.aux_neg_ignored", r2_cfg_is(0.20f,0.20f), 1);
        r2_env_set("1","1.5",NULL);
        expect_eq("route2.invalid.aux_gt1_ignored", r2_cfg_is(0.20f,0.20f), 1);
        r2_env_set("1","0.5x",NULL);
        expect_eq("route2.invalid.aux_junk_ignored", r2_cfg_is(0.20f,0.20f), 1);
        r2_env_set("1","",NULL);
        expect_eq("route2.invalid.aux_empty_ignored", r2_cfg_is(0.20f,0.20f), 1);
        r2_env_set("0",NULL,NULL);
        expect_eq("route2.invalid.guard0_no_preset", r2_cfg_is(0.0f,0.0f), 1);
        r2_env_set("true",NULL,NULL);
        expect_eq("route2.invalid.guard_true_no_preset", r2_cfg_is(0.0f,0.0f), 1);
        r2_env_set(NULL,"1","0");
        expect_eq("route2.boundary.aux1_comp0_cfg", r2_cfg_is(1.0f,0.0f), 1);
        expect_eq("route2.boundary.aux1_reject_below", gate(2,0.0f,.999f,.999f,0), 0);
        expect_eq("route2.boundary.aux1_pass_exact", gate(2,0.0f,1.0f,0.0f,0), 1);

        r2_env_clear();
        expect_eq("route2.cleanup.cfg_zero", r2_cfg_is(0.0f,0.0f), 1);
        expect_eq("route2.cleanup.default_pass", gate(2,0.0f,tv_aux,tv_comp,0), 1);
    }

    /* ---- 7. timing21 / fragmented21 JSON parsing boundaries ---- */
    const char *ok = "{\"wake_dur_ms\":1600,\"max_gap_ms\":920}";
    expect_eq("timing.wake_dur", t21(ok,"\"wake_dur_ms\""),1600);
    expect_eq("timing.max_gap", t21(ok,"\"max_gap_ms\""),920);
    expect_eq("timing.spaced", t21("{\"wake_dur_ms\" : 1200 ,\"x\":1}","\"wake_dur_ms\""),1200);
    expect_eq("timing.missing", t21("{\"x\":1}","\"wake_dur_ms\""),-1);
    expect_eq("timing.negative", t21("{\"wake_dur_ms\":-5}","\"wake_dur_ms\""),-1);
    expect_eq("timing.over60000", t21("{\"wake_dur_ms\":60001}","\"wake_dur_ms\""),-1);
    expect_eq("timing.at60000", t21("{\"wake_dur_ms\":60000}","\"wake_dur_ms\""),60000);
    expect_eq("timing.quoted", t21("{\"wake_dur_ms\":\"1200\"}","\"wake_dur_ms\""),-1);
    expect_eq("timing.trailing_junk", t21("{\"wake_dur_ms\":1200x}","\"wake_dur_ms\""),-1);
    expect_eq("timing.no_colon", t21("{\"wake_dur_ms\" 1200}","\"wake_dur_ms\""),-1);
    expect_eq("frag.dur1600 gap920 long-window", frag(ok,1760),0);
    expect_eq("frag.dur1800 gap1000", frag("{\"wake_dur_ms\":1800,\"max_gap_ms\":1000}",1760),1);
    expect_eq("frag.dur1760 boundary", frag("{\"wake_dur_ms\":1760,\"max_gap_ms\":1000}",1760),0);
    expect_eq("frag.dur1761", frag("{\"wake_dur_ms\":1761,\"max_gap_ms\":1000}",1760),1);
    expect_eq("frag.gap999", frag("{\"wake_dur_ms\":1800,\"max_gap_ms\":999}",1760),0);
    expect_eq("frag.gap1000", frag("{\"wake_dur_ms\":1800,\"max_gap_ms\":1000}",1760),1);
    expect_eq("frag.missing_gap", frag("{\"wake_dur_ms\":5000}",1760),0);
    expect_eq("frag.over60000_gap", frag("{\"wake_dur_ms\":5000,\"max_gap_ms\":60001}",1760),0);
    expect_eq("dispersed.gap500", t21("{\"max_gap_ms\":500}","\"max_gap_ms\"")>=500,1);
    expect_eq("dispersed.gap499", t21("{\"max_gap_ms\":499}","\"max_gap_ms\"")>=500,0);
    expect_eq("dispersed.missing", t21("{}","\"max_gap_ms\"")>=500,0);

    /* ---- 8. route selection and R24b promotion helpers ---- */
    expect_eq("route.primary", kws_route_for(0,1,1,1,1),0);
    expect_eq("route.aux.plain", kws_route_for(1,0,0,0,0),1);
    expect_eq("route.aux.consensus", kws_route_for(1,1,1,0,0),2);
    expect_eq("route.aux.overlap", kws_route_for(1,0,1,0,0),3);
    expect_eq("route.wake19.strong", kws_route_for(1,1,1,1,1),4);
    expect_eq("route.wake19.weak", kws_route_for(1,0,0,1,0),5);
    expect_eq("route.r24b.3+cross", kws_route_r24b(3,1),7);
    expect_eq("route.r24b.3-nocross", kws_route_r24b(3,0),3);
    expect_eq("route.r24b.1+cross", kws_route_r24b(1,1),1);
    expect_eq("route.r24b.2+cross", kws_route_r24b(2,1),2);
    expect_eq("route.r24b.4+cross", kws_route_r24b(4,1),4);
    expect_eq("route.r24b.0+cross", kws_route_r24b(0,1),0);
    expect_eq("route.r24b.7+cross", kws_route_r24b(7,1),7);
    expect_eq("cross24.set", kws_cross24("{\"event\":\"keyword\",\"cross24\":1}"),1);
    expect_eq("cross24.zero", kws_cross24("{\"event\":\"keyword\",\"cross24\":0}"),0);
    expect_eq("cross24.missing", kws_cross24("{\"event\":\"keyword\"}"),0);

    /* ---- 9. same-utterance repeat ring ---- */
    expect_eq("repeat.empty", lat_same_utterance(16000),0);
    lat_note_review(16000,0);
    expect_eq("repeat.exact", lat_same_utterance(16000),1);
    expect_eq("repeat.within_800ms", lat_same_utterance(16000+12800),1);
    expect_eq("repeat.beyond_800ms", lat_same_utterance(16000+12801),0);
    lat_note_review(16000+12801,0);
    expect_eq("repeat.ring.has_two", g_lat_reviews==2 && g_lat_repeat==0,1);
    lat_note_review(16000,1);
    expect_eq("repeat.counted", g_lat_reviews==3 && g_lat_repeat==1,1);

    /* ---- 10. Muse measured R24b/R25 regression cases (2026-12-22) ----
     * Source: D:\Codex\2026-12-20\lx04\outputs\R24-validation\
     *         R24b-validation.md + R24b-followup.md (reported via chat).
     * These pin the current rule outcome at the measured feature values so
     * an R25 rule change cannot silently move these rows.
     */

    /* blind-202 ("你好小陈"): 3-way FP, route=5 (wake19, strong19=0),
     * gap=280ms, cnn=0.0489, aux=0.9987, complete=0.989. */
    expect_eq("muse.blind202.route5_measured_fp", gate(5,.0489f,.9987f,.989f,0),1);
    expect_eq("muse.blind202.route4_measured_fp", gate(4,.0489f,.9987f,.989f,0),1);
    expect_eq("muse.blind202.route5_cnn_1e-7_rejected", gate(5,1e-7f,.9987f,.989f,0),0);
    expect_eq("muse.blind202.gap280_not_dispersed",
        t21("{\"max_gap_ms\":280}","\"max_gap_ms\"")>=500,0);
    expect_eq("muse.blind202.main_gap280_passes", gate(0,.0489f,.9987f,.989f,0),1);
    expect_eq("muse.blind202.dispersed_complete989_passes", gate(0,.0489f,.9987f,.989f,1),1);
    expect_eq("muse.blind202.route7_clause1_would_pass", gate(7,.0489f,.9987f,.989f,0),1);

    /* audit12-114: 3-way FN, aux=0.9958, complete=0.436. */
    expect_eq("muse.audit114.route4_comp_below_050", gate(4,0.0f,.9958f,.436f,0),0);
    expect_eq("muse.audit114.route5_comp_below_050", gate(5,1e-3f,.9958f,.436f,0),0);
    expect_eq("muse.audit114.main_weak_cnn_cutoff_050", gate(0,1e-7f,.9958f,.436f,0),0);
    expect_eq("muse.audit114.main_strong_cnn_passes", gate(0,1e-3f,.9958f,.436f,0),1);
    expect_eq("muse.audit114.main_dispersed_085_blocks", gate(0,1e-3f,.9958f,.436f,1),0);
    expect_eq("muse.audit114.route1_weak_cnn", gate(1,1e-7f,.9958f,.436f,0),0);
    expect_eq("muse.audit114.route3_clause1_would_pass", gate(3,1e-7f,.9958f,.436f,0),1);
    expect_eq("muse.audit114.route7_clause1_would_pass", gate(7,1e-7f,.9958f,.436f,0),1);

    /* audit12-206: 3-way FN, aux=0.8873, complete=0.7018. */
    expect_eq("muse.audit206.main_weak_aux", gate(0,1e-5f,.8873f,.7018f,0),0);
    expect_eq("muse.audit206.main_strong_passes", gate(0,1e-3f,.8873f,.7018f,0),1);
    expect_eq("muse.audit206.main_dispersed_085_blocks", gate(0,1e-3f,.8873f,.7018f,1),0);
    expect_eq("muse.audit206.route3_cnn_1e-5_reject", gate(3,1e-5f,.8873f,.7018f,0),0);
    expect_eq("muse.audit206.route3_cnn_1e-4_pass", gate(3,1e-4f,.8873f,.7018f,0),1);
    expect_eq("muse.audit206.route7_rescue_misses_aux_8873", gate(7,1e-5f,.8873f,.7018f,0),0);
    expect_eq("muse.audit206.route5_aux_below_090", gate(5,1e-3f,.8873f,.7018f,0),0);
    expect_eq("muse.audit206.route4_aux_below_090", gate(4,0.0f,.8873f,.7018f,0),0);

    /* mixed0.02-61: 3-way FN, aux=0.7606, complete=0.1858. */
    expect_eq("muse.mixed61.route3_aux_below_085", gate(3,1e-3f,.7606f,.1858f,0),0);
    expect_eq("muse.mixed61.route7_rescue_aux_below_090", gate(7,1e-3f,.7606f,.1858f,0),0);
    expect_eq("muse.mixed61.main_weak_aux", gate(0,1e-5f,.7606f,.1858f,0),0);
    expect_eq("muse.mixed61.route5_aux_below_090", gate(5,1e-3f,.7606f,.1858f,0),0);

    /* mixed0.02-97: 3-way FN, aux=0.5079, complete≈0. */
    expect_eq("muse.mixed97.complete_zero_main", gate(0,1e-3f,.5079f,0.0f,0),0);
    expect_eq("muse.mixed97.complete_zero_route1", gate(1,1e-3f,.5079f,0.0f,0),0);
    expect_eq("muse.mixed97.route3_aux_below_085", gate(3,1e-3f,.5079f,0.0f,0),0);

    /* ---- 11. R25 dual anchor / strong-anchor retention (anchor25.h) ---- */
    {
        Anchor25 st; int alt=0, e;
        /* Baseline strong ticket: votes=3, best=8 at off=2 (age 2 hops). */
        anchor25_reset(&st);
        e=anchor25_step(&st,100000,3,0,8.f,2,3,4.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.strong.no_emit",e,0);
        expect_eq("a25.strong.waiting4",st.waiting,4);
        expect_eq("a25.strong.anchor",(long)st.anchor,100000-2*1280);
        expect_eq("a25.strong.weak_only",st.weak_only,0);
        expect_eq("a25.strong.has_strong",st.has_strong,1);
        expect_eq("a25.strong.not_dual",st.alt_anchor==st.anchor,1);
        for(int i=0;i<3;i++)
            e=anchor25_step(&st,100000+(i+1)*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.strong.waiting1",st.waiting,1);
        e=anchor25_step(&st,100000+4*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.strong.emit_4hops",e,1);
        expect_eq("a25.strong.no_alt",alt,0);

        /* Weak-only spike: peak>=8 + companion>5, no strong ticket follows.
         * Tail anchor = last hop with v_now>5 inside the look-ahead. */
        anchor25_reset(&st); alt=0;
        e=anchor25_step(&st,200000,1,0,8.5f,0,2,8.5f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.weak.trigger",e==0 && st.waiting==4 && st.weak_only==1,1);
        expect_eq("a25.weak.anchor_spike",(long)st.anchor,200000);
        anchor25_step(&st,201280,1,0,7.0f,0,2,6.0f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.weak.tail_updated",(long)st.alt_anchor,201280);
        anchor25_step(&st,202560,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        anchor25_step(&st,203840,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.weak.waiting1",st.waiting,1);
        e=anchor25_step(&st,205120,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.weak.emit",e,1);
        expect_eq("a25.weak.emit_alt",alt,1);
        expect_eq("a25.weak.primary_kept",(long)st.anchor,200000);
        expect_eq("a25.weak.alt_is_tail",(long)st.alt_anchor,201280);

        /* Weak-only spike with no tail hop >5: no dual anchor. */
        anchor25_reset(&st); alt=0;
        anchor25_step(&st,210000,1,0,8.2f,0,2,8.2f,0,-1000.f,0,0,1,&alt);
        for(int i=1;i<=4;i++)
            e=anchor25_step(&st,210000+i*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.weak.no_tail_no_dual",e==1 && alt==0,1);
        expect_eq("a25.weak.no_tail_alt_eq_anchor",st.alt_anchor==st.anchor,1);

        /* Strong-anchor retention (audit12-91): weak spike at T, strong ticket
         * at T+2 upgrades to the baseline anchor and restarts the baseline
         * wait; weak and baseline runs must emit the same anchor on the same
         * hop with no dual flag. */
        {
            Anchor25 sw, sb; int altw=0, altb=0, ew=0, eb=0;
            anchor25_reset(&sw); anchor25_reset(&sb);
            anchor25_step(&sw,300000,1,0,8.2f,0,2,8.2f,0,-1000.f,0,0,1,&altw);
            anchor25_step(&sb,300000,1,0,8.2f,0,2,8.2f,0,-1000.f,0,0,0,&altb);
            anchor25_step(&sw,301280,1,0,6.f,1,2,6.f,0,-1000.f,0,0,1,&altw);
            anchor25_step(&sb,301280,1,0,6.f,1,2,6.f,0,-1000.f,0,0,0,&altb);
            anchor25_step(&sw,302560,3,1,7.5f,1,3,7.f,0,-1000.f,0,0,1,&altw);
            anchor25_step(&sb,302560,3,1,7.5f,1,3,7.f,0,-1000.f,0,0,0,&altb);
            expect_eq("a25.retain.weak_cleared",sw.weak_only,0);
            expect_eq("a25.retain.anchor_matches_baseline",(long)sw.anchor,(long)sb.anchor);
            expect_eq("a25.retain.wait_matches_baseline",sw.waiting,sb.waiting);
            expect_eq("a25.retain.strong_anchor_value",(long)sw.anchor,302560-1280);
            for(int k=1;k<=3;k++){
                ew=anchor25_step(&sw,302560+k*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&altw);
                eb=anchor25_step(&sb,302560+k*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,0,&altb);
            }
            expect_eq("a25.retain.both_waiting1",sw.waiting==1 && sb.waiting==1,1);
            expect_eq("a25.retain.no_early_emit",ew,0);
            ew=anchor25_step(&sw,302560+4*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,1,&altw);
            eb=anchor25_step(&sb,302560+4*1280,0,0,0.f,0,0,0.f,0,-1000.f,0,0,0,&altb);
            expect_eq("a25.retain.emit_same_hop",ew==1 && eb==1,1);
            expect_eq("a25.retain.no_dual_after_upgrade",altw,0);
        }

        /* Spike ticket criteria and WAKE13_WEAK=0 baseline lock. */
        anchor25_reset(&st);
        anchor25_step(&st,210000,1,0,8.0f,0,1,8.0f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.spike.needs_companion",st.waiting,0);
        anchor25_reset(&st);
        anchor25_step(&st,210000,1,0,7.9f,0,2,7.9f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.spike.peak_below_8",st.waiting,0);
        anchor25_reset(&st);
        anchor25_step(&st,210000,1,0,8.0f,0,2,8.0f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.spike.peak8_companion_true",st.waiting!=0 && st.weak_only==1,1);
        anchor25_reset(&st);
        anchor25_step(&st,210000,1,0,8.5f,0,2,8.5f,0,-1000.f,0,0,0,&alt);
        expect_eq("a25.spike.disabled_when_weak0",st.waiting,0);

        /* Weak trigger during a strong wait is ignored (baseline no-retrigger). */
        anchor25_reset(&st);
        anchor25_step(&st,400000,3,0,7.5f,0,3,7.5f,0,-1000.f,0,0,1,&alt);
        anchor25_step(&st,401280,1,0,8.5f,0,2,8.5f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.strong_wait.weak_ignored",
            st.anchor==400000 && st.waiting==3 && st.weak_only==0 &&
            st.alt_anchor==st.anchor,1);

        /* cross24 still accumulates during a weak wait window. */
        anchor25_reset(&st);
        anchor25_step(&st,500000,1,0,8.5f,0,2,8.5f,0,-1000.f,0,0,1,&alt);
        anchor25_step(&st,501280,1,0,6.f,1,2,6.f,3,6.2f,1,0,1,&alt);
        expect_eq("a25.weak.cross24_kept",st.cross24,1);

        /* wake19 baseline ticket and strong wake13 override. */
        anchor25_reset(&st);
        anchor25_step(&st,600000,0,0,0.f,0,0,0.f,3,6.5f,1,0,1,&alt);
        expect_eq("a25.wake19.trigger",
            st.fast_path==1 && st.waiting==5 && st.anchor==600000,1);
        anchor25_step(&st,601280,3,0,8.f,0,3,8.f,0,-1000.f,0,0,1,&alt);
        expect_eq("a25.wake19.strong13_overrides",
            st.fast_path==0 && st.anchor==601280 && st.waiting==4,1);
    }

    /* ---- 12. R25 gate25.h helpers: alt parsing, span, JSON rewrite ---- */
    expect_eq("g25.alt.present", kws_alt_fed("{\"event\":\"keyword\",\"alt_fed_samples\":12345}"), 12345);
    expect_eq("g25.alt.missing", kws_alt_fed("{\"event\":\"keyword\"}"), -1);
    expect_eq("g25.alt.negative", kws_alt_fed("{\"alt_fed_samples\":-1}"), -1);
    expect_eq("g25.alt.quoted", kws_alt_fed("{\"alt_fed_samples\":\"12\"}"), -1);
    expect_eq("g25.alt.trailing_junk", kws_alt_fed("{\"alt_fed_samples\":12x}"), -1);
    expect_eq("g25.alt.zero", kws_alt_fed("{\"alt_fed_samples\":0}"), 0);
    expect_eq("g25.span.ok", kws_dual_span_ok(1000,1000+1280), 1);
    expect_eq("g25.span.same_reject", kws_dual_span_ok(1000,1000), 0);
    expect_eq("g25.span.earlier_reject", kws_dual_span_ok(1000,900), 0);
    expect_eq("g25.span.max_ok", kws_dual_span_ok(1000,1000+KWS_DUAL_MAX_SAMPLES), 1);
    expect_eq("g25.span.over_max", kws_dual_span_ok(1000,1001+KWS_DUAL_MAX_SAMPLES), 0);
    {
        char buf[256]; char *nl;
        strcpy(buf, "{\"event\":\"keyword\",\"fed_samples\":1000,\"fed_ms\":62,\"alt_fed_samples\":3000}");
        size_t plen=strlen(buf); nl=buf+plen;
        expect_eq("g25.patch.grow_rc", kws_patch_anchor(buf,&plen,sizeof buf,buf,&nl,3000), 0);
        expect_eq("g25.patch.grow_content", strcmp(buf,
            "{\"event\":\"keyword\",\"fed_samples\":3000,\"fed_ms\":187,\"alt_fed_samples\":3000}")==0, 1);
        expect_eq("g25.patch.grow_len", (long)plen, (long)strlen(buf));
        expect_eq("g25.patch.nl_moved", nl==buf+plen, 1);
        expect_eq("g25.patch.shrink_rc", kws_patch_anchor(buf,&plen,sizeof buf,buf,&nl,999), 0);
        expect_eq("g25.patch.shrink_content", strcmp(buf,
            "{\"event\":\"keyword\",\"fed_samples\":999,\"fed_ms\":62,\"alt_fed_samples\":3000}")==0, 1);
        expect_eq("g25.patch.shrink_len", (long)plen, (long)strlen(buf));
    }
    {
        char buf[32]; char *nl; size_t plen;
        strcpy(buf, "{\"fed_samples\":1,\"fed_ms\":0}");
        plen=strlen(buf); nl=buf+plen;
        expect_eq("g25.patch.too_small_rc", kws_patch_anchor(buf,&plen,sizeof buf,buf,&nl,999999), -1);
        expect_eq("g25.patch.too_small_unchanged", strcmp(buf,"{\"fed_samples\":1,\"fed_ms\":0}")==0, 1);
    }

    /* ---- 13. R25 route3 rejection reason classifier (route25.h) ---- */
    {
        char rb[96];
        expect_eq("r25.r3.pass_c1", (long)route25_route3(0.f,.98f,.30f,0), 1);
        route25_route3_reason(0.f,.98f,.30f,0,rb,sizeof rb);
        expect_eq("r25.r3.pass_c1_reason", strcmp(rb,"accept_c1")==0, 1);
        expect_eq("r25.r3.fail_below_c1", (long)route25_route3(0.f,.979f,.99f,0), 0);
        expect_eq("r25.r3.pass_c2", (long)route25_route3(.0001f,.85f,.50f,0), 1);
        expect_eq("r25.r3.pass_c3", (long)route25_route3(0.f,.90f,.90f,1), 1);
        route25_route3_reason(0.f,.90f,.90f,1,rb,sizeof rb);
        expect_eq("r25.r3.pass_c3_reason", strcmp(rb,"accept_c3")==0, 1);
        /* Typical early-anchor spike positive: aux .90 (<.98), cnn 5e-5 (<1e-4). */
        expect_eq("r25.r3.reject_aux_cnn", (long)route25_route3(.00005f,.90f,.60f,0), 0);
        route25_route3_reason(.00005f,.90f,.60f,0,rb,sizeof rb);
        expect_eq("r25.r3.reason_aux_cnn", strcmp(rb,"rej|c1:aux|c2:cnn")==0, 1);
        route25_route3_reason(.00005f,.90f,.60f,1,rb,sizeof rb);
        expect_eq("r25.r3.reason_r7_comp", strcmp(rb,"rej|c1:aux|c2:cnn|c3:comp")==0, 1);
        expect_eq("r25.r3.r7_rescues", (long)route25_route3(.00005f,.90f,.90f,1), 1);
        expect_eq("r25.r3.reject_low_comp", (long)route25_route3(.01f,.99f,.20f,0), 0);
        route25_route3_reason(.01f,.99f,.20f,0,rb,sizeof rb);
        expect_eq("r25.r3.reason_low_comp", strcmp(rb,"rej|c1:comp|c2:comp")==0, 1);
        route25_route45_reason(5,1e-7f,.95f,.80f,rb,sizeof rb);
        expect_eq("r25.r45.reason_cnn", strcmp(rb,"rej|cnn<1e-6")==0, 1);
        expect_eq("r25.r45.pass", (long)route25_route45(5,1.e-6f,.90f,.50f), 1);
        expect_eq("r25.r45.route4_no_cnn", (long)route25_route45(4,0.f,.90f,.50f), 1);
    }

    /* ---- 14. R25 lazy cnn/complete path equivalence ---- */
    expect_eq("r25.lazy.route4_skip",
        (long)route25_route45(4,0.f,.95f,.80f)==(long)route25_route45(4,.99f,.95f,.80f), 1);
    expect_eq("r25.lazy.r3_c1_skip", (long)route25_route3(0.f,.99f,.31f,0), 1);
    expect_eq("r25.lazy.r3_c3_skip", (long)route25_route3(0.f,.92f,.92f,1), 1);
    expect_eq("r25.lazy.r3_c2_needs_cnn",
        (long)route25_route3(0.f,.90f,.60f,0)==0 &&
        (long)route25_route3(.0002f,.90f,.60f,0)==1, 1);
    expect_eq("r25.lazy.r5_prefix_reject", (long)route25_route45(5,0.f,.89f,.90f), 0);

    /* ---- 15. R25 GATEWAY_PCM_TEE read-only non-blocking PCM tee (pcmtee.h) ---- */
    {
        PcmTeeConfig c;
        ptee_test_unset_env();
        /* 15.1 env parsing / defaults: default must be completely off */
        expect_eq("tee.cfg.default_off", pcmtee_config_from_env(&c), 0);
        expect_eq("tee.cfg.default_enabled0", c.enabled, 0);
        setenv("GATEWAY_PCM_TEE", "0", 1); setenv("TEE_PATH", "/tmp/ptee-x", 1);
        expect_eq("tee.cfg.switch0_off", pcmtee_config_from_env(&c), 0);
        setenv("GATEWAY_PCM_TEE", "1", 1); unsetenv("TEE_PATH");
        expect_eq("tee.cfg.missing_path_off", pcmtee_config_from_env(&c), 0);
        setenv("TEE_PATH", "/tmp/ptee-x", 1);
        expect_eq("tee.cfg.on_ok", pcmtee_config_from_env(&c), 1);
        expect_eq("tee.cfg.on_enabled", c.enabled, 1);
        expect_eq("tee.cfg.default_segment_bytes", (long)c.segment_bytes, 1920000);
        expect_eq("tee.cfg.default_keep0", c.keep_segments, 0);
        expect_eq("tee.cfg.default_log_ms", c.log_interval_ms, 60000);
        expect_eq("tee.cfg.default_retry_ms", c.retry_ms, 1000);
        expect_eq("tee.cfg.default_timeout_ms", c.write_timeout_ms, 100);
        setenv("TEE_MODE", "fifo", 1); setenv("TEE_SEGMENT_SECS", "2", 1);
        setenv("TEE_KEEP_SEGMENTS", "3", 1); setenv("TEE_LOG_SECS", "0", 1);
        setenv("TEE_RETRY_MS", "25", 1); setenv("TEE_WRITE_TIMEOUT_MS", "0", 1);
        setenv("TEE_DROP_LOG", "/tmp/ptee-stats.log", 1);
        expect_eq("tee.cfg.parsed_ok", pcmtee_config_from_env(&c), 1);
        expect_eq("tee.cfg.mode_fifo", c.mode, PTEE_MODE_FIFO);
        expect_eq("tee.cfg.segment_2s", (long)c.segment_bytes, 64000);
        expect_eq("tee.cfg.keep3", c.keep_segments, 3);
        expect_eq("tee.cfg.log_off", c.log_interval_ms, 0);
        expect_eq("tee.cfg.retry25", c.retry_ms, 25);
        expect_eq("tee.cfg.timeout0", c.write_timeout_ms, 0);
        expect_eq("tee.cfg.drop_log_path", strcmp(c.drop_log, "/tmp/ptee-stats.log") == 0, 1);
        ptee_test_unset_env();

        /* 15.2 default-off: start is a no-op, push returns 0, no file appears */
        {
            char td[128];
            expect_eq("tee.off.mkdtemp", ptee_test_mkdtemp(td, sizeof td), 1);
            char fp[300]; snprintf(fp, sizeof fp, "%s/nope.s16", td);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig off; memset(&off, 0, sizeof off);
            off.enabled = 0; snprintf(off.path, sizeof off.path, "%s", fp);
            expect_eq("tee.off.start_rc0", pcmtee_start(t, &off), 0);
            expect_eq("tee.off.not_started", t->thread_started, 0);
            uint8_t buf[64], orig[64]; ptee_test_rng(buf, sizeof buf, 7);
            memcpy(orig, buf, sizeof buf);
            expect_eq("tee.off.push_rc0", pcmtee_push(t, buf, sizeof buf), 0);
            expect_eq("tee.off.no_counters", (long)(t->written_bytes + t->dropped_chunks + t->open_err), 0);
            expect_eq("tee.off.no_file", access(fp, F_OK) != 0, 1);
            expect_eq("tee.off.buf_unchanged", memcmp(buf, orig, sizeof buf) == 0, 1);
            PcmTee zero; memset(&zero, 0, sizeof zero);
            expect_eq("tee.off.zero_ctx_push0", pcmtee_push(&zero, buf, sizeof buf), 0);
            pcmtee_stop(t);
            free(t);
        }

        /* 15.3 auto mode resolution */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char dslash[300]; snprintf(dslash, sizeof dslash, "%s/", td);
            expect_eq("tee.auto.dir_slash", pcmtee_resolve_mode(dslash, PTEE_MODE_AUTO), PTEE_MODE_DIR);
            expect_eq("tee.auto.dir_stat", pcmtee_resolve_mode(td, PTEE_MODE_AUTO), PTEE_MODE_DIR);
            char fifo[300]; snprintf(fifo, sizeof fifo, "%s/f", td); mkfifo(fifo, 0600);
            expect_eq("tee.auto.fifo_stat", pcmtee_resolve_mode(fifo, PTEE_MODE_AUTO), PTEE_MODE_FIFO);
            int ls = socket(AF_UNIX, SOCK_STREAM, 0);
            char sock[300]; snprintf(sock, sizeof sock, "%s/s.sock", td);
            struct sockaddr_un sa; memset(&sa, 0, sizeof sa); sa.sun_family = AF_UNIX;
            snprintf(sa.sun_path, sizeof sa.sun_path, "%s", sock);
            bind(ls, (struct sockaddr *)&sa, sizeof sa); listen(ls, 1);
            expect_eq("tee.auto.sock_stat", pcmtee_resolve_mode(sock, PTEE_MODE_AUTO), PTEE_MODE_UNIX);
            char newsock[300]; snprintf(newsock, sizeof newsock, "%s/new.sock", td);
            expect_eq("tee.auto.sock_suffix", pcmtee_resolve_mode(newsock, PTEE_MODE_AUTO), PTEE_MODE_UNIX);
            char nf[300]; snprintf(nf, sizeof nf, "%s/new.s16", td);
            expect_eq("tee.auto.file_missing", pcmtee_resolve_mode(nf, PTEE_MODE_AUTO), PTEE_MODE_FILE);
            expect_eq("tee.auto.explicit_over", pcmtee_resolve_mode(td, PTEE_MODE_FIFO), PTEE_MODE_FIFO);
            close(ls); unlink(sock); unlink(fifo);
        }

        /* 15.4 enabled file mode: written bytes are byte-identical */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char fp[300]; snprintf(fp, sizeof fp, "%s/out.s16", td);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_FILE;
            snprintf(cfg.path, sizeof cfg.path, "%s", fp);
            cfg.log_interval_ms = 0; cfg.retry_ms = 50; cfg.write_timeout_ms = 0;
            cfg.queue_slots = 16;
            expect_eq("tee.file.start", pcmtee_start(t, &cfg), 0);
            size_t sizes[] = {4096, 17, 2048, 1, 4096, 320, 4000, 2, 127, 3333};
            uint8_t all[32768]; size_t total = 0;
            for (unsigned i = 0; i < sizeof sizes / sizeof sizes[0]; i++) {
                uint8_t *chunk = malloc(sizes[i]);
                ptee_test_rng(chunk, sizes[i], 100 + i);
                size_t before = total;
                memcpy(all + total, chunk, sizes[i]);
                total += sizes[i];
                expect_eq("tee.file.push_full", pcmtee_push(t, chunk, sizes[i]), (long)sizes[i]);
                expect_eq("tee.file.src_unchanged", memcmp(chunk, all + before, sizes[i]) == 0, 1);
                free(chunk);
            }
            expect_eq("tee.file.flush", pcmtee_flush(t, 3000), 1);
            pcmtee_stop(t);
            expect_eq("tee.file.written_total", (long)t->written_bytes, (long)total);
            expect_eq("tee.file.dropped0", (long)t->dropped_chunks, 0);
            expect_eq("tee.file.open_err0", (long)t->open_err, 0);
            uint8_t *got = malloc(total);
            size_t gn = ptee_test_read_file(fp, got, total);
            expect_eq("tee.file.size", (long)gn, (long)total);
            expect_eq("tee.file.bytes_identical", gn == total && memcmp(got, all, total) == 0, 1);
            free(got); free(t);
        }

        /* 15.5 rolling directory: segments concatenate identically + prune */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char segdir[300]; snprintf(segdir, sizeof segdir, "%s/seg", td); mkdir(segdir, 0700);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_DIR;
            snprintf(cfg.path, sizeof cfg.path, "%s/", segdir);
            cfg.segment_bytes = 1024; cfg.keep_segments = 0;
            cfg.log_interval_ms = 0; cfg.retry_ms = 50; cfg.write_timeout_ms = 0;
            expect_eq("tee.dir.start", pcmtee_start(t, &cfg), 0);
            uint8_t all[3000]; ptee_test_rng(all, sizeof all, 55);
            for (int i = 0; i < 10; i++) pcmtee_push(t, all + i * 300, 300);
            expect_eq("tee.dir.flush", pcmtee_flush(t, 3000), 1);
            pcmtee_stop(t);
            expect_eq("tee.dir.written", (long)t->written_bytes, 3000);
            expect_eq("tee.dir.segments4", (long)t->segments, 4);
            expect_eq("tee.dir.dropped0", (long)t->dropped_chunks, 0);
            char names[8][520]; int nn = 0;
            DIR *d = opendir(segdir); struct dirent *de;
            while (d && (de = readdir(d)) && nn < 8) {
                if (strncmp(de->d_name, "pcm-", 4) == 0) {
                    snprintf(names[nn], sizeof names[nn], "%s/%s", segdir, de->d_name);
                    nn++;
                }
            }
            if (d) closedir(d);
            expect_eq("tee.dir.file_count4", nn, 4);
            qsort(names, (size_t)nn, sizeof names[0], ptee_test_path_cmp);
            uint8_t joined[3000]; size_t jn = 0;
            for (int i = 0; i < nn; i++) jn += ptee_test_read_file(names[i], joined + jn, sizeof joined - jn);
            expect_eq("tee.dir.joined_len", (long)jn, 3000);
            expect_eq("tee.dir.joined_identical", jn == 3000 && memcmp(joined, all, 3000) == 0, 1);
            /* keep newest 2 segments (and drop a stale older pcm file) */
            char segdir2[300]; snprintf(segdir2, sizeof segdir2, "%s/seg2", td); mkdir(segdir2, 0700);
            char stale[520]; snprintf(stale, sizeof stale, "%s/pcm-0000000000000-000001.s16", segdir2);
            uint8_t stale_b[8] = {1,2,3,4,5,6,7,8};
            FILE *sf = fopen(stale, "wb"); if (sf) { fwrite(stale_b, 1, sizeof stale_b, sf); fclose(sf); }
            PcmTee *t2 = calloc(1, sizeof *t2);
            PcmTeeConfig c2 = cfg; c2.segment_bytes = 600; c2.keep_segments = 2;
            snprintf(c2.path, sizeof c2.path, "%s", segdir2);
            expect_eq("tee.dir.keep_start", pcmtee_start(t2, &c2), 0);
            uint8_t a2[3000]; ptee_test_rng(a2, sizeof a2, 77);
            for (int i = 0; i < 10; i++) pcmtee_push(t2, a2 + i * 300, 300);
            expect_eq("tee.dir.keep_flush", pcmtee_flush(t2, 3000), 1);
            pcmtee_stop(t2);
            int files2 = 0; size_t bytes2 = 0;
            d = opendir(segdir2);
            while (d && (de = readdir(d))) {
                if (strncmp(de->d_name, "pcm-", 4) == 0) {
                    files2++;
                    char pth[520]; snprintf(pth, sizeof pth, "%s/%s", segdir2, de->d_name);
                    struct stat st; if (stat(pth, &st) == 0) bytes2 += st.st_size;
                }
            }
            if (d) closedir(d);
            expect_eq("tee.dir.keep_two_files", files2, 2);
            expect_eq("tee.dir.keep_two_bytes", (long)bytes2, 1200);
            expect_eq("tee.dir.stale_pruned", access(stale, F_OK) != 0, 1);
            free(t2); free(t);
        }

        /* 15.6 open failures: FIFO without reader, missing directory */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char fp[300]; snprintf(fp, sizeof fp, "%s/fifo", td); mkfifo(fp, 0600);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_FIFO;
            snprintf(cfg.path, sizeof cfg.path, "%s", fp);
            cfg.log_interval_ms = 0; cfg.retry_ms = 5000; cfg.write_timeout_ms = 0;
            expect_eq("tee.noreader.start", pcmtee_start(t, &cfg), 0);
            uint8_t b[100]; ptee_test_rng(b, sizeof b, 3);
            for (int i = 0; i < 5; i++) pcmtee_push(t, b, sizeof b);
            pcmtee_stop(t);
            expect_eq("tee.noreader.written0", (long)t->written_bytes, 0);
            expect_eq("tee.noreader.dropped5", (long)t->dropped_chunks, 5);
            expect_eq("tee.noreader.open_err1", (long)t->open_err, 1);
            free(t); unlink(fp);
            PcmTee *t2 = calloc(1, sizeof *t2);
            PcmTeeConfig c2 = cfg; c2.mode = PTEE_MODE_FILE;
            snprintf(c2.path, sizeof c2.path, "%s/no/such/dir/out.s16", td);
            expect_eq("tee.missingdir.start", pcmtee_start(t2, &c2), 0);
            pcmtee_push(t2, b, sizeof b);
            pcmtee_stop(t2);
            expect_eq("tee.missingdir.open_err", t2->open_err >= 1, 1);
            expect_eq("tee.missingdir.dropped1", (long)t2->dropped_chunks, 1);
            free(t2);
        }

        /* 15.7 blocked FIFO peer: push never blocks, drops counted accurately */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char fp[300]; snprintf(fp, sizeof fp, "%s/fifo", td); mkfifo(fp, 0600);
            int rd = open(fp, O_RDONLY | O_NONBLOCK);
            expect_eq("tee.block.reader_open", rd >= 0, 1);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_FIFO;
            snprintf(cfg.path, sizeof cfg.path, "%s", fp);
            cfg.log_interval_ms = 0; cfg.retry_ms = 50; cfg.write_timeout_ms = 0;
            cfg.queue_slots = PTEE_SLOTS;
            expect_eq("tee.block.start", pcmtee_start(t, &cfg), 0);
            uint8_t b[4096]; ptee_test_rng(b, sizeof b, 9);
            const int chunks = 200;
            uint64_t t0 = ptee_mono_ms();
            for (int i = 0; i < chunks; i++) pcmtee_push(t, b, sizeof b);
            uint64_t dt = ptee_mono_ms() - t0;
            expect_eq("tee.block.push_nonblocking", dt < 150, 1);
            ptee_sleep_us(120000);
            pcmtee_stop(t);
            uint64_t total = (uint64_t)chunks * sizeof b;
            expect_eq("tee.block.accounting", (long)(t->written_bytes + t->dropped_bytes), (long)total);
            expect_eq("tee.block.drops_counted", t->dropped_chunks > 0, 1);
            expect_eq("tee.block.chunk_identity", (long)t->dropped_chunks,
                      (long)(chunks - (int)(t->written_bytes / sizeof b)));
            int cap = -1;
#ifdef F_GETPIPE_SZ
            cap = fcntl(rd, F_GETPIPE_SZ);
#endif
            expect_eq("tee.block.written_bounded", cap > 0 ? t->written_bytes <= (uint64_t)cap : 1, 1);
            close(rd); free(t); unlink(fp);
        }

        /* 15.8 FIFO peer closes: EPIPE handled, process survives, reconnect works */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char fp[300]; snprintf(fp, sizeof fp, "%s/fifo", td); mkfifo(fp, 0600);
            int rd = open(fp, O_RDONLY | O_NONBLOCK);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_FIFO;
            snprintf(cfg.path, sizeof cfg.path, "%s", fp);
            cfg.log_interval_ms = 0; cfg.retry_ms = 30; cfg.write_timeout_ms = 30;
            expect_eq("tee.epipe.start", pcmtee_start(t, &cfg), 0);
            uint8_t c1[512], c2[512], c3[512];
            ptee_test_rng(c1, sizeof c1, 21); ptee_test_rng(c2, sizeof c2, 22); ptee_test_rng(c3, sizeof c3, 23);
            pcmtee_push(t, c1, sizeof c1);
            expect_eq("tee.epipe.flush1", pcmtee_flush(t, 2000), 1);
            uint8_t rbuf[512]; size_t rn = 0;
            for (int i = 0; i < 200 && rn < sizeof rbuf; i++) {
                ssize_t r = read(rd, rbuf + rn, sizeof rbuf - rn);
                if (r > 0) rn += (size_t)r; else ptee_sleep_us(1000);
            }
            expect_eq("tee.epipe.first_bytes", rn == sizeof c1 && memcmp(rbuf, c1, sizeof c1) == 0, 1);
            close(rd);
            pcmtee_push(t, c2, sizeof c2);
            for (int i = 0; i < 400 && t->write_err == 0; i++) ptee_sleep_us(1000);
            expect_eq("tee.epipe.write_err", t->write_err >= 1, 1);
            expect_eq("tee.epipe.dropped_chunk", t->dropped_chunks >= 1, 1);
            ptee_sleep_us(60000);
            int rd2 = open(fp, O_RDONLY | O_NONBLOCK);
            expect_eq("tee.epipe.reopen_reader", rd2 >= 0, 1);
            pcmtee_push(t, c3, sizeof c3);
            expect_eq("tee.epipe.flush2", pcmtee_flush(t, 2000), 1);
            expect_eq("tee.epipe.reconnected", t->reconnects >= 1, 1);
            expect_eq("tee.epipe.written_total", (long)t->written_bytes, (long)(sizeof c1 + sizeof c3));
            rn = 0;
            for (int i = 0; i < 200 && rn < sizeof rbuf; i++) {
                ssize_t r = read(rd2, rbuf + rn, sizeof rbuf - rn);
                if (r > 0) rn += (size_t)r; else ptee_sleep_us(1000);
            }
            expect_eq("tee.epipe.third_bytes", rn == sizeof c3 && memcmp(rbuf, c3, sizeof c3) == 0, 1);
            pcmtee_stop(t);
            close(rd2); free(t); unlink(fp);
        }

        /* 15.9 Unix socket: late listener reconnect, bytes identical, EPIPE safe */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char sock[300]; snprintf(sock, sizeof sock, "%s/x.sock", td);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_UNIX;
            snprintf(cfg.path, sizeof cfg.path, "%s", sock);
            cfg.log_interval_ms = 0; cfg.retry_ms = 20; cfg.write_timeout_ms = 20;
            expect_eq("tee.unix.start", pcmtee_start(t, &cfg), 0);
            uint8_t b1[256], b2[256], b3[256];
            ptee_test_rng(b1, sizeof b1, 31); ptee_test_rng(b2, sizeof b2, 32); ptee_test_rng(b3, sizeof b3, 33);
            pcmtee_push(t, b1, sizeof b1);
            for (int i = 0; i < 300 && t->open_err == 0; i++) ptee_sleep_us(1000);
            expect_eq("tee.unix.no_listener_open_err", t->open_err >= 1, 1);
            expect_eq("tee.unix.no_listener_dropped", t->dropped_chunks >= 1, 1);
            int ls = socket(AF_UNIX, SOCK_STREAM, 0);
            struct sockaddr_un sa; memset(&sa, 0, sizeof sa); sa.sun_family = AF_UNIX;
            snprintf(sa.sun_path, sizeof sa.sun_path, "%s", sock);
            bind(ls, (struct sockaddr *)&sa, sizeof sa); listen(ls, 2);
            ptee_sleep_us(40000);
            pcmtee_push(t, b2, sizeof b2);
            expect_eq("tee.unix.flush_after_listen", pcmtee_flush(t, 2000), 1);
            expect_eq("tee.unix.reconnected", t->reconnects >= 1, 1);
            int cs = -1;
            for (int i = 0; i < 300 && cs < 0; i++) { cs = accept(ls, NULL, NULL); if (cs < 0) ptee_sleep_us(1000); }
            expect_eq("tee.unix.accept", cs >= 0, 1);
            uint8_t rb[256]; size_t rn = 0;
            for (int i = 0; i < 300 && rn < sizeof rb; i++) {
                ssize_t r = read(cs, rb + rn, sizeof rb - rn);
                if (r > 0) rn += (size_t)r; else ptee_sleep_us(1000);
            }
            expect_eq("tee.unix.bytes_identical", rn == sizeof b2 && memcmp(rb, b2, sizeof b2) == 0, 1);
            close(cs);
            pcmtee_push(t, b3, sizeof b3);
            for (int i = 0; i < 400 && t->write_err == 0; i++) ptee_sleep_us(1000);
            expect_eq("tee.unix.peer_close_write_err", t->write_err >= 1, 1);
            expect_eq("tee.unix.peer_close_dropped", t->dropped_chunks >= 2, 1);
            pcmtee_stop(t);
            close(ls); unlink(sock); free(t);
        }

        /* 15.10 stats keys + TEE_DROP_LOG */
        {
            char td[128]; ptee_test_mkdtemp(td, sizeof td);
            char fp[300], sp[300]; snprintf(fp, sizeof fp, "%s/o.s16", td); snprintf(sp, sizeof sp, "%s/stats.log", td);
            PcmTee *t = calloc(1, sizeof *t);
            PcmTeeConfig cfg; memset(&cfg, 0, sizeof cfg);
            cfg.enabled = 1; cfg.mode = PTEE_MODE_FILE;
            snprintf(cfg.path, sizeof cfg.path, "%s", fp);
            snprintf(cfg.drop_log, sizeof cfg.drop_log, "%s", sp);
            cfg.log_interval_ms = 0; cfg.retry_ms = 50; cfg.write_timeout_ms = 0;
            expect_eq("tee.stats.start", pcmtee_start(t, &cfg), 0);
            uint8_t b[128]; ptee_test_rng(b, sizeof b, 11); pcmtee_push(t, b, sizeof b);
            expect_eq("tee.stats.flush", pcmtee_flush(t, 2000), 1);
            pcmtee_stop(t);
            char txt[4096]; size_t tn = ptee_test_read_file(sp, (uint8_t *)txt, sizeof txt - 1);
            txt[tn] = 0;
            expect_eq("tee.stats.has_written_key", strstr(txt, "\"tee_written_bytes\":128") != NULL, 1);
            expect_eq("tee.stats.has_dropped_key", strstr(txt, "\"tee_dropped_chunks\":0") != NULL, 1);
            expect_eq("tee.stats.has_open_err_key", strstr(txt, "\"tee_open_err\":0") != NULL, 1);
            expect_eq("tee.stats.has_summary", strstr(txt, "[pcm-tee] summary") != NULL, 1);
            free(t);
        }
    }

    /* ---- 16. R25 [diag] read-only diagnostic scores (HM_DIAG_SCORES) ---- */
    /* 16.1 env gate: only exactly "1" enables; unset/0/other stays OFF. */
    expect_eq("diag.env.unset", diag25_env_enabled(NULL), 0);
    expect_eq("diag.env.empty", diag25_env_enabled(""), 0);
    expect_eq("diag.env.zero", diag25_env_enabled("0"), 0);
    expect_eq("diag.env.one", diag25_env_enabled("1"), 1);
    expect_eq("diag.env.one_extra", diag25_env_enabled("10"), 0);
    expect_eq("diag.env.true", diag25_env_enabled("true"), 0);

    /* 16.2 exact format: null for skipped/unavailable scores, 0.000 for a
     * genuinely computed 0.0, never the other way round. */
    {
        Diag25Record r; char line[512];
        diag25_record_init(&r);
        r.wall_ms = 1700000000123ULL; r.mono_ms = 12345ULL;
        r.route = 2; r.cross24 = 1; r.decision = "reject";
        r.reason = "route2_low_aux";
        r.aux = 0.1234; r.complete = 0.044; r.cnn = -1.0;
        r.cnn_skipped = 1; r.guard2_thr_aux = 0.20; r.guard2_thr_complete = 0.20;
        r.review_ms = 87;
        diag25_format(line, sizeof line, &r);
        const char *want = "[diag] v=1 wall_ms=1700000000123 mono_ms=12345 route=2 cross24=1 decision=reject reason=route2_low_aux aux=0.123 complete=0.044 cnn=null cnn_skipped=1 peak_aux=null peak_aux_off_ms=null peak_complete=null peak_complete_off_ms=null guard2_thr_aux=0.20 guard2_thr_complete=0.20 tick_mask=null tick_missing=null window_complete=null review_ms=87";
        expect_eq("diag.fmt.exact_null", strcmp(line, want) == 0, 1);
        if (strcmp(line, want) != 0) printf("  got: %s\n", line);
        expect_eq("diag.fmt.21_fields", diag_token_count(line), 22);

        diag25_record_init(&r);
        r.wall_ms = 1; r.mono_ms = 2; r.route = 7; r.cross24 = 0;
        r.decision = "accept"; r.reason = "accept_c1";
        r.aux = 1.0; r.complete = 0.0; r.cnn = 0.0; r.cnn_skipped = 0;
        r.peak_aux = 0.5; r.peak_aux_off_ms = 120;
        r.peak_complete = 0.6; r.peak_complete_off_ms = 0;
        r.guard2_thr_aux = 0.20; r.guard2_thr_complete = 0.20;
        r.tick_mask = "1110"; r.tick_missing = 2; r.window_complete = 0;
        r.review_ms = 0;
        diag25_format(line, sizeof line, &r);
        expect_eq("diag.fmt.zero_not_null",
            strstr(line, " aux=1.000 complete=0.000 cnn=0.000 cnn_skipped=0 peak_aux=0.500 peak_aux_off_ms=120 peak_complete=0.600 peak_complete_off_ms=0 guard2_thr_aux=0.20 guard2_thr_complete=0.20 tick_mask=1110 tick_missing=2 window_complete=0 review_ms=0") != NULL, 1);

        diag25_record_init(&r);
        r.aux = -0.5; r.complete = -1.0; r.cnn = -1.0;
        r.reason = "bad reason\nx";
        diag25_format(line, sizeof line, &r);
        expect_eq("diag.fmt.neg_null",
            strstr(line, " reason=bad_reason_x aux=null complete=null cnn=null cnn_skipped=0 ") != NULL, 1);
        expect_eq("diag.fmt.null_tail",
            strstr(line, " tick_mask=null tick_missing=null window_complete=null review_ms=null") != NULL, 1);
        diag25_record_init(&r);
        expect_eq("diag.fmt.default_reason", strcmp(r.reason, "-") == 0, 1);
    }

    /* 16.3 rate limiter: <=120 lines per fixed 1-hour monotonic window. */
    {
        Diag25 d; diag25_init(&d);
        int ok = 0;
        for (int i = 0; i < 120; i++) ok += diag25_allow(&d, 1000);
        expect_eq("diag.rate.first120", ok, 120);
        expect_eq("diag.rate.121st", diag25_allow(&d, 1000), 0);
        expect_eq("diag.rate.before_rollover", diag25_allow(&d, 1000 + 3600000 - 1), 0);
        expect_eq("diag.rate.rollover", diag25_allow(&d, 1000 + 3600000), 1);
        int ok2 = 0;
        for (int i = 0; i < 300; i++) ok2 += diag25_allow(&d, 1000 + 3600000);
        expect_eq("diag.rate.second_window_remaining", ok2, 119);
        expect_eq("diag.rate.suppressed_counted", d.suppressed, 183);
        diag25_init(&d); ok = 0;
        for (int i = 0; i < 120; i++) ok += diag25_allow(&d, (uint64_t)i * 1000);
        expect_eq("diag.rate.sparse_120", ok, 120);
        expect_eq("diag.rate.sparse_denied", diag25_allow(&d, 3599999), 0);
        expect_eq("diag.rate.sparse_roll", diag25_allow(&d, 3600000), 1);
    }

    /* 16.4 OFF emits zero [diag] lines; ON emits one well-formed line per
     * decision; decision outcomes are identical between OFF and ON. */
    {
        char path[64], first[1024];
        int saved;
        int dec_off[DIAG_NPROF], dec_on[DIAG_NPROF];

        unsetenv("HM_DIAG_SCORES");
        r2_env_set("1", NULL, NULL);
        saved = diag_redirect_stderr(path, sizeof path);
        gate_diag_init();
        for (int i = 0; i < DIAG_NPROF; i++) {
            DiagProfile p = diag_profiles[i];
            dec_off[i] = diag_sim_one(p.route, p.cross24, p.cnn, p.aux, p.complete, p.skip);
        }
        diag_restore_stderr(saved);
        expect_eq("diag.off.unset_flag", g_diag_on, 0);
        expect_eq("diag.off.unset_zero_lines", diag_count_substr(path, "[diag]", first, sizeof first), 0);
        unlink(path);

        setenv("HM_DIAG_SCORES", "0", 1);
        saved = diag_redirect_stderr(path, sizeof path);
        gate_diag_init();
        for (int i = 0; i < DIAG_NPROF; i++) {
            DiagProfile p = diag_profiles[i];
            diag_sim_one(p.route, p.cross24, p.cnn, p.aux, p.complete, p.skip);
        }
        diag_restore_stderr(saved);
        expect_eq("diag.off.zero_flag", g_diag_on, 0);
        expect_eq("diag.off.zero_zero_lines", diag_count_substr(path, "[diag]", first, sizeof first), 0);
        unlink(path);

        r2_env_set("1", NULL, NULL);
        setenv("HM_DIAG_SCORES", "1", 1);
        saved = diag_redirect_stderr(path, sizeof path);
        gate_diag_init();
        for (int i = 0; i < DIAG_NPROF; i++) {
            DiagProfile p = diag_profiles[i];
            dec_on[i] = diag_sim_one(p.route, p.cross24, p.cnn, p.aux, p.complete, p.skip);
        }
        diag_restore_stderr(saved);
        expect_eq("diag.on.flag", g_diag_on, 1);
        expect_eq("diag.on.one_line_per_decision",
            diag_count_substr(path, "[diag] v=1 wall_ms=", first, sizeof first), DIAG_NPROF);
        expect_eq("diag.on.total_diag_lines",
            diag_count_substr(path, "[diag]", first, sizeof first), DIAG_NPROF);
        expect_eq("diag.on.line_21_fields", diag_token_count(first), 22);
        {
            unsigned long long wms = 0, mms = 0;
            sscanf(first, "[diag] v=1 wall_ms=%llu mono_ms=%llu", &wms, &mms);
            expect_eq("diag.on.wall_ms_epoch", wms > 1600000000000ULL, 1);
            expect_eq("diag.on.mono_ms_valid", mms > 0, 1);
        }
        expect_eq("diag.on.route2_low_both_line",
            diag_file_contains(path, " route=2 cross24=1 decision=reject reason=route2_low_both aux=0.002 complete=0.044 cnn=null cnn_skipped=1 "), 1);
        expect_eq("diag.on.route2_low_aux_line",
            diag_file_contains(path, " route=2 cross24=0 decision=reject reason=route2_low_aux aux=0.001 complete=0.200 cnn=null cnn_skipped=1 "), 1);
        expect_eq("diag.on.guard2_20_20",
            diag_file_contains(path, " guard2_thr_aux=0.20 guard2_thr_complete=0.20 "), 1);
        expect_eq("diag.on.route4_accept_cnn_null",
            diag_file_contains(path, " route=4 cross24=0 decision=accept reason=accept aux=0.900 complete=0.500 cnn=null cnn_skipped=1 "), 1);
        expect_eq("diag.on.route5_cnn_zero_not_null",
            diag_file_contains(path, " route=5 cross24=0 decision=reject reason=rej|cnn<1e-6 aux=0.900 complete=0.500 cnn=0.000 cnn_skipped=0 "), 1);
        expect_eq("diag.on.route7_rescue_accept",
            diag_file_contains(path, " route=7 cross24=1 decision=accept reason=accept_c3 "), 1);
        expect_eq("diag.on.tracked_unavailable_null",
            diag_file_contains(path, " peak_aux=null peak_aux_off_ms=null peak_complete=null peak_complete_off_ms=null ") &&
            diag_file_contains(path, " tick_mask=null tick_missing=null window_complete=null review_ms=87"), 1);
        {
            int same = 1;
            for (int i = 0; i < DIAG_NPROF; i++) if (dec_on[i] != dec_off[i]) same = 0;
            expect_eq("diag.decisions_identical_on_off", same, 1);
        }
        unlink(path);

        /* 16.5 emit path rate limit: 125 decisions -> 120 lines. */
        saved = diag_redirect_stderr(path, sizeof path);
        gate_diag_init();
        for (int i = 0; i < 125; i++) {
            verify_diag_aux = 0.5f; verify_diag_complete = 0.5f;
            verify_diag_cnn = -1.0f; verify_cnn_skipped = 1;
            gate_diag_note_decision(2, 1, 0, 0, "route2_low_aux", 10);
        }
        diag_restore_stderr(saved);
        expect_eq("diag.on.emit_capped_120",
            diag_count_substr(path, "[diag]", first, sizeof first), 120);
        unlink(path);

        /* 16.6 guard thresholds are the active route2 config (factual). */
        r2_env_set(NULL, NULL, NULL);
        setenv("HM_DIAG_SCORES", "1", 1);
        saved = diag_redirect_stderr(path, sizeof path);
        gate_diag_init();
        diag_sim_one(2, 1, -1.0f, 0.002f, 0.044f, 1);
        diag_restore_stderr(saved);
        expect_eq("diag.on.guard2_default_00",
            diag_file_contains(path, " guard2_thr_aux=0.00 guard2_thr_complete=0.00 ") &&
            diag_file_contains(path, " decision=accept reason=route2_consensus "), 1);
        unlink(path);

        unsetenv("HM_DIAG_SCORES");
        r2_env_clear();
        gate_diag_init();
    }

    /* ---- 17. R25.1 strict route guards (route25.h) ---- */
    {
        char rb[96];
        unsetenv("ROUTE_GUARD_STRICT");
        unsetenv("ROUTE4_CHECK_CNN");
        unsetenv("ROUTE4_MIN_CNN");
        unsetenv("ROUTE37_MIN_CNN");
        unsetenv("ROUTE1_MIN_CNN");
        r2_env_clear();

        /* 17.1 default off preserves R25 behavior */
        expect_eq("r251.default.r4_no_cnn", (long)route25_route45_guarded(4, 0.0f, .95f, .95f, route25_route4_min_cnn_eff()), 1);
        expect_eq("r251.default.r7_c3_no_cnn", (long)route25_route3_guarded(0.0f, .95f, .95f, 1, route25_route3_min_cnn_eff()), 1);
        expect_eq("r251.default.r1_min_zero", route25_route1_min_cnn_eff() == 0.0f, 1);

        /* 17.2 ROUTE_GUARD_STRICT=1 activates all 4 route guards */
        setenv("ROUTE_GUARD_STRICT", "1", 1);
        {
            Route25Route2Guard g;
            route25_route2_config(&g);
            expect_eq("r251.strict.r2_cfg", g.min_aux == 0.85f && g.min_complete == 0.50f, 1);
            /* Both 72h route2 false wakes blocked */
            expect_eq("r251.strict.r2_block_1228_2034", (long)route25_route2_guard(.761f, .801f, g.min_aux, g.min_complete), 0);
            expect_eq("r251.strict.r2_block_1229_1238", (long)route25_route2_guard(.217f, .332f, g.min_aux, g.min_complete), 0);
            /* Real wake 08:47:26 passes */
            expect_eq("r251.strict.r2_pass_real", (long)route25_route2_guard(.987f, .996f, g.min_aux, g.min_complete), 1);
        }
        /* route4 requires cnn >= 1e-6 */
        expect_eq("r251.strict.r4_block_zero", (long)route25_route45_guarded(4, 0.0f, .996f, .994f, route25_route4_min_cnn_eff()), 0);
        route25_route45_guarded_reason(4, 0.0f, .996f, .994f, route25_route4_min_cnn_eff(), rb, sizeof rb);
        expect_eq("r251.strict.r4_reason", strcmp(rb, "rej|r4_cnn") == 0, 1);
        expect_eq("r251.strict.r4_pass_1e6", (long)route25_route45_guarded(4, 1e-6f, .996f, .994f, route25_route4_min_cnn_eff()), 1);
        expect_eq("r251.strict.r4_neg_sentinel", (long)route25_route45_guarded(4, 0.0f, .996f, -1.0f, route25_route4_min_cnn_eff()), -1);

        /* route3/route7 require cnn >= 1e-6 (closes c1/c3 cnn-skip bypass) */
        expect_eq("r251.strict.r7_c3_block_zero", (long)route25_route3_guarded(0.0f, .956f, .997f, 1, route25_route3_min_cnn_eff()), 0);
        expect_eq("r251.strict.r3_c1_block_zero", (long)route25_route3_guarded(0.0f, .990f, .600f, 0, route25_route3_min_cnn_eff()), 0);
        expect_eq("r251.strict.r7_c3_pass_1e6", (long)route25_route3_guarded(1e-6f, .956f, .997f, 1, route25_route3_min_cnn_eff()), 1);

        /* route1 floor = 1e-6 */
        expect_eq("r251.strict.r1_min_1e6", route25_route1_min_cnn_eff() == 1e-6f, 1);

        /* 17.3 explicit env overrides win over strict preset */
        setenv("ROUTE4_MIN_CNN", "0", 1);
        setenv("ROUTE37_MIN_CNN", "0", 1);
        setenv("ROUTE1_MIN_CNN", "0", 1);
        setenv("ROUTE2_MIN_AUX", "0.50", 1);
        expect_eq("r251.override.r4_off", (long)route25_route45_guarded(4, 0.0f, .95f, .95f, route25_route4_min_cnn_eff()), 1);
        expect_eq("r251.override.r37_off", (long)route25_route3_guarded(0.0f, .95f, .95f, 1, route25_route3_min_cnn_eff()), 1);
        expect_eq("r251.override.r1_off", route25_route1_min_cnn_eff() == 0.0f, 1);
        {
            Route25Route2Guard g;
            route25_route2_config(&g);
            expect_eq("r251.override.r2_aux", g.min_aux == 0.50f && g.min_complete == 0.50f, 1);
        }

        /* 17.4 standalone ROUTE4_CHECK_CNN=1 works without strict */
        unsetenv("ROUTE_GUARD_STRICT");
        unsetenv("ROUTE4_MIN_CNN");
        setenv("ROUTE4_CHECK_CNN", "1", 1);
        expect_eq("r251.standalone.r4_check", route25_route4_min_cnn_eff() == 1e-6f, 1);

        unsetenv("ROUTE4_CHECK_CNN");
        unsetenv("ROUTE37_MIN_CNN");
        unsetenv("ROUTE1_MIN_CNN");
        r2_env_clear();
    }

    /* ---- 18. R25.2 route0 weak_agree env override (route25.h) ---- */
    {
        unsetenv("ROUTE0_WEAK_AUX");
        unsetenv("ROUTE0_WEAK_MIN_COMPLETE");
        expect_eq("r252.default.r0_weak_aux", route25_route0_weak_aux() == 0.98f, 1);
        expect_eq("r252.default.r0_weak_comp", route25_route0_weak_min_complete() == 0.0f, 1);

        setenv("ROUTE0_WEAK_AUX", "0.90", 1);
        setenv("ROUTE0_WEAK_MIN_COMPLETE", "0.50", 1);
        expect_eq("r252.override.r0_weak_aux", route25_route0_weak_aux() == 0.90f, 1);
        expect_eq("r252.override.r0_weak_comp", route25_route0_weak_min_complete() == 0.50f, 1);

        setenv("ROUTE0_WEAK_AUX", "bad", 1);
        setenv("ROUTE0_WEAK_MIN_COMPLETE", "1.5", 1);
        expect_eq("r252.invalid.r0_weak_aux", route25_route0_weak_aux() == 0.98f, 1);
        expect_eq("r252.invalid.r0_weak_comp", route25_route0_weak_min_complete() == 0.0f, 1);

        unsetenv("ROUTE0_WEAK_AUX");
        unsetenv("ROUTE0_WEAK_MIN_COMPLETE");
    }

    if(failed){printf("%d of %d checks FAILED\n",failed,checks);return 1;}
    printf("%d checks passed\n",checks);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'test.c'
    p.write_text(harness, encoding='utf-8')
    exe = Path(d) / 'test.exe'
    subprocess.run([sys.argv[1] if len(sys.argv) > 1 else 'cc', str(p), '-o', str(exe), '-pthread'], check=True)
    subprocess.run([str(exe)], check=True, stderr=subprocess.DEVNULL)
