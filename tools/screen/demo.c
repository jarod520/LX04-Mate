#include <sys/socket.h>
#include <sys/un.h>
#include <string.h>
#include <unistd.h>
#include <stdio.h>
int main(int n,char**v){
    const char *msg[]={
        "{\"state\":\"idle\"}",
        "{\"state\":\"listening\"}",
        "{\"state\":\"thinking\"}",
        "{\"state\":\"speaking\",\"text\":\"一加一等于二。\"}",
        "{\"state\":\"ack\",\"text\":\"我在\"}",
        "{\"state\":\"question\",\"text\":\"一加一等于几？\"}",
        "{\"state\":\"filler\",\"text\":\"我想想\"}",
        "{\"state\":\"hearing\"}"};
    if(n!=2||strlen(v[1])!=1||*v[1]<'0'||*v[1]>'7')return 2;
    int fd=socket(AF_UNIX,SOCK_DGRAM,0);
    struct sockaddr_un u={.sun_family=AF_UNIX,.sun_path="/dev/lx04-mate-screen/ui.sock"};
    const char *s=msg[*v[1]-'0'];
    if(sendto(fd,s,strlen(s),MSG_DONTWAIT,(void*)&u,sizeof(u))<0){perror("test");return 3;}
    close(fd);
    return 0;
}
