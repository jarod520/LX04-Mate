#include <math.h>
#include <stdio.h>
#include "params11.h"
float temporal10(const float *x,int n) {
    if(n!=42||!x)return -1;
    float z[46][128]={{0}},v[96]={0};
    for(int t=0;t<n;t++)for(int j=0;j<128;j++){
        float y=(x[128*t+j]-center10[j])/scale10[j];
        if(!isfinite(y))return -1;
        z[t+2][j]=y>6?6:y< -6?-6:y;
    }
    for(int t=0;t<n;t++){
        float h[48];
        for(int i=0;i<48;i++)h[i]=bias10[i];
        for(int k=0;k<640;k++){
            const float a=z[t+k/128][k%128];
            for(int i=0;i<48;i++)h[i]+=a*kernel10[k*48+i];
        }
        for(int i=0;i<48;i++){
            if(h[i]>v[i])v[i]=h[i];
            if(h[i]>0)v[48+i]+=h[i]/42;
        }
    }
    float q[4],mx=-INFINITY,den=0;
    for(int i=0;i<4;i++){
        q[i]=offset10[i];
        for(int j=0;j<96;j++)q[i]+=v[j]*out10[4*j+i];
        if(q[i]>mx)mx=q[i];
    }
    for(int i=0;i<4;i++)den+=expf(q[i]-mx);
    return expf(q[0]-mx)/den;
}
int allow10(float old,float score){
    return (old>=.30f&&score>=.20f)||(old>=.00001f&&score>=.50f)||(old>=.000001f&&score>=.90f);
}
