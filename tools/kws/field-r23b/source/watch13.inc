/* Secondary detector reads the same ring without blocking the audio pump.
 * The main thread owns verification and all writes to the gateway. */
extern float step13(const int16_t*,int);
extern float logit19;
static int altpipe[2];
static volatile int end_alt;
static void *watch13(void *unused){
    (void)unused;
    int16_t hop[1360];
    float recent[6]={0},fast[6]={0};int fast_path=0;
    int cross24=0; /* R24b: wake19 also strong during the wake13 wait window */
    int warm=0,hold=0,waiting=0,strong=0; uint64_t anchor=0; float peak=0;
    uint64_t end=1280,blocked=0;
    while(!__atomic_load_n(&end_alt,__ATOMIC_ACQUIRE)){
        pthread_mutex_lock(&g_ring_mu);
        uint64_t available=g_write_pos/2;
        pthread_mutex_unlock(&g_ring_mu);
        if(available<end+40){usleep(10000);continue;}
        if(available>end+16000){
            end=((available-40)/1280)*1280;
            warm=hold=waiting=0;cross24=0;
            memset(recent,0,sizeof recent);memset(fast,0,sizeof fast);
            log_msg("[wake13] delayed; reset window\n");
        }
        uint64_t start=end>=1320?end-1320:0;
        int pad=end>=1320?0:40;
        if(pad)memset(hop,0,80);
        size_t got=ring_extract(start*2,(end+40)*2,(uint8_t*)(hop+pad));
        if(got!=sizeof(hop)-pad*2){end+=1280;warm=0;continue;}
        if(pcm_rms((uint8_t*)hop,sizeof hop)>.0015)hold=6;
        if(warm<22)warm++;
        float v=step13(hop,hold>0 && warm>=12 && end>=blocked);
        if(hold)hold--;
        memmove(recent,recent+1,5*sizeof(float));
        recent[5]=v;memmove(fast,fast+1,5*sizeof(float));fast[5]=logit19;
        int nv=0,of=0;float mx=-1000;
        for(int j=0;j<6;j++){
            if(fast[j]>5.f)nv++;
            if(fast[j]>mx){mx=fast[j];of=5-j;}
        }
        int votes=0,high=0;float best=-1000;int off=0;
        for(int j=0;j<6;j++){
            if(recent[j]>7.f)votes++; if(recent[j]>11.f)high++;
            if(recent[j]>best){best=recent[j];off=5-j;}
        }
        if((!waiting || fast_path) && votes>=3){
            fast_path=0;cross24=0;
            anchor=end-off*1280;
            peak=best;strong=0;waiting=5;
        }
        if(!waiting && nv>=3 && mx>=6.f){
            fast_path=1;cross24=0;anchor=end-of*1280;peak=mx;strong=0;waiting=6;
        }
        if(waiting && !fast_path && high>=4)strong=1;
        /* R24b: during a wake13 wait window, >=3 of the last 6 wake19 frames
         * above 5 with peak >= 6 means both detectors agree on this utterance.
         * The flag travels with the candidate line so the gate never races on
         * a shared variable. */
        if(waiting && !fast_path && nv>=3 && mx>=6.f)cross24=1;
        if(waiting && --waiting==0){
            char msg[384];
            int c24=fast_path?0:cross24;
            int len=snprintf(msg,sizeof msg,
                "{\"event\":\"keyword\",\"keyword\":\"%s\",\"fed_samples\":%llu,\"fed_ms\":%llu,\"tier\":\"real\",\"source\":\"%s\",\"consensus\":%d,\"strong19\":%d,\"cross24\":%d,\"t_wall_ms\":%llu}\n",
                KW_WAKE_UTF8,(unsigned long long)anchor,(unsigned long long)(anchor/16),fast_path?"wake19":"wake13",strong,fast_path && peak>=7.f,c24,(unsigned long long)lat_wall_ms());
            if(len>0 && len<(int)sizeof msg){
                ssize_t w=write(altpipe[1],msg,(size_t)len);
                if(w==len)log_msg("[wake13] candidate fed=%llu peak=%.2f cross24=%d\n",(unsigned long long)anchor,peak,c24);
            }
            fast_path=0;cross24=0;blocked=end+16000;
            memset(recent,0,sizeof recent);memset(fast,0,sizeof fast);
        }
        end+=1280;
    }
    return NULL;
}
