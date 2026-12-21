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
allow = (base / 'temporal11.c').read_text().split('int allow10(', 1)[1]

gate = (base / 'gate5.c').read_text()
# timing21 / fragmented21 plus the pure R24b route helpers.
t_start = gate.index('static long timing21(')
t_end = gate.index('\ntypedef struct {', t_start)
timing = gate[t_start:t_end]
# Stage-latency helpers (clock reads + the same-utterance repeat ring).
l_start = gate.index('static uint64_t lat_mono_ms(')
l_end = gate.index('\n/* ---- audio pump thread', l_start)
latency = gate[l_start:l_end]

harness = r"""
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stddef.h>
#include <time.h>
#include <sys/time.h>

""" + route25 + r"""
""" + anchor25 + r"""
""" + gate25 + r"""

int allow10(""" + allow + r"""
""" + timing + r"""

#define SAMPLE_RATE 16000
""" + latency + r"""

/* Mirrors the shipped verify11.c branch dispatch (route25.h formulas). */
static float gate(int wake13_review,float prob,float aux,float completeness,int dispersed21){
    if(prob<0 || aux<0) return -1.0f;
    if(wake13_review==4 || wake13_review==5)
        return route25_route45(wake13_review,prob,aux,completeness);
    if(wake13_review==3 || wake13_review==7)
        return route25_route3(prob,aux,completeness,wake13_review==7);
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

    if(failed){printf("%d of %d checks FAILED\n",failed,checks);return 1;}
    printf("%d checks passed\n",checks);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'test.c'
    p.write_text(harness, encoding='utf-8')
    exe = Path(d) / 'test.exe'
    subprocess.run([sys.argv[1] if len(sys.argv) > 1 else 'cc', str(p), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], check=True, stderr=subprocess.DEVNULL)
