#pragma once
/* Offline only. Never mutates the decision or waits for the primary recognizer. */
#include <sys/socket.h>
#include <math.h>
struct margin_packet { int64_t tick; float target; float margin; };
static int margin_fd[2]={-1,-1};
static struct margin_packet margin_history[32];

static void margin_setup(void){
    if(!getenv("MATE_MARGIN_FILE"))return;
    if(socketpair(AF_UNIX,SOCK_DGRAM,0,margin_fd)<0)
        margin_fd[0]=margin_fd[1]=-1;
}
static void margin_child(void){
    if(margin_fd[1]<0)return;
    close(margin_fd[0]);
    char value[32];
    snprintf(value,sizeof(value),"%d",margin_fd[1]);
    setenv("MATE_MARGIN_FD",value,1);
}
static void margin_drain(void){
    if(margin_fd[0]<0)return;
    struct margin_packet p;
    for(int n=0;n<64;n++){
        ssize_t got=recv(margin_fd[0],&p,sizeof(p),MSG_DONTWAIT);
        if(got<0)break;
        if(got!=sizeof(p) || p.tick<450 || (p.tick-450)%320 ||
           !isfinite(p.target) || !isfinite(p.margin))continue;
        fprintf(stderr,"[shadow25-score] %lld %.4f %.4f\n",(long long)p.tick,p.target,p.margin);
        margin_history[((p.tick-450)/320)%32]=p;
    }
}
static void margin_observe(int64_t samples,int original){
    if(margin_fd[0]<0 || samples<4000)return;
    margin_drain();
    int64_t fed=samples/16;
    int64_t early=450+((fed+200-450)/320)*320;
    for(int n=0;n<2;n++){
        int64_t tick=early+n*320;
        struct margin_packet p=margin_history[((tick-450)/320)%32];
        if(p.tick!=tick)
            fprintf(stderr,"[shadow25] fed=%lld original=%d tick=%lld missing\n",
                (long long)fed,original,(long long)tick);
        else
            fprintf(stderr,"[shadow25] fed=%lld original=%d tick=%lld target=%.4f margin=%.4f\n",
                (long long)fed,original,(long long)tick,p.target,p.margin);
    }
}
