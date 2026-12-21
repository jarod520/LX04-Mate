"""Extract and execute the actual field gate decision with fixed, non-audio scores."""
from pathlib import Path
import subprocess, tempfile, sys
base=Path(__file__).resolve().parent/'source'
s=(base/'verify11.c').read_text()
decision=s[s.index('    if(prob<0 || aux<0)'):s.index('\ndone:',s.index('    if(prob<0 || aux<0)'))]
allow=(base/'temporal11.c').read_text().split('int allow10(',1)[1]
code="""
#include <stdio.h>
#include <assert.h>
static float v;
static float complete12(void* a,int b){return v;}
int allow10("""+allow+"""
static float gate(int wake13_review,float prob,float aux,float completeness,int dispersed21){
    v=completeness;
    void *enc=NULL;int t_enc=42;
"""+decision+"""
    return prob;
}
int main(void){
    assert(gate(3,1e-7f,.48f,1,0)==0);
    assert(gate(3,.00002f,.979f,1,0)==0);
    assert(gate(3,.001f,.91f,.49f,0)==0);
    assert(gate(3,.001f,.91f,.51f,0)==1);
    assert(gate(3,.000001f,.99f,.29f,0)==0);
    assert(gate(3,.000001f,.99f,.31f,0)==1);
    assert(gate(0,.00005f,.95f,.99f,0)==0);
    assert(gate(0,.00005f,.999f,.99f,0)==1);
    assert(gate(0,.95f,.999f,.999f,0)==1);
    assert(gate(0,.95f,.999f,.20f,1)==0);
    assert(gate(3,.1f,1,-1,0)<0);
    assert(gate(4,.00000001f,.99f,.98f,0)==1);
    assert(gate(5,.00000001f,.99f,.98f,0)==0);
    puts("13 checks passed");
}
"""
with tempfile.TemporaryDirectory() as d:
    p=Path(d)/'test.c'
    p.write_text(code,encoding='utf-8')
    exe=Path(d)/'test.exe'
    subprocess.run([sys.argv[1] if len(sys.argv)>1 else 'cc',str(p),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True,stderr=subprocess.DEVNULL)
