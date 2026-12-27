"""Build an isolated source copy. This gate requires an offline binary prefix."""
from pathlib import Path
import argparse
import shutil


def replace_once(text,old,new):
    if text.count(old)!=1:
        raise ValueError('unexpected gate source: '+old)
    return text.replace(old,new)


def prepare(dest,ordered=False,white=False):
    here=Path(__file__).resolve().parent
    src=here.parent/'field-r23b'/'source'
    gate=(src/'gate5.c').read_text(encoding='utf8')
    verify=(src/'verify11.c').read_text(encoding='utf8')
    helper=(here/'background25.c').read_text(encoding='utf8').split('int main(void)')[0]
    helper+=r"""
#include <unistd.h>
#include <string.h>
#include <errno.h>
int bg25_init(void){
    unsigned char block[8+3*1920*4];
    size_t pos=0;
    while(pos<sizeof block){
        ssize_t r=read(0,block+pos,sizeof block-pos);
        if(r<0 && errno==EINTR)continue;
        if(r<=0)return -1;
        pos+=r;
    }
    if(memcmp(block,"BG25LAB1",8))return -1;
    memcpy(mean,block+8,sizeof mean);
    memcpy(sd,block+8+sizeof mean,sizeof sd);
    memcpy(weight,block+8+sizeof mean+sizeof sd,sizeof weight);
    for(int i=0;i<1920;i++)
        if(!isfinite(mean[i]) || !isfinite(sd[i]) || sd[i]<=0 ||
           !isfinite(weight[i]))return -1;
    return 0;
}
void bg25_observe(const float *data,int frames,int route){
    if(frames!=42)return;
    int64_t start=ns();
    memcpy(x,data,sizeof x);
    double y=score();
    fprintf(stderr,"[bg25] route=%d score=%.7f ms=%.6f\n",route,y,(ns()-start)/1e6);
}
"""
    if white:
        helper=(here/"ordered_whiten.c").read_text(encoding="utf8")
    elif ordered:
        helper=(here/"ordered25.c").read_text(encoding="utf8")
    marker='static void *audio_pump(void *arg) {'
    gate=replace_once(gate,marker,marker+"""
    extern int bg25_init(void);
    if(bg25_init()!=0)_exit(65);""")
    gate=replace_once(gate,'if (r == 0) break;\n        if (ring_append',r'''if (r == 0) {
            fprintf(stderr,"[bg25-input] bytes=%llu eof=1\n",(unsigned long long)g_write_pos);
            break;
        }
        if (ring_append''')
    marker='int r = wake13_review;'
    verify=replace_once(verify,marker,marker+"""
    extern void bg25_observe(const float *,int,int);
    bg25_observe(enc,(int)t_enc,r);""")
    build=(src/'build.ps1').read_text(encoding='utf8')
    build=replace_once(build,'"$PSScriptRoot/fbank.c"','"$PSScriptRoot/fbank.c" "$PSScriptRoot/bg25.c"')
    shutil.copytree(src,dest)
    if white:
        shutil.copyfile(here/"ordered25.c",dest/"ordered25.c")
    for name,text in [('gate5.c',gate),('verify11.c',verify),('bg25.c',helper),('build.ps1',build)]:
        (dest/name).write_bytes(text.encode())


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('dest',type=Path)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--white',action='store_true')
    mode.add_argument('--ordered',action='store_true')
    args=parser.parse_args()
    prepare(args.dest,args.ordered,args.white)
